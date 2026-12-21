//! The socket, end to end: a server that speaks the platform's half of the
//! channel, and the agent talking to it.
//!
//! The unit tests beside this one are about the disk. This one is about the
//! protocol, which is where a mirror actually fails: a listing that never says
//! `final`, a read whose frames carry no correlation id, a refusal that arrives
//! as silence. None of that shows up in a test that calls functions.

use std::collections::BTreeMap;
use std::sync::Arc;
use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use serde_json::{Value, json};
use tokio::net::TcpListener;
use tokio_tungstenite::tungstenite::protocol::Message;

use mpa_dir_agent::agent::{Agent, serve};
use mpa_dir_agent::config::Config;

/// Long enough for a file system event to arrive on a loaded machine, short
/// enough that a broken test fails rather than hangs.
const PATIENCE: Duration = Duration::from_secs(10);
/// A correlation id is fixed-width hex so a binary frame can carry one as a
/// prefix without a length field.
const ID: &str = "0123456789abcdef0123456789abcdef";

struct Share {
    dir: std::path::PathBuf,
}

impl Share {
    fn new() -> Share {
        let mut dir = std::env::temp_dir();
        dir.push(format!(
            "mpa-dir-agent-socket-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(dir.join("vorhaben/probe-01")).unwrap();
        std::fs::write(dir.join("vorhaben/probe-01/notizen.md"), b"# Notizen\n").unwrap();
        std::fs::create_dir_all(dir.join("entwurf")).unwrap();
        Share { dir }
    }

    fn config(&self, host: &str) -> Config {
        let path = self.dir.join("agent.yaml");
        std::fs::write(
            &path,
            format!(
                r#"
host: {host}
instance: labor

sources:
  - name: vorhaben
    path: {root}/vorhaben
    mode: container
    create: auto
    files:
      - match: {{ name: "*.md" }}
        aspects: [minimal]

  - name: entwurf
    path: {root}/entwurf
    mode: project
    write: [upload]
"#,
                root = self.dir.display()
            ),
        )
        .unwrap();
        Config::load(&path).unwrap()
    }
}

impl Drop for Share {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_answers_the_platform_and_says_what_changed() {
    let share = Share::new();
    let (mut socket, client, hello) = greeted(&share).await;
    the_handshake_offers_each_source(&hello);
    a_ping_is_answered(&mut socket).await;
    a_listing_is_one_final_inventory(&mut socket).await;
    a_read_answers_with_its_id(&mut socket).await;
    a_source_refuses_what_it_does_not_allow(&mut socket, &share).await;
    a_source_does_what_it_allows(&mut socket, &share).await;
    the_watcher_reports_files_and_folders(&mut socket, &share).await;
    client.abort();
}

fn the_handshake_offers_each_source(hello: &Value) {
    assert_eq!(hello["instance"], "labor");
    assert_eq!(hello["channel"], "3.0");
    assert_eq!(hello["manifest"]["storage"]["endpoint"], "/content");
    let offers: BTreeMap<String, Value> = hello["roots"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| (r["path"].as_str().unwrap().to_string(), r.clone()))
        .collect();
    assert_eq!(
        offers.keys().cloned().collect::<Vec<_>>(),
        vec!["entwurf", "vorhaben/probe-01"]
    );
    // What may be done, and whether the corpus should make the project itself,
    // travel with the offer — the platform has nowhere else to ask.
    assert_eq!(offers["vorhaben/probe-01"]["create"], "auto");
    assert_eq!(offers["vorhaben/probe-01"]["write"], json!([]));
    assert_eq!(offers["entwurf"]["write"], json!(["upload"]));
}

/// The platform's keepalive asks after a silence; any answer will do, and an
/// empty one is the answer.
async fn a_ping_is_answered(socket: &mut Socket) {
    ask(socket, "ping", json!({})).await;
    let answer = next_json(socket).await;
    assert_eq!(answer["id"], ID);
    assert_eq!(answer["ok"], true);
}

async fn a_listing_is_one_final_inventory(socket: &mut Socket) {
    ask(
        socket,
        "sync",
        json!({"project_id": 1, "path": "vorhaben/probe-01"}),
    )
    .await;
    let inventory = next_json(socket).await;
    assert_eq!(inventory["ev"], "inventory");
    assert_eq!(inventory["args"]["project_id"], 1);
    // Only a COMPLETE listing may make the platform delete what it does not
    // mention, so the last batch says so and the others do not.
    assert_eq!(inventory["args"]["final"], true);
    let entries = inventory["args"]["entries"].as_array().unwrap();
    assert_eq!(entries.len(), 1);
    assert_eq!(entries[0]["path"], "notizen.md");
    assert_eq!(entries[0]["content_type"], "text/markdown");
    // The scope a rule of the source set travels with the entry.
    assert_eq!(entries[0]["aspects"], json!(["minimal"]));
    let answer = next_json(socket).await;
    assert_eq!(answer["ok"], true);
    assert_eq!(answer["result"]["files"], 1);
}

async fn a_read_answers_with_its_id(socket: &mut Socket) {
    ask(
        socket,
        "read",
        json!({"path": "vorhaben/probe-01/notizen.md"}),
    )
    .await;
    let frame = next_binary(socket).await;
    assert_eq!(&frame[..ID.len()], ID.as_bytes());
    assert_eq!(&frame[ID.len()..], b"# Notizen\n");
    assert_eq!(next_json(socket).await["ok"], true);
}

async fn a_source_refuses_what_it_does_not_allow(socket: &mut Socket, share: &Share) {
    ask(
        socket,
        "write",
        json!({"path": "vorhaben/probe-01/neu.md", "data": "eA=="}),
    )
    .await;
    let refused = next_json(socket).await;
    assert_eq!(refused["ok"], false);
    assert!(
        refused["error"]
            .as_str()
            .unwrap()
            .contains("does not allow"),
        "{refused}"
    );
    assert!(!share.dir.join("vorhaben/probe-01/neu.md").exists());
}

async fn a_source_does_what_it_allows(socket: &mut Socket, share: &Share) {
    ask(
        socket,
        "write",
        json!({"path": "entwurf/unterordner/neu.md", "data": "eA=="}),
    )
    .await;
    let written = next_json(socket).await;
    assert_eq!(written["ok"], true, "{written}");
    assert_eq!(
        std::fs::read(share.dir.join("entwurf/unterordner/neu.md")).unwrap(),
        b"x"
    );
}

async fn the_watcher_reports_files_and_folders(socket: &mut Socket, share: &Share) {
    std::fs::write(
        share.dir.join("vorhaben/probe-01/zug.csv"),
        b"Probe;Rm\nA;512\n",
    )
    .unwrap();
    let changed = wait_for(socket, "changed").await;
    let seen = changed["args"]["entries"].as_array().unwrap();
    assert!(
        seen.iter().any(|e| e["path"] == "zug.csv"),
        "the watcher did not report the new file: {changed}"
    );

    // A project folder made on the share is a new offer, and nobody should
    // have to restart an agent for it.
    std::fs::create_dir(share.dir.join("vorhaben/probe-02")).unwrap();
    let announced = wait_for(socket, "roots").await;
    let paths: Vec<&str> = announced["args"]["roots"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| r["path"].as_str().unwrap())
        .collect();
    assert!(paths.contains(&"vorhaben/probe-02"), "{announced}");
}

/// A listing longer than one frame is one listing: every frame names the same
/// listing, and only the last is final. The platform deletes what none of them
/// named — judged on the last frame alone, it took everything else for gone.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_long_listing_says_which_listing_each_frame_belongs_to() {
    let share = Share::new();
    let folder = share.dir.join("vorhaben/probe-01/messwerte");
    std::fs::create_dir_all(&folder).unwrap();
    for n in 0..1200 {
        std::fs::write(folder.join(format!("wert-{n:04}.csv")), b"A;1\n").unwrap();
    }
    let (mut socket, client) = connect(&share).await;

    ask(
        &mut socket,
        "sync",
        json!({"project_id": 1, "path": "vorhaben/probe-01"}),
    )
    .await;
    let mut frames = Vec::new();
    loop {
        let frame = next_json(&mut socket).await;
        if frame["ev"] == "inventory" {
            frames.push(frame);
        } else if frame["id"] == ID {
            // The answer closes the listing: nothing of it comes after.
            assert_eq!(frame["result"]["files"], 1201);
            break;
        }
    }
    assert_eq!(frames.len(), 3, "1 201 files in frames of 500");
    let listing = &frames[0]["args"]["listing"];
    assert!(listing.is_string(), "{}", frames[0]["args"]);
    assert!(frames.iter().all(|f| &f["args"]["listing"] == listing));
    let finals: Vec<bool> = frames
        .iter()
        .map(|f| f["args"]["final"].as_bool().unwrap())
        .collect();
    assert_eq!(finals, [false, false, true]);
    let named: usize = frames
        .iter()
        .map(|f| f["args"]["entries"].as_array().unwrap().len())
        .sum();
    assert_eq!(named, 1201);

    // A second listing of the same directory is a different one.
    ask(
        &mut socket,
        "sync",
        json!({"project_id": 1, "path": "vorhaben/probe-01"}),
    )
    .await;
    let again = wait_for(&mut socket, "inventory").await;
    assert_ne!(&again["args"]["listing"], listing);
    client.abort();
}

/// A read goes no further ahead than the platform let it: the window, then
/// one frame per `more`, and nothing after a `cancel`. The platform no longer
/// stops reading the socket for a slow reader, so this is what paces a file.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_read_sends_only_what_it_was_granted() {
    let share = Share::new();
    let big: Vec<u8> = (0..(5 << 20) + 7).map(|n| (n % 251) as u8).collect();
    std::fs::write(share.dir.join("vorhaben/probe-01/scan.pdf"), &big).unwrap();
    let (mut socket, client) = connect(&share).await;

    ask(
        &mut socket,
        "read",
        json!({"path": "vorhaben/probe-01/scan.pdf", "window": 2}),
    )
    .await;
    let mut got = Vec::new();
    for _ in 0..2 {
        got.extend_from_slice(&next_binary(&mut socket).await[ID.len()..]);
    }
    assert_eq!(quiet_for(&mut socket, 400).await, 0, "sent past its window");

    tell(&mut socket, "more", json!({"id": ID, "chunks": 1})).await;
    got.extend_from_slice(&next_binary(&mut socket).await[ID.len()..]);
    assert_eq!(quiet_for(&mut socket, 400).await, 0, "sent past its credit");
    assert_eq!(got, big[..got.len()]);

    tell(&mut socket, "cancel", json!({"id": ID})).await;
    let answer = next_json(&mut socket).await;
    assert_eq!(answer["id"], ID);
    assert_eq!(answer["ok"], false, "a cancelled read is not a whole file");
    assert_eq!(quiet_for(&mut socket, 400).await, 0, "sent after a cancel");
    client.abort();
}

/// A span is read as a span: the first byte of a file is one frame of one
/// byte, and a resumed transfer starts where it broke.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_read_of_a_span_sends_only_the_span() {
    let share = Share::new();
    let big: Vec<u8> = (0..(3 << 20) + 11).map(|n| (n % 241) as u8).collect();
    std::fs::write(share.dir.join("vorhaben/probe-01/scan.pdf"), &big).unwrap();
    let (mut socket, client) = connect(&share).await;

