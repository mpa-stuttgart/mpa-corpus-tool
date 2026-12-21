//! The socket: what the platform may ask, and what this agent says by itself.
//!
//! The direction of the CALL is inverted and nothing else is. The platform
//! still asks and this agent still answers; it dials out because the machine
//! that holds the files is usually not one the platform can reach, and
//! pretending otherwise is how this kind of thing ends up needing a VPN and a
//! static address.
//!
//! Four things happen here, and the order matters.
//!
//! 1. **The handshake** says who this agent is — its instance name, what it
//!    offers, what may be done to each offer, and its manifest.
//! 2. **Questions get answered**: a listing, the bytes of one file, its size
//!    and revision, and — where a source allows it — a write, a delete or a
//!    rename.
//! 3. **Changes get reported** by the watcher, including a project directory
//!    that appeared in a container since the handshake.
//! 4. **The socket reconnects.** A drop is normal — a laptop closes, a VPN
//!    blinks — and the platform's answer to a missing agent is "those files
//!    cannot be read right now", never "those files are gone". On the way back
//!    in the listing runs again, because the watcher saw nothing while it was
//!    away.
//!
//! What goes out takes one of two lanes (`Outbox`). Answers and the bytes of a
//! file are what somebody is waiting for; listings and change reports are what
//! keeps the mirror right, and a listing of a big share is hundreds of frames.
//! The writer always empties the first lane before it takes from the second,
//! so a file opened in a browser right after a restart does not queue behind
//! the whole share.
//!
//! The bytes of a file go only as far ahead as the platform lets them
//! (`Transfers`). A read is granted a window of frames, and every frame past
//! it waits for the platform to say `more`, which it does as its reader takes
//! them. Without that the platform had to stop reading the socket whenever one
//! reader fell behind, and every other transfer on it stopped with that one.

use std::collections::HashMap;
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};

use anyhow::{Context, Result, anyhow};
use base64::Engine;
use base64::engine::general_purpose::STANDARD as BASE64;
use futures_util::{SinkExt, StreamExt};
use serde_json::{Value, json};
use tokio::io::{AsyncReadExt, AsyncSeekExt};
use tokio::sync::{Mutex, Semaphore, mpsc};
use tokio_tungstenite::tungstenite::client::IntoClientRequest;
use tokio_tungstenite::tungstenite::http::HeaderValue;
use tokio_tungstenite::tungstenite::protocol::Message;

use crate::config::{Config, Permission, permission_check};
use crate::scan;
use crate::watch;

/// The protocol this agent speaks. Same versioning rule as the plugin
/// contract: a different MAJOR is a refusal.
///
/// 2.0 (2026-12-15): an entry of a listing or a change may carry `aspects`,
/// the default scope a rule of its source set for that file. A platform that
/// spoke 1.x would drop it without a word and analyse the 4 GB log the rules
/// said to leave alone, so the major moved and the two refuse each other.
///
/// 3.0 (2026-12-19): a read sends no more frames than the platform granted
/// (`window`, then `more`), stops at `cancel`, and may start at `offset` and
/// stop after `length`. A 2.x agent would flood a 3.x platform that no longer
/// stops reading for a slow reader, so the two refuse each other.
pub const CHANNEL: &str = "3.0";
/// The manifest's version. It changes when the manifest changes — the platform
/// refuses a manifest that moved under a version that did not.
pub const VERSION: &str = "0.2.0";
/// How many entries travel in one inventory or change frame.
pub const BATCH: usize = 500;
const CHUNK: usize = 1 << 20;
/// Frames a read may send ahead when the platform names no window.
const WINDOW: usize = 8;

/// Listings this process has sent, so each can say which one its frames
/// belong to: the platform judges what is gone by everything one listing said,
/// and two listings of the same project may be under way at once (a reconnect
/// and a vanished folder).
static LISTINGS: AtomicU64 = AtomicU64::new(1);

/// Project id -> the path key it is bound to, as the platform told us.
pub type Bound = Arc<Mutex<HashMap<i64, String>>>;

/// The reads in flight on one socket: correlation id -> the frames the
/// platform still lets each send. `more` adds to it, `cancel` and the end of
/// the socket close it, and a read waiting on a closed one stops.
///
/// Per read and not per socket, because the platform has one reader per read:
/// a browser that went quiet holds back its own file and nobody else's.
pub type Transfers = Arc<std::sync::Mutex<HashMap<String, Arc<Semaphore>>>>;

