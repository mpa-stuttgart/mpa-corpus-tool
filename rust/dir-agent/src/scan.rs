//! The disk: what is offered, what is in it, and what a file's bytes are worth.
//!
//! Everything here is blocking and deliberately dull. The interesting decisions
//! are two: a path from the platform is resolved in ONE place so that `..` is
//! refused once instead of at four call sites, and a revision is a content
//! hash rather than a timestamp so that a restored backup does not re-derive a
//! corpus.

use std::io::{Read, Seek, SeekFrom};
use std::path::{Component, Path, PathBuf};

use anyhow::{Result, anyhow, bail};
use blake2::{Blake2b128, Digest};
use serde::Serialize;

use crate::config::{Config, Create, Hash, Mode, Permission, Source};
use crate::rules::{self, Action, Verdict};

/// How much of a file the fast revision reads from each end.
pub const EDGE: u64 = 64 * 1024;
const CHUNK: usize = 1 << 20;

/// Suffixes this agent types itself, because the machine it runs on must not
/// get a vote.
///
/// A guess that consults the operating system — on Windows the registry, where
/// whatever last claimed an extension has written itself in — makes the type of
/// a file a property of the machine that mirrors it. A box with Excel installed
/// would call every `.csv` `application/vnd.ms-excel`, so the SAME directory
/// mirrored from two machines would arrive at the platform as two different
/// kinds of file, and which plugin claims it would change with somebody's
/// installed software.
///
/// Only the text and data formats where registries actually disagree; anything
/// else goes to the compiled-in table, which is the same on every machine.
const STABLE_TYPES: &[(&str, &str)] = &[
    ("csv", "text/csv"),
    ("json", "application/json"),
    ("log", "text/plain"),
    ("md", "text/markdown"),
    ("txt", "text/plain"),
    ("xml", "application/xml"),
    ("yaml", "application/yaml"),
    ("yml", "application/yaml"),
];

/// One directory a project can be bound to, as the platform sees it.
///
/// `path` is the whole address — the source's alias and, for a container, the
/// directory inside it. It is what a binding stores, so it may not contain
/// anything about this machine.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Offer {
    pub path: String,
    pub label: String,
    pub mode: Mode,
    pub create: Create,
    pub write: Vec<Permission>,
    /// What a project made from this offer should be analysed for. Skipped
    /// entirely when the source says nothing, so the platform can tell "no
    /// opinion" from "analysed for nothing" — and so an offer from a share that
    /// never heard of aspects looks exactly as it always did.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub aspects: Option<Vec<String>>,
    /// Whether the share keeps deciding the base, or only seeded it.
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub aspects_follow_source: bool,
    /// Whether a project made from this offer is picked up by the regular
    /// runs. Skipped when the source says nothing, which the platform reads as
    /// on.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub analysis_enabled: Option<bool>,
    /// The access group a project made from this offer is created in. Skipped
    /// when the source names none, which the platform reads as its default
    /// group.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub group: Option<String>,
}

fn offer(source: &Source, path: String, label: String) -> Offer {
    Offer {
        path,
        label,
        mode: source.mode,
        create: source.create,
        write: source.write.iter().copied().collect(),
        aspects: source.aspects.clone(),
        aspects_follow_source: source.aspects_follow_source,
        analysis_enabled: source.analysis_enabled,
        group: source.group.clone(),
    }
}

/// Every directory this agent offers right now.
///
/// A container is read at the moment it is asked, so a project folder created
/// on the share this morning is offered this afternoon without anybody
/// restarting anything. A source whose directory is missing contributes
/// nothing and is not an error — the share is not mounted, and the platform's
/// answer to that is "not readable right now", never "gone".
pub fn offers(config: &Config) -> Vec<Offer> {
    let mut out = Vec::new();
    for source in &config.sources {
        match source.mode {
            Mode::Project => {
                if !source.path.is_dir() {
                    log::warn!(
                        "source {}: {} is not a directory right now",
                        source.name,
                        source.path.display()
                    );
                }
                out.push(offer(source, source.name.clone(), source.label()));
            }
            Mode::Container => {
                let mut names = match std::fs::read_dir(&source.path) {
                    Ok(entries) => entries
                        .filter_map(|e| e.ok())
                        .filter(|e| e.path().is_dir())
                        .map(|e| e.file_name().to_string_lossy().into_owned())
                        .filter(|name| !source.prunes(name))
                        .collect::<Vec<_>>(),
                    Err(err) => {
                        log::warn!(
                            "source {}: cannot read {} — {err}",
                            source.name,
                            source.path.display()
                        );
                        Vec::new()
                    }
                };
                names.sort();
                for name in names {
                    let path = format!("{}/{}", source.name, name);
                    out.push(offer(source, path, name));
                }
            }
        }
    }
    out
}

