//! What this agent mirrors, as a file somebody edits.
//!
//! The old agent took one `--root` and offered every directory one level below
//! it. That is a single answer to three questions that have different answers
//! per directory: is THIS folder a project or a shelf full of them, may the
//! platform write into it, and should it appear in the corpus by itself or
//! wait to be picked. A flag cannot say that, so a file does.
//!
//! ```yaml
//! host: wss://recherche.example.org
//! instance: labor
//!
//! sources:
//!   - name: berichte         # the alias every path from here begins with
//!     path: /srv/berichte
//!     mode: project          # this directory IS one project
//!     create: auto           # it appears in the corpus by itself
//!     write: [upload]        # what the platform may do to it
//!
//!   - name: vorhaben
//!     path: /srv/vorhaben
//!     mode: container        # every directory below is a project of its own
//!     create: manual         # offered, and bound by a person
//! ```
//!
//! **The alias is the address**, not the directory on disk. A key that
//! travelled to the platform as `/srv/vorhaben/probe-01` would put one
//! machine's file system into another machine's database, and a project would
//! stop resolving the day somebody moved the share — so a source is named, the
//! name is what the platform stores, and the path under it is this file's
//! business alone.

use std::collections::BTreeSet;
use std::fmt;
use std::path::{Path, PathBuf};

use anyhow::{Context, Result, anyhow, bail};
use serde::{Deserialize, Serialize};

use crate::rules::{self, Rule, Verdict};

/// How a revision is computed. See [`crate::scan::revision`].
#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize, Default)]
#[serde(rename_all = "lowercase")]
pub enum Hash {
    #[default]
    Fast,
    Full,
}

/// What a source is: one project, or a shelf of them.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "lowercase")]
pub enum Mode {
    /// The directory itself is the project.
    #[default]
    Project,
    /// Every directory directly below it is a project, found as it appears.
    Container,
}

/// Whether the platform makes the project by itself or waits to be asked.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "lowercase")]
pub enum Create {
    /// The corpus creates and binds a project for this directory on its own.
    Auto,
    /// Offered only. A person picks it in the interface, or nothing happens.
    #[default]
    Manual,
}

/// One thing the platform may do to a mirrored directory.
///
/// Read is not among them: mirroring IS reading, and a source that could not
/// be read would not be a source. What is here is everything that changes
/// somebody else's disk, one permission per gesture in the interface — because
/// "bidirectional" is three different amounts of trust and a deployment should
/// not have to grant the largest to get the smallest.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Permission {
    /// Put a file into the directory, and make the folders on the way.
    Upload,
    /// Remove a file (and an emptied folder) from it.
    Delete,
    /// Rename a file or folder, and move one within the project.
    Rename,
}

impl fmt::Display for Permission {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Permission::Upload => "upload",
            Permission::Delete => "delete",
            Permission::Rename => "rename",
        })
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Source {
    /// The alias: one segment, unique in this file, and the first part of
    /// every path key this source produces.
    pub name: String,
    pub path: PathBuf,
    #[serde(default)]
    pub mode: Mode,
    #[serde(default)]
    pub create: Create,
    /// What the platform may do here. Absent or empty is a read-only mirror,
    /// which is the safe answer for a directory somebody else works in.
    #[serde(default)]
    pub write: BTreeSet<Permission>,
    /// How it reads in the interface. Only meaningful for `mode = "project"` —
    /// a container's members are named after their own directories.
    #[serde(default)]
    pub label: Option<String>,
    /// Which files are mirrored, and what each is analysed for
    /// (`crate::rules`): a matching `mirror: false` rule always wins,
    /// otherwise the last matching scope rule decides.
    #[serde(default)]
    pub files: Vec<Rule>,
    /// The key that said this before `files:` did. Read only to refuse it
    /// with a sentence: a configuration that kept it would otherwise mirror
    /// everything it used to leave out, without a word.
    #[serde(default)]
    exclude: Option<serde_norway::Value>,
    /// What a project made from this source is analysed FOR — its base set of
    /// aspects (`mpa_corpus.aspects` on the platform).
    ///
    /// `Option` and not `Vec`, because absent and empty are different
    /// instructions and the platform reads them differently: absent is "this
    /// share has no opinion", empty is "analysed for nothing at all". An older
    /// agent sends neither, which is why the field is skipped rather than
    /// serialised as null when nobody said anything.
    #[serde(default)]
    pub aspects: Option<Vec<String>>,
    /// Whether this share keeps deciding, or only says what to start with.
    ///
    /// Default false, deliberately: the aspects above are a DEFAULT AT
    /// CREATION, and afterwards the base belongs to the project. Otherwise one
    /// line of YAML on somebody else's machine would silently overwrite what a
    /// person chose in the interface here — the same argument `mirror_declined`
    /// is made of, that a decision is not a state to be re-announced.
    #[serde(default)]
    pub aspects_follow_source: bool,
    /// Whether the platform's regular pipeline runs pick a project made from
    /// this source up at all. A DEFAULT AT CREATION and nothing more — there
    /// is no following it: afterwards it is switched in the interface. Absent
    /// is on, and is not sent, so an offer from a source that says nothing
    /// looks exactly as it always did.
    #[serde(default)]
    pub analysis_enabled: Option<bool>,
    /// The access group a project made from this source is created in, by its
    /// name on the platform. A DEFAULT AT CREATION, like the aspects: once the
    /// project exists its group belongs to the platform, and moving it is a
    /// decision made there — this file only says where an auto-created project
    /// goes. Trimmed; absent or blank is not sent. The platform has no
    /// default group (2026-11-13): without a group it knows, an auto source
    /// makes no project, and the platform says so in its log.
    #[serde(default)]
    pub group: Option<String>,
}

