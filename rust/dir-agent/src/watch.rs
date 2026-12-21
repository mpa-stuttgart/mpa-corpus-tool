//! What changes under the sources, as it happens.
//!
//! Not a poll: a corpus of 200 000 files cannot be walked every minute, and a
//! change that takes an hour to notice is a search that answers from a file
//! that no longer says that.
//!
//! The watcher reports a PATH, not a diff — the platform is told the file and
//! asks for its revision itself. That keeps the decision about what a change
//! costs in the one place that knows; a watcher that guessed would eventually
//! guess that a touched file needs re-analysing.
//!
//! What it listens to is what can change a file's CONTENT: a create, a write,
//! a removal, a rename (`moves_content`). Not a read. inotify reports every
//! open, and this agent opens every file it reports to hash it — so a watcher
//! that took an open for a change re-read and re-reported the whole share
//! about twice a second, forever (2026-10-04: 11 GB read from 135 MB in under
//! a minute, every round one message naming all 20 000 files, and the bytes
//! of a file somebody opened queued behind it). Nor a change of metadata:
//! a revision is a hash of the bytes, and a `chmod` or an access time does not
//! move it.
//!
//! Two things it does that a file watcher usually does not:
//!
//! * **A directory that goes takes an unknown number of files with it.** The
//!   platform deletes by name, so a removed folder would leave the rows below
//!   it behind. A folder removal therefore triggers a complete listing of that
//!   project — the one message that is allowed to delete what it does not
//!   mention.
//! * **A container's members are the offer.** A project folder appearing on
//!   the share is a new thing to bind, and nobody should have to restart an
//!   agent for it, so the offer list is re-announced.

use std::collections::{BTreeSet, HashMap};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use notify::event::{AccessKind, AccessMode, EventKind, ModifyKind, RemoveKind, RenameMode};
use notify::{RecursiveMode, Watcher};
use serde_json::json;
use tokio::sync::mpsc;
use tokio_tungstenite::tungstenite::protocol::Message;

use crate::agent::{Agent, BATCH, Bound, Outbox, send_inventory};
use crate::config::{Config, Mode};
use crate::scan;
use crate::scan::Entry;

/// How long changes are collected before anything is sent. A save in an editor
/// is three file system events, and a copy of a folder is thousands.
const SETTLE: Duration = Duration::from_millis(400);
/// How often a source that could not be watched is tried again — a share
/// mounted after the laptop woke up should not need a restart.
const REARM: Duration = Duration::from_secs(60);

pub async fn run(agent: Arc<Agent>, bound: Bound, out: Outbox) {
    let (tx, mut rx) = mpsc::unbounded_channel::<notify::Event>();
    let mut watcher = match notify::recommended_watcher(move |result| match result {
        Ok(event) => {
            let _ = tx.send(event);
        }
        Err(err) => log::warn!("the watcher stumbled: {err}"),
    }) {
        Ok(watcher) => watcher,
        Err(err) => {
            log::error!(
                "no file watcher on this machine ({err}) — changes will only be seen on the next connection"
            );
            return;
        }
    };
    let mut watched: BTreeSet<PathBuf> = BTreeSet::new();
    arm(&mut watcher, &agent, &mut watched);

    let mut rearm = tokio::time::interval(REARM);
    rearm.tick().await;
    loop {
        let first = tokio::select! {
            _ = rearm.tick() => { arm(&mut watcher, &agent, &mut watched); continue }
            event = rx.recv() => match event { Some(event) => event, None => return },
        };
        let mut batch = vec![first];
        let settle = tokio::time::sleep(SETTLE);
        tokio::pin!(settle);
        loop {
            tokio::select! {
                _ = &mut settle => break,
                event = rx.recv() => match event {
                    Some(event) => batch.push(event),
                    None => break,
                },
            }
        }
        apply(&agent, &bound, &out, batch).await;
    }
}

/// Watch every source that can be watched right now, and say so once per
/// source rather than once per attempt.
fn arm(watcher: &mut dyn Watcher, agent: &Agent, watched: &mut BTreeSet<PathBuf>) {
    for source in &agent.config.sources {
        if watched.contains(&source.path) {
            continue;
        }
        match watcher.watch(&source.path, RecursiveMode::Recursive) {
            Ok(()) => {
                watched.insert(source.path.clone());
                log::info!("watching {} ({})", source.path.display(), source.name);
            }
            Err(err) => log::warn!(
                "not watching {} yet ({err}) — trying again every {}s",
                source.path.display(),
                REARM.as_secs()
            ),
        }
    }
}

