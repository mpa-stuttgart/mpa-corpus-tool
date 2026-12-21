# mpa-dir-agent

A directory on **this** machine, mirrored into the MPA corpus. The agent calls
the platform (WebSocket), reports what it offers, and answers questions: a
listing, the bytes of a file, its size and revision. The files stay where they
are.

Rust, because it runs on the machine that holds the files — a workstation, a
file server, a laptop in the lab. One binary, no runtime beside it.

## Building and starting

Every release of the repository carries this agent as a download, one archive
per platform (Linux x86_64 and aarch64, statically linked; Windows x86_64;
macOS Apple silicon and Intel), with this README and `agent.example.yaml`
beside the binary. Or build it:

```bash
cargo build --release                      # target/release/mpa-dir-agent
mpa-dir-agent --config agent.yaml --once   # what it offers, without connecting
mpa-dir-agent --config agent.yaml --check  # what the `files:` rules decide, per rule
MPA_PLUGIN_SECRET=… mpa-dir-agent --config agent.yaml
```

`--root <dir>` still exists for a quick look: a shelf of projects, read-only,
nothing is created, and no rules — the share as it is, `.git` and all.
Everything else needs a file.

## The configuration

YAML (`agent.example.yaml` next to it is a commented template):

```yaml
host: wss://recherche.example.org  # ws:// or wss://
instance: labor                 # the name under which bindings are stored
                                # — assign it, do not let it be invented
name: Labor (Prüfhalle)         # how it appears in the UI
hash: fast                      # or "full", see below
retry_seconds: 5

sources:
  - name: vorhaben       # the prefix of every path the platform stores
    path: /srv/vorhaben
    mode: container      # every directory inside is a project
    create: auto         # and is created in the corpus by itself
    write: []            # read-only (the normal case)
    aspects: [minimal]          # what a project from here is analysed for
    group: Werkstoffprüfung     # the access group in which it is created
    files:               # which files, and what for — keeping out always wins
      - match: { name: "*.txt", min_size: 20MB }
        aspects: []      # mirrored, analysed for nothing
      - match: { name: _archiv }
        mirror: false    # never mirrored, nor anything below it
      - match: { name: ".git" }
        mirror: false

  - name: berichte
    path: /srv/berichte
    mode: project        # this directory IS a project
    label: Berichte 2026 # what it is called when it is created
    create: manual       # offered; someone binds it in the UI
    write: [upload]      # the platform may store files here
```

Seven decisions per directory, and all seven belong here, because this machine
is the only place that can answer them:

- **`name` is the address.** It stands at the beginning of every path the
  platform stores; where it points is the business of this file. An absolute
  path in the platform's database would be a project that no longer resolves
  as soon as someone moves the share.
- **`mode`** — one project or a shelf full of them. A shelf is read at the
  moment it is asked: a folder created early this morning is an offer by noon,
  without a restart.
- **`create`** — `auto` creates the project in the corpus, `manual` only
  offers it. An `auto` project that someone deletes in the UI does **not**
  come back; the platform remembers that and can bind it again by hand on
  request.
- **`write`** — what the platform may do here: `upload`, `delete`, `rename`,
  individually. Empty or omitted means read-only, and that is the default. The
  UI draws exactly this list; what is not on it is also refused server-side.
- **`aspects`** — what a project from here is analysed for
  (`mpa_corpus.aspects`, in the seed graph the levels `minimal`, `standard`,
  `full`). A project without a basis runs only the steps no aspect caps, and
  in a real graph that is almost nothing — so the share is the only place the
  platform can ask at the moment it creates the project. **Omitted** means
  "this share says nothing about it" and not "analyse for nothing"; the empty
  list means the latter. It is a **default at creation**: after that the basis
  belongs to the project, so that a line in this file does not overwrite on
  every reconnect what someone decided in the UI. Whoever explicitly wants
  that sets `aspects_follow_source: true`.
- **`analysis_enabled`** — whether the regular pipeline runs pick up a project
  from here at all. Omitted means yes. `false` creates the project paused:
  nothing is deleted, and a request for a single thing in it still runs. This
  too is only a **default at creation** — after that it is switched in the UI,
  and there is no following.
- **`group`** — the platform's access group in which a project from here is
  created, by its name. Leading and trailing spaces do not count. For
  `create: auto` it is required: omitted, empty or a name the platform does
  not know creates no project (there has been no default group since
  2026-11-13), and the platform writes that to its log; the offer is adopted as
  soon as it names a known group. Like `aspects`, a **default at creation**:
  after that the project's group belongs to the platform, and moving it is a
  decision made there — this file only says where a project created by itself
  goes.

## Which files, and what for: `files:`

One list of rules per source. A rule has a `match` and says one of two things:

