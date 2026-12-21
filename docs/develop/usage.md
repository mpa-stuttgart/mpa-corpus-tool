# Usage per group

A group sees what it uses: how much its holdings take up, how many tokens its
models spent and for what, and how long the pipeline ran for it — in real time
and summed over its slices. The group's admins read it on the group page (tab
**Usage**), the global admin reads every group side by side under **Users and
groups → Usage**. Nothing here steers anything; it is a record.

## Attribution: the owning group

Everything is attributed to the group that **owns** a project
(`projects.group_id`). A project shared into another group counts for its owner,
never for the group it is shared with, and never twice. Chat uploads belong to no
group (`group_id` NULL); they appear as their own row in the global view only. In
the tables, group `0` means "no group" and `-1` the installation as a whole
(storage only).

## Storage: a snapshot, exact

`backend.data.usage.storage` counts what each group holds on a thread of its own,
never on a request. A snapshot goes into `usage_storage(taken_at, group_id, kind,
bytes, rows)`; the page shows the latest. The flusher takes one a day when the
last is older than 20 hours, and **Count again** (`POST …/usage/recount`) takes
one at once; while it runs, the page asks again every few seconds.

| Kind | What is counted |
|---|---|
| `originals_platform` | `files.file_size` of the files the platform keeps (`storage_plugin = 'builtin'`), no folders |
| `originals_agent` | the same for files a directory agent keeps on its own machine |
| `items`, `item_text`, `file_text`, `statements`, `vectors`, `visual_vectors`, `attributes`, `field_values` | rows and their byte length (`octet_length` on Postgres, `length(CAST … AS BLOB)` on SQLite), each joined through its item to its file and through the file to its project's group |
| `renditions`, `item_blobs` | the blobs `file_renditions.blob_ref` and `items.blob_ref` name, sized off one listing of the blob store (`BlobStore.iter_sizes`: an S3 listing or a directory walk, not one request per key) |

The installation row (`-1`) holds what belongs to no group: the database
(`pg_database_size`, or page count times page size on SQLite), the full-text and
vector indexes (`pg_indexes_size`; on SQLite the FTS tables through `dbstat`,
skipped where SQLite lacks it) and the blob store as a whole.

All of that is exact. One figure is an **estimate**, and the page says so: a
group's share of the shared indexes, computed as its share of the indexed rows
(`report.index_estimate`). An index does not know whose rows it holds.

## Tokens: per call, exact counts

Every model answer that carries a count reports it to `record.spent(model,
prompt, completion)`: the native and compat paths of `services.llm` (chat, raw,
streams), the LangChain callback on the research models (`agentgraph.model.
usage_callback`, `stream_usage=True` for compat), the embedder (Ollama and
`/v1/embeddings`), the visual embedder and the reranker. Counting never blocks or
fails a call: `spent` swallows its own errors.

Who a call was for is the context's, in this order:

1. **Made for a plugin's item**: the tokens travel with the item (below) and
   count for the group of the item's own file, exactly.
2. **Inside a pipeline slice** (`mpa_corpus.usage.current()`) the tokens go to the
   slice. When the slice ends they are split over the groups of its files by item
   count (largest remainder, so the sums stay whole), as purpose `pipeline` (or
   `demand` for a request) with the node kind as detail and the pipeline id. A
   model-door call that is not marked as the item's (an older plugin SDK, a
   thread without the item's context) finds the slice by its `step_key`
   (`usage.for_step`), as before.
3. **Otherwise the innermost `record.spending(purpose, group)`**: the lead agent
   (`research`, `eval` for an eval turn, `comparison` for a column of the direct
   comparison), a worker (`worker`), the stand, the
   evidence check (`verify`), the correction (`mend`), the progress ledger, the
   narrator, the status line (`progress`), the evidence ranking of `/api/evidence`
   (`evidence`) and an image in the chat (`attachment`). The group is the turn's
   `access.GROUP`.
4. **A search-time call** — the query embedding and the reranker — is `search`
   in the enclosing scope's group (`record.searching()`), except inside the
   evidence ranking, which stays `evidence`, and inside a comparison, which
   stays the comparison's (detail `search`).
5. **Otherwise** `other`, in the asker's group, else no group.

### Tokens travel with the item

A plugin's model call reaches the core over HTTP, and with several backend
replicas the one that answers the model door need not be the one running the
slice; in memory, only that one knows the slice. The item does know: so the
tokens travel with it, like its CPU time.

- The model door (`POST /api/plugins/model/chat`) answers what the call spent,
  per model and service: `usage: [{model, service, prompt_tokens,
  completion_tokens, calls}]` — also on a refused answer (`ok: false`), which
  was computed all the same. The door notes the calls with `record.heard`.
