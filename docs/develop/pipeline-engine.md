# Pipeline engine

The analysis engine (`python/corpus-pipeline`, import name `mpa_corpus`) turns files into a
searchable, embedded corpus. What happens to a file is not a fixed chain: it is a **graph of
steps** that an administrator edits in the pipeline editor. The engine computes that graph
incrementally, shares results between pipelines that share a step, and never loses more than
the slice that was running when something crashed.

## Nodes, node types and the graph

A **pipeline** (`pipelines`) is a directed graph of **nodes** (`pipeline_nodes`) connected by
**edges** (`pipeline_edges`). Each node has a stable `node_id`, a `kind` (its node type),
parameters, and optionally an aspect annotation (see [Aspects](#aspects-and-levels)).

A **node type** (`mpa_corpus.nodes`) describes what a kind of step does: which item types it
accepts, which ports it has, which parameters change its output, what it writes. Built-in
kinds include:

| Family | Kinds |
|---|---|
| Sources and routing | `source.documents`, `route.file`, `route.rule` |
| Text | `text.compose`, `text.chunk`, `read.pair` |
| Vision | `vision.describe`, `vision.analyze`, `vision.structure` |
| Language models | `llm.extract`, `llm.classify`, `llm.review`, `llm.crosscheck` |
| Attributes | `attr.regex`, `attr.lookup`, `attr.derive`, `store.attributes` |
| Document graph | `docgraph.link`, `docgraph.assemble`, `embed.evidence` |
| Publishing | `store.item` (text and vector of one item type), `embed.visual` |
| Human review | `human.review`, `human.attributes` |

Plugins contribute further kinds under their namespace (`pdf:extract`, `pdf:blocks_ocr`,
`office:sections`, `image:extract`, …). The engine does not distinguish them from built-in
kinds once they are registered; it calls them through `POST /run` on the plugin.

Vision steps read **properties, not types**: their input is declared as `ANY_VISUAL`,
`ANY_DESCRIBED`, `ANY_PART` or `ANY_ITEM`, and the concrete type comes from the topology. A
crop from a PDF and a photo from the image plugin are described by the same step.

### Ports: the object or its words

An edge says what it carries:

| Port | Constant | Meaning |
|---|---|---|
| `in` | `nodes.P_IN` | the item itself (its bytes, its address) |
| `items` | `nodes.P_ITEMS` | items of a type the upstream step produced |
| `text` | `nodes.P_TEXT` | the **element text** of the item: its text under the key of the upstream step |

An element text (called `reading` in the code) is the text of an item as one particular step
read it. A page may have three: the PDF text layer, a Tesseract reading and a VLM reading.
`text.compose` merges readings into one; `read.pair` joins words and things that come from
different steps. Among equally near readings a merge takes the one whose edge ranks first
(`pipeline_edges.precedence`, ties broken by edge order). This is how "the VLM reading wins
on pages Tesseract read weakly" is expressed without code.

Both text arms of a composition arrive as readings (`text`), never as the object (`in`).
Otherwise every page would wait for the result of an arm the router never sent it to.

A file-type router is a table over one fact (`plugin | content_type | extension`,
`mpa_corpus.file_routes`), and a step below it is keyed by its outlet (`port_key`), so adding
a file type to one branch does not re-key the others.

### Validation and warnings

`graph.validate()` rejects graphs the engine cannot run; `graph.warnings()` flags graphs that
will run but probably not as intended (an unwired outcome, two rival subdivisions, a vision
model on the lowest level). Problems are attached to the card they concern
(`graph.problem_nodes`), and a model name that no service provides shows the card in red
(`models.model_warnings`) — it warns, it does not refuse.

## Step keys and fingerprints

Every node gets a fingerprint:

```text
step_key = sha256(kind, output-relevant params, sorted step_keys of predecessors
                  [, plugin_id@node_version])[:16]
```

(`graph.step_key`). Every derived row carries the `step_key` of the node that produced it.
Consequences:

- Two pipelines that share a step share its results.
- A changed prompt or default creates a **new** step; the old results stay, so going back
  costs nothing.
- Moving, renaming or changing the batch size of a node costs nothing: those parameters are
  not output-relevant.

For a plugin kind, `plugin_id@version` joins the payload, because the step's code is as much
an input as its prompt. The version is the **node's own** (`plugin.node(version=)`,
`NodeType.version`) if it names one, otherwise the plugin's. The plugin version moves with
every manifest change, so pinning per node keeps unrelated steps from being recomputed. Whoever
changes the code of a step — including a shared helper — bumps that node's version
(`test_a_node_is_keyed_by_its_own_version.py`).

`tests/test_step_contract.py` freezes the fingerprints of all node kinds. A changed prompt,
default or hash rule turns it red and the new constant appears in the diff. This matters
because a silent re-key is invisible: the rows remain, the queries look under new keys, and
the corpus reads empty without any error.

Model tags (`@name`, `mpa_corpus.model_tags`) let a node name a tag instead of a model. Tags
are resolved when the step runs (`runner.Ctx.params`), never in the `step_key`, so switching a
tag recomputes nothing. Embedding models cannot be tagged: a vector space must not change
underneath its index.

### `{holdings}`: a prompt says whose documents it reads

Any prompt parameter may carry `{holdings}`, the description of its group's holdings that the
research prompts carry too (`mpa_corpus.holdings`). The shipped defaults do, and since
2026-11-30 none names an institute or a document kind ("Du liest eine Seite eines
Dokuments.{holdings} …"). Unlike a model tag the text is part of the step key:

- `graph.save_graph` asks the core for the domain's sentence (the `holdings` port; the core
  renders the group's German description, else its English one, as " Zum Bestand: …."),
  computes the keys over the substituted prompt and stores the text beside the draft
  (`pipelines.holdings`). The node parameter keeps the placeholder for editing.
- A run snapshots that text with its graph (`runs.snapshot`), and `runner.Ctx` fills exactly
  it, so a step computes with what its key says.
- Editing a description re-keys the group's pipelines (`holdings.rekey_domain`): every draft is
  saved again, and the domain's adopted run and the run "Speichern" targets take the re-keyed
  graph. Only steps whose prompt carries the placeholder move; a prompt pinned without it keeps
  its key. The holdings editor shows which steps a change would recompute before it saves
  (`POST /api/groups/{id}/holdings/preview`, `PUT …/holdings`; the installation's, which the
  standard pipeline reads, at `/api/holdings` for the global admin, on the "Installation" tab).
- `{holdings}` is a placeholder every prompt accepts; any other unknown placeholder still
  blocks the graph. Braces in a description become parentheses, so it can never read as a
  placeholder.

**Design rationale.** Run-time substitution, as for model tags, would silently mix results
computed from different texts under one key. Changing a shipped default re-keys every node that
relies on it, so before the neutral defaults went out, installations pinned the old texts into
their nodes (`tools/pin_prompt_defaults.py`, which proves that no key moves). The PDF plugin's
transcription node kept its version for the same reason: its default is a parameter, and a
version bump would have re-keyed the nodes that were pinned.

### A copy is analysed once, within its group

A step's answer for an item is a function of its key and of what it reads. A step that reads
nothing but the file's bytes says so (`NodeType.answers_the_bytes`); every contributed kind does
by the contract, since a plugin is told an item's address and media type and fetches only the
bytes and the core's renditions of them, never a name or a path. For such a step the runner asks
`mpa_corpus.copies` before the executor (`runner._with_copies`):

- **Twins.** A file's copies are the other files with the same owner, the same
  `content_revision`, the same media type and the same full digest. The item at the same address
  in a copy is the item's twin; an address is the chain of (type, position, locator) from the file
  down to the item.
- **Recall.** An item whose twin has an answer at the same step key (any outcome but `attempt`
  and `error`) is not sent to the plugin. The twin's answer is rebuilt from its rows into the
  result line the plugin sent and written through `remote.apply_result`, the same door a fresh
  answer goes through (`remote.recall`). Every file keeps its own items, ids, readings, attributes
  and renditions; a citation into a copy resolves into the copy. A rendition's bytes are copied
  under the copy's own key, never shared, because a file's blobs go with its generation. The
  recalled row says where its answer came from (`detail.copy_of`) and carries no CPU of the
  plugin. Where the rows do not tell the answer whole (more than one rendition, an item with
  bytes of its own, a division the step neither made nor read), the item is computed.
- **One slice, two copies.** Two copies in one slice are computed once; the second is recalled
  after the first is written.
- **Vectors.** `store.item` reads names (a passage's context line names its report), so it is not
  such a step. It takes a twin's vector only when the twin's published text and label embed to
  the very string this item would embed, under the same model (`runner._vectors_of_copies`).

Two rules make it safe:

- **Within one owner, never across.** Which files may share an answer is the core's word (the
  `owner` port: SQL naming a project's owner, `projects.group_id`). A copy held by another group
  is computed again, even when it is the same bytes, because an answer that arrived at once would
  tell a group, in the run view and in its usage, that another group holds the file. A chat upload
  (no group) has no twin, and an engine whose host names no owner shares nothing.
- **A revision is a candidate, never a proof.** `content_revision` is the holder's word, and the
  directory agent's default reads the size and the first and last 64 KiB only. Candidates are
  hashed whole (blake2b, once per generation, `file_digests`), and only an equal digest makes two
  files copies. A file nobody copied is never read for this. A digest is committed on its own
  the moment it is known, and no transaction is open while the bytes are read. *Why
  (2026-12-18):* a twin is a file another slice of the same step may hold; hashed in one
  transaction with the slice's own file, two slices whose files were each other's twins wrote the
  two digest rows in opposite order, and Postgres killed one of them (six deadlocks in ten minutes
  at 99 slices).

Guards: `test_a_copy_is_analysed_once_per_group.py`,
`test_two_slices_of_one_step_do_not_deadlock.py` (the deadlock itself on Postgres).

**Design rationale.** An archive mirrored from file shares holds many byte-identical copies
(a report filed under the order, the customer and the year), and every copy paid the whole
pipeline again. Merging the files
would have renumbered what citations and derived rows point at; recalling per step keeps every
id and skips only the computation. The media type takes part because it is not in the bytes and
a plugin divides by it (the same text is Markdown as `.md` and plain as `.txt`).

## Runs: a run is a version

A **run** (`pipeline_runs`) is a version of a pipeline: it stores the graph it computes
(`graph`) and a `graph_key` over nodes, edges, ports, precedence and aspects. The editor
autosaves a draft; only one of two actions makes it compute:

| Action | Function | Effect |
|---|---|---|
| **Save** | `runs.revise` | writes the draft into the pipeline's run (`runs.save_target`: the adopted run, else the newest). What only the old graph held is collected at once. |
| **New run** | `runs.start` | starts the draft as a run beside the existing ones, for comparison. |

The adopted run of a group is its **data state**: what searches and the agent read. It keeps
itself current — it reopens from `stopped` when new files arrive and cannot be stopped (the
brake is the pause). A run is **done** when nothing in its whole graph is open and nothing has
finally failed, counted from rows rather than from `status`.

## Open work is tracked, not counted

Open work is **derived**: a (step, item) pair is open when no result row exists for it under
that step's key. There is no work queue to get out of sync.

Recomputing that with one query per pass does not scale, so the engine tracks it:

1. Triggers on every table the derivation reads write the affected file into `file_changes`
   (`mpa_corpus.changes`; `0` means "everything"). A new table the derivation reads needs its
   own `Watch`.
2. The backlog thread (`mpa_corpus.backlog`) holds, per (run, step), the open items per file:
   it applies deltas for changed files, sweeps in growing file-id ranges
   (`SWEEP_START`, `SWEEP_TARGET_S`) on its own threads (`MPA_BACKLOG_SWEEP_THREADS`), and
   audits everything daily (`AUDIT_S`). A change is forgotten (`changes.ack`) only once it
   has been applied, so a restart hands on what the last process saw but did not apply. A take
   that names `RESWEEP_FILES` (5,000) files or more is not asked about file by file: every step
   is swept again from its newest file and is not complete until that pass is through (a pass
   already under way starts over). *Why (2026-12-18):* a recompute of 12,128 files was one such
   take, and its deltas, one step after another on the feed thread, ramped the fleet for twenty
   minutes; a full pass of all 86 steps took 221 s.
3. The scheduler reads only memory. A slice claims its files (`backlog.claim`) and records
   even an empty result with `settle`.

A **finished** run (the adopted one, `done` or `stopped`) is read too, so that a file arriving
after it reopens it. A restart does not sweep its steps again: a step that was complete with
nothing open leaves a mark (`backlog_clean`: the digest of its statement and when its sweep
ended), and the next process restores it from the mark instead. A step without a mark, with
another statement or with a sweep older than `AUDIT_S` is swept, after every step of a running
run. The feed takes nothing before the planner's first pass has read every step, and the marks
are rewritten before every acknowledgement, so a step that gained work, was dropped or changed
its statement has lost its mark before the change is forgotten.
*Why (2026-12-18):* on the house installation the finished run's steps were half of every
recount after a restart, the two slowest statements among them, at about 30 minutes per
rollout, only to learn that nothing was open. Skipping the sweep alone would have been wrong:
the feed used to forget a change when it took it, so a file taken by a process that died before
applying it, or taken before the finished run's steps were registered, would never have
reopened the run.

What happens is reported: `backlog.status` appears in `scheduler.status`, with heartbeat lines,
slow chunks with their statement, long slices and restarted threads. Every number a page
shows comes from the counter `backend.data.counts`, which answers from a recent count and
recounts in the background — a page never waits for its numbers.

## The scheduler

`mpa_corpus.scheduler` picks candidates (run, step) by priority and runs **slices**: a batch
of items of one step.

- **Resources.** Each model service, the core's CPU and each plugin is a resource
  (`scheduler._resource_of`). `MPA_SCHEDULER_WORKERS` slices run side by side;
  `MPA_SCHEDULER_CPU_SLOTS` bounds the core's own steps and each plugin.
- **More than one slice of a step.** A slice claims the files it takes its work from
  (`backlog.claim`, a lease per file and per fingerprint, given back when the slice ends,
  `LEASE_S` as the backstop for one that never does). A kind that works item by item
  (`NodeType.item_wise`: every plugin kind that is not a singleton, and the built-ins `store.item`,
  `text.compose`, `route.file`, `attr.regex` and `attr.lookup`) may then run
  up to `MPA_SCHEDULER_STEP_SLICES` slices at once, each on files no other holds; every step gets
  its first slice before any step its second. The ceiling is per step, i.e. per run: two
  pipelines that share a node's fingerprint (every divider, since the rebuild keeps them) each
  have their own, while the leases stay shared, since one fingerprint has one result per file.
  *Why (2026-12-20):* counted per fingerprint, the run that started first took the whole
  ceiling. Every other kind keeps one writer per fingerprint.
  The step's schedule line (`sched.step_slices`) says how many it has and what refused the next
  (`ceiling`, `no_spare_work` with the lease state, `workers_full`, `resource_full`, `held`); the
  log says it when it changes. A slice is offered several batches' worth of files
  (`OFFER_FACTOR`), so that one whose first files turn out done still fills its batch; once its
  items are chosen it gives back every file it took none from (`backlog.narrow`). *Why
  (2026-12-18):* held until the slice ended, those files counted as held work, and `spare`
  refused a further slice with 453 open items in 70 held files and 32 slices allowed.
  *Why:* without a lease two slices of one step were offered the same newest-first files and
  selected the same items, so "one writer per fingerprint" stood in for it — and pinned the number
  of slices to the number of steps with work, while plugin pods and slots stood idle. Per file and
  not per item, because a plugin caches a parsed document per process: a deck split over two
  slices would be fetched and parsed twice. Two slices failing on one cause are charged once (a
  failure charged after a slice was admitted is not charged again by it, nor cleared by it).
  *Why these built-ins (2026-12-18):* each writes nothing beyond the items and files of its own
  slice, and what one keeps per file (`store.item` rebuilds a file's text) is rebuilt by the one
  slice that holds the file. On the house installation 383,000 items had waited behind five
  projections and a composition allowed one writer each, and a re-keyed `route.file` re-routed
  every file in 3,045 slices one after another. `attr.derive`, `store.attributes`,
  `docgraph.assemble` and `merge` compose across items and keep one writer.
- **A model service takes one slice**, unless `MPA_SCHEDULER_SERVICE_SLICES` names it (by service,
  or by GPU group). One is right for a generative service, whose engine one slice already fills.
  It is wrong for a pooling one: the embedding engine sat idle in 42 % of its ten-second windows
  while four projections took turns at its one slot.
- **Threads inside a slice.** `mpa_corpus.parallel.compute` prepares and writes on the
  calling thread and runs only the model call in a pool; `MPA_STEP_PARALLELISM` sets the width
  per kind (`{"*": 8, "vision.describe": 48, "store.item": 4, …}`). A plugin gets one request
  per slice with the width as `parallel`, and its threads fetch each file once.
- **Width follows capacity.** A model step's width matches what its engine can batch, not
  caution. Embeddings go in batches of `MPA_EMBED_BATCH_SIZE` with `MPA_EMBED_PREFETCH` batches
  ahead. A plugin's own work is Python behind one GIL (PDFium behind one lock as well), so a plugin
  pod computes about one core however wide its slices are: its throughput is pods × slices, and
  its width stays narrow (pdf 4, office 2 in the chart), buying only what leaves the GIL.
  *Why (2026-12-18):* at widths of 24–48 and 99 slices every busy pdf pod sat at one core, and the
  threads' fetches drowned the content door.
- **The content door has threads of its own.** `/api/content` is asynchronous; its lookup runs in
  the API's pool (`MPA_API_THREADS`, Starlette's default of 40 raised at start-up), its transfer in
  a pool of its own (`MPA_CONTENT_TRANSFERS`). *Why (2026-12-18):* every chunk of every fetch went
  through the 40, beside every synchronous route; at 99 slices the plugins sat at 3 millicores
  waiting on bytes and 64 fetches timed out in ten minutes.
- **One planner.** Exactly one process plans (`MPA_ANALYSIS_WORKER`).
- **Visibility.** The run view's slot strip shows every running slice; the header's button
  "n steps running" lists the steps in the machine behind a popover, so the header keeps its width.
  A step has one name on every surface (canvas card, strip, run list, panels): its label or its
  kind's name, followed where that repeats in the graph by what it works on and, if still
  repeated, a number (`lib/stepTitles`); never its node id. The poll (`GET /api/pipelines/runs?pipeline=`)
  draws only the pipeline on screen, the others are rows of the picker; it carries no slot
  history and no live run summary. The strip asks `/api/pipelines/runs/{id}/slots` for its window,
  merged into about a pixel per column (`binned_slots`, 800 columns), when the run or zoom
  changes, when a live slice finishes and every 30 s, and draws one tooltip for all bars; a
  run's numbers come from `/api/pipelines/runs/{id}/summary` when its row is opened.

### Failures and waiting

| Situation | Handling |
|---|---|
| A step fails on an item | the item gets a result with `outcome="error"`; the failure is a page in the run view (`RunResultPanel`) and links to its file |
| A step fails repeatedly | it moves back (`_failure_streak`, backoff `STEP_BACKOFF_S` up to 30 min; a streak older than `STREAK_STALE_S` is forgotten) |
| The environment fails (service down) | the wait grows, not the position (`ENV_BACKOFF_S`, ending at 5 min) |
| A plugin is unreachable | the step is held without item rows and reports `cause`, `since`, `plugin` — never `error` |
| A plugin's process ends under a slice | the connection broke rather than went quiet (`SliceCut.died`): what was delivered is written, the unfinished items become suspects (an `attempt` row, nothing charged), a suspect is sent to the plugin in a request of its own, and an item under which the process ended `FATAL_DEATHS` (2) times while it was alone gets a final `error` that says so (`_SliceGuard.died`) |
| The embedding service refuses a text | `store.item` splits the refused batch in halves down to the text (`embed.embed_each`), stores the vectors that came back and settles the refused item with a final `error` carrying the service's sentence; a new text of the item takes the row away. A batch of which nothing could be embedded is checked with a control text, and if that is refused too the slice fails as before |
| A step waits for an input | `runner.NotReady`: not a failure, no streak; held for `WAIT_HOLD_S`, shown as `waiting_for_input` |
| A step needs something installed | `node(requires=)` names a capability; the scheduler holds it with `not_ready` until `capabilities.available` says so |
| A picture no vision model accepts | no model step asks: a PNG whose long side is more than `visuals.SLIVER_RATIO` (200) times its short one, or with a side of 0, makes `runner._png` raise `Unseeable`, and the step settles the item with `unseen` (`"433x1"`) in its own terms: an empty statement (describe, structure, review, link), `conflict` (crosscheck), `other` (classify), no deep reading (analyze), outcome `unseen` (`embed.visual`, which has no vector to store). It does not count as an answer from the model |

**Design rationale.** A picture placed mostly past the edge of its PDF page is cut to the paper
when it is drawn, and what is left is a strip such as 433 × 1 pixels. The image processor of the
Qwen-VL family refuses any picture beyond 200:1 (vLLM answers 400 "Failed to apply
Qwen3VLProcessor"), on every attempt, so the item ended as a final error and the run was never
done. The engine therefore reads the size from the PNG header (`visuals.unseeable`, no image
library: the engine opens no format) before any step shows a picture to a model, and settles the
item without one. Each step settles it the way it already settles an answer that says nothing:
an unchecked cross-check is a conflict, never a pass; a classification without a judgement leaves
through `other`. Such an item does not
reset the guard's dead streak (`_SliceGuard.ok(answered=False)`): it says nothing about whether the
model answers. The fix sits in the engine and not in the PDF plugin's measurement, because
measuring only the visible part there would move `V_FIGURES` and have every figure described
again.

**Design rationale.** A failure is charged to whatever caused it, not to its neighbours. On
2026-12-17 an embedding service computing in float16 overflowed on two texts of 128 and answered
the batches they were in with a 400; `store.item` raised on the batch, the scheduler backed off and
drew the same batch again, and for nine hours no vector was written while 126 good texts were
thrown away with the two. The same night, one file that ended the plugin's process came back in
every slice, because a transport failure is deliberately never the items' fault. Both are now
narrowed to the item: a refusal by halving the batch, a process death by asking about a suspect
alone. Neither is believed on the first sign. A refusal counts only beside an answer — when no
text of a batch could be embedded, a control text decides whether the request or the texts are at
fault, or a misconfigured service would mark every item it was shown as failed. A process death
counts only when the item was alone, and twice: a process also ends for its machine's reasons (a
memory peak of another slice, a rollout), and those hit whatever happens to be running, the same
reasoning `ocr_seats` applies to a crashed Tesseract one level down. A connection that merely goes
quiet is never counted: silence is a slow item, not a dead process.

Human review never blocks: `human.review` and `human.attributes` apply a `default_decision`
and invalidate what lies below when a person decides differently.

## Retention and cleanup

- Steps that leave every graph are **retired**, not deleted (`retired_steps`); after
  `RETIRED_GRACE_S` (24 h) `graph.sweep_retired` removes their rows. Saved runs keep their
  intermediate results.
- `retention.sweep` keeps two generations of a file's items.
- What hangs off an item goes **by the item**, whatever its type: statements, vectors and
  visual vectors of a type the purging process does not know right now are in the general
  tables too, and are taken (until 2026-12-20 they were skipped, and a purge during a
  plugin's absence left 1.1 million statements and 0.6 million vectors of purged items behind,
  under ids that come back). A file of any number of items purges: every id list is chunked,
  since one Postgres statement takes at most 65,535 parameters. Rows whose item went without
  them are reached by nothing else; `retention.orphans` (`tools/drop_orphaned_rows.py
  --dry-run|--apply`) counts and takes them.
- A file's division stays while a live step holds it. A divider that adopts a division keeps
  the rows of the step that first made them, so the cleanup used to delete an adopted
  division along with its retired maker and leave the live divider's `out` behind: a file
  counted as divided with no parts (1,521 files on 2026-12-20, after a plaintext re-key). Now
  `gc` hands such parts to a live divider of their type with an answer for the file before
  the items go, and checks again right before the delete, since dropping the text takes
  minutes on a live corpus. A twin with no parts left is no answer for a copy.
  `retention.hollow_divisions` (in the same tool) finds what was left that way and takes the
  answer away, so the step divides the file again.
- Saving a draft into its run collects what only the old graph held at once, and keys chain
  downstream, so a plugin's new node version re-keys its whole branch. A stored draft keeps the
  keys it was written with, so the upgrade stays inert until it is saved again.
  `runs.revise_preview` (`tools/revise_pipelines.py --dry-run|--apply`) names every node whose
  key moves and counts what the revise would drop, before anything is written.
- Both tools load the host and the plugins the way the backend does, and refuse while a graph
  names a node kind the process cannot resolve (`graph.unknown_kinds`). Without the plugins,
  every plugin-contributed step is invisible, and a repair counted a confident zero.
- Excluding is preferred over deleting: `item_exclusions` turns off an item's `text`, `vector`
  or `visual` channel.
- Recomputing goes through the pipeline (`…/recompute`); there is no separate analysis settings
  page.

## Aspects and levels

An **aspect** is something a step makes available about a file ("what is a file analysed
for"). Steps declare the aspect they serve (`plugin.node(aspects=)`, overridable per node);
projects, folders and files say which aspects they want (`projects.aspects`, `files.aspects`,
resolved into `file_aspects`).

- An annotation is a **cap**: a node runs for a file only if one of the node's aspects is
  wanted. Without an own declaration a node inherits the union of its consumers
  (`aspects.gates`).
- The stored column `pipeline_nodes.aspects` is the **declaration**, not the gate. An empty one
  does not mean "runs always": in a wired graph the node takes the gate of what it feeds, and only
  a node nothing gates downstream is ALWAYS. The effective gate is `aspects.gates` (per channel
  `aspects.gates_for`), served per node as `gate` in the editor's payload; read that, not the column.
- The cost preview of a draft (`graph.cost_preview`, "What does this cost?" in the editor) counts
  with the same clause: per moved step the estimate in the analysis scope (`recompute`) and, beside
  it, the upper bound over every item of the type as if no scope were chosen
  (`recompute_ungated`). Neither follows a router's branches; both come off the counter
  (`backend.data.counts`, `counting` while a statement is outstanding).
- Aspects are never in the `step_key` (changing scope recomputes nothing) but they are in the
  `graph_key`.
- One clause (`work._aspect_clause`) serves counter and denominator; the vector channel
  narrows the text channel.
- **Levels** are ordered aspects: `minimal < minimal-plus < standard < full`. They are an installation
  setting (`aspects.LEVELS_SETTING`, edited in the levels dialog), not code. `*` ("all") is
  not a level; it is a placeholder every picker offers.

The standard pipeline uses four levels:

| Level | Adds |
|---|---|
| `minimal` | text layer, scans read by Tesseract, every other text a file carries, attributes; no vision model looks at a picture, no text is embedded |
| `minimal-plus` | the vector of every text `minimal` publishes, pages included; nothing else |
| `standard` | passages with vectors, VLM reading of scan pages Tesseract read weakly, describing standalone images |
| `full` | deep reading of every page (`vision.analyze` → `mpa/analysis`) |

On the lowest level no model sees an image: a node with a `vision_model` parameter must not run
there (`graph.vision_at`; guard
`test_no_model_looks_at_a_picture_at_the_lowest_level.py`). `tools/rebuild_standard_pipeline.py`
holds `minimal-plus` to the same promise.

**Why `minimal-plus` is a level and not a switch.** Whether a projection embeds is decided by its
`vector` aspect, never by its `embed` parameter. A parameter is in the `step_key`, an aspect is
not: with the aspect, a file raised from `minimal` to `minimal-plus` keeps the step it was
published by, and the second pass computes the vectors and publishes nothing again (guard
`test_raising_minimal_embeds_and_publishes_nothing_again.py`). Until 2026-12-19 the page
projection of the standard pipeline carried `embed: false`, which no level could reach, and a
flat annotation on other projections let their vector follow their text down to `minimal`. So
`minimal` embedded sections and plain text but not pages or sheets. The rebuild removes the
parameter and gives every projection that publishes at `minimal` its vector from `minimal-plus`
up. Taking the parameter away re-keys the page projection once. Pages are about four in five of
the vectors this adds.

A kind of file a plugin divides and the standard pipeline has no branch for (plain text on a graph
drawn before the plain-text plugin) gets the branch the seed draws, on a port of the file router
of its own, when the rebuild runs. Only the router, the new branch and the attribute derivation it
feeds are keyed anew.

A project can be taken out of analysis entirely (`projects.analysis_enabled`, in the same
clause via `aspects.paused_sql`); nothing is deleted.

### A source sets the scope of its files

A file's scope starts from a **base** and folders add to it. The base is the project's
(`projects.aspects`) — unless the file's source set one: a directory agent's `files:` rules may say
what a file is analysed for (see [Directory agent](./dir-agent#which-files-and-what-for)), stored
as `files.source_aspects` and written only by the mirror. One function decides
(`aspects.base_of`), and `resolve_file` and the preview (`preview_change`) both read it:

| The file has | Its base | The file's own set |
|---|---|---|
| no source scope | the project's | adds (as always; `[]` adds nothing) |
| a source scope, nothing of its own | the source's (label `source` in `file_aspects`) | — |
| a source scope and a set of its own | its own (lower or higher, `[]` = nothing) | replaces the source's |

Folders add on top in every row. A project's scope therefore does not reach a file with a source
scope, and a change of it does not count such a file in the preview; the project page says how many
there are. "Follow the source again" stores `NULL` as the file's own set, which is why `files.aspects`
distinguishes `NULL` from `[]` on such a file (and only there). The source scope is a default and
not a ceiling: an empty one behaves as any empty scope does — an unannotated step still runs, a
request still goes past it — and nothing about it is special in the derivation, which reads
`file_aspects` as before.

## Demand: a request for one thing goes first

The agent's tool `request_analysis` (and the demand dialog) asks for one item or one file
(`mpa_corpus.demand`). A demand:

- computes the chain for exactly that thing and never widens (`work.pending_sql(ungated=True)`;
  the vector half stays gated);
- has no second execution path — it runs the same steps;
- goes first even when the pipeline is paused (only `models_paused` refuses): the background
  gives way (`scheduler.giving_way`) and the demand's calls travel with priority class `demand`;
- is recorded beside its rows (`demands`, `item_demands`); the regular run releases the mark
  later (`demand.release`).

## Domains: a pipeline per group

Each group can analyse its own holdings. A pipeline belongs to a **domain**
(`pipelines.domain`, `mpa_corpus.domains`): a group id, or `None` for the installation. Per
domain there is a primary pipeline, an adopted run and a set of levels (settings suffixed
`@<group>`).

- A pipeline computes only its group's projects and those shared into it
  (`Runtime.domain_scope`).
- Live columns and unkeyed rows are written only by the adopted run of a file's own group
  (`domains.owns_file`).
- A group without a pipeline **inherits** the standard pipeline of the installation domain.
  Creating one (`POST /api/groups/{id}/pipeline`) copies the primary pipeline, starts and adopts
  it; `DELETE` returns to the standard pipeline.
- Only the global administrator edits the standard pipeline.

## Further reading

- `mpa_corpus/graph.py`, `nodes.py`, `work.py`, `runs.py`, `scheduler.py`, `backlog.py`
- [Data model](./data-model) for what the steps write
- [The plugin contract](../plugins/contract) for how plugin steps are called
