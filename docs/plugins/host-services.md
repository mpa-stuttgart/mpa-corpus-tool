# Core services

These are the SDK's *host services*: what the core (called host in the SDK)
provides to a plugin. A plugin holds no address of its own other than
`MPA_HOST`, and no credential other than its secret. Everything it needs from
outside — the bytes of a file, a model, a place to keep a derived form — it
gets from the core, through a handful of doors on the `Step` object a handler
receives. This page describes them.

```text
  plugin                                   core
  ------                                   ----
  step.fetch(item)           GET  /api/content/{file_id}?version=N
  step.fetch_path(item)      GET  /api/content/{file_id}?version=N   (to disk)
  step.rendition_of(item,k)  GET  /api/content/{file_id}?rendition=k
  step.rendition_path(...)   GET  /api/content/{file_id}?rendition=k (to disk)
  step.put_rendition(...)    PUT  /api/content/{file_id}/rendition/{kind}
  step.chat(...)             POST /api/plugins/model/chat
  step.wake_model(...)       POST /api/plugins/model/wake
```

Every call carries `X-Plugin-Secret`. While a handler waits at one of these
doors, the SDK reports the wait to the core every `MPA_PLUGIN_PROGRESS_S`
seconds, so a long model call never trips the silence budget of `/run`.

## Fetching content

```python
data = step.fetch(item)          # bytes of the item's file
```

Each item in a `/run` request carries a `content_url`
(`/api/content/{file_id}?version={n}`) — for a part, the URL of the file it
belongs to. `fetch` resolves it against `MPA_HOST`. Three properties:

- **Pinned to a generation.** The version in the URL is the file's version
  when the slice was planned. If the bytes have been replaced since, the core
  answers `409` instead of silently serving something else.