/// The two ways out of this agent, onto one socket.
///
/// `live` carries what the platform is waiting for — answers, and the bytes of
/// a file. `background` carries what this agent says by itself — listings,
/// change reports, its offers — and the answer to a `sync`, which must come
/// after the listing it closes. Within a lane the order is kept; between them
/// the writer prefers `live`.
#[derive(Clone)]
pub struct Outbox {
    live: mpsc::Sender<Message>,
    background: mpsc::Sender<Message>,
}

impl Outbox {
    /// The two lanes, and the receiving ends the writer drains.
    pub fn open() -> (Outbox, mpsc::Receiver<Message>, mpsc::Receiver<Message>) {
        // Bounded, so a 400 MB file and a listing of 200 000 files are paced by
        // the socket rather than by memory.
        let (live, live_rx) = mpsc::channel::<Message>(32);
        let (background, background_rx) = mpsc::channel::<Message>(32);
        (Outbox { live, background }, live_rx, background_rx)
    }

    /// Something the platform is waiting for.
    pub async fn answer(&self, message: Message) -> Result<()> {
        self.live
            .send(message)
            .await
            .map_err(|_| anyhow!("the socket is gone"))
    }

    /// Something this agent says by itself.
    pub async fn report(&self, message: Message) -> Result<()> {
        self.background
            .send(message)
            .await
            .map_err(|_| anyhow!("the socket is gone"))
    }
}

/// Drain both lanes onto the socket, the live one first whenever it has
/// something. Ends when both are closed or the socket is.
async fn write<S>(
    mut sink: S,
    mut live: mpsc::Receiver<Message>,
    mut background: mpsc::Receiver<Message>,
) where
    S: futures_util::Sink<Message> + Unpin,
{
    loop {
        let message = tokio::select! {
            biased;
            Some(message) = live.recv() => message,
            Some(message) = background.recv() => message,
            else => break,
        };
        if sink.send(message).await.is_err() {
            break;
        }
    }
}

pub struct Agent {
    pub config: Config,
    pub instance: String,
    pub name: String,
}

impl Agent {
    pub fn new(config: Config) -> Agent {
        let instance = config.instance_id();
        let name = config
            .name
            .clone()
            .filter(|n| !n.trim().is_empty())
            .unwrap_or_else(|| instance.clone());
        Agent {
            config,
            instance,
            name,
        }
    }

    /// What this agent contributes, in the platform's own shape.
    ///
    /// A storage plugin and nothing else: it holds bytes, contributes no node
    /// kinds, no content types and no browser module.
    ///
    /// `accepts` is declared unconditionally, and what may actually be written
    /// is decided per source when the write arrives. The manifest is a
    /// property of the PROGRAM — the platform hashes it and refuses one that
    /// changed under an unchanged version — so a manifest that varied with a
    /// line in somebody's configuration file would lock the agent out every
    /// time a directory was made writable.
    pub fn manifest(&self) -> Value {
        json!({
            "id": self.config.plugin,
            "version": VERSION,
            "contract": "1.0",
            "name": {"de": "Verzeichnis", "en-US": "Directory"},
            "storage": {
                "accepts": [{"priority": 1, "content_types": ["*/*"]}],
                "endpoint": "/content",
            },
        })
    }

    pub fn hello(&self) -> Value {
        json!({
            "channel": CHANNEL,
            "instance": self.instance,
            "name": self.name,
            "roots": scan::offers(&self.config),
            "uploads": self.config.any_upload(),
            "manifest": self.manifest(),
        })
    }
}

/// One connection, from the handshake to the drop.
pub async fn serve(agent: Arc<Agent>, secret: Option<String>) -> Result<()> {
    let url = format!(
        "{}/api/connect/{}",
        agent.config.host.trim_end_matches('/'),
        agent.config.plugin
    );
    let mut request = url.as_str().into_client_request()?;
    if let Some(secret) = secret.as_deref() {
        request.headers_mut().insert(
            "X-Plugin-Secret",
            HeaderValue::from_str(secret).context("the plugin secret is not a header value")?,
        );
    }
    let (socket, _) = tokio_tungstenite::connect_async(request).await?;
    let (sink, mut stream) = socket.split();

    // One writer, because a socket has one. Everything that speaks — the
    // handlers, the watcher, the byte streams — goes through the two lanes of
    // the outbox, and the writer takes the live one first.
    let (out, live, background) = Outbox::open();
    let writer = tokio::spawn(write(sink, live, background));

    out.answer(Message::text(agent.hello().to_string())).await?;
    log::info!(
        "connected to {} as {}/{}",
        agent.config.host,
        agent.config.plugin,
        agent.instance
    );

    let bound: Bound = Arc::new(Mutex::new(HashMap::new()));
    let transfers: Transfers = Arc::default();
    let watcher = tokio::spawn(watch::run(agent.clone(), bound.clone(), out.clone()));

    let outcome = loop {
        let frame = match stream.next().await {
            None => break Ok(()),
            Some(Err(err)) => break Err(err.into()),
            Some(Ok(frame)) => frame,
        };
        match frame {
            Message::Text(text) => {
                let message: Value = match serde_json::from_str(&text) {
                    Ok(message) => message,
                    Err(err) => {
                        log::warn!("unreadable frame: {err}");
                        continue;
                    }
                };
                dispatch(
                    agent.clone(),
                    bound.clone(),
                    transfers.clone(),
                    out.clone(),
                    message,
                );
            }
            Message::Close(_) => break Ok(()),
            // The platform sends this agent no bytes.
            _ => continue,
        }
    };
    watcher.abort();
    // A read waiting for credit holds a way out; nobody will grant it now,
    // and the writer ends only once every way out is dropped.
    for (_, credit) in transfers.lock().unwrap().drain() {
        credit.close();
    }
    drop(out);
    let _ = writer.await;
    outcome
}