/// The path of `path` within `source`, with `/`, or None when it is not in it.
pub fn within(source: &Source, path: &Path) -> Option<String> {
    let rest = path.strip_prefix(&source.path).ok()?;
    Some(rest.to_string_lossy().replace('\\', "/"))
}

/// The source a path on this machine belongs to.
pub fn source_of<'a>(config: &'a Config, path: &Path) -> Option<&'a Source> {
    config.sources.iter().find(|s| path.starts_with(&s.path))
}

/// A path inside a source, or an error.
///
/// The platform is not trusted with a path any more than this agent is trusted
/// with the corpus. `..` and absolute paths are refused, and the result is
/// checked against the source it claims to be in — including through symlinks,
/// which is why the deepest existing ancestor is canonicalised rather than the
/// string being compared. A mirror that can be talked into reading
/// `/etc/shadow` is not a mirror, it is a hole.
pub fn resolve(config: &Config, key: &str, rest: &str) -> Result<PathBuf> {
    let mut segments: Vec<String> = Vec::new();
    for text in [key, rest] {
        let text = text.replace('\\', "/");
        if text.starts_with('/') {
            // Refused rather than read as relative: serving `<source>/etc/shadow`
            // for `/etc/shadow` would answer a question nobody asked, and a
            // caller that sends an absolute path has a bug worth seeing.
            bail!("a path is relative to a source: {text:?} is not");
        }
        for piece in text.split('/') {
            match piece {
                "" | "." => continue,
                ".." => bail!("a path may not leave its source"),
                _ => segments.push(piece.to_string()),
            }
        }
    }
    let alias = segments
        .first()
        .ok_or_else(|| anyhow!("an empty path names no source"))?
        .clone();
    let source = config
        .source(&alias)
        .ok_or_else(|| anyhow!("no source {alias:?} here"))?;
    let mut path = source.path.clone();
    for piece in &segments[1..] {
        path.push(piece);
    }
    // What the rules keep out is not here as far as the platform is
    // concerned — not even through a path that names it. A file judged by
    // its size is judged by the size it has now.
    let rel = segments[1..].join("/");
    let kept_out = if path.is_file() {
        source.keeps_out(&rel, false)
            || path
                .metadata()
                .is_ok_and(|m| source.verdict(&rel, Some(m.len())) == Verdict::Skip)
    } else {
        source.keeps_out(&rel, path.is_dir())
    };
    if kept_out {
        bail!("{rel} is not mirrored");
    }
    if !inside(&source.path, &path)? {
        bail!("a path may not leave its source");
    }
    Ok(path)
}

/// Whether `path` is `base` or below it, resolved through symlinks as far as
/// the file system actually goes. A path that does not exist yet (an upload
/// about to be written) is judged by its deepest existing ancestor.
fn inside(base: &Path, path: &Path) -> Result<bool> {
    let base = base.canonicalize().unwrap_or_else(|_| base.to_path_buf());
    let mut probe = path.to_path_buf();
    let mut tail: Vec<PathBuf> = Vec::new();
    let real = loop {
        match probe.canonicalize() {
            Ok(real) => break real,
            Err(_) => match probe.parent() {
                Some(parent) if parent != probe => {
                    if let Some(name) = probe.file_name() {
                        tail.push(PathBuf::from(name));
                    }
                    probe = parent.to_path_buf();
                }
                _ => return Ok(false),
            },
        }
    };
    let mut resolved = real;
    for name in tail.iter().rev() {
        resolved.push(name);
    }
    // After canonicalisation nothing normal remains to normalise; a leftover
    // `..` would mean a symlink resolved into one, which is not a path this
    // agent serves.
    if resolved
        .components()
        .any(|c| matches!(c, Component::ParentDir))
    {
        return Ok(false);
    }
    Ok(resolved == base || resolved.starts_with(&base))
}