- **Once per slice.** The SDK keeps a file's bytes while the slice still owes
  items of it and shares one download between threads (see
  [Parallelism](./contract#parallelism)).
- **Ranged reads.** The content door honours HTTP `Range` and passes the
  range on to the storage backend, so reading a slice of a large file does
  not transfer the whole of it. The SDK uses this itself to ask whether a
  rendition exists (`Range: bytes=0-0`).

A 404 for an item is that item's error. A connection failure, a timeout or a
5xx raises `HostUnreachable`, which hands the whole slice back without
charging anyone (see [Errors](./contract#errors-item-slice-wait)).

### A large file: `step.fetch_path()` {#large-file}

```python
path = step.fetch_path(item)     # a path on disk, for a reader that takes one
```

`fetch` holds the whole file in memory for as long as the slice owes items of
it, and several slices of one process may hold the same report at once. For a
reader that opens a path (PDFium, pypdf, pdfplumber, `zipfile`, openpyxl),
`fetch_path` writes the file to disk instead, once per process: slices and
drawings of the same file share one copy, a copy nobody holds stays for the
next step, and copies nobody holds are dropped, least recently used first,
past `MPA_PLUGIN_SPOOL_MB` (8,192). The directory is `MPA_PLUGIN_SPOOL_DIR`,
by default the system's temporary directory (`/tmp`, an `emptyDir` in the
chart). The same resume and ceiling apply as for `fetch`.

A copy is kept under its address **and** the core's `ETag` for the bytes behind
it, asked once per slice with a one-byte range: a core reinstalled under a
plugin that kept running numbers its files from 1 again, and the old bytes
must not be served under the new address. The path is the step's until its
slice no longer owes an item of the file; read it, never write it.
`step.rendition_path(item, kind)` is the same for a form the core holds (or
`None`): the PDF plugin's page steps read a 2 GB scan's searchable copy so.
`step.put_rendition` takes a path too and streams it to the core.

## Models: `step.chat()` and `step.wake_model()`

A plugin **never spends a model of its own**. It asks the core:

```python
@plugin.node(kind="transcribe", input_type="mpa/page", model_param="model",
             params={"model": {"type": "model", "default": "…",
                               "affects_output": True}}, text=True)
def transcribe(step, item):
    png = render_page(step.fetch(item), item["locator"]["page_no"])
    answer = step.chat("Transcribe this page.", images=[png])
    if not answer.ok:
        return Result(outcome="error", error=answer.error)
    return Result(text=answer.text)
```

Why through the core, even though a plugin could hold an endpoint itself:

- **The brake.** An operator can pause every step that spends a model so the
  GPUs go to interactive research. The brake can only hold calls it can see.
- **Nothing leaves the house.** For a confidential corpus, "no page image
  reaches an external service" is a promise the core makes and enforces
  before every model call. No manifest can keep that promise on its behalf.
- **One configuration.** Which service serves which model name, and how a
  service scaled to zero is woken, is configured once, in the core.

Rules of the door:

- The node must declare `model_param`. The core refuses a call from a step
  that spends a model without saying so, because the brake reads that
  declaration before the step is dispatched.
- `model` defaults to the value of the node's model parameter — the picker
  in the editor. A parameter may also name a *model tag* (`@name`), which the
  core resolves when the call is made.
- `images` are raw PNG bytes. They are the one place the contract puts bytes
  in a request body (a page you just rendered exists nowhere else), capped by
  the core's payload limit (32 MB). Keep them to what a model can read; a
  page at 150 dpi is the intended size.
- `structured=True` says you ask for a form (JSON, an id); `False` for
  language. That chooses the core's sampling preset. Leave `temperature`
  unset unless you really want one pinned answer — greedy decoding is not a
  neutral setting and makes some model families repeat themselves.
- `num_ctx`, `num_predict` and `timeout` (default 600 s) bound the call.
- The return value is an `Answer(ok, text, error, duration_s)`. `ok=False`
  means it did not arrive (or was refused, including `503` while models are
  paused); `ok=True` with empty text means the model answered with nothing —
  usually worth one retry.

- The door answers what the call spent (`usage`: per model and service, the
  prompt and completion tokens and the calls), also on a refused answer. The
  SDK charges it to the item being worked on and sends
  `X-Mpa-Accounted: item`, so the door does not book the call a second time;
  the tokens reach the usage view on the item's result line (see
  [What an item cost](./contract#what-an-item-cost)). Accounting never fails a
  call.

`step.chat()` wakes a sleeping model service itself before forwarding.
`step.wake_model(model=None, timeout=420)` is for the other case: your work
reaches a model **without** this door — you post to a service of your own
that calls a model on your behalf. Call it once before such a slice. It
returns `False` when the service will not come up; then raise
`HostUnreachable`, because a missing GPU is the slice's problem, not the
item's.
The model behind such a service spends tokens the core never sees: charge them
to the item with `charge_tokens(model, service, prompt, completion,
estimated=…)` — what the service reports exactly, otherwise an estimate marked
`estimated=True` (the PDF plugin's `recognizer_tokens` does both for the
PaddleOCR-VL parser).

## Renditions

A **rendition** is the whole file again in another form: the searchable PDF
of a scan, the `.docx` of a Word 97 file, a PDF preview of a spreadsheet. It
is not an item and not a part. A rendition has a bare `kind` you choose; the
core does not interpret it and serves whatever is asked for by name.
`searchable` is the one kind the platform itself asks for.

### Recording one from a step

A step that produces a rendition declares it and returns it:

```python
@plugin.node(kind="preview", input_type="mpa/file", renditions=["preview"])
def preview(step, item):
    pdf = render_to_pdf(step.fetch(item))
    ref = step.put_rendition(item, "preview", pdf, "application/pdf")
    return Result(rendition=ref)
```

Two steps, on purpose: `put_rendition` stores the bytes at the core
(`PUT /api/content/{id}/rendition/{kind}`) and returns a key; the rendition is
**recorded** only when the core applies the step's result, in the same
transaction as everything else the step said. Failing after the upload leaves
an orphan blob the retention sweep collects; the other order would leave a
recorded rendition pointing at bytes nobody stored. A node that did not
declare `renditions` may not write one.

### Made once: `step.derived()`

When several steps need the same expensive form — a conversion through a
helper, a normalised copy — use `derived`:

```python
got = step.derived(item, "docx", lambda raw: convert(raw),
                   media_type=DOCX_MEDIA_TYPE)
data = got.data              # the converted bytes
return Result(items=parts_of(data), rendition=got.rendition)
```

1. If the process already holds the form (an in-memory cache keyed by
   `content_url`, `MPA_PLUGIN_DERIVED_CACHE_MB`, default 256), that is the
   answer.
2. Else, if the core has a rendition of that kind for the file's current
   generation, those bytes are the answer and `make` is not called.
3. Else `make(file_bytes)` runs — once, even when several threads ask at the
   same moment: the first makes it, the others wait at a gate.

Only a step whose node declares the kind in `renditions` gets
`got.rendition` and records it — **also** when the core already had the form,
because a rendition belongs to the step that records it and the first maker
may be swept with its run. A step that did not declare it (a figure step, a
drawing) uses the bytes and keeps nothing. `got.made` says whether this call
made the form.

For a form a step *can use* but does not need, ask without making it:

```python
ocr_copy = step.rendition_of(item, "searchable")   # bytes or None, never made
ocr_copy = step.rendition_path(item, "searchable") # the same, on disk
```

The PDF plugin's `pdf:blocks_ocr` reads a scanned page from the searchable
copy when `pdf:searchable` has made one, and recognises the page itself when
not.

### Made on request for a viewer: `plugin.rendition()`

A viewer may need a form before any run has reached the file — for example a
Word 97 file the browser reader cannot draw. Declare a maker:

```python
@plugin.rendition("docx", media_type=DOCX_MEDIA_TYPE, of=["application/msword"])
def docx_for_viewer(step, item):
    got = step.derived(item, "docx", convert, media_type=DOCX_MEDIA_TYPE)
    return Media(data=got.data, media_type=DOCX_MEDIA_TYPE)
```

`of` lists the claimed media types the form is made of. A browser module asks
with `contentUrl(fileId, { rendition: "docx", make: true })`; the core calls
the claimant's `POST /rendition` with `{kind, item}`. Nothing is recorded —
recording belongs to the step that says it makes the form — but the result
stays in the plugin's process cache, so the run that reaches the file later
does not convert it again.

| The maker raises | The core answers |
| --- | --- |
| `HelperRefused` | `422`: this file cannot be made into that form |
| `LookupError` | `404` → the core serves the original file |
| `HostUnreachable` / `HelperUnavailable` | `503` |

### Reading a rendition back

`GET /api/content/{id}?rendition=searchable` — for a browser and a plugin
alike. A kind nobody produced is answered **with the file** rather than a
404, and the header `X-Content-Rendition` says what was served (the kind, or
`original`). A viewer that believes it has the searchable copy would
otherwise offer a search that finds nothing.

## Health and readiness probes

| Endpoint | Auth | Answers |
| --- | --- | --- |
| `GET /healthz` | none | `{ok, plugins}` — the process is up and its event loop turns |
| `GET /ready` | secret | `{ready, capabilities: [{id, ok, detail}]}` — what the plugin can do now |

`/healthz` is deliberately unauthenticated, `async` and empty, so an
orchestrator can use a plain HTTP probe that is answered on the event loop —
not in the thread pool where `/run` keeps workers busy for minutes. A probe
that queued behind the work it watches would take the pod out of service
exactly when it is busiest. It says nothing about what the plugin *can do*;
that is `/ready`, which may look at a mount or a binary and stays behind the
secret because its answer describes the deployment.

## Secrets

`MPA_PLUGIN_SECRET` is shared between the core and one plugin. The core
presents it as `X-Plugin-Secret` on every call except `/healthz`; the plugin
checks it in constant time and presents the same secret on every call back
to the core. Without the check, anything that could reach the plugin's
address could make it fetch corpus content with the plugin's credential.

With no secret configured, the SDK checks nothing — convenient on a
development machine, never right in a deployment. The core learns which
plugin is calling from the secret, so each plugin needs its own.

## Storage plugins

A plugin can also **hold bytes** for the platform: `plugin.storage(store,
accepts=[…])` with rules over `content_types`, `path_patterns`, size and
`priority`. The core routes new files by the declared rules without asking;
`placement=` is a fallback callable for a decision that cannot be written
down. `DirectoryStore` is a ready-made store; see
`python/plugin-sdk/examples/smallfiles/` for a plugin that keeps small files
and declines large ones.
