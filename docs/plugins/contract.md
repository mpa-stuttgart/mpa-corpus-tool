# The plugin contract

This page describes every declaration a plugin can make and the protocol the
core (called host in the SDK) uses to run its steps. All names are those of `mpa_plugin_sdk`
(`python/plugin-sdk/src/mpa_plugin_sdk/`). The contract version the SDK speaks
is `CONTRACT = "1.0"`; a core on a different major refuses the plugin with a
reason.

## The manifest

`GET /` returns the manifest, built by `Plugin.manifest()` from your
declarations. Its shape:

```text
{ id, contract, version, name, requires,
  analysis:     { nodes: [...], fields: [...] },
  presentation: { content_types, file_types, media, renditions, ui },
  readiness: true,            # only with a @plugin.readiness handler
  storage: {...} }            # only for a storage plugin
```

Every **optional** field appears only when it is set. That is not thrift: the
core digests the manifest, and a field that was always written out would
change the digest of every deployed plugin the day it was introduced.

`Plugin(requires=[{"id": "other-plugin", …}])` names other plugins this one
depends on; the core enables plugins in dependency order and refuses a cycle
or a missing dependency.

### Namespaces

Everything you name is **bare**, and the core prefixes your plugin id:

| You write | The core registers |
| --- | --- |
| `node(kind="split")` | `wordcount:split` |
| `content_type(id="paragraph")` | `wordcount/paragraph` |
| `field("author")` | `wordcount/author` |
| `Capability(id="tesseract")` | `pdf/tesseract` |
| `node(aspects=["figures"])` | `pdf/figures` |

Another plugin's type, or the core's, is written in full (`mpa/file`,
`mpa/page`). The plugin id `mpa` is reserved. Because the core does the
prefixing, no plugin can claim a built-in name or another plugin's.

## Versions and fingerprints {#versions-and-fingerprints}

Every step's results are stored under a `step_key`: a fingerprint of the node
kind, its parameters and its **origin**, `plugin_id@version`. The code of a
step is as much an input to its output as a prompt is, so the version has to
move when the code does — otherwise the core keeps reading old results as if
the new code had made them.

Two versions are involved:

- **The plugin version** (`Plugin(version=…)`) must change with every change
  to the manifest. The core keeps a digest of the manifest it last saw under
  each version and **refuses a manifest whose content moved under an
  unchanged version** — forgetting the bump becomes a startup error instead
  of a silently wrong corpus.
- **The node version** (`plugin.node(version=…)`) is the version of that
  step's code, and it is what keys the step. Without it, the plugin version
  stands in, and every step of the plugin recomputes whenever anything in the
  manifest changes.

```python
V_EXTRACT = "2026-10-21.1"

@plugin.node(kind="extract", version=V_EXTRACT, input_type="mpa/file",
             output_type=PAGE, …)
def extract(step, item): …
```

Pin each node, and bump a node's version when what **it** makes changes —
its code, a helper function it calls, a default it reads. The PDF plugin pins
every node (`V_*` constants). To start pinning without recomputing anything,
set each node's version to the plugin version it last ran under: the key is
the same string. A node version may be neither empty nor contain `@`.

## File types

```python
plugin.file_type(
    media_type="application/pdf",
    extensions=[".pdf"],
    subdivides="mpa/page",
    name={"de": "PDF-Bericht", "en-US": "PDF report"},
    icon='<svg …>…</svg>',
    local=("open", "reveal"),
)
```

| Parameter | Meaning |
| --- | --- |
| `media_type` | What the file is on the wire; compared with the file's recorded content type |
| `extensions` | Used at the upload door, where browsers and shares send unreliable headers: the claimant of an extension decides its media type. Two plugins claiming one extension means neither decides |
| `subdivides` | The **one** type a file of this kind is divided into |
| `icon` | An SVG string, sanitised by the core against an allow-list, drawn with `currentColor` |