- The plugin SDK charges that to the item being worked on (`tokens.py`, a
  context variable like the CPU meter) and marks its request
  `X-Mpa-Accounted: item`; the door then **books nothing itself**. A request
  without the mark is booked by the door as before. A call whose answer never
  reaches the plugin (the door raised) is booked by the door after all
  (`Heard.book_now`), so nothing is lost and nothing counted twice.
- The item's result line carries the sum as `tokens` (failed items included).
  `executors.remote` hands them to the current slice per **file**
  (`Slice.add_for_file`) before the line is checked, so a line the core refuses
  still counts what it spent. The slice reports them as `file_tokens`, and the
  host (`slices._account_item_tokens`) books each for the group of its file —
  on the replica that runs the slice, exactly, without a split by item count.
- A model a plugin's own service reaches is charged the same way
  (`charge_tokens`). `pdf:blocks_vlm` on the `full` engine posts the page to the
  layout parser, which has every region read by PaddleOCR-VL itself:
  `recognizer_tokens` charges what the parser reports (`usage` or
  `prompt_tokens`/`completion_tokens`, at the top or per block), otherwise an
  **estimate**, marked `estimated` (next section). An empty service is named
  from the model (`MPA_OPENAI_COMPAT_MODELS`, `paddleocr-vl=rag-ocr`).

### Estimated tokens

`usage_tokens` keeps, beside `prompt_tokens` and `completion_tokens`, how many of
them are estimates (`estimated_prompt_tokens`, `estimated_completion_tokens`,
included in the totals). The report carries `estimated_prompt` and
`estimated_completion` per row and `estimated` per group; the page marks such a
count with "≈" and a tooltip saying how many are estimated.

The estimate for the PaddleOCR-VL recognizer, stated as assumptions:

- One call per region the parser answered content for (a region without content
  — a picture — was not read).
- Prompt tokens per call: the image tokens of the region's box, in the pixels of
  the page that was sent, by the Qwen2-VL rule PaddleOCR-VL's processor follows
  (`preprocessor_config.json`: patch 14 px, 2×2 merge, so one token per 28×28 px;
  each side rounded to a multiple of 28, the area scaled into
  [147,384, 2,822,400] px keeping the aspect), plus 12 tokens of chat template
  and task prompt. The processor's own code was not read; the rule is inferred.
- Completion tokens: the characters it answered, one token per three.

Calls are summed in memory per hour, group, purpose, detail, pipeline and model,
and a flusher thread (`backend.data.usage.flush`, every 60 s) adds them to
`usage_tokens` with one additive upsert. A failed write puts the buckets back.

**A comparison is its own purpose.** A column of the direct comparison runs as
an ordinary research turn, but its thread says what it is: the panel sends
`comparison: true` when the thread starts (`AgentRequest.comparison`; continuing
a stored column implies it, and either needs `require_comparer`), and the state
carries `comparison` for every later turn of the thread. Every node of the graph
runs in the turn's scope (`graph._accounted`, `turn_spending`): `comparison`
with detail `research` for the lead. Inside a scope of purpose `comparison`
every purpose nested in it becomes the comparison's, the nested one kept as its
detail (`comparison/worker`, `comparison/stand`, `comparison/verify`,
`comparison/mend`, `comparison/ledger`, `comparison/narrator`,
`comparison/progress`, `comparison/search`). The threads a turn starts — the
workers' pool, the Stand's folder, the narrator, the status line aside, the
check's and the correction's pools — start without the turn's context, so each
is handed the caller's scope and only that (`record.carried`); the folds of a
stored column being rebuilt run in it too (`engine._rebuild_spending`). An
eval turn and a research turn keep the names of their side calls.

## Pipeline time: every slice

The scheduler and the request door wrap each slice in `usage.slice_of(…)` and
hand it to the host when it ends (`Runtime.usage`, port `ports.Usage.slice_done`):
pipeline, run, node, kind, step key, resource, start, end, and per file the
items, the wall milliseconds and the CPU milliseconds `step_results` holds for
them, and the CPU its meter measured that no row took (`cpu_rest_ms`). The host (`backend.data.usage.slices`) turns that into two records:

- `usage_steps(hour, group_id, pipeline_id, kind, demand, …)`: slices, slice
  milliseconds, items, the summed `step_results.ms` with how many items had one,
  and the CPU milliseconds with how many items they cover (below). A slice over
  several groups splits its slice milliseconds by items, like its tokens.
- `usage_spans(pipeline_id, group_id, started_at, finished_at)`: the slice's
  interval, once per group it computed for. The writer merges an interval with
  the rows it touches, so a busy pipeline keeps a few long rows, not one per
  slice.

