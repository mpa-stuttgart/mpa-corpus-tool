//! Which files of a source are mirrored, and what each one is analysed for.
//!
//! One list of rules per source, and two questions answered from it:
//!
//! * **Is the file mirrored?** No, as soon as ANY `mirror: false` rule matches
//!   it, wherever that rule stands. Keeping something out never depends on
//!   the order, so a broad scope rule written later cannot let a `.git` or a
//!   `~$lock.docx` back in. A directory is kept out (and not entered) when a
//!   `mirror: false` rule without a size condition matches it.
//! * **What is it analysed for?** Among the `aspects` rules that match, **the
//!   last one decides** — the way a `.gitignore` reads, so a general rule comes
//!   first and its exceptions after it. A scope rule is about files and never
//!   matches a directory.
//!
//! ```yaml
//! files:
//!   - match: { name: ".git" }                 # never mirrored, nor below it
//!     mirror: false
//!   - match: { name: "*.tmp" }
//!     mirror: false
//!   - match: { path: "export/**" }
//!     aspects: [minimal]
//!   - match: { path: "export/summary/**" }
//!     aspects: ["*"]
//!   - match: { name: "*.txt", min_size: 20MB }
//!     aspects: []                             # mirrored, analysed for nothing
//! ```
//!
//! A rule says one of two things. `mirror: false`: the file does not exist as
//! far as the platform is concerned. `aspects: [...]`: it is mirrored, and
//! these are what it is analysed for until somebody on the platform adds to
//! them — its default scope, in place of its project's. A file no rule
//! matches is mirrored and takes its project's scope.
//!
//! Why the person at this machine decides it, and not the platform: this file
//! sits beside the share, and whoever writes it knows that the 4 GB text
//! exports in `export/` are logs nobody wants embedded. The platform sees a
//! file of 4 GB and a type; it cannot tell a log from a report.
//!
//! There used to be a built-in list of names that were never mirrored (`.git`,
//! `Thumbs.db`, …) beside a per-source `exclude`. Both are gone: a guess made in
//! code is invisible to whoever reads the configuration, and the guess was
//! always one entry short. The example configuration carries the usual
//! entries as rules, where they can be read and changed.

use std::collections::BTreeSet;
use std::fmt;

use serde::Deserialize;

/// A number of bytes, as written in the configuration: a plain integer, or a
/// number with a decimal (`KB`, `MB`, `GB`, `TB`) or binary (`KiB`, `MiB`,
/// `GiB`, `TiB`) unit. Both kinds, because both are what people write, and a
/// `20MB` that silently meant 20 MiB would put a file of 20.5 million bytes on
/// the wrong side of the rule.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Size(pub u64);

impl Size {
    pub fn parse(text: &str) -> Result<Size, String> {
        let text = text.trim();
        let split = text
            .find(|c: char| !(c.is_ascii_digit() || c == '.'))
            .unwrap_or(text.len());
        let (number, unit) = text.split_at(split);
        let unit = unit.trim();
        let factor: u64 = match unit.to_ascii_lowercase().as_str() {
            "" | "b" => 1,
            "kb" => 1_000,
            "mb" => 1_000_000,
            "gb" => 1_000_000_000,
            "tb" => 1_000_000_000_000,
            "kib" => 1 << 10,
            "mib" => 1 << 20,
            "gib" => 1 << 30,
            "tib" => 1 << 40,
            _ => {
                return Err(format!(
                    "{text:?} is not a size: use bytes, or KB/MB/GB/TB, or KiB/MiB/GiB/TiB"
                ));
            }
        };
        if number.is_empty() {
            return Err(format!("{text:?} is not a size: the number is missing"));
        }
        if factor == 1 && number.contains('.') {
            return Err(format!("{text:?} is not a size: bytes are whole"));
        }
        let value: f64 = number
            .parse()
            .map_err(|_| format!("{text:?} is not a size"))?;
        let bytes = value * factor as f64;
        if !bytes.is_finite() || bytes > u64::MAX as f64 {
            return Err(format!("{text:?} is too large a size"));
        }
        Ok(Size(bytes.round() as u64))
    }
}