impl Source {
    /// How this source reads when it is one project.
    pub fn label(&self) -> String {
        if let Some(label) = self.label.as_deref().map(str::trim)
            && !label.is_empty()
        {
            return label.to_string();
        }
        self.path
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_else(|| self.name.clone())
    }

    pub fn permits(&self, permission: Permission) -> bool {
        self.write.contains(&permission)
    }

    /// What the rules say about the file at `rel`, the path within this
    /// source. `size` None asks only the rules without a size condition.
    pub fn verdict(&self, rel: &str, size: Option<u64>) -> Verdict {
        rules::verdict(&self.files, rel, size)
    }

    /// Whether the directory at `rel` is kept out, and everything below it.
    pub fn prunes(&self, rel: &str) -> bool {
        rules::pruning(&self.files, rel).is_some()
    }

    /// Whether anything on the way to `rel` — a directory above it, or `rel`
    /// itself as a directory (`is_dir`) or as a file by its name and path — is
    /// kept out.
    pub fn keeps_out(&self, rel: &str, is_dir: bool) -> bool {
        let segments: Vec<&str> = rel.split('/').filter(|s| !s.is_empty()).collect();
        for depth in 1..segments.len() {
            if self.prunes(&segments[..depth].join("/")) {
                return true;
            }
        }
        if segments.is_empty() {
            return false;
        }
        if is_dir {
            self.prunes(rel)
        } else {
            self.verdict(rel, None) == Verdict::Skip
        }
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Config {
    /// The platform, as a `ws://` or `wss://` address.
    #[serde(default = "default_host")]
    pub host: String,
    /// The plugin id this agent is an instance OF. `dir` unless a deployment
    /// runs a second kind of directory holder.
    #[serde(default = "default_plugin")]
    pub plugin: String,
    /// A stable name for THIS agent. Bindings are stored against it, so a
    /// generated one means every project bound to this machine is orphaned the
    /// next time it starts — the file should name it.
    #[serde(default)]
    pub instance: Option<String>,
    #[serde(default)]
    pub name: Option<String>,
    #[serde(default)]
    pub hash: Hash,
    #[serde(default = "default_retry")]
    pub retry_seconds: f64,
    /// The plugin secret. `MPA_PLUGIN_SECRET` wins over it: a file that lives
    /// beside the share is a worse place for a secret than the environment of
    /// the service that runs this.
    #[serde(default)]
    pub secret: Option<String>,
    #[serde(default)]
    pub sources: Vec<Source>,
}

fn default_host() -> String {
    "ws://127.0.0.1:8040".to_string()
}

fn default_plugin() -> String {
    "dir".to_string()
}

fn default_retry() -> f64 {
    5.0
}

impl Config {
    pub fn load(path: &Path) -> Result<Config> {
        let text = std::fs::read_to_string(path)
            .with_context(|| format!("cannot read {}", path.display()))?;
        let mut config: Config = serde_norway::from_str(&text).with_context(|| {
            // The configuration was TOML until 2026-09-09. A file left over
            // from then fails as a YAML syntax error somewhere in the middle,
            // which says nothing about what is actually wrong with it.
            if text.contains("[[source]]") {
                format!("{} looks like the old TOML configuration — this agent\
                         \n       reads YAML now (see rust/dir-agent/README.md)",
                        path.display())
            } else {
                format!("cannot read {}", path.display())
            }
        })?;
        config.normalise(path.parent().unwrap_or(Path::new(".")))?;
        Ok(config)
    }

    /// One source, the way `--root` used to mean it: a shelf of projects,
    /// offered and not created, read-only.
    pub fn from_root(root: PathBuf) -> Result<Config> {
        let mut config = Config {
            host: default_host(),
            plugin: default_plugin(),
            instance: None,
            name: None,
            hash: Hash::default(),
            retry_seconds: default_retry(),
            secret: None,
            sources: vec![Source {
                name: "root".to_string(),
                path: root,
                mode: Mode::Container,
                create: Create::Manual,
                write: BTreeSet::new(),
                label: None,
                // No rules: a quick look shows the share as it is, tooling
                // and all. Anything kept is a configuration file's to say.
                files: Vec::new(),
                exclude: None,
                // `--root` says nothing about analysis, which is not the same
                // as saying nothing is to be analysed.
                aspects: None,
                aspects_follow_source: false,
                analysis_enabled: None,
                group: None,
            }],
        };
        config.normalise(Path::new("."))?;
        Ok(config)
    }

    /// Everything that must be true before this agent says a word, checked
    /// once here rather than at each of the places that would trip over it.
    ///
    /// A source whose directory is missing is NOT an error: a share is mounted
    /// after the laptop wakes, and an agent that refused to start would be
    /// down exactly when it is least convenient. It offers nothing until the
    /// directory is there, which is the same shape as a directory that is
    /// there and empty.
    fn normalise(&mut self, base: &Path) -> Result<()> {
        if self.sources.is_empty() {
            bail!("no [[source]] in the configuration — there is nothing to mirror");
        }
        let mut seen: BTreeSet<String> = BTreeSet::new();
        for source in &mut self.sources {
            let name = source.name.trim().to_string();
            if name.is_empty()
                || name == "."
                || name == ".."
                || name.contains('/')
                || name.contains('\\')
            {
                bail!(
                    "a source name is one path segment and not empty: {:?} is not",
                    source.name
                );
            }
            if !seen.insert(name.clone()) {
                bail!("two sources are called {name:?} — a name is an address here");
            }
            source.name = name;
            if source.exclude.is_some() {
                bail!(
                    "source {:?}: `exclude` is gone — say it as a rule under `files:`,\
                     \n       for example `- match: {{ name: \"_archiv\" }}` with `mirror: false`\
                     \n       (see rust/dir-agent/README.md)",
                    source.name
                );
            }
            source.group = source
                .group
                .take()
                .map(|group| group.trim().to_string())
                .filter(|group| !group.is_empty());
            if source.path.as_os_str().is_empty() {
                bail!("source {:?} has no path", source.name);
            }
            if source.path.is_relative() {
                source.path = base.join(&source.path);
            }
            // Resolved when it exists, kept as written when it does not: a
            // path that cannot be canonicalised is a share that is not
            // mounted, and that is a state to report and not to die of.
            if let Ok(real) = source.path.canonicalize() {
                source.path = real;
            }
        }
        if self.retry_seconds < 1.0 {
            self.retry_seconds = 1.0;
        }
        Ok(())
    }

    pub fn source(&self, name: &str) -> Option<&Source> {
        self.sources.iter().find(|s| s.name == name)
    }

    /// The instance id this agent introduces itself with.
    pub fn instance_id(&self) -> String {
        match self.instance.as_deref().map(str::trim) {
            Some(id) if !id.is_empty() => id.to_string(),
            _ => {
                let host = gethostname::gethostname().to_string_lossy().into_owned();
                let suffix: u16 = rand::random();
                format!("{host}-{suffix:04x}")
            }
        }
    }

    /// Whether any source may be written to — what the interface shows beside
    /// the machine's name, and what the handshake carries as `uploads`.
    pub fn any_upload(&self) -> bool {
        self.sources.iter().any(|s| s.permits(Permission::Upload))
    }
}

/// The permissions of the source a path key belongs to, or an error naming the
/// key. One place, because a permission the caller works out for itself is a
/// permission that will one day be worked out differently in two places.
pub fn permission_check(config: &Config, key: &str, wanted: Permission) -> Result<()> {
    let alias = key.split('/').next().unwrap_or("");
    let source = config
        .source(alias)
        .ok_or_else(|| anyhow!("no source {alias:?} here"))?;
    if !source.permits(wanted) {
        bail!(
            "{} does not allow {wanted} — this mirror is read-only there",
            source.name
        );
    }
    Ok(())
}