/// Whether an event can mean that a file's bytes are different now.
///
/// A file closed after WRITING is the one access that counts — it is how a
/// long write announces that it is finished. Every other access is a read,
/// most of them this agent's own, and a metadata change (permissions, times)
/// leaves the bytes, and so the revision, where they were.
pub fn moves_content(kind: &EventKind) -> bool {
    match kind {
        EventKind::Access(AccessKind::Close(AccessMode::Write)) => true,
        EventKind::Access(_) => false,
        EventKind::Modify(ModifyKind::Metadata(_)) => false,
        _ => true,
    }
}

/// The folders this event took away, if any. A removal by rename counts: the
/// path is gone from where the platform knows it, and what was below it went
/// along.
///
/// The PATHS and not a flag, because a folder that went in one project says
/// nothing about the other four. A batch of file system events routinely
/// touches every watched directory at once — a reconnect reads them all — and
/// a flag would make one deleted folder re-list the whole machine.
fn folders_gone(event: &notify::Event) -> Vec<PathBuf> {
    let gone: Vec<PathBuf> = match event.kind {
        EventKind::Remove(RemoveKind::Folder) => event.paths.clone(),
        EventKind::Remove(RemoveKind::Any)
        | EventKind::Remove(RemoveKind::Other)
        | EventKind::Modify(ModifyKind::Name(RenameMode::From))
        | EventKind::Modify(ModifyKind::Name(RenameMode::Any)) => {
            // The path is gone, so the file system can no longer say what it
            // was. Anything with a suffix is taken for a file — the cost of
            // being wrong is one extra listing, and the cost of the opposite
            // is rows for files nobody holds any more.
            event
                .paths
                .iter()
                .filter(|p| !p.exists() && p.extension().is_none())
                .cloned()
                .collect()
        }
        _ => Vec::new(),
    };
    gone
}

async fn apply(agent: &Arc<Agent>, bound: &Bound, out: &Outbox, batch: Vec<notify::Event>) {
    let moved = Moved::of(agent, &batch);
    if moved.offers_changed {
        announce_offers(agent, out).await;
    }
    if moved.touched.is_empty() {
        return;
    }
    let bindings: HashMap<i64, String> = bound.lock().await.clone();
    for (project, key) in bindings {
        apply_to_project(agent, out, &moved, project, key).await;
    }
}

/// What one batch of file system events moved.
struct Moved {
    /// A set, not a list: one save is three file system events, and the same
    /// path twice in one message would be applied twice — the second insert of
    /// a row the first one made is a UNIQUE violation that costs the whole
    /// batch. What a batch says is WHICH paths moved, once each.
    touched: BTreeSet<PathBuf>,
    gone: Vec<PathBuf>,
    offers_changed: bool,
}

impl Moved {
    fn of(agent: &Agent, batch: &[notify::Event]) -> Moved {
        let mut moved = Moved {
            touched: BTreeSet::new(),
            gone: Vec::new(),
            offers_changed: false,
        };
        for event in batch.iter().filter(|e| moves_content(&e.kind)) {
            moved.gone.extend(folders_gone(event));
            // What a container offers changes when a directory comes, goes or is
            // renamed — not when a file inside one is written, and not when the
            // file system merely touches an attribute. Announcing on those would
            // send an offer list on every save.
            let structural = matches!(
                event.kind,
                EventKind::Create(_)
                    | EventKind::Remove(_)
                    | EventKind::Modify(ModifyKind::Name(_))
            );
            for path in &event.paths {
                if ignored(agent, path) {
                    continue;
                }
                moved.offers_changed |= structural && at_a_container(agent, path);
                moved.touched.insert(path.clone());
            }
        }
        moved
    }
}

/// Tells the platform the directories on offer, after one came or went.
async fn announce_offers(agent: &Agent, out: &Outbox) {
    let frame = json!({
        "ev": "roots",
        "args": {
            "roots": scan::offers(&agent.config),
            "uploads": agent.config.any_upload(),
        },
    });
    let _ = out.report(Message::text(frame.to_string())).await;
    log::info!("the offered directories changed");
}

