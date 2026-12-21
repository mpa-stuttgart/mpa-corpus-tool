# Directory agent

`rust/dir-agent` mirrors directories on another machine — a file server, a workstation, a lab
laptop — into the holdings. The files stay where they are. The agent calls the platform over a
WebSocket, says what it offers, and answers questions: a listing, the bytes of a file, its size
and revision, and, where a directory allows it, a write, a delete or a rename.

It is written in Rust because it runs on the machine that holds the files: one binary, no
runtime beside it.

## Why it dials in

The direction of the *call* is inverted and nothing else is. The platform still asks and the
agent still answers; it dials out because the machine holding the files is usually one the
platform cannot reach (behind NAT, a VPN, a desktop firewall). An inbound design would need a
VPN and a static address per machine. On the platform side the agent connects to its own door,
`/api/connect/{plugin_id}`, on a dedicated gateway port (see
[Deployment](./deployment#directory-agents)).

```text
machine with files                         platform
mpa-dir-agent ── wss://host:8081/api/connect/dir ──> gateway (agent port) ──> backend
   │   handshake: instance, offers, permissions, manifest
   │ <── questions: list, sync, head, read, write, delete, rename
   │ ──> answers (live lane) / inventory, changed, removed, roots (background lane)
```

The agent is an instance of a plugin (id `dir` by default). It presents the plugin's secret in
`X-Plugin-Secret`; the core checks it against `MPA_PLUGIN_SECRETS`.

## Build and run

Every release carries the agent as a download, one archive per platform (Linux x86_64 and
aarch64, Windows x86_64, macOS Apple silicon and Intel), each with `agent.example.yaml` beside
the binary; `SHA256SUMS` lists their checksums. Or build it:

```bash
cd rust/dir-agent
cargo build --release                        # target/release/mpa-dir-agent
mpa-dir-agent --config agent.yaml --once     # print what it offers, without connecting
mpa-dir-agent --config agent.yaml --check    # what the `files:` rules decide, without connecting
MPA_PLUGIN_SECRET=… mpa-dir-agent --config agent.yaml
mpa-dir-agent --root /srv/projects           # quick look: a read-only shelf, nothing created, no rules
```

`--config` can also come from `MPA_AGENT_CONFIG`, the host address from `MPA_HOST`, the instance
name from `MPA_INSTANCE`. The secret comes from `MPA_PLUGIN_SECRET`, or from `secret:` in the file;
the environment wins, because the service that runs the agent is a better place for a secret than
a file beside the share.

## Configuration

YAML; `agent.example.yaml` next to the sources is a commented template.

```yaml
host: wss://research.example.org:8081   # ws:// or wss://
instance: lab-server            # stable name; bindings are stored against it
name: Lab server                # how it appears in the UI
hash: fast                      # or "full"
retry_seconds: 5

sources:
  - name: projects        # prefix of every path the platform stores
    path: /srv/projects
    mode: container       # every directory inside is a project
    create: auto          # and is created in the holdings by itself
    write: []             # read-only (the normal case)
    aspects: [minimal]    # what a project from here is analysed for
    group: Research team  # the group it is created in
    files:                # which files, and what for (see below)
      - match: { name: "*.txt", min_size: 20MB }
        aspects: []       # mirrored, analysed for nothing
      - match: { name: _archive }
        mirror: false     # never mirrored
      - match: { name: ".git" }
        mirror: false

  - name: reports
    path: /srv/reports
    mode: project         # this directory IS one project
    label: Reports 2026   # its name when it is created
    create: manual        # offered; somebody binds it in the UI
    write: [upload]       # the platform may store files here
```

| Key | Meaning |
|---|---|
| `instance` | A stable name. Bindings are stored against it; a generated name would orphan every bound project at the next start. |
| `name` (source) | The address. It prefixes every path the platform stores; where it points is this file's business. An absolute path in the platform's database would break as soon as a share moves. |
| `mode` | `project`: the directory is a project. `container`: every directory in it is one. A container is read when asked, so a folder created this morning is an offer by noon, without a restart. |
| `create` | `auto` creates the project in the holdings; `manual` only offers it. An `auto` project that someone deletes in the UI does **not** come back (`mirror_declined`); it can be bound again by hand. |
| `write` | What the platform may do here: any of `upload`, `delete`, `rename`. Empty or missing means read-only, the default. The UI shows exactly this list, and anything not on it is refused server-side as well. |
| `aspects` | What a project from here is analysed for (levels such as `minimal`, `standard`, `full`). Missing means "this source says nothing"; an empty list means "analyse for nothing". A default at creation: afterwards the project owns its scope, unless `aspects_follow_source: true`. |
| `analysis_enabled` | Whether regular pipeline runs take up projects from here. Missing means yes; `false` creates them paused (a demand for a single item still runs). A default at creation. |
| `group` | The platform group a project from here is created in, by name. Required for `create: auto`: without a known group no project is created and the platform logs why. A default at creation. |
| `files` | Rules per file: which files are mirrored, and what each is analysed for (next section). Replaces the earlier `exclude`, which is refused at start with a sentence saying what to write instead. |
| `hash` | `fast` or `full` (see revisions below). |

All five per-directory decisions live in this file because this machine is the only place that
can answer them at the moment the platform first sees the directory.

## Which files, and what for

A share is rarely all reports. Beside them lie exports of several gigabytes of plain text, logs,
raw data — files that are worth having in the holdings (found by name, opened, cited) but not worth
a full-text index and vectors. Which ones those are is known to whoever looks after the share, not
to the platform: it sees a large file of type `text/plain` and cannot tell a log from a report. So
the rule is written where that knowledge is, per source, as a list:

```yaml
files:
  - match: { path: "*/export/**" }           # a glob over the path within the source
    aspects: [minimal]
  - match: { path: "*/export/summary/**" }
    aspects: ["*"]                            # "*" = everything the platform can do
  - match: { name: "*.txt", min_size: 20MB }  # a glob over the leaf name, and a size
    aspects: []                               # mirrored, analysed for nothing
  - match: { name: ".git" }
    mirror: false                             # never mirrored, nor anything below it
```

- **`match`**: `name` (glob over the leaf name: `*`, `?`, `[a-z]`, `[!a-z]`), `path` (the same over
  the path within the source, from its top, `**` for any number of folders; in a container the
  path begins with the project's directory), `min_size`, `max_size` (bytes, or `KB`/`MB`/`GB`/`TB`,
  or `KiB`/`MiB`/`GiB`/`TiB`). Every condition given must hold; a rule needs at least one.
- **Exactly one of** `mirror: false` (the platform never hears of the file) **or**
  `aspects: [...]` (mirrored, with this scope). A rule with both or neither is refused at start.
- **Keeping out wins wherever it stands.** A file that any `mirror: false` rule matches is not
  mirrored, whatever comes before or after it. Whether a `.git` or an Office lock file reaches the
  platform must not depend on where somebody inserted a broad scope rule.
- **Among the scope rules the last match decides**, as in a `.gitignore`: the general rule first,
  its exceptions after it. A file no rule matches is mirrored and takes its project's scope.
- **A directory is kept out**, and not entered, when a `mirror: false` rule without a size
  condition matches it. A scope rule is about files and never matches a directory.

There is no built-in list any more. The agent used to skip `.git`, `Thumbs.db` and a few others on
its own, beside a per-source `exclude` of directory names. A guess made in code is invisible to
whoever reads the configuration and was always one entry short; `agent.example.yaml` now carries
the usual entries (`.git`, `.svn`, `.hg`, `__pycache__`, `.DS_Store`, `Thumbs.db`, `$RECYCLE.BIN`,
`System Volume Information`, Office lock files `~$*`, editor swap files) as rules that can be read
and changed.

`--check` is the dry run: it walks every source, connects nowhere, and prints per rule how many
files and bytes it decides (for a directory it keeps out, everything below it), the files no rule
matches, and the totals mirrored and not mirrored. It is the answer to "what does this rule
actually catch?" before anything reaches the platform.

### The scope a rule sets is a default, not a limit

An entry of a listing or a change carries the result as `aspects` (left out where no rule set one).
The platform stores it as the file's **source scope** (`files.source_aspects`) and reads it in one
place (`mpa_corpus.aspects.base_of`):

- it **replaces the project's scope** for that file. Widening the project's scope later does not
  reach it; the person at the share said what this file is for;
- **folders still add** to it, as to every file;
- a scope chosen **on the file itself** in the platform replaces the source's — lower as well as
  higher, `[]` included — until "Follow the source again" clears it. The agent never writes that
  column, so the choice survives every restart and every change of the rules.

A default and not a ceiling, deliberately: the share knows what its files are, the platform knows
what a question needs, and the person in the platform keeps the last word for one file without
editing a file on somebody else's machine. A ceiling that only the share could lift would turn a
rule written for 4 GB logs into a wall in front of the one log someone needs to search.

A changed rule result — a rule edited and the agent restarted, a file grown past a `min_size` —
reaches the platform at the next listing or change report as an update of the source scope **without
the bytes being fetched again** (`mirror.Result.rescoped`): the revision has not moved, so nothing
is a new generation. A name in `aspects` that the platform does not know matches no step; it is a
name like any other that nothing declares, so a typo analyses a file for less than meant, never for
more, and the mirror logs it as a warning with the names and how many files carry them.

### Protocol version

The channel is protocol **3.0** (`CHANNEL` in `agent.rs`, `channel.CHANNEL` in the core). A
different major is refused in both directions. 2.0 added `aspects` on entries: a 1.x core would
drop the field without a word and index the logs the rules said to leave alone. 3.0 paces a read by
credit and lets it name a span (below): a 2.x agent would send every file whole and at once into a
core that no longer stops reading for it.

## What the agent guarantees

- **Only a complete listing may delete.** A listing goes out in frames of 500 entries, each
  carrying the id of its listing (`listing`), and only the last is `final`. The platform removes
  what *no* frame of that listing named (`mirror.apply_inventory(listed=)`), not what is missing
  from the last frame. An aborted pass sends no `final`, and a missing directory is an error, not
  an empty list — otherwise an unmounted share would read as "everything deleted".
- **A frame reads only what it names.** Each frame of a listing looks up the rows of the paths it
  names and of their folders, at the moment it is applied; only the `final` frame reads the whole
  project, once, to find what is gone. Reading the whole project per frame made a listing
  quadratic (125,000 files in 500-entry frames: about 31 million row loads). Nothing is carried
  from one frame to the next but the set of paths named (`Connection.listings`), so an upload, a
  rename or a change report applied between two frames needs no snapshot to be kept current: the
  next lookup simply finds it.
- **Reading is not a change.** The watcher reports what can move a file's content — create,
  write, delete, rename — but not opens or metadata. inotify reports every open, and the agent
  opens every file it hashes; read as a change, that was a loop over the whole share.
- **Whoever waits goes first.** Outgoing frames take one of two lanes (`Outbox`): answers and file
  bytes on `live`, listings and change reports on `background`. The writer always empties `live`
  first, so a file opened in the browser right after a restart does not queue behind the listing
  of a large share. In the core, reports are applied by one worker per connection
  (`connect._apply_events`), and the read loop does not wait on the database until
  `MPA_CONNECT_EVENT_BACKLOG` reports are waiting; then it stops reading, and the agent is slowed
  down by its socket.
- **A held channel is not a dead one.** That back-pressure stops the core reading the socket on
  purpose — and then nothing the agent sends can
  arrive, the pong to a WebSocket ping least of all. uvicorn's pong deadline (20 s) ran on through
  that and closed the channel as "keepalive ping timeout"; the agent reconnected and walked its
  share again from the start, forever. So the server sends no pings (`UVICORN_WS_PING_INTERVAL=0`
  in the image, `ws_ping_interval=0` in `backend.cli.serve`) and the channel keeps itself alive: a
  deadline for silence, not for the core's work. After `MPA_CONNECT_KEEPALIVE` seconds in which
  the agent said nothing while the core was reading, the core asks (`op: "ping"`, any answer will
  do, even an older agent's "unknown op"), and closes the socket only after as long again without
  a word (`connect._keep_alive`, `Connection.silence`, which is 0 while a frame is held). The
  agent sets no deadline of its own on the core, so it waits out a held channel too.
- **A slow reader holds back its own file, and nobody else's.** Every byte transfer has credit
  of its own: a `read` names a `window` (`MPA_CONNECT_STREAM_WINDOW`, 8 frames of 1 MB), the agent
  sends that many and then waits, and the core says `more` as its reader takes them (in halves of
  the window). A frame therefore always has room in the core, and the loop that reads the socket
  never waits for a reader (`channel._Transfer`). A reader that leaves early says `cancel`, and the
  agent stops reading the file. A read may name a span (`offset`, `length`), which the content door
  uses for every range request (`PluginStorage.stream_range` → `SocketTransport.get_range`): a
  probe of the first byte and a resumed fetch are no longer the whole file.

  The design rationale: all of an agent's files arrive on one socket, read by one loop. With
  back-pressure on the socket, one reader that fell behind (a plugin busy between two reads)
  stopped that loop, and every other transfer with it. Measured on one machine, the channel carries
  about 1 GB/s; one slow reader among eight took it to 19 MB/s, and a full re-analysis of
  12,128 files was fed at 10–28 MB/s, about 4 of the cluster's cores (2026-12-19). With credit per
  transfer, the same slow reader leaves the channel at about 1.1 GB/s. More sockets per agent,
  larger frames or several instances over one share were not needed.
- **A revision is opaque and not a clock.** blake2b-128 over the size and the first and last
  64 KiB. A copy that keeps the content stays the same file. It is blind to a change in the middle
  of a file of the same size; `hash: full` hashes everything.
- **A path never leaves its source**, not even through a symlink.
- **The type of a file is a property of the file**, not of the machine: common extensions are
  mapped in the agent, so the same share does not land differently in the holdings depending on a
  machine's registry.
- **Unreachable is not gone.** When the connection drops, the platform keeps its holdings and
  shows those files as temporarily unavailable. On reconnect the listing runs again, because
  nobody watched in between. A restart of the agent takes nothing away.

## Testing

```bash
cd rust/dir-agent
cargo test
```

`tests/agent.rs` checks the disk side (offers, paths, permissions, revisions, which watcher
events count); `tests/channel.rs` checks the protocol against a real socket (handshake, a ping,
a listing over several frames, bytes, a refusal, what the watcher reports, and that a read is not
a report).

Neither suite sees the seam to the core. For that, from the repository root:

```bash
uv run python tools/e2e_dir_agent.py          # end-to-end checks on a throwaway host
uv run python tools/e2e_dir_agent.py --keep   # leave it running to look at
```

It starts the core on a disposable database, builds a share (`tools/dir_agent_demo.py`: three
directories, one setting each) and walks through what a person does with it — from "a directory
becomes a project" to "an agent that leaves takes nothing with it".

## Deploying an agent

1. Add the plugin id to `syncAgents.agents` in the release (for example `[dir]`); the chart
   generates a secret under `agent-dir` and registers it in `MPA_PLUGIN_SECRETS`.
2. Admit the agent's machine in `syncAgents.from` and expose the agent port.
3. On the machine: install the binary, write the YAML with `host: wss://<address>:<port>`, and
   run it as a service with `MPA_PLUGIN_SECRET` set.

Several agents may share one credential; their `instance` decides whose bindings are whose.