    ask(
        &mut socket,
        "read",
        json!({"path": "vorhaben/probe-01/scan.pdf", "offset": 0, "length": 1, "window": 8}),
    )
    .await;
    assert_eq!(next_binary(&mut socket).await[ID.len()..], big[..1]);
    assert_eq!(next_json(&mut socket).await["ok"], true);

    let from = (2 << 20) + 5;
    ask(
        &mut socket,
        "read",
        json!({"path": "vorhaben/probe-01/scan.pdf", "offset": from, "window": 8}),
    )
    .await;
    let mut got = Vec::new();
    loop {
        match socket_next(&mut socket).await {
            Message::Binary(bytes) => got.extend_from_slice(&bytes[ID.len()..]),
            Message::Text(text) => {
                let frame: Value = serde_json::from_str(&text).unwrap();
                if frame["id"] == ID {
                    assert_eq!(frame["ok"], true);
                    break;
                }
            }
            _ => {}
        }
    }
    assert_eq!(got, big[from..]);
    client.abort();
}

/// Reading a file is not changing it. The watcher hears every open, and this
/// agent opens every file it reads or hashes — taken for a change, that was a
/// report of the whole share twice a second, forever.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_read_is_not_reported_as_a_change() {
    let share = Share::new();
    let (mut socket, client) = connect(&share).await;
    ask(
        &mut socket,
        "sync",
        json!({"project_id": 1, "path": "vorhaben/probe-01"}),
    )
    .await;
    wait_for(&mut socket, "inventory").await;
    for _ in 0..3 {
        ask(
            &mut socket,
            "read",
            json!({"path": "vorhaben/probe-01/notizen.md"}),
        )
        .await;
    }
    // Three settle windows of quiet: anything the watcher sends now, it
    // made up out of reads.
    let quiet = std::time::Instant::now() + Duration::from_millis(1500);
    while let Ok(Some(Ok(frame))) = tokio::time::timeout_at(quiet.into(), socket.next()).await {
        if let Message::Text(text) = frame {
            let frame: Value = serde_json::from_str(&text).unwrap();
            assert_ne!(frame["ev"], "changed", "a read was reported: {frame}");
        }
    }
    client.abort();
}