/// Reports what a batch moved under one bound directory.
async fn apply_to_project(
    agent: &Arc<Agent>,
    out: &Outbox,
    moved: &Moved,
    project: i64,
    key: String,
) {
    let Ok(base) = scan::resolve(&agent.config, &key, "") else {
        return;
    };
    let mine: Vec<PathBuf> = moved
        .touched
        .iter()
        .filter(|p| p.starts_with(&base))
        .cloned()
        .collect();
    if mine.is_empty() {
        return;
    }
    if moved.gone.iter().any(|p| p.starts_with(&base)) {
        // The complete listing is the only message that may delete what it
        // does not mention, and it is what a vanished folder needs.
        log::info!("a folder went in project {project} — listing {key} again");
        if let Err(err) = send_inventory(agent, out, project, &key).await {
            log::warn!("cannot list {key} for project {project}: {err:#}");
        }
        return;
    }
    // Hashing reads files, so it runs where blocking is allowed — on the
    // runtime it would hold up a worker that a read for a viewer needs.
    let config = agent.config.clone();
    let looked = tokio::task::spawn_blocking(move || look_at(&config, &base, &mine)).await;
    let Ok((entries, removed)) = looked else {
        return;
    };
    report_changes(out, project, &entries, &removed).await;
}

/// Entries for the files that are there, relative paths for those that are
/// not — or that the rules keep out now, a file grown past a `min_size` of a
/// `mirror: false` rule being the one that was mirrored a moment ago.
fn look_at(config: &Config, base: &Path, paths: &[PathBuf]) -> (Vec<Entry>, Vec<String>) {
    let mut entries = Vec::new();
    let mut removed = Vec::new();
    for path in paths {
        if path.is_file() {
            let Some(source) = scan::source_of(config, path) else {
                continue;
            };
            match scan::judged(source, base, path, config.hash) {
                Ok(Some(entry)) => entries.push(entry),
                Ok(None) => {
                    if let Ok(relative) = path.strip_prefix(base) {
                        removed.push(relative.to_string_lossy().replace('\\', "/"));
                    }
                }
                Err(err) => log::warn!("skipping {}: {err}", path.display()),
            }
        } else if !path.exists()
            && let Ok(relative) = path.strip_prefix(base)
        {
            removed.push(relative.to_string_lossy().replace('\\', "/"));
        }
    }
    (entries, removed)
}

/// Sends the changed and removed paths of one project.
async fn report_changes(out: &Outbox, project: i64, entries: &[Entry], removed: &[String]) {
    // In batches, like a listing: a folder of thousands copied onto the
    // share is thousands of entries, and one frame of all of them is one
    // long stretch of the platform's database work in a single piece.
    for page in entries.chunks(BATCH) {
        let frame = json!({
            "ev": "changed",
            "args": {"project_id": project, "entries": page, "final": false},
        });
        let _ = out.report(Message::text(frame.to_string())).await;
    }
    for page in removed.chunks(BATCH) {
        let frame = json!({
            "ev": "removed",
            "args": {"project_id": project, "paths": page},
        });
        let _ = out.report(Message::text(frame.to_string())).await;
    }
}

/// Whether the rules of its source keep this path out by its name and place
/// alone — a directory they prune, anything below one, a file a rule without
/// a size condition leaves out. Such a path was never mirrored, so there is
/// nothing to report about it, not even that it went. A file kept out by its
/// SIZE is not ignored here: it may have been mirrored while it was smaller,
/// and `look_at` reports it as gone.
fn ignored(agent: &Agent, path: &Path) -> bool {
    let Some(source) = scan::source_of(&agent.config, path) else {
        return false;
    };
    let Some(rel) = scan::within(source, path) else {
        return false;
    };
    source.keeps_out(&rel, path.is_dir())
}

/// Whether this path sits directly in a container source — where a directory
/// appearing or going is a change to what this agent offers.
fn at_a_container(agent: &Agent, path: &Path) -> bool {
    agent.config.sources.iter().any(|source| {
        source.mode == Mode::Container && path.parent().map(|p| p == source.path).unwrap_or(false)
    })
}