impl<'de> Deserialize<'de> for Size {
    fn deserialize<D: serde::Deserializer<'de>>(de: D) -> Result<Size, D::Error> {
        #[derive(Deserialize)]
        #[serde(untagged)]
        enum Raw {
            Bytes(u64),
            Text(String),
        }
        match Raw::deserialize(de)? {
            Raw::Bytes(n) => Ok(Size(n)),
            Raw::Text(text) => Size::parse(&text).map_err(serde::de::Error::custom),
        }
    }
}

/// One `*`, `?` and `[...]` pattern over ONE path segment.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Segment(Vec<char>);

impl Segment {
    fn matches(&self, text: &str) -> bool {
        let text: Vec<char> = text.chars().collect();
        glob(&self.0, &text)
    }
}

/// `*` is any run of characters, `?` one character, `[abc]`, `[a-z]` and
/// `[!a-z]` one character of (or not of) a set. Case matters, as it does on
/// the file systems a share usually sits on.
fn glob(pattern: &[char], text: &[char]) -> bool {
    match pattern.first() {
        None => text.is_empty(),
        Some('*') => (0..=text.len()).any(|skip| glob(&pattern[1..], &text[skip..])),
        Some('?') => !text.is_empty() && glob(&pattern[1..], &text[1..]),
        Some('[') => match class(&pattern[1..]) {
            Some((set, rest)) => {
                !text.is_empty() && set.contains(text[0]) && glob(rest, &text[1..])
            }
            None => text.first() == Some(&'[') && glob(&pattern[1..], &text[1..]),
        },
        Some(c) => text.first() == Some(c) && glob(&pattern[1..], &text[1..]),
    }
}

struct Class {
    negated: bool,
    ranges: Vec<(char, char)>,
}

impl Class {
    fn contains(&self, c: char) -> bool {
        self.ranges.iter().any(|(a, b)| *a <= c && c <= *b) != self.negated
    }
}

/// The set after a `[`, and the pattern after its `]`; None for a `[` that
/// does not open a set, which then stands for itself.
fn class(pattern: &[char]) -> Option<(Class, &[char])> {
    let (negated, mut i) = match pattern.first() {
        Some('!') | Some('^') => (true, 1),
        _ => (false, 0),
    };
    let mut ranges = Vec::new();
    let mut first = true;
    while i < pattern.len() {
        let c = pattern[i];
        if c == ']' && !first {
            return Some((Class { negated, ranges }, &pattern[i + 1..]));
        }
        first = false;
        if i + 2 < pattern.len() && pattern[i + 1] == '-' && pattern[i + 2] != ']' {
            ranges.push((c, pattern[i + 2]));
            i += 3;
        } else {
            ranges.push((c, c));
            i += 1;
        }
    }
    None
}

/// A pattern over a path within the source: segments, where `**` stands for
/// any number of them, none included.
#[derive(Clone, Debug, PartialEq, Eq)]
enum Piece {
    Any,
    One(Segment),
}

fn path_matches(pattern: &[Piece], path: &[&str]) -> bool {
    match pattern.first() {
        None => path.is_empty(),
        Some(Piece::Any) => (0..=path.len()).any(|skip| path_matches(&pattern[1..], &path[skip..])),
        Some(Piece::One(segment)) => {
            !path.is_empty() && segment.matches(path[0]) && path_matches(&pattern[1..], &path[1..])
        }
    }
}

/// The conditions of a rule as written. Every one that is given must hold.
#[derive(Clone, Debug, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Match {
    /// A pattern over the leaf name: `*.tmp`, `~$*`, `.git`.
    #[serde(default)]
    pub name: Option<String>,
    /// A pattern over the path within the source, from its top: `export/**`.
    /// For a container source the path begins with the project's directory.
    #[serde(default)]
    pub path: Option<String>,
    /// At least this many bytes.
    #[serde(default)]
    pub min_size: Option<Size>,
    /// At most this many bytes.
    #[serde(default)]
    pub max_size: Option<Size>,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct RawRule {
    #[serde(rename = "match")]
    when: Match,
    #[serde(default)]
    mirror: Option<bool>,
    #[serde(default)]
    aspects: Option<Vec<String>>,
}

/// What a matching rule does.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Action {
    /// Not mirrored: the platform never hears of the file.
    Skip,
    /// Mirrored, with this default scope (`[]` is "analysed for nothing").
    Aspects(Vec<String>),
}