/// The agent, connected to a socket this test holds; the handshake read.
async fn connect(share: &Share) -> (Socket, tokio::task::JoinHandle<anyhow::Result<()>>) {
    let (socket, client, hello) = greeted(share).await;
    assert_eq!(hello["instance"], "labor");
    (socket, client)
}

/// The agent, connected to a socket this test holds, and what it said first.
async fn greeted(share: &Share) -> (Socket, tokio::task::JoinHandle<anyhow::Result<()>>, Value) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();
    let agent = Arc::new(Agent::new(share.config(&format!("ws://127.0.0.1:{port}"))));
    let connection = tokio::spawn(async move {
        let (stream, _) = listener.accept().await.unwrap();
        tokio_tungstenite::accept_async(stream).await.unwrap()
    });
    let client = tokio::spawn(serve(agent, None));
    let mut socket = connection.await.unwrap();
    let hello = next_json(&mut socket).await;
    (socket, client, hello)
}

// -- the platform's half -------------------------------------------------------

type Socket = tokio_tungstenite::WebSocketStream<tokio::net::TcpStream>;

async fn ask(socket: &mut Socket, op: &str, args: Value) {
    let frame = json!({"id": ID, "op": op, "args": args});
    socket.send(Message::text(frame.to_string())).await.unwrap();
}