fn dispatch(agent: Arc<Agent>, bound: Bound, transfers: Transfers, out: Outbox, message: Value) {
    if let Some(event) = message.get("ev").and_then(Value::as_str) {
        let read = message
            .pointer("/args/id")
            .and_then(Value::as_str)
            .unwrap_or("");
        match event {
            "refused" => log::error!(
                "the platform refused this agent: {}",
                message
                    .pointer("/args/reason")
                    .and_then(Value::as_str)
                    .unwrap_or("no reason given")
            ),
            // Its reader took frames: that many more may go.
            "more" => {
                let chunks = message
                    .pointer("/args/chunks")
                    .and_then(Value::as_u64)
                    .unwrap_or(0) as usize;
                if let Some(credit) = transfers.lock().unwrap().get(read) {
                    credit.add_permits(chunks.min(1024));
                }
            }
            // Its reader left: what is still unread stays on the disk.
            "cancel" => {
                if let Some(credit) = transfers.lock().unwrap().remove(read) {
                    credit.close();
                }
            }
            _ => {}
        }
        return;
    }
    let (Some(id), Some(op)) = (
        message
            .get("id")
            .and_then(Value::as_str)
            .map(str::to_string),
        message
            .get("op")
            .and_then(Value::as_str)
            .map(str::to_string),
    ) else {
        return;
    };
    let args = message.get("args").cloned().unwrap_or_else(|| json!({}));
    // A read's credit exists before its task does: a `more` for it may come in
    // on the very next frame.
    let credit = (op == "read").then(|| {
        let window = args
            .get("window")
            .and_then(Value::as_u64)
            .map_or(WINDOW, |w| w.clamp(1, 1024) as usize);
        let credit = Arc::new(Semaphore::new(window));
        transfers.lock().unwrap().insert(id.clone(), credit.clone());
        credit
    });
    // Each question on its own task: a listing of a share must not hold up the
    // read of a file somebody is waiting for in a viewer.
    tokio::spawn(async move {
        let answer = handle(agent, bound, &out, &id, &op, args, credit).await;
        if op == "read" {
            transfers.lock().unwrap().remove(&id);
        }
        let frame = match answer {
            Ok(result) => json!({"id": id, "ok": true, "result": result}),
            Err(err) => json!({"id": id, "ok": false, "error": format!("{err:#}")}),
        };
        let frame = Message::text(frame.to_string());
        // The answer to a sync closes its listing, so it travels behind the
        // listing's frames; every other answer is somebody waiting.
        let _ = if op == "sync" {
            out.report(frame).await
        } else {
            out.answer(frame).await
        };
    });
}

async fn handle(
    agent: Arc<Agent>,
    bound: Bound,
    out: &Outbox,
    id: &str,
    op: &str,
    args: Value,
    credit: Option<Arc<Semaphore>>,
) -> Result<Value> {
    let path = str_arg(&args, "path");
    match op {
        // The host's keepalive: it asks after a silence, and any answer will
        // do. It counts silence only while it reads, so a host that holds the
        // socket (back-pressure) never takes this agent for dead.
        "ping" => Ok(json!({})),
        "list" => Ok(json!({
            "roots": scan::offers(&agent.config),
            "uploads": agent.config.any_upload(),
        })),
        "sync" => {
            let project = args
                .get("project_id")
                .and_then(Value::as_i64)
                .ok_or_else(|| anyhow!("a sync names a project"))?;
            sync(agent, bound, out, project, path).await
        }
        "head" => blocking(&agent, move |config| op_head(config, &path)).await,
        "read" => {
            let span = Span {
                offset: args.get("offset").and_then(Value::as_u64).unwrap_or(0),
                length: args.get("length").and_then(Value::as_u64),
            };
            let credit = credit.ok_or_else(|| anyhow!("a read without credit"))?;
            read(agent, out, id, path, span, credit).await
        }
        "write" => {
            let data = str_arg(&args, "data");
            blocking(&agent, move |config| op_write(config, &path, data)).await
        }
        "delete" => blocking(&agent, move |config| op_delete(config, &path)).await,
        "rename" => {
            let to = str_arg(&args, "to");
            blocking(&agent, move |config| op_rename(config, &path, &to)).await
        }
        other => Err(anyhow!("unknown op {other:?}")),
    }
}

