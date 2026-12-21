//! What this agent may say, and what it may not.
//!
//! This program speaks for a directory, and a platform on the other end
//! believes it. Everything below is about one of three ways that goes wrong: a
//! path that reaches outside what was offered, a listing that lies about what
//! is there, and a permission somebody did not grant.

use std::fs;
use std::path::Path;

use mpa_dir_agent::agent::Agent;
use mpa_dir_agent::config::{Config, Hash, Permission, permission_check};
use mpa_dir_agent::scan;

/// A share the way one actually looks: a shelf of project folders, a folder
/// that is a project by itself, and the tooling nobody asked to mirror.
fn share() -> (tempdir::TempDir, Config) {
    let dir = tempdir::TempDir::new();
    let root = dir.path();
    fs::create_dir_all(root.join("vorhaben/probe-01/messwerte")).unwrap();
    write(&root.join("vorhaben/probe-01/notizen.md"), "# Notizen\n");
    write(
        &root.join("vorhaben/probe-01/messwerte/zug.csv"),
        "Probe;Rm\nA;512\n",
    );
    fs::create_dir_all(root.join("vorhaben/probe-02")).unwrap();
    fs::create_dir_all(root.join("vorhaben/.git")).unwrap();
    write(&root.join("vorhaben/.git/config"), "x");
    fs::create_dir_all(root.join("vorhaben/_archiv")).unwrap();
    write(&root.join("vorhaben/_archiv/alt.pdf"), "%PDF-1.4\n");
    fs::create_dir_all(root.join("berichte")).unwrap();
    write(&root.join("berichte/2026-08.pdf"), "%PDF-1.4\n");

    let config = load(
        &dir,
        &format!(
            r#"
host: ws://127.0.0.1:8040
instance: labor

sources:
  - name: vorhaben
    path: {root}/vorhaben
    mode: container
    create: auto
    files:
      - match: {{ name: ".git" }}
        mirror: false
      - match: {{ name: _archiv }}
        mirror: false
    aspects: [text, metadata]
    group: "  Werkstoffprüfung  "

  - name: berichte
    path: {root}/berichte
    mode: project
    label: Berichte 2026
    write: [upload, delete]
    analysis_enabled: false
"#,
            root = root.display()
        ),
    );
    (dir, config)
}

fn load(dir: &tempdir::TempDir, text: &str) -> Config {
    let path = dir.path().join("agent.yaml");
    fs::write(&path, text).unwrap();
    Config::load(&path).expect("this configuration should load")
}

fn write(path: &Path, text: &str) {
    // Bytes, not text: in text mode Windows writes "\r\n" for every "\n", so a
    // fixture that asks for ten bytes would get eleven on disk and the size
    // assertions below would be testing line endings rather than the agent.
    fs::write(path, text.as_bytes()).unwrap();
}

fn paths(offers: &[scan::Offer]) -> Vec<&str> {
    offers.iter().map(|o| o.path.as_str()).collect()
}

#[test]
fn a_container_offers_the_directories_in_it_and_a_project_offers_itself() {
    let (_dir, config) = share();
    let offers = scan::offers(&config);
    assert_eq!(
        paths(&offers),
        vec!["vorhaben/probe-01", "vorhaben/probe-02", "berichte"]
    );
    // The label is what a person reads, and a project source may name itself.
    let berichte = offers.iter().find(|o| o.path == "berichte").unwrap();
    assert_eq!(berichte.label, "Berichte 2026");
}

#[test]
fn a_directory_that_appears_is_offered_without_a_restart() {
    let (dir, config) = share();
    fs::create_dir(dir.path().join("vorhaben/probe-03")).unwrap();
    assert!(paths(&scan::offers(&config)).contains(&"vorhaben/probe-03"));
}

#[test]
fn the_tooling_of_a_working_folder_is_not_the_work() {
    let (_dir, config) = share();
    // Neither offered as something to bind...
    let offers = scan::offers(&config);
    let offered = paths(&offers);
    assert!(!offered.contains(&"vorhaben/.git"));
    assert!(!offered.contains(&"vorhaben/_archiv"));
    // ...nor readable through a path that names it.
    assert!(scan::resolve(&config, "vorhaben/.git", "config").is_err());
    assert!(scan::resolve(&config, "vorhaben/_archiv", "alt.pdf").is_err());
}