```yaml
files:
  - match: { path: "export/**" }             # a glob over the path in the source
    aspects: [minimal]
  - match: { path: "export/summary/**" }
    aspects: ["*"]                            # "*": everything the platform can do
  - match: { name: "*.txt", min_size: 20MB }  # a glob over the leaf name, and a size
    aspects: []                               # mirrored, analysed for nothing
  - match: { name: "*.tmp" }
    mirror: false                             # never mirrored
```

- **`match`** takes `name` (a glob over the leaf name: `*`, `?`, `[a-z]`,
  `[!a-z]`), `path` (the same over the path within the source, from its top,
  with `**` for any number of folders; in a container the path begins with
  the project's directory), `min_size` and `max_size` (bytes, or `KB`/`MB`/`GB`/
  `TB`, or `KiB`/`MiB`/`GiB`/`TiB`). Every condition given must hold; a rule
  needs at least one.
- **`mirror: false`** — the platform never hears of the file. **`aspects:
  [...]`** — the file is mirrored, and this is its scope: what it is analysed
  for, in place of its project's (`[]` is "analysed for nothing"). Exactly one
  of the two; a rule with both, or neither, is refused at start.
- **Keeping out wins wherever it stands**: a file any `mirror: false` rule
  matches is not mirrored, whatever comes before or after it.
- **Among the scope rules the last match decides**, as in a `.gitignore`: the
  general rule first, its exceptions after it. A file no rule matches is
  mirrored and takes its project's scope.
- **A directory** is kept out — and not entered — when a `mirror: false` rule
  without a size condition matches it. A scope rule is about files and never
  matches a directory.

There is no built-in list any more: `.git`, `Thumbs.db` and friends are rules
in `agent.example.yaml`, where they can be read and changed. The old
`exclude:` is refused with a sentence that says what to write instead.

The scope a rule sets is a **default for that file**, not a limit: on the
platform it stands in for the project's scope, folders still add to it, and a
person can choose another one on the file itself, lower or higher — that
choice wins until they let the file follow the source again, and no restart
of the agent and no change of the rules takes it away. A file whose rule
answer changes (a rule was edited, a file grew past a `min_size`) reaches the
platform as an update; its bytes are not fetched again for that.

`--check` walks every source, connects nowhere, and prints per rule how many
files and bytes it decides — for a directory it keeps out, everything below
it — and the totals mirrored and not mirrored.

The secret comes from `MPA_PLUGIN_SECRET` (or, if it must, from `secret:` in
the file — the environment wins).

## What it guarantees

- **Only a complete listing may delete.** An aborted pass reports no `final`,
  and a missing directory is an error and not an empty listing — otherwise the
  platform would read an unmounted share as "everything deleted". A listing
  goes out in messages of 500 entries, and each carries the id of its listing
  (`listing`): what is deleted is what **none** of them named, not what is
  missing from the last one.
- **Reading is not changing.** The watcher reports what can move the content of
  a file — create, write, delete, rename — but no opening and no metadata.
  inotify reports every open, and the agent opens every file it hashes; read as
  a change, that was a loop over the whole share.
- **Whoever waits comes first.** Answers and the bytes of a file have a lane of
  their own to the socket, and the writer drains it before the lane for
  listings and change reports. A file someone opens right after a restart does
  not queue behind the whole share.
- **A revision is opaque and not a clock:** blake2b-128 over the size and the
  first and last 64 KiB. A copy that only preserves the content stays the same
  file; it is blind to a change in the middle of a file of the same size — for
  that, `hash: full`.
- **A path does not leave its source**, not even via a symlink.
- **The type of a file is a property of the file**, not of this machine:
  `.csv`, `.md`, `.json` and a few more are hard-wired, because a registry on a
  Windows machine otherwise reports `application/vnd.ms-excel` and the same
  share ends up in the corpus differently depending on the machine.
- **Unreachable is not gone.** If the connection drops, the platform's holdings
  stay as they are; on reconnecting, the listing runs again, because nobody was
  watching in the meantime.

## Tests

```bash
cargo test
```

`tests/agent.rs` checks the disk (offers, paths, permissions, revision, which
events the watcher takes seriously), `tests/channel.rs` the protocol against a
real socket: handshake, listing over several messages, bytes, a refusal, what
the watcher reports and that a read is not a report.

Neither of the two checks the seam to the core — for that there is, in the
repo root:

```bash
uv run python tools/e2e_dir_agent.py          # 16 checks, own port
uv run python tools/e2e_dir_agent.py --keep   # leave it running to look at
```

That starts a core on a throwaway database, builds a share
(`tools/dir_agent_demo.py`: three directories, one setting each) and goes
through what a person does with it — from "a directory becomes a project" to
"an agent that leaves takes nothing with it". Two errors that neither of the
suites could see came from there.