/// An opaque marker for these bytes. Cheap, stable, and not a clock.
///
/// Size, plus the first and last 64 KiB. A copy that preserves nothing but the
/// content still reads as the same file, which is what keeps a restored backup
/// from re-deriving a corpus — and a change confined to the middle of a file
/// whose size did not move is the one case it misses. `hash = "full"` buys that
/// case for a full read of every file.
pub fn revision(path: &Path, mode: Hash) -> Result<String> {
    let mut digest = Blake2b128::new();
    let mut file = std::fs::File::open(path)?;
    let size = file.metadata()?.len();
    digest.update(size.to_string().as_bytes());
    if mode == Hash::Full || size <= 2 * EDGE {
        let mut buffer = vec![0u8; CHUNK];
        loop {
            let read = file.read(&mut buffer)?;
            if read == 0 {
                break;
            }
            digest.update(&buffer[..read]);
        }
    } else {
        let mut edge = vec![0u8; EDGE as usize];
        file.read_exact(&mut edge)?;
        digest.update(&edge);
        file.seek(SeekFrom::End(-(EDGE as i64)))?;
        file.read_exact(&mut edge)?;
        digest.update(&edge);
    }
    Ok(hex::encode(digest.finalize()))
}

pub fn content_type(path: &Path) -> String {
    let suffix = path
        .extension()
        .map(|e| e.to_string_lossy().to_lowercase())
        .unwrap_or_default();
    if let Some((_, pinned)) = STABLE_TYPES.iter().find(|(ext, _)| *ext == suffix) {
        return (*pinned).to_string();
    }
    mime_guess::from_path(path)
        .first_raw()
        .unwrap_or("application/octet-stream")
        .to_string()
}

/// One file, as the platform records it.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Entry {
    pub path: String,
    pub size: u64,
    pub revision: String,
    pub content_type: String,
    /// The file's default scope, where a rule of its source set one
    /// (`crate::rules`). Skipped when none did, which the platform reads as
    /// "take the project's".
    #[serde(skip_serializing_if = "Option::is_none")]
    pub aspects: Option<Vec<String>>,
}

pub fn entry(base: &Path, path: &Path, mode: Hash) -> Result<Entry> {
    Ok(Entry {
        path: path
            .strip_prefix(base)?
            .to_string_lossy()
            .replace('\\', "/"),
        size: path.metadata()?.len(),
        revision: revision(path, mode)?,
        content_type: content_type(path),
        aspects: None,
    })
}

/// The entry for a file the rules mirror, or None for one they keep out.
/// `base` is what the entry's path is relative to, `source` what the rules
/// read it against.
pub fn judged(source: &Source, base: &Path, path: &Path, mode: Hash) -> Result<Option<Entry>> {
    let rel =
        within(source, path).ok_or_else(|| anyhow!("{} is outside its source", path.display()))?;
    let size = path.metadata()?.len();
    match source.verdict(&rel, Some(size)) {
        Verdict::Skip => Ok(None),
        Verdict::Mirror(aspects) => {
            let mut row = entry(base, path, mode)?;
            row.aspects = aspects;
            Ok(Some(row))
        }
    }
}

/// Everything under a bound directory.
///
/// A missing directory is an error and NOT an empty listing: an empty complete
/// listing means "everything in this project is gone" and the platform would
/// believe it. One unreadable file, on the other hand, is left out — the
/// listing promises what this agent can actually serve.
pub fn walk(config: &Config, key: &str) -> Result<Vec<Entry>> {
    let base = resolve(config, key, "")?;
    if !base.is_dir() {
        bail!("{} is not a directory", base.display());
    }
    let alias = key.split('/').next().unwrap_or("");
    let source = config
        .source(alias)
        .ok_or_else(|| anyhow!("no source {alias:?} here"))?;
    let mut out = Vec::new();
    let walker = walkdir::WalkDir::new(&base)
        .follow_links(false)
        .sort_by_file_name()
        .into_iter()
        .filter_entry(|e| {
            e.depth() == 0
                || !e.file_type().is_dir()
                || !within(source, e.path()).is_some_and(|rel| source.prunes(&rel))
        });
    for found in walker {
        let found = match found {
            Ok(found) => found,
            Err(err) => {
                log::warn!("skipping an entry below {}: {err}", base.display());
                continue;
            }
        };
        if !found.file_type().is_file() {
            continue;
        }
        match judged(source, &base, found.path(), config.hash) {
            Ok(Some(row)) => out.push(row),
            Ok(None) => {}
            // One unreadable file is not a broken listing. Leaving it out is
            // honest: a row for a file that always fails to open would be a
            // promise this agent cannot keep.
            Err(err) => log::warn!("skipping {}: {err}", found.path().display()),
        }
    }
    out.sort_by(|a, b| a.path.cmp(&b.path));
    Ok(out)
}