#[test]
fn a_listing_is_relative_to_the_bound_directory() {
    let (_dir, config) = share();
    let entries = scan::walk(&config, "vorhaben/probe-01").unwrap();
    let names: Vec<&str> = entries.iter().map(|e| e.path.as_str()).collect();
    assert_eq!(names, vec!["messwerte/zug.csv", "notizen.md"]);
    assert_eq!(entries[0].content_type, "text/csv");
    assert_eq!(entries[1].size, "# Notizen\n".len() as u64);
}

#[test]
fn a_missing_directory_is_a_failure_and_not_an_empty_one() {
    // The sharpest edge in the whole mirror: an empty COMPLETE listing means
    // "everything in this project is gone", and the platform believes it.
    let (dir, config) = share();
    fs::remove_dir_all(dir.path().join("berichte")).unwrap();
    assert!(scan::walk(&config, "berichte").is_err());
}

#[test]
fn a_path_may_not_leave_its_source() {
    let (dir, config) = share();
    for (key, rest) in [
        ("vorhaben/../..", ""),
        ("vorhaben/probe-01", "../../../etc/passwd"),
        ("/etc", "passwd"),
        ("berichte", "/etc/passwd"),
        ("nowhere", "a.pdf"),
    ] {
        assert!(
            scan::resolve(&config, key, rest).is_err(),
            "{key:?} + {rest:?} resolved, and it should not have"
        );
    }
    // A symlink is not a way round it either: the deepest existing ancestor is
    // canonicalised, so what the file system really points at is what counts.
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink("/etc", dir.path().join("berichte/aussen")).unwrap();
        assert!(scan::resolve(&config, "berichte", "aussen/passwd").is_err());
    }
    let _ = dir;
}

#[test]
fn a_revision_is_these_bytes_and_not_a_clock() {
    // The values are the ones the Python agent produced (blake2b-128 over the
    // size and the edges). They are frozen because a revision that changed
    // with the implementation would re-derive every mirrored file in the
    // corpus the day this agent replaced that one.
    let dir = tempdir::TempDir::new();
    let small = dir.path().join("notizen.md");
    write(&small, "# Notizen\n");
    assert_eq!(
        scan::revision(&small, Hash::Fast).unwrap(),
        "1ffeb9ee8f8272fa2bddfbca28e1e2ff"
    );

    let big = dir.path().join("scan.bin");
    let bytes: Vec<u8> = (0..=255u8).cycle().take(256 * 1024).collect();
    fs::write(&big, &bytes).unwrap();
    assert_eq!(
        scan::revision(&big, Hash::Fast).unwrap(),
        "05a35bb32e1180d52ec54387b5743637"
    );
    assert_eq!(
        scan::revision(&big, Hash::Full).unwrap(),
        "add21774f2807bd0f0df5144b8802150"
    );

    // The one case the fast revision misses, and the reason `hash = "full"`
    // exists: a change in the middle of a file whose size did not move.
    let mut middle = bytes.clone();
    middle[128 * 1024] ^= 0xff;
    fs::write(&big, &middle).unwrap();
    assert_eq!(
        scan::revision(&big, Hash::Fast).unwrap(),
        "05a35bb32e1180d52ec54387b5743637"
    );
    assert_ne!(
        scan::revision(&big, Hash::Full).unwrap(),
        "add21774f2807bd0f0df5144b8802150"
    );
}

#[test]
fn a_read_is_not_a_change() {
    use mpa_dir_agent::watch::moves_content;
    use notify::event::{
        AccessKind, AccessMode, CreateKind, DataChange, EventKind, MetadataKind, ModifyKind,
        RemoveKind,
    };
    // inotify reports every open, and this agent opens every file it hashes:
    // taking those for changes re-read the share twice a second, forever.
    assert!(!moves_content(&EventKind::Access(AccessKind::Open(
        AccessMode::Any
    ))));
    assert!(!moves_content(&EventKind::Access(AccessKind::Close(
        AccessMode::Read
    ))));
    // A revision is a hash of the bytes; permissions and times do not move it.
    assert!(!moves_content(&EventKind::Modify(ModifyKind::Metadata(
        MetadataKind::Any
    ))));
    // What can move the bytes still counts — a finished write included.
    assert!(moves_content(&EventKind::Access(AccessKind::Close(
        AccessMode::Write
    ))));
    assert!(moves_content(&EventKind::Create(CreateKind::File)));
    assert!(moves_content(&EventKind::Modify(ModifyKind::Data(
        DataChange::Any
    ))));
    assert!(moves_content(&EventKind::Remove(RemoveKind::File)));
    assert!(moves_content(&EventKind::Any));
}