/// A string argument of a question, empty when it is missing.
fn str_arg(args: &Value, name: &str) -> String {
    args.get(name)
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string()
}

/// Runs a file operation off the event loop, on its own copy of the config.
async fn blocking<F>(agent: &Agent, work: F) -> Result<Value>
where
    F: FnOnce(&Config) -> Result<Value> + Send + 'static,
{
    let config = agent.config.clone();
    tokio::task::spawn_blocking(move || work(&config)).await?
}

/// Size and revision of a file.
fn op_head(config: &Config, path: &str) -> Result<Value> {
    let file = scan::resolve(config, path, "")?;
    Ok(json!({
        "size": file.metadata()?.len(),
        "revision": scan::revision(&file, config.hash)?,
    }))
}

/// Writes an upload and answers with what is now there.
fn op_write(config: &Config, path: &str, data: String) -> Result<Value> {
    permission_check(config, path, Permission::Upload)?;
    let file = scan::resolve(config, path, "")?;
    if let Some(parent) = file.parent() {
        std::fs::create_dir_all(parent)?;
    }
    std::fs::write(&file, BASE64.decode(data)?)?;
    Ok(json!({
        "size": file.metadata()?.len(),
        "revision": scan::revision(&file, config.hash)?,
    }))
}

/// Removes a file, or a folder the platform has emptied.
fn op_delete(config: &Config, path: &str) -> Result<Value> {
    permission_check(config, path, Permission::Delete)?;
    let file = scan::resolve(config, path, "")?;
    if file.is_dir() {
        // Only an emptied one, and only because the platform empties
        // a folder before it removes it. A recursive delete down
        // somebody else's tree is not a thing this agent offers.
        std::fs::remove_dir(&file)?;
    } else if file.exists() {
        std::fs::remove_file(&file)?;
    }
    Ok(json!({}))
}

/// Moves a file within the shares, never onto another one.
fn op_rename(config: &Config, path: &str, to: &str) -> Result<Value> {
    permission_check(config, path, Permission::Rename)?;
    permission_check(config, to, Permission::Rename)?;
    let from = scan::resolve(config, path, "")?;
    let onto = scan::resolve(config, to, "")?;
    if onto.exists() {
        return Err(anyhow!("{} is taken", onto.display()));
    }
    if let Some(parent) = onto.parent() {
        std::fs::create_dir_all(parent)?;
    }
    std::fs::rename(&from, &onto)?;
    Ok(json!({}))
}

/// Everything under a bound directory, and the binding remembered.
async fn sync(
    agent: Arc<Agent>,
    bound: Bound,
    out: &Outbox,
    project: i64,
    key: String,
) -> Result<Value> {
    let files = send_inventory(&agent, out, project, &key).await?;
    // Remembered only after it listed: a binding to a directory this agent
    // cannot read is a binding the watcher would report changes for and the
    // platform could not use.
    bound.lock().await.insert(project, key);
    Ok(json!({"files": files}))
}

/// One complete listing, in batches.
///
/// Batched because a listing of an archive is megabytes of JSON and the
/// platform should be able to start writing rows before the last one arrives.
/// Only the LAST batch is `final`, and only a final batch may make the platform
/// delete: a listing that stopped halfway must never read as an empty
/// directory. Every batch carries the listing's id, because what the platform
/// may delete is what NONE of the batches named — judged on the last batch
/// alone, a share of 1 501 files lost 1 500 of them on every restart.
pub async fn send_inventory(
    agent: &Arc<Agent>,
    out: &Outbox,
    project: i64,
    key: &str,
) -> Result<usize> {
    let config = agent.config.clone();
    let listing = {
        let key = key.to_string();
        tokio::task::spawn_blocking(move || scan::walk(&config, &key)).await?
    };
    // A failure sends NO inventory: the platform keeps the tree it has, and
    // the log says which directory could not be read.
    let entries = listing?;
    log::info!(
        "listing {key} for project {project}: {} files",
        entries.len()
    );
    let pages: Vec<&[scan::Entry]> = if entries.is_empty() {
        vec![&[]]
    } else {
        entries.chunks(BATCH).collect()
    };
    let last = pages.len() - 1;
    let listing = LISTINGS.fetch_add(1, Ordering::Relaxed).to_string();
    for (index, page) in pages.iter().enumerate() {
        let frame = json!({
            "ev": "inventory",
            "args": {
                "project_id": project,
                "listing": listing,
                "entries": page,
                "final": index == last,
            },
        });
        out.report(Message::text(frame.to_string())).await?;
    }
    Ok(entries.len())
}