Declaring a file type is what makes a plugin the **claimant** of that kind of
file. Only claimed files enter the holdings; the core opens no file itself.

`subdivides` joins two declarations nothing else could join: what a file is
called and what a node produces. With it, the core can warn before a run that
"thirty files of this kind exist and no branch produces their parts", and
refuse a graph that would divide the same files twice. A file is divided
**once** — two part types for the same place would list every passage twice
in the index. Two plugins dividing the same media type differently are
refused at enable time.

## Content types

```python
plugin.content_type(
    "figure", parent="mpa/page",
    name={"de": "Abbildung", "en-US": "Figure"},
    name_plural={"de": "Abbildungen", "en-US": "Figures"},
    locator={"page_no": "int", "x0": "float", "y0": "float",
             "x1": "float", "y1": "float"},
    label={"de": "S. {page_no}", "en-US": "p. {page_no}"},
    visual="drawn",
)
```

| Parameter | Meaning |
| --- | --- |
| `parent` | The type items of this type hang under (bare for your own, full for others) |
| `locator` | The keys of an item's address, with types. The core checks every locator before writing |
| `label` | How a citation into one reads, as a template over locator keys. The core never invents one; the same string is what a model reads in a prompt |
| `name_plural` | The word a file's size is counted in ("40 sheets") |
| `citable`, `indexable` | Whether an item can be cited, and whether its text goes into the passage index |
| `visual` | That an item **has a picture**: `"drawn"` (your `@plugin.media` handler draws it), `"file"` (the file is the picture), `"blob"` (bytes you handed over as `Made(blob_ref=…)`) |
| `described` | With `visual`: whether the picture is a **subject** the platform's vision steps describe. `False` for a page that is drawn only to be transcribed |

Setting `visual` is what puts your items in front of the platform's own
vision steps (`vision.describe`, `vision.analyze`, the visual embedding)
without your writing one. Declare it only for a picture you can actually
produce.

Every part is an **Item** in one table, and `items.make` is the single door
through which items are created. That door keeps four promises no producer can
keep alone: a set of parts is replaced, never appended to; the position
(ordinal) belongs to the core, the address belongs to the locator; a file is
divided once; and an existing division is **adopted** by comparing addresses,
so item ids — and the citations that point at them — survive a recompute.

## Nodes

```python
@plugin.node(kind="transcribe", version=V_TRANSCRIBE,
             input_type="mpa/page", group="model",
             outputs=("out", "error"),
             params={"model": {"type": "model", "default": "…",
                               "affects_output": True}},
             model_param="model", text=True, reads_source=True,
             name={"de": "Seite transkribieren", "en-US": "Transcribe page"},
             description={"en-US": "Reads a scanned page with a vision model."})
def transcribe(step, item): …
```