#[test]
fn a_type_is_a_property_of_the_file_and_not_of_this_machine() {
    // Whatever this operating system thinks a `.csv` is, two agents mirroring
    // the same directory must report the same thing — otherwise which plugin
    // claims a file changes with somebody's installed software.
    assert_eq!(scan::content_type(Path::new("a/zug.csv")), "text/csv");
    assert_eq!(scan::content_type(Path::new("a/notiz.md")), "text/markdown");
    assert_eq!(
        scan::content_type(Path::new("a/bericht.pdf")),
        "application/pdf"
    );
    assert_eq!(
        scan::content_type(Path::new("a/unbekannt.qqq")),
        "application/octet-stream"
    );
}

#[test]
fn read_only_is_what_a_source_says_it_is() {
    let (_dir, config) = share();
    // The container never said `write`, so nothing may be done to it.
    for wanted in [Permission::Upload, Permission::Delete, Permission::Rename] {
        assert!(permission_check(&config, "vorhaben/probe-01", wanted).is_err());
    }
    // The project source granted two of three, and the third is not implied.
    assert!(permission_check(&config, "berichte", Permission::Upload).is_ok());
    assert!(permission_check(&config, "berichte", Permission::Delete).is_ok());
    assert!(permission_check(&config, "berichte", Permission::Rename).is_err());
    // A path nobody offers permits nothing at all.
    assert!(permission_check(&config, "nowhere", Permission::Upload).is_err());
}

#[test]
fn the_manifest_does_not_move_when_a_directory_becomes_writable() {
    // The platform hashes the manifest and refuses one that changed under an
    // unchanged version. What may be written is a line in somebody's
    // configuration file, so it may not reach the manifest — otherwise turning
    // one directory read-write locks the agent out of the platform until an
    // operator deletes a row.
    let (_dir, mut config) = share();
    let before = Agent::new(config.clone()).manifest();
    for source in &mut config.sources {
        source.write.clear();
    }
    let after = Agent::new(config).manifest();
    assert_eq!(before, after);
}

#[test]
fn what_a_source_allows_travels_with_the_offer() {
    // The interface may only draw a gesture the holder allows, and it learns
    // that from the offer — there is nowhere else it could ask.
    let (_dir, config) = share();
    let offers = scan::offers(&config);
    let berichte = offers.iter().find(|o| o.path == "berichte").unwrap();
    assert_eq!(berichte.write, vec![Permission::Upload, Permission::Delete]);
    let probe = offers
        .iter()
        .find(|o| o.path == "vorhaben/probe-01")
        .unwrap();
    assert!(probe.write.is_empty());
    // And so does whether the platform makes the project by itself.
    assert_eq!(
        serde_json::to_value(probe.create).unwrap(),
        serde_json::json!("auto")
    );
    assert_eq!(
        serde_json::to_value(berichte.create).unwrap(),
        serde_json::json!("manual")
    );
}

#[test]
fn what_a_source_is_analysed_for_travels_with_the_offer() {
    // A share says what a project made from it is FOR, because the platform has
    // nowhere else to ask at the moment it creates one — and a project created
    // with no answer analyses only what no aspect gates, which is a corpus that
    // quietly does nothing.
    let (_dir, config) = share();
    let offers = scan::offers(&config);
    let probe = offers
        .iter()
        .find(|o| o.path == "vorhaben/probe-01")
        .unwrap();
    assert_eq!(
        probe.aspects.as_deref(),
        Some(&["text".to_string(), "metadata".to_string()][..])
    );
    // Saying nothing is not saying "nothing". The key is absent, so the
    // platform reads "this share has no opinion" and not "analyse it for
    // nothing at all" — and an older agent, which has never heard of the field,
    // produces exactly this.
    let berichte = offers.iter().find(|o| o.path == "berichte").unwrap();
    assert!(berichte.aspects.is_none());
    let json = serde_json::to_value(berichte).unwrap();
    assert!(json.get("aspects").is_none());
    // And the share only SEEDS the base: afterwards it belongs to the project.
    assert!(!probe.aspects_follow_source);
    assert!(json.get("aspects_follow_source").is_none());
}