/// Which bytes of a file a read wants: from `offset`, at most `length`.
struct Span {
    offset: u64,
    length: Option<u64>,
}

/// Bytes, in binary frames carrying the correlation id.
///
/// Streamed rather than answered: a report is 40 MB and a scan of an old binder
/// is 400, and base64 in a JSON body would be a third more of it held twice in
/// memory. Each frame waits for credit before the disk is read for it, so a
/// reader that went quiet costs a waiting task here and nothing on the socket.
///
/// A span is read as a span: the platform probes a file with its first byte
/// and resumes a cut transfer from where it broke, and read from byte 0 each
/// was the whole file sent down the socket for the platform to throw away.
async fn read(
    agent: Arc<Agent>,
    out: &Outbox,
    id: &str,
    key: String,
    span: Span,
    credit: Arc<Semaphore>,
) -> Result<Value> {
    let config = agent.config.clone();
    let path = tokio::task::spawn_blocking(move || scan::resolve(&config, &key, "")).await??;
    let mut file = tokio::fs::File::open(&path)
        .await
        .with_context(|| format!("{}", path.display()))?;
    if span.offset > 0 {
        file.seek(std::io::SeekFrom::Start(span.offset)).await?;
    }
    let mut left = span.length.unwrap_or(u64::MAX);
    let mut buffer = vec![0u8; CHUNK];
    while left > 0 {
        credit
            .acquire()
            .await
            .map_err(|_| anyhow!("the platform no longer reads this"))?
            .forget();
        let want = usize::try_from(left).map_or(CHUNK, |left| left.min(CHUNK));
        let read = file.read(&mut buffer[..want]).await?;
        if read == 0 {
            break;
        }
        left -= read as u64;
        let mut frame = Vec::with_capacity(id.len() + read);
        frame.extend_from_slice(id.as_bytes());
        frame.extend_from_slice(&buffer[..read]);
        out.answer(Message::Binary(frame.into())).await?;
    }
    Ok(json!({}))
}

/// Stay connected. A drop is normal and is not an incident: the platform reads
/// a missing agent as files it cannot fetch right now, and the listing on the
/// way back in covers whatever changed while nobody was watching.
pub async fn run(agent: Arc<Agent>, secret: Option<String>) -> ! {
    let retry = std::time::Duration::from_secs_f64(agent.config.retry_seconds);
    loop {
        match serve(agent.clone(), secret.clone()).await {
            Ok(()) => log::warn!("the platform closed the connection"),
            Err(err) => log::warn!("not connected ({err:#}); retrying in {retry:?}"),
        }
        tokio::time::sleep(retry).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Both lanes full, as they are right after a restart: a listing queued and
    /// a reader waiting. The reader's frame leaves first.
    #[tokio::test]
    async fn the_writer_takes_what_somebody_waits_for_first() {
        let (out, live, background) = Outbox::open();
        for n in 0..5 {
            out.report(Message::text(format!("listing {n}")))
                .await
                .unwrap();
        }
        out.answer(Message::text("bytes")).await.unwrap();
        drop(out);
        let sent = Arc::new(std::sync::Mutex::new(Vec::<String>::new()));
        let into = sent.clone();
        let sink = futures_util::sink::unfold((), move |(), message: Message| {
            let into = into.clone();
            async move {
                into.lock()
                    .unwrap()
                    .push(message.into_text().unwrap().to_string());
                Ok::<_, std::convert::Infallible>(())
            }
        });
        futures_util::pin_mut!(sink);
        write(sink, live, background).await;
        let order = sent.lock().unwrap().clone();
        assert_eq!(order[0], "bytes");
        assert_eq!(
            &order[1..],
            [
                "listing 0",
                "listing 1",
                "listing 2",
                "listing 3",
                "listing 4"
            ]
        );
    }
}