/// One rule, checked when the configuration is read.
#[derive(Clone, Debug, Deserialize)]
#[serde(try_from = "RawRule")]
pub struct Rule {
    pub when: Match,
    pub action: Action,
    name: Option<Segment>,
    path: Option<Vec<Piece>>,
}

impl TryFrom<RawRule> for Rule {
    type Error = String;

    fn try_from(raw: RawRule) -> Result<Rule, String> {
        let when = raw.when;
        check_match(&when)?;
        let action = action_of(raw.mirror, raw.aspects)?;
        let name = when.name.as_deref().map(name_pattern).transpose()?;
        let path = when.path.as_deref().map(path_pattern).transpose()?;
        Ok(Rule {
            when,
            action,
            name,
            path,
        })
    }
}

/// A `match` that asks something, and asks it consistently.
fn check_match(when: &Match) -> Result<(), String> {
    if when.name.is_none()
        && when.path.is_none()
        && when.min_size.is_none()
        && when.max_size.is_none()
    {
        return Err("a rule's `match` needs at least one of name, path, \
                    min_size, max_size (`name: \"*\"` matches every file)"
            .to_string());
    }
    if let (Some(min), Some(max)) = (when.min_size, when.max_size)
        && min > max
    {
        return Err(format!(
            "min_size {} is larger than max_size {}",
            min.0, max.0
        ));
    }
    Ok(())
}

/// What a rule does: exactly one of `mirror: false` and `aspects: [...]`.
fn action_of(mirror: Option<bool>, aspects: Option<Vec<String>>) -> Result<Action, String> {
    match (mirror, aspects) {
        (Some(_), Some(_)) => {
            Err("a rule says `mirror: false` or `aspects: [...]`, not both".to_string())
        }
        (None, None) => Err(
            "a rule says `mirror: false` or `aspects: [...]` — this one says neither".to_string(),
        ),
        (Some(true), None) => Err(
            "`mirror: true` is what a file is when no rule says otherwise; \
             give it `aspects: [...]` to say what it is analysed for"
                .to_string(),
        ),
        (Some(false), None) => Ok(Action::Skip),
        (None, Some(names)) => {
            let names: BTreeSet<String> = names
                .into_iter()
                .map(|n| n.trim().to_string())
                .filter(|n| !n.is_empty())
                .collect();
            Ok(Action::Aspects(names.into_iter().collect()))
        }
    }
}

fn name_pattern(text: &str) -> Result<Segment, String> {
    if text.is_empty() || text.contains('/') {
        return Err(format!(
            "`name: {text:?}` is one leaf name — a pattern across folders is `path`"
        ));
    }
    Ok(Segment(text.chars().collect()))
}

fn path_pattern(text: &str) -> Result<Vec<Piece>, String> {
    let pieces: Vec<Piece> = text
        .replace('\\', "/")
        .split('/')
        .filter(|s| !s.is_empty())
        .map(|s| {
            if s == "**" {
                Piece::Any
            } else {
                Piece::One(Segment(s.chars().collect()))
            }
        })
        .collect();
    if pieces.is_empty() {
        return Err(format!("`path: {text:?}` names no path"));
    }
    Ok(pieces)
}

impl Rule {
    /// Whether this rule matches the entry at `rel` (the path within the
    /// source, with `/`). `size` is None for a directory — and a rule with a
    /// size condition never matches one, since a directory has no size worth
    /// the name — and for a file whose size is not known.
    pub fn matches(&self, rel: &str, size: Option<u64>) -> bool {
        let segments: Vec<&str> = rel.split('/').filter(|s| !s.is_empty()).collect();
        if let Some(name) = &self.name
            && !segments.last().is_some_and(|leaf| name.matches(leaf))
        {
            return false;
        }
        if let Some(path) = &self.path
            && !path_matches(path, &segments)
        {
            return false;
        }
        if self.when.min_size.is_some() || self.when.max_size.is_some() {
            let Some(size) = size else { return false };
            if self.when.min_size.is_some_and(|min| size < min.0) {
                return false;
            }
            if self.when.max_size.is_some_and(|max| size > max.0) {
                return false;
            }
        }
        true
    }