#[test]
fn whether_the_regular_runs_pick_a_project_up_travels_with_the_offer() {
    // A default at creation, like the aspects. Said, it is sent; unsaid, the
    // key is absent and the platform reads it as on — which is also what an
    // older agent produces.
    let (_dir, config) = share();
    let offers = scan::offers(&config);
    let berichte = offers.iter().find(|o| o.path == "berichte").unwrap();
    assert_eq!(berichte.analysis_enabled, Some(false));
    let json = serde_json::to_value(berichte).unwrap();
    assert_eq!(
        json.get("analysis_enabled"),
        Some(&serde_json::json!(false))
    );

    let probe = offers
        .iter()
        .find(|o| o.path == "vorhaben/probe-01")
        .unwrap();
    assert!(probe.analysis_enabled.is_none());
    assert!(
        serde_json::to_value(probe)
            .unwrap()
            .get("analysis_enabled")
            .is_none()
    );
}

#[test]
fn the_group_a_project_is_created_in_travels_with_the_offer() {
    // A default at creation, like the aspects: the share names where an
    // auto-created project goes, and afterwards the group belongs to the
    // platform. Trimmed, because a name with stray blanks is not another group.
    let (_dir, config) = share();
    assert_eq!(
        config.source("vorhaben").unwrap().group.as_deref(),
        Some("Werkstoffprüfung")
    );
    let offers = scan::offers(&config);
    let probe = offers
        .iter()
        .find(|o| o.path == "vorhaben/probe-01")
        .unwrap();
    assert_eq!(probe.group.as_deref(), Some("Werkstoffprüfung"));
    assert_eq!(
        serde_json::to_value(probe).unwrap().get("group"),
        Some(&serde_json::json!("Werkstoffprüfung"))
    );

    // Unsaid, the key is absent and the platform takes its default group —
    // which is also what an older agent produces.
    let berichte = offers.iter().find(|o| o.path == "berichte").unwrap();
    assert!(config.source("berichte").unwrap().group.is_none());
    assert!(berichte.group.is_none());
    assert!(serde_json::to_value(berichte).unwrap().get("group").is_none());
}

#[test]
fn a_blank_group_is_no_group() {
    let dir = tempdir::TempDir::new();
    let path = dir.path().join("agent.yaml");
    for blank in ["\"\"", "\"   \"", "null"] {
        fs::write(
            &path,
            format!(
                "sources:\n  - name: share\n    path: {}\n    group: {blank}\n",
                dir.path().display()
            ),
        )
        .unwrap();
        let config = Config::load(&path).expect("a blank group is not a bad configuration");
        assert!(config.source("share").unwrap().group.is_none(), "{blank}");
        let offers = scan::offers(&config);
        let offer = offers.first().expect("the directory exists, so it is offered");
        assert!(serde_json::to_value(offer).unwrap().get("group").is_none());
    }
}

#[test]
fn a_name_is_an_address_and_two_sources_may_not_share_one() {
    let dir = tempdir::TempDir::new();
    let text = format!(
        r#"
sources:
  - name: a
    path: {root}
  - name: a
    path: {root}
"#,
        root = dir.path().display()
    );
    let path = dir.path().join("agent.yaml");
    fs::write(&path, &text).unwrap();
    let err = Config::load(&path).unwrap_err().to_string();
    assert!(err.contains("two sources"), "{err}");

    // And a name that is a path is not a name.
    fs::write(&path, text.replacen("name: a", "name: a/b", 1)).unwrap();
    assert!(Config::load(&path).is_err());
}

#[test]
fn a_configuration_that_mirrors_nothing_is_refused() {
    let dir = tempdir::TempDir::new();
    let path = dir.path().join("agent.yaml");
    fs::write(&path, "host: ws://127.0.0.1:8040\n").unwrap();
    let err = Config::load(&path).unwrap_err().to_string();
    assert!(err.contains("nothing to mirror"), "{err}");
}

#[test]
fn a_configuration_left_over_from_the_toml_days_says_so() {
    // It fails either way — what this buys is a sentence a person can act on
    // instead of a YAML syntax error pointing at line four.
    let dir = tempdir::TempDir::new();
    let path = dir.path().join("agent.yaml");
    fs::write(&path, "[[source]]\nname = \"a\"\npath = \"/srv/a\"\n").unwrap();
    let err = format!("{:#}", Config::load(&path).unwrap_err());
    assert!(err.contains("reads YAML now"), "{err}");
}