/// How many files and bytes.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Tally {
    pub files: u64,
    pub bytes: u64,
}

impl Tally {
    fn add(&mut self, size: u64) {
        self.files += 1;
        self.bytes += size;
    }

    pub fn plus(self, other: Tally) -> Tally {
        Tally {
            files: self.files + other.files,
            bytes: self.bytes + other.bytes,
        }
    }
}

/// What the rules of one source do to what is in it right now (`--check`).
#[derive(Clone, Debug, Default)]
pub struct Check {
    pub source: String,
    /// Per rule, in the order written: the files it decides, which for a rule
    /// that keeps a directory out is everything below that directory.
    pub rules: Vec<Tally>,
    /// Files no rule matches: mirrored, with their project's scope.
    pub unruled: Tally,
    /// Files lying loose in a container source, which belong to no project.
    pub loose: Tally,
    pub mirrored: Tally,
    pub not_mirrored: Tally,
    /// Why the source could not be read, when it could not.
    pub error: Option<String>,
}

/// A dry run of every source's rules over what is on disk, connecting
/// nowhere. Unlike a listing it walks INTO what a rule keeps out, to say how
/// much that is.
pub fn check(config: &Config) -> Vec<Check> {
    config.sources.iter().map(check_source).collect()
}

fn check_source(source: &Source) -> Check {
    let mut out = Check {
        source: source.name.clone(),
        rules: vec![Tally::default(); source.files.len()],
        ..Check::default()
    };
    if !source.path.is_dir() {
        out.error = Some(format!("{} is not a directory", source.path.display()));
        return out;
    }
    // The rule that kept each directory out, if one did — inherited by
    // everything below it, since a directory kept out is never entered.
    let mut held: std::collections::HashMap<PathBuf, usize> = std::collections::HashMap::new();
    for found in walkdir::WalkDir::new(&source.path).follow_links(false) {
        let Ok(found) = found else { continue };
        if found.depth() == 0 {
            continue;
        }
        let path = found.path();
        let above = path.parent().and_then(|p| held.get(p).copied());
        let Some(rel) = within(source, path) else {
            continue;
        };
        if found.file_type().is_dir() {
            if let Some(rule) = above.or_else(|| rules::pruning(&source.files, &rel)) {
                held.insert(path.to_path_buf(), rule);
            }
        } else if found.file_type().is_file() {
            let size = found.metadata().map(|m| m.len()).unwrap_or(0);
            let loose = source.mode == Mode::Container && found.depth() == 1;
            count_file(source, &mut out, &rel, size, above, loose);
        }
    }
    out
}

/// One file into the tally: under the rule that kept a directory above it
/// out, as loose in a container, or under the rule that decides it.
fn count_file(
    source: &Source,
    out: &mut Check,
    rel: &str,
    size: u64,
    above: Option<usize>,
    loose: bool,
) {
    if let Some(rule) = above {
        out.rules[rule].add(size);
        out.not_mirrored.add(size);
    } else if loose {
        out.loose.add(size);
        out.not_mirrored.add(size);
    } else {
        match rules::deciding(&source.files, rel, Some(size)) {
            Some(rule) => {
                out.rules[rule].add(size);
                if source.files[rule].action == Action::Skip {
                    out.not_mirrored.add(size);
                } else {
                    out.mirrored.add(size);
                }
            }
            None => {
                out.unruled.add(size);
                out.mirrored.add(size);
            }
        }
    }
}