    /// Whether this rule can keep a whole directory out: it says
    /// `mirror: false` and asks nothing a directory cannot answer.
    pub fn prunes(&self) -> bool {
        self.action == Action::Skip && self.when.min_size.is_none() && self.when.max_size.is_none()
    }
}

impl fmt::Display for Rule {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let mut parts = Vec::new();
        if let Some(name) = &self.when.name {
            parts.push(format!("name={name}"));
        }
        if let Some(path) = &self.when.path {
            parts.push(format!("path={path}"));
        }
        if let Some(min) = self.when.min_size {
            parts.push(format!("min_size={}", bytes(min.0)));
        }
        if let Some(max) = self.when.max_size {
            parts.push(format!("max_size={}", bytes(max.0)));
        }
        let action = match &self.action {
            Action::Skip => "mirror: false".to_string(),
            Action::Aspects(names) => format!("aspects: [{}]", names.join(", ")),
        };
        write!(f, "{action:<24} {}", parts.join(" "))
    }
}

/// What the rules say about one file.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Verdict {
    /// Not mirrored.
    Skip,
    /// Mirrored; `Some` where a rule set its default scope.
    Mirror(Option<Vec<String>>),
}

/// The index of the rule that decides: the first matching `mirror: false`
/// rule if there is one — keeping out wins regardless of order — otherwise
/// the last matching `aspects` rule.
pub fn deciding(rules: &[Rule], rel: &str, size: Option<u64>) -> Option<usize> {
    rules
        .iter()
        .position(|rule| rule.action == Action::Skip && rule.matches(rel, size))
        .or_else(|| rules.iter().rposition(|rule| rule.matches(rel, size)))
}

/// What the rules say about the file at `rel`.
pub fn verdict(rules: &[Rule], rel: &str, size: Option<u64>) -> Verdict {
    match deciding(rules, rel, size).map(|i| &rules[i].action) {
        Some(Action::Skip) => Verdict::Skip,
        Some(Action::Aspects(names)) => Verdict::Mirror(Some(names.clone())),
        None => Verdict::Mirror(None),
    }
}

/// The rule that keeps the directory at `rel` out, if one does: a
/// `mirror: false` rule without a size condition that matches it. An
/// `aspects` rule says what a FILE is analysed for and never matches a
/// directory. A directory kept out is not entered, and no rule brings back a
/// file below it.
pub fn pruning(rules: &[Rule], rel: &str) -> Option<usize> {
    rules
        .iter()
        .position(|rule| rule.prunes() && rule.matches(rel, None))
}