#[test]
fn a_source_whose_share_is_not_mounted_is_a_state_and_not_a_crash() {
    // A laptop that wakes before its share is mounted must still connect: the
    // platform's word for a directory it cannot read is "not right now".
    let dir = tempdir::TempDir::new();
    let path = dir.path().join("agent.yaml");
    fs::write(
        &path,
        format!(
            "sources:\n  - name: share\n    path: {}/not-mounted\n    mode: container\n",
            dir.path().display()
        ),
    )
    .unwrap();
    let config = Config::load(&path).expect("a missing directory is not a bad configuration");
    assert!(scan::offers(&config).is_empty());
}

/// A source with rules, over files whose sizes are known.
fn ruled() -> (tempdir::TempDir, Config) {
    let dir = tempdir::TempDir::new();
    let root = dir.path().join("daten");
    fs::create_dir_all(root.join("export/summary")).unwrap();
    fs::create_dir_all(root.join("export/.git")).unwrap();
    fs::create_dir_all(root.join("export/keep")).unwrap();
    write(&root.join("export/log.txt"), &"x".repeat(3000));
    write(&root.join("export/kurz.txt"), "kurz");
    write(&root.join("export/summary/fazit.pdf"), "%PDF-1.4\n");
    write(&root.join("export/summary/riesig.txt"), &"y".repeat(3000));
    write(&root.join("export/.git/HEAD"), "ref");
    write(&root.join("export/keep/a.tmp"), "tmp");
    write(&root.join("export/~$bericht.docx"), "lock");
    write(&root.join("bericht.pdf"), "%PDF-1.4\n");
    let config = load(
        &dir,
        &format!(
            r#"
sources:
  - name: daten
    path: {root}
    mode: project
    files:
      - match: {{ name: ".git" }}
        mirror: false
      - match: {{ path: "export/**" }}
        aspects: [minimal]
      - match: {{ path: "export/summary/**" }}
        aspects: ["*"]
      - match: {{ name: "*.txt", min_size: 2KB }}
        aspects: []
      - match: {{ name: "*.tmp" }}
        mirror: false
      - match: {{ name: "~$*" }}
        mirror: false
"#,
            root = root.display()
        ),
    );
    (dir, config)
}

fn listed(config: &Config) -> Vec<(String, Option<Vec<String>>)> {
    scan::walk(config, "daten")
        .unwrap()
        .into_iter()
        .map(|e| (e.path, e.aspects))
        .collect()
}

fn names(list: &[&str]) -> Option<Vec<String>> {
    Some(list.iter().map(|s| s.to_string()).collect())
}

#[test]
fn the_last_matching_rule_decides_what_a_file_is_analysed_for() {
    let (_dir, config) = ruled();
    assert_eq!(
        listed(&config),
        vec![
            ("bericht.pdf".to_string(), None),
            ("export/kurz.txt".to_string(), names(&["minimal"])),
            ("export/log.txt".to_string(), names(&[])),
            ("export/summary/fazit.pdf".to_string(), names(&["*"])),
            ("export/summary/riesig.txt".to_string(), names(&[])),
        ]
    );
}

#[test]
fn an_entry_without_a_rule_says_nothing_about_aspects() {
    // Absent is "take the project's scope"; an empty list is "analysed for
    // nothing". The wire keeps them apart by leaving the key out.
    let (_dir, config) = ruled();
    let entries = scan::walk(&config, "daten").unwrap();
    let plain = serde_json::to_value(&entries[0]).unwrap();
    assert!(plain.get("aspects").is_none(), "{plain}");
    let empty = serde_json::to_value(&entries[2]).unwrap();
    assert_eq!(empty["aspects"], serde_json::json!([]));
}

#[test]
fn a_rule_that_keeps_a_directory_out_keeps_out_what_is_below_it() {
    // `.git` comes FIRST in the fixture and `export/**` after it: a scope rule
    // is about files, so it does not let the directory back in.
    let (_dir, config) = ruled();
    assert!(listed(&config).iter().all(|(p, _)| !p.contains(".git")));
    assert!(scan::resolve(&config, "daten", "export/.git/HEAD").is_err());
    assert!(scan::resolve(&config, "daten", "export/keep/a.tmp").is_err());
    assert!(scan::resolve(&config, "daten", "export/~$bericht.docx").is_err());
    assert!(scan::resolve(&config, "daten", "export/log.txt").is_ok());
    let source = config.source("daten").unwrap();
    assert!(source.prunes("export/.git"));
    assert!(source.keeps_out("export/.git/HEAD", false));
}