async fn tell(socket: &mut Socket, event: &str, args: Value) {
    let frame = json!({"ev": event, "args": args});
    socket.send(Message::text(frame.to_string())).await.unwrap();
}

async fn socket_next(socket: &mut Socket) -> Message {
    match tokio::time::timeout(PATIENCE, socket.next()).await {
        Ok(Some(Ok(message))) => message,
        other => panic!("expected a frame, got {other:?}"),
    }
}

/// How many binary frames arrive within `ms` milliseconds.
async fn quiet_for(socket: &mut Socket, ms: u64) -> usize {
    let until = tokio::time::Instant::now() + Duration::from_millis(ms);
    let mut frames = 0;
    while let Ok(Some(Ok(frame))) = tokio::time::timeout_at(until, socket.next()).await {
        if let Message::Binary(_) = frame {
            frames += 1;
        }
    }
    frames
}

async fn next_json(socket: &mut Socket) -> Value {
    loop {
        match tokio::time::timeout(PATIENCE, socket.next()).await {
            Ok(Some(Ok(Message::Text(text)))) => return serde_json::from_str(&text).unwrap(),
            Ok(Some(Ok(_))) => continue,
            other => panic!("expected a frame, got {other:?}"),
        }
    }
}

async fn next_binary(socket: &mut Socket) -> Vec<u8> {
    loop {
        match tokio::time::timeout(PATIENCE, socket.next()).await {
            Ok(Some(Ok(Message::Binary(bytes)))) => return bytes.to_vec(),
            Ok(Some(Ok(_))) => continue,
            other => panic!("expected bytes, got {other:?}"),
        }
    }
}

/// The next event of a given name. Anything else on the way is another change
/// the file system reported, which is normal and not the subject of the test.
async fn wait_for(socket: &mut Socket, event: &str) -> Value {
    let deadline = std::time::Instant::now() + PATIENCE;
    while std::time::Instant::now() < deadline {
        let frame = next_json(socket).await;
        if frame["ev"] == event {
            return frame;
        }
    }
    panic!("no {event} event arrived");
}