**Running time** is the union of the intervals (per pipeline, per day, per
group), clipped to the period: slices running side by side count once. **Slice
time** is their sum and exceeds the running time whenever slices overlap. Both
are wall time; neither is GPU time.

**CPU** comes from one meter per slice (`mpa_corpus.cpu.Meter`, the clock of the
slice's thread plus what its pool calls spent). Each `step_results` row takes
what the meter measured since the previous one; what no row took — the whole of
a step that writes no `step_results` row (`store.item` with its batched
embeddings, `text.chunk`, `text.compose`, `read.pair`, the document graph) and
whatever any step spends after its last row — is the **remainder**:
`runner.run` hands it to the running slice when the step returns
(`usage.leftover`), the slice reports it as `cpu_rest_ms`, and the host splits it
over the slice's groups by items (largest remainder, as the tokens) and adds it
to `cpu_ms`. Rows plus remainder are what the meter measured; nothing is counted
twice. For a step of the core's own the meter saw everything, so every item of
the slice counts as measured (`metered`). A plugin's step counts only the items
whose rows carry a figure: its row holds what the plugin reported plus what the
core spent applying it; where the plugin reported nothing the row stays NULL and
the core's part goes to the remainder. The page says for how many items CPU time
was measured ("measured for N of M items").

## Exact and estimated

| Exact | Estimated or allocated |
|---|---|
| file sizes, row counts and row bytes, blob sizes | a group's share of a shared index (by rows) |
| tokens per call as the service reports them; a plugin's tokens per item | tokens a core step spent in a slice that computed for several groups, slice time and the CPU no row took (split by items) |
| — | tokens of a model a plugin's service reached without reporting them (marked `estimated`) |
| slice intervals, running time, `step_results.ms` and `cpu_ms` | — |

## What no group is charged for

Some work belongs to no group and is not attributed: the scheduler and the
backlog's sweeps, Postgres itself (vacuum, index maintenance), the warm-up of a
model service, the plugins' own processes between calls, and any model call made
outside a request and outside a slice (it is `other` in group `0`). A
model-door call of a plugin that does not mark it as its item's (an older SDK)
and lands on a replica other than the one running its slice still cannot find
the slice and counts as `other` there. A GPU estimate is not made.

## API

| Route | Who | What |
|---|---|---|
| `GET /api/groups/{id}/usage?from=&to=` | the group's admins and the global admin; another group is 404 | storage (last snapshot), tokens and pipeline time of the period |
| `POST /api/groups/{id}/usage/recount` | likewise | take a snapshot now |
| `GET /api/admin/usage?from=&to=` | the global admin | every group, the chat uploads and the installation |
| `POST /api/admin/usage/recount` | the global admin | take a snapshot now |

`from`/`to` are ISO instants (without a zone: UTC); the default is the last seven
days, a period ending before it starts is 400, and nothing reaches back past the
retention. Both doors flush the memory first, so the page includes the last
minute.

## Retention and configuration

`MPA_USAGE_RETENTION_DAYS` (host, default 400) bounds `usage_tokens`,
`usage_steps`, `usage_spans` and `usage_storage`; the flusher forgets older rows
once a day. The four tables are known only to the host (`db_sqlite.SCHEMA`,
`db_postgres.PG_SCHEMA`); the engine only knows the port.

## Design rationale

**Why the owning group.** A project has exactly one owner; counting it for every
group it is shared into would make the installation total larger than the
installation. Sharing is reading, and reading costs the owner nothing it would
not have paid anyway.

**Why a snapshot and not a live count.** Summing every byte of the derived tables
takes as long as the tables are large. "A page does not wait for its numbers":
the page shows the last snapshot with its time and takes a new one in the
background.

**Why the union of intervals.** "How long did the pipeline run" is asked in real
time. Twelve slices at once for one hour are one hour of running and twelve
hours of slice time; both are true, and the page shows both.

**Why tokens travel with the item.** The core's model door is a door, not the
slice: several replicas answer it, and a call carries no context. The item is
the one thing that knows whom a call was for, wherever it was answered, and its
result line already goes to the replica running the slice. Carrying the tokens
there makes them exact per file and needs no shared memory between replicas.

**Why an estimate is marked and not left out.** A recognizer behind a service
reports nothing, and leaving it out would read as "this step costs no model".
An estimate that says it is one is the honest middle; where the service reports
counts, they win.

**Why the usage view shows durations.** "The interface shows no durations"
keeps a clock out of the research. Here the duration is the subject; the usage
view is an exception next to the pipeline editor and the comparison lab.

Guards: `python/app/tests/test_a_group_sees_what_it_uses.py`,
`python/app/tests/test_tokens_travel_with_the_item.py`.