/// A size for a person: `12.3 MB`.
pub fn bytes(n: u64) -> String {
    const UNITS: [&str; 5] = ["B", "KB", "MB", "GB", "TB"];
    let mut value = n as f64;
    let mut unit = 0;
    while value >= 1000.0 && unit < UNITS.len() - 1 {
        value /= 1000.0;
        unit += 1;
    }
    if unit == 0 {
        format!("{n} B")
    } else {
        format!("{value:.1} {}", UNITS[unit])
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rule(yaml: &str) -> Result<Rule, String> {
        serde_norway::from_str::<Rule>(yaml).map_err(|e| e.to_string())
    }

    #[test]
    fn a_size_reads_decimal_binary_and_plain_bytes() {
        assert_eq!(Size::parse("20MB"), Ok(Size(20_000_000)));
        assert_eq!(Size::parse("20 MiB"), Ok(Size(20 * 1024 * 1024)));
        assert_eq!(Size::parse("1.5GB"), Ok(Size(1_500_000_000)));
        assert_eq!(Size::parse("2kib"), Ok(Size(2048)));
        assert_eq!(Size::parse("512"), Ok(Size(512)));
        assert_eq!(Size::parse("512B"), Ok(Size(512)));
        assert!(Size::parse("20 parsecs").is_err());
        assert!(Size::parse("MB").is_err());
        assert!(Size::parse("1.5").is_err());
    }

    #[test]
    fn a_name_pattern_is_a_glob_over_the_leaf() {
        let r = rule("match: { name: \"*.tmp\" }\nmirror: false").unwrap();
        assert!(r.matches("a/b/x.tmp", Some(1)));
        assert!(r.matches("x.tmp", None));
        assert!(!r.matches("a/x.tmp/y.txt", Some(1)));
        let r = rule("match: { name: \"~$*\" }\nmirror: false").unwrap();
        assert!(r.matches("Bericht/~$ entwurf.docx", Some(1)));
        let r = rule("match: { name: \"[!a-c]?.log\" }\nmirror: false").unwrap();
        assert!(r.matches("d1.log", Some(1)));
        assert!(!r.matches("a1.log", Some(1)));
    }

    #[test]
    fn a_path_pattern_is_anchored_at_the_source_and_double_star_spans_folders() {
        let r = rule("match: { path: \"export/**\" }\naspects: [minimal]").unwrap();
        assert!(r.matches("export/a.txt", Some(1)));
        assert!(r.matches("export/x/y/z.txt", Some(1)));
        assert!(!r.matches("other/export/a.txt", Some(1)));
        let r = rule("match: { path: \"**/raw/*.csv\" }\naspects: []").unwrap();
        assert!(r.matches("raw/a.csv", Some(1)));
        assert!(r.matches("p/q/raw/a.csv", Some(1)));
        assert!(!r.matches("p/raw/sub/a.csv", Some(1)));
    }

    #[test]
    fn a_size_condition_never_matches_a_directory() {
        let r = rule("match: { name: \"*\", min_size: 1 }\nmirror: false").unwrap();
        assert!(!r.matches("folder", None));
        assert!(r.matches("file", Some(1)));
        assert!(!r.matches("file", Some(0)));
        assert!(!r.prunes());
    }

    #[test]
    fn a_rule_says_exactly_one_thing() {
        assert!(rule("match: { name: a }\nmirror: false\naspects: []").is_err());
        assert!(rule("match: { name: a }").is_err());
        assert!(rule("match: { name: a }\nmirror: true").is_err());
        assert!(rule("match: {}\nmirror: false").is_err());
        assert!(rule("match: { name: a/b }\nmirror: false").is_err());
        assert!(rule("match: { name: a, color: red }\nmirror: false").is_err());
        assert!(rule("match: { min_size: 2MB, max_size: 1MB }\naspects: []").is_err());
    }

    #[test]
    fn the_last_matching_scope_rule_decides() {
        let rules: Vec<Rule> = serde_norway::from_str(
            r#"
- match: { path: "export/**" }
  aspects: [minimal]
- match: { path: "export/summary/**" }
  aspects: ["*"]
- match: { name: "*.txt", min_size: 20MB }
  aspects: []
- match: { name: "*.tmp" }
  mirror: false
"#,
        )
        .unwrap();
        let v = |rel: &str, size: u64| verdict(&rules, rel, Some(size));
        assert_eq!(
            v("export/a.pdf", 1),
            Verdict::Mirror(Some(vec!["minimal".into()]))
        );
        assert_eq!(
            v("export/summary/a.pdf", 1),
            Verdict::Mirror(Some(vec!["*".into()]))
        );
        assert_eq!(
            v("export/summary/big.txt", 30_000_000),
            Verdict::Mirror(Some(vec![]))
        );
        assert_eq!(v("export/summary/x.tmp", 1), Verdict::Skip);
        assert_eq!(v("elsewhere/a.pdf", 1), Verdict::Mirror(None));
    }

    #[test]
    fn keeping_out_wins_wherever_it_stands() {
        let rules: Vec<Rule> = serde_norway::from_str(
            r#"
- match: { name: "*.tmp" }
  mirror: false
- match: { name: "*.log", min_size: 1MB }
  mirror: false
- match: { path: "export/**" }
  aspects: [minimal]
- match: { path: "export/summary/**" }
  aspects: ["*"]
"#,
        )
        .unwrap();
        let v = |rel: &str, size: u64| verdict(&rules, rel, Some(size));
        assert_eq!(v("export/x.tmp", 1), Verdict::Skip);
        assert_eq!(v("export/summary/x.tmp", 1), Verdict::Skip);
        assert_eq!(v("export/summary/big.log", 2_000_000), Verdict::Skip);
        assert_eq!(
            v("export/summary/small.log", 10),
            Verdict::Mirror(Some(vec!["*".into()]))
        );
        assert_eq!(deciding(&rules, "export/x.tmp", Some(1)), Some(0));
    }
}