| Parameter | Meaning |
| --- | --- |
| `kind` | Bare node kind |
| `input_type`, `output_type` | The type the node works on and the type of items it makes |
| `outputs` | The ports an item can leave through. Default `("out", "error")`. Routers declare their branches (`("text", "scan", "error")`) |
| `group` | Palette group in the editor (`ingest`, `detect`, `model`, `flow`) |
| `params` | Parameters shown on the card; each with `type`, `default`, `affects_output` (whether it enters the fingerprint) |
| `model_param` | Which parameter holds the model. Required to spend a model through the core |
| `text=True` | The node produces a **reading** of a part. Several branches may read the same part; only declared producers are candidates for publication |
| `reads_source` | The node reads the file's bytes |
| `renditions` | Whole-file forms the node records (see [Core services](./host-services#renditions)) |
| `attributes=True` | The node states facts about the file. Only on `input_type="mpa/file"` |
| `requires` | The bare id of a capability your `@readiness` handler reports |
| `aspects` | The aspects the step serves; it runs only for files that want one of them |
| `singleton` | At most one instance per pipeline |
| `name`, `description` | What the step is called on the canvas and what it does, per locale. Say both: without them, the card shows the raw id |
| `version` | The node's own version (see above) |

### `text=True` — offering a reading

A part can be read in several ways: the text layer of a page, Tesseract, a
vision model. A step that returns `text` (or `Made` items carrying text) and
declares `text=True` is a candidate; which reading is published for an item
is decided by the pipeline, not by the plugin. An undeclared producer is never
in the running.

Use `Made(label=…)` for what you **know** and nothing should supersede — a
caption, a sheet name, the exact text of a table cell. `text` is a reading a
later step may outbid; `label` is not.

The core stores your `text` and `label` in its one spelling: ligatures split,
lookalikes folded, mojibake repaired, Symbol's private-use codes read as the
letters they print ([data model](../develop/data-model.md#one-spelling)). What
needs the document itself is yours to do. A font name is the only thing that
says a run in Symbol means σ where it writes `s`; `mpa_plugin_sdk.glyphs.from_font(text, font)`
maps such a run.

### `requires=` — what must be installed

```python
@plugin.readiness
def ready():
    return [Capability(id="tesseract", ok=have_tesseract(), detail="tesseract missing")]

@plugin.node(kind="searchable", input_type="mpa/file", requires="tesseract", …)
```

When the plugin reports the capability as not `ok`, the scheduler holds the
step with the reason `not_ready` instead of handing it thousands of files to
fail one at a time. A capability nobody reports on counts as present.
Readiness is asked live (cached for 30 s); it must be cheap, local, and must
not raise — a handler that raises is reported as "cannot say", a third state.

### `aspects=` — what the step is for

An **aspect** is what a file is analysed *for* (figures, model transcription,
a deep reading). A deployment chooses aspects per project, folder or file;
a step that names aspects runs only for files that want at least one of them.
An annotation is a cap, never inherited downward. Leave it empty and the step
runs for every file — safe, but rarely right for a step that spends a model.
`requires` is about the machine; `aspects` is about the work.

## Handlers and results

A handler takes `(step, item)`. Name the second parameter `items` and it is
called **once per slice** with the whole batch, returning
`{item_id: Result}` — for a step that batches into one model call.

| A handler returns | Meaning |
| --- | --- |
| `Result(...)` | The full answer: outcome, text, locator, made items, rendition, attributes |
| `str` | Text on the default port |
| `Made` / `list[Made]` | Items made |
| `Answer` (from `step.chat`) | Its text, or `outcome="error"` if the call failed |
| `None` | Not done — the item stays pending |

`Result` fields:

| Field | Meaning |
| --- | --- |
| `outcome` | The port the item leaves through; must be a declared output |
| `text`, `locator` | A reading of the input item, and its address |
| `items` | `Made` entries — new items of the node's `output_type` |
| `rendition` | A `Rendition` returned by `put_rendition` or `derived` |
| `attributes` | Facts about the file, under bare field names |
| `error` | One sentence for a person: what was wrong with this item (max. 300 characters) |
| `detail` | Machine-shaped evidence, stored as JSON beside `error` |

`Made` fields: `text`, `label`, `locator`, `ordinal` (an order request; the
core turns it into a position), `meta`, `blob_ref`, `parent_id`.

The core checks a result before writing anything: the outcome must be a
declared port, the type of made items comes from the manifest and not from
the answer, and locators must use the content type's keys.

## Fields

```python
plugin.field("author", name={"de": "Verfasser", "en-US": "Author"}, facet=True)
plugin.field("sheet_names", type="multi", name={"de": "Blätter"})

@plugin.node(kind="properties", input_type="mpa/file", attributes=True)
def properties(step, item):
    doc = load(step.fetch(item))
    return Result(attributes={"author": doc.author,
                              "sheet_names": [s.name for s in doc.sheets]})
```

Field types are `string`, `text`, `int`, `date` (`YYYY[-MM[-DD]]`), `enum`
and `multi`. `facet=True` offers the field in the search filters;
`vocabulary` names a vocabulary group that labels its values; `icon` is a
sanitised SVG.

Attributes are a **complete statement**, not an addition: a field you leave
out is removed. `{}` means "looked, found nothing"; `None` means "not my
business" and leaves the previous statement standing. Only a node over
`mpa/file` may state attributes — over parts, each part would erase what the
previous one said. When two steps state the same field, the later one in the
graph wins.

## Drawings

```python
@plugin.media(content_type="figure", media_type="image/png")
def draw(step, item):
    return Media(data=render_crop(step.fetch(item), item["locator"]),
                 media_type="image/png")
```

A drawing is a **function of the item**, not a stored artefact: the core
asks `POST /media` when it needs a picture (`GET /api/items/{type}/{id}/media`)
and caches it by generation. A browser-requested drawing has its own timeout
(`MPA_PLUGIN_DRAW_TIMEOUT`, default 60 s).

## The `POST /run` protocol

The core sends one request per slice:

```json
{ "contract": "1.0", "kind": "split", "step_key": "…",
  "params": {"min_chars": 1},
  "input_type": "mpa/file", "output_type": "wordcount/paragraph",
  "parallel": 8,
  "items": [ { "id": 42, "type": "mpa/file", "file_id": 42,
               "file_version": 3, "locator": {},
               "media_type": "text/markdown",
               "content_url": "/api/content/42?version=3" } ] }
```

A file item carries `media_type`, the content type the file is recorded under,
so a plugin that claims several kinds can tell which one it got without
guessing from bytes or a name (the plain text plugin reads Markdown and plain
text differently). Items of a part type also carry `ordinal` and `meta`. There
are never bytes.

The answer is **NDJSON** (`application/x-ndjson`): one JSON object per line,
the last of which is the result.

```text
{"progress": {"note": "slice", "done": 0, "total": 64}}
{"result": {"item_id": 4711, "outcome": "out", "items": [...]}}
{"progress": {"note": "item", "done": 1, "total": 64, "item": 4711}}
{"progress": {"note": "computing", "items": [4712], "cpu_s": 14.2}}
{"progress": {"note": "waiting on the host's model", "waited_s": 15}}
{"results": [...]}
```

When the request carries `"stream_results": true` (the core always sends it),
each item's result goes out as a `{"result": …}` line the moment the item is
done, in the order items finish, and the last line holds only the results not
sent yet. A slice the core gives up on — silent past the budget, an error
line, a process gone — then loses only the items not yet done: the core
writes every result that arrived, and the rest go back unrun and uncharged.
Without the flag the SDK answers as before, everything in the last line.

### A budget for silence, not for work

The core gives a slice **no total time limit**. It gives it a silence
budget, `MPA_PLUGIN_TIMEOUT` (default 300 s), and every line resets it. A
slice may take an hour if the work takes an hour; a plugin that has really
stopped is noticed within minutes.

The SDK writes the lines for you:

- one when the slice starts, and one per settled item (failed items count);
- one every `MPA_PLUGIN_PROGRESS_S` (default 15 s) while a handler waits at a
  door of the core (`fetch`, `chat`, `wake_model`, `put_rendition`);
- one every `MPA_PLUGIN_PROGRESS_S` naming the items whose threads are
  **computing**, read off each thread's own CPU clock: opening a 1.6 GB deck
  is one library call nobody can report from inside. A thread that is blocked
  — a deadlock, a socket outside the core's doors — spends no CPU and says
  nothing, so a plugin that has really hung is still noticed.

A handler whose **single item** runs longer than the budget off its own
thread — OCR in a child process for a 200-page scan, where the handler's
thread only waits — says so itself:

```python
for n, page in enumerate(pages, 1):
    ocr(page)
    step.progress("page", done=n, total=len(pages))
```

A plugin that answers plain `application/json` instead (for example, when
`dispatch` is mounted in another framework) still works; the budget then
applies to the whole call. An answer that ends without a result line is an
error.

#### Talking is not moving

A note can be true for ever. A parse queued behind the office plugin's byte
budget said "waiting for the parse budget" every fifteen seconds for as long
as the parse ahead of it took, and on 2026-12-20 forty-five slices had been
open for seven to fourteen hours that way, nineteen of them on a step that
owed nothing — each holding a share of the slice ceiling from the files that
were still owed. So the core keeps a second clock, `MPA_PLUGIN_STALL`
(default 3600 s): a result line, or a note naming a count it has not heard
before (`done`), **moves** the slice; a note that the plugin is waiting or
computing keeps the socket open and does not. A slice that has not moved for
that long is cut like a silent one. What was delivered is written; the items
the last `computing` note named are the ones the stall is laid at, the way a
process that died is laid at its items: a suspect in a crowd, sent alone, and
settled as an error after it stalls twice alone. An item that was only
waiting goes back uncharged.

A plugin learns that the core has left: the SDK sets `step.gone` when the
core hangs up, an item not yet started is not started, and a wait of the
plugin's own should look at it and leave by raising `HostUnreachable` (the
office plugin's parse budget does).

### What an item cost: `cpu_ms`, `ms` and `tokens` {#what-an-item-cost}

Every result line the SDK writes carries two optional numbers: `ms`, the wall
clock the item's handler took, and `cpu_ms`, the CPU it cost. The core stores
them in `step_results` (adding to `cpu_ms` what it spent itself applying the
result), and the usage view of a group sums them per file, project and group —
container metrics cannot, since one plugin serves every group.

```text
{"results": [{"item_id": 4711, "outcome": "out", "ms": 2140, "cpu_ms": 1310, ...}]}
```

- The SDK measures the item's own thread with `time.thread_time()`: exact in
  the slice's thread pool, and waiting (on the core, a model, a lock) is not
  counted.
- Work in a **child process** is not on that clock. Whoever starts one charges
  it with `charge_cpu(ms)` (`from mpa_plugin_sdk import charge_cpu`);
  `mpa_plugin_sdk.cpu.finish(process, data, timeout, kill)` runs a started
  `Popen` to its end and reaps it with `os.wait4`, which returns the child's
  user and system time, also for a killed or crashed one. The PDF plugin's
  `ocr_seats` charges every Tesseract call this way, both attempts of a crash
  included. A helper's CPU arrives through `call` (see [Helpers](./helpers)).
- Work **shared by several items** is charged to the item during which it
  happened: the first item of a file pays for fetching it, the item that makes
  a `step.derived` form pays for making it. The sum over a file is right.
- A **slice handler** (`items`) is measured as a whole and its CPU split evenly
  over the items it answered, without an `ms`.
- **Threads a handler starts itself** are not measured; a `charge_cpu` from
  such a thread reaches the item only when the thread runs in a copy of the
  item's context (`contextvars.copy_context().run`).

A third optional field, `tokens`, says what the item spent on **models**, per
model, service and whether the count is an estimate:

```text
{"item_id": 4711, "outcome": "out", "ms": 2140, "cpu_ms": 1310,
 "tokens": [{"model": "paddleocr-vl", "service": "rag-ocr",
             "prompt_tokens": 1830, "completion_tokens": 212, "calls": 4},
            {"model": "paddleocr-vl", "service": "", "prompt_tokens": 2400,
             "completion_tokens": 90, "calls": 3, "estimated": true}]}
```

- A call through the core's model door (`step.chat`) is charged by the SDK
  itself: the door answers what the call spent (`usage`), and the SDK sends
  `X-Mpa-Accounted: item` so that the door does not book it a second time. The
  core books the line's tokens for the group of the item's own file — exact,
  whichever core replica answered the call. A request without the header (an
  older SDK, a thread without the item's context) is booked by the door.
- A model your own service reaches is charged with
  `charge_tokens(model, service, prompt, completion, estimated=False, calls=1)`
  (`from mpa_plugin_sdk import charge_tokens`). Pass `estimated=True` when you
  could not read a count and estimated it; the usage view marks it so. An empty
  `service` is named by the core from the model.
- A failed item carries its tokens too: the call was spent. A slice handler's
  tokens are split evenly over the items it answered. Charging never raises,
  and outside an item it is a no-op.

These fields are measurements, never output: no step key, node version or
manifest moves with them. A plugin that sends none still works; its rows
keep `cpu_ms` NULL and its model-door calls are booked by the door. The
contract stays `1.0` — the fields and the header are optional, and the contract
version is part of every manifest's digest.

## Errors: item, slice, wait {#errors-item-slice-wait}

| What happens | Where it lands |
| --- | --- |
| A handler raises | **This item** fails through its `error` port, with the exception text as `Result.error` (a `ValueError`, `LookupError` or `RuntimeError` as you worded it, any other exception with its type in front, `TimeoutError: timed out`); the rest of the slice continues. Keep `"error"` in `outputs` — without it, the exception fails the whole slice |
| You return `Result(outcome="error", error="…")` | The item settles as failed with your sentence. Use this for an item you looked at and rejected |
| You return `None` | The item stays pending; nothing is settled |
| `HostUnreachable` (or `HelperUnavailable`) is raised | The **slice** goes back: `/run` ends with a `503` line, the core holds the step and backs off, no item is charged an attempt. In a parallel slice, items not yet started are skipped |
| A capability in `requires` is reported missing | The scheduler does not dispatch the step (`not_ready`) |

The difference matters: a restarting service is not a broken document. A
single connection error during a rollout must never settle a good file as
permanently failed. The SDK raises `HostUnreachable` itself for transport
failures and 5xx answers of the core; a 404 for an item stays that item's
error. Don't catch it in your handler. A transport failure is any of them: a
refused connection, a read that stays silent for `MPA_PLUGIN_FETCH_TIMEOUT`
(60 s, per read and not per transfer), a body cut short, a dropped
connection. Until 2026-12-18 only the first was; the others escaped as the
item's own error, and 2,301 good Office files were settled as "timed out"
during three hours of heavy load.

A body cut short is first picked up where it stopped: `fetch` asks the core for
the rest (`Range: bytes=N-`), up to five times and only while each try brings
bytes the last did not; only then does the slice go back. A file larger than
`MPA_PLUGIN_FETCH_MAX_MB` (2,048) is the item's own error, said from the size
the core announces before any of the body is read, so its attempts cost no
transfer. A file of that size belongs on disk, not in memory:
`step.fetch_path` (see [Core services](./host-services#large-file)).

Write `error` the way you would to someone who cannot see your code: what
you were trying to do and what was wrong with the item. It is the line under
the item in the run view and the headline of its failure page.

## Parallelism {#parallelism}

Within a slice, the SDK runs items on several threads. The width is the
core's word when it sends one (`parallel`, from the step's configured
parallelism — the capacity of the engine behind it); otherwise
`MPA_PLUGIN_PARALLEL` (default 4). A handler's time is mostly spent waiting
on the core's bytes or model, so threads pay off.

This is safe by construction: a handler holds no database connection and is
given one item. Two rules follow for you:

- Keep handlers free of shared mutable state, or guard it.
- Native libraries that are not thread-safe, or that can crash, belong in a
  process of their own. The PDF plugin runs Tesseract as its command line, a
  process per call (`ocr_seats`): linked in, Leptonica did not tolerate a
  second thread, and a segfault in Tesseract ended the plugin and every slice
  in flight with it.

**A file is fetched once per slice.** Items are worked through file by file;
`step.fetch(item)` holds the bytes while the slice still owes an item of that
file and lets them go after its last item. Several threads asking for the same
file at once wait at one gate and share one download. A slice of 64 pages of
one report is one fetch, not 64.

Each plugin is its own resource in the core's scheduler, so a slow plugin
does not take slots from another.