#[test]
fn a_rule_with_a_size_never_keeps_a_directory_out() {
    let dir = tempdir::TempDir::new();
    let root = dir.path().join("daten");
    fs::create_dir_all(root.join("gross.d")).unwrap();
    write(&root.join("gross.d/klein.bin"), "k");
    write(&root.join("gross.bin"), &"z".repeat(5000));
    let config = load(
        &dir,
        &format!(
            "sources:\n  - name: daten\n    path: {}\n    files:\n      - match: {{ name: \"gross*\", min_size: 1KiB }}\n        mirror: false\n",
            root.display()
        ),
    );
    assert!(!config.source("daten").unwrap().prunes("gross.d"));
    let paths: Vec<String> = listed(&config).into_iter().map(|(p, _)| p).collect();
    assert_eq!(paths, vec!["gross.d/klein.bin"]);
}

#[test]
fn the_old_exclude_is_refused_with_a_sentence() {
    let dir = tempdir::TempDir::new();
    let path = dir.path().join("agent.yaml");
    fs::write(
        &path,
        format!(
            "sources:\n  - name: a\n    path: {}\n    exclude: [_archiv]\n",
            dir.path().display()
        ),
    )
    .unwrap();
    let err = format!("{:#}", Config::load(&path).unwrap_err());
    assert!(err.contains("`exclude` is gone") && err.contains("files:"), "{err}");
}

#[test]
fn a_rule_that_says_two_things_or_none_is_refused() {
    let dir = tempdir::TempDir::new();
    let path = dir.path().join("agent.yaml");
    for rule in [
        "{ match: { name: a }, mirror: false, aspects: [] }",
        "{ match: { name: a } }",
        "{ match: { name: a, min_size: 20 parsecs }, aspects: [] }",
    ] {
        fs::write(
            &path,
            format!(
                "sources:\n  - name: a\n    path: {}\n    files: [{rule}]\n",
                dir.path().display()
            ),
        )
        .unwrap();
        assert!(Config::load(&path).is_err(), "{rule}");
    }
    // And a key a source does not know is a typo, not a wish.
    fs::write(
        &path,
        format!("sources:\n  - name: a\n    path: {}\n    file: []\n", dir.path().display()),
    )
    .unwrap();
    assert!(Config::load(&path).is_err());
}

#[test]
fn a_check_counts_what_each_rule_decides() {
    let (_dir, config) = ruled();
    let checks = scan::check(&config);
    let check = &checks[0];
    assert!(check.error.is_none());
    let files: Vec<u64> = check.rules.iter().map(|t| t.files).collect();
    // .git, export/**, export/summary/**, big *.txt, *.tmp, ~$
    assert_eq!(files, vec![1, 1, 1, 2, 1, 1]);
    assert_eq!(check.rules[3].bytes, 6000);
    assert_eq!(check.unruled.files, 1);
    assert_eq!(check.mirrored.files, 5);
    assert_eq!(check.not_mirrored.files, 3);
}

#[test]
fn check_prints_a_dry_run_and_connects_nowhere() {
    let (dir, _config) = ruled();
    let out = std::process::Command::new(env!("CARGO_BIN_EXE_mpa-dir-agent"))
        .args(["--config", dir.path().join("agent.yaml").to_str().unwrap(), "--check"])
        // Nothing listens here; a run that tried to connect would hang or fail.
        .env("MPA_HOST", "ws://127.0.0.1:9")
        .output()
        .unwrap();
    assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
    let text = String::from_utf8_lossy(&out.stdout);
    assert!(text.contains("source daten"), "{text}");
    assert!(text.contains("mirror: false"), "{text}");
    assert!(text.contains("total mirrored"), "{text}");
    assert!(text.contains("total not mirrored"), "{text}");
}

/// A temporary directory that removes itself. Small enough to keep here rather
/// than take a dependency for it.
mod tempdir {
    use std::path::{Path, PathBuf};

    pub struct TempDir(PathBuf);

    impl TempDir {
        pub fn new() -> TempDir {
            let mut path = std::env::temp_dir();
            path.push(format!(
                "mpa-dir-agent-{}-{}",
                std::process::id(),
                COUNT.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
            ));
            std::fs::create_dir_all(&path).unwrap();
            TempDir(path)
        }

        pub fn path(&self) -> &Path {
            &self.0
        }
    }

    impl Drop for TempDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    static COUNT: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
}
