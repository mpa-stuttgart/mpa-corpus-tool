# mpa-plugin-sdk

Writing a plugin for the corpus pipeline.

A plugin is a service that answers two questions: **what it contributes**
(`GET /`, the manifest) and **how a slice of work is done** (`POST /run`).
Everything else — addresses, credentials, scheduling, retries, what a
fingerprint is — belongs to the core (called host in the SDK). This package
makes sure a plugin author does not need to know any of that.

## The smallest complete plugin

```python
from mpa_plugin_sdk import Made, Plugin, Result, asgi_app

plugin = Plugin(id="wordcount", version="2026-08-21.1",
                name={"de": "Wortzähler", "en-US": "Word count"})

plugin.content_type(id="paragraph", parent="mpa/file",
                    locator={"index": "int"})

@plugin.node(kind="split", input_type="mpa/file", output_type="paragraph")
def split(step, item):
    text = step.fetch(item).decode("utf-8")
    return Result(items=[
        Made(text=part.strip(), locator={"index": i})
        for i, part in enumerate(text.split("\n\n")) if part.strip()
    ])

app = asgi_app(plugin)
```

Start:

```bash
MPA_HOST=http://mpa-backend:8040 MPA_PLUGIN_SECRET=… \
    uv run uvicorn plugin:app --port 8090
```

Register it with the core — two variables, not one, so that the inventory
stays readable without reading the secret along with it:

```
MPA_PLUGINS="wordcount=http://wordcount:8090"
MPA_PLUGIN_SECRETS="wordcount=…"
```

A complete example is in `examples/wordcount/plugin.py`.

## The four rules that really count

**The version is not decoration.** It goes into the fingerprint of *every*
step built on this plugin's node kinds. If what a node *does* changes — a
prompt, a default, a threshold, the code behind it —, the version has to go
up. Otherwise the core keeps reading the old results as if the new code had
made them. The core refuses a manifest whose content moved under an unchanged
version: forgetting thereby becomes a startup error instead of a silently
wrong corpus.

**The core assigns the names.** `id` on `content_type` and `kind` on `node`
are *bare* names; the core puts the plugin's namespace in front
(`wordcount/paragraph`, `wordcount:split`). A plugin that could choose its own
name could claim `mpa/page` and write into the pages of every report. Foreign
types — `mpa/file` — are, by contrast, written out in full.

**Bytes are never in the request.** A run carries ids and an address;
`step.fetch(item)` fetches the file through the *core*, with the plugin's own
secret. One door, one checkpoint — and the confidential corpus does not travel
in a JSON body by accident.

**Returning nothing is an answer.** If a handler returns `None`, the item
stays open. That is more honest than completing an item on which nothing was
done.

## What a kind of file is, and what it divides into

`plugin.file_type(...)` says what a file is **called** and what it **looks
like** — and with `subdivides` also **what** it divides into:

```python
plugin.file_type(
    media_type="application/vnd.ms-excel",
    extensions=[".xls", ".xlsx"],
    subdivides="sheet",          # a bare type of this plugin's own
)
```

The first parameter is called `media_type` because it is one — what the file
is *on the wire*. `content_type()` further up, by contrast, declares a kind of
**part**. The same word for two things once stood here in one sentence; the
old key name keeps working.

`subdivides` is the connection nobody else could make: `file_type` said what a
file is called, a node said what it produces, and no declaration connected the
two. With it the core can say **before** a run "thirty files of this kind, and
no branch produces their parts", and refuse a graph that would divide the same
files a second time. A file is divided **once** — otherwise the same passage is
in the passage index twice, once per type, and the search offers both. Two
plugins that divide the same kind of file differently are refused by the core
when enabling them: which one applies would otherwise depend on the order of
an environment variable.

## What this plugin can do right now

`@plugin.readiness` answers the one question the core cannot ask by calling —
a service that **runs**, answers every call and lacks the program, the model
or the mount that half of its nodes need:

```python
@plugin.readiness
def ready():
    return [Capability(id="tiff", ok=have_libtiff(), detail="libtiff fehlt")]
```

It is called on **every** check, not once on import: the interesting cases
change during operation — a mount disappears, a model server comes up. It
must be cheap, must stay local, must not throw. A check that throws is
reported as "this plugin cannot say", and that is a **third** state: a plugin
nobody has asked is not a plugin that is fine. If a single capability is
missing, the plugin is not "ready", and the capabilities are listed one by
one — losing TIFF and losing everything are different days.

## The whole file once more

Some of what a plugin makes is not a part and not an item, but **the same file
in another form**: the searchable PDF of a scan, the PDF preview of a
spreadsheet, the HTML version of an e-mail. A node that produces something
like that announces it:

```python
@plugin.node(kind="preview", input_type="mpa/file", renditions=["preview"])
def preview(step, item):
    pdf = render_to_pdf(step.fetch(item))
    ref = step.put_rendition(item, "preview", pdf, "application/pdf")
    return Result(rendition=ref)
```

Two steps, because bytes never travel in the run body: `put_rendition` stores
them with the **core** (`PUT /api/content/{id}/rendition/{kind}`, with the own
secret) and returns a key; the derivative is only **recorded** once the core
applies the step's result. Whoever records it first the other way round has a
row pointing to bytes nobody accepted — a 404 for a reader.

`kind` is a bare word and not a list maintained anywhere; the core does not
interpret it, it serves what was requested under that name. The one the
platform itself uses is called `searchable`. A node that has **not** declared
`renditions` may not write any — otherwise the editor cannot show where the
bytes a reader gets come from.

It comes back **out** through the same door as the file itself:
`GET /api/content/{id}?rendition=searchable`, for the browser as for a plugin.
A kind nobody made is answered with the **file** instead of with a 404 — a
scan nobody has read yet shows itself, unsearchable —, and the header
`X-Content-Rendition` says what it turned out to be. A viewer that believes it
has the searchable version otherwise offers a search that finds nothing.

## A UI that is more than one file

`plugin.ui(module, styles=…)` took two files, and that was enough as long as a
viewer was a list. As soon as it **decodes** a format, it is not enough: a
decoder beside the main thread is by definition a second file, and the WASM it
loads a third.

```python
plugin.ui("dist/module.js", styles="dist/styles.css", assets="dist/ui")
```

`assets` is a **directory**. For it the manifest carries
`presentation.ui.assets: true` — a flag, not a path, because which file is
needed at runtime only the module knows. The core serves the directory **next
to** the module (`…/ui.js` and `…/ui/worker.js`), so that a bundle that
addresses its worker relative to `import.meta.url` resolves correctly without
knowing where it is mounted and under which id this deployment registered the
plugin.

Two rules, both because these bytes land on the **core's** origin: only an
allow-list of kinds is served (`.js`, `.wasm`, `.css`, fonts, images — no
`.html`, no `.env`), and a path that leaves the directory is no path. Both
ends check, because both ends are shipped separately.

## What you know about a file

A content type says what an item **is**; a field says what can be **known**
about a file — author, sheet names, a revision. For a format whose facts are in
the file and not in the file name, that is the only way to get them into the
corpus: the core does not read your format.

```python
plugin.field("author", name={"de": "Verfasser", "en-US": "Author"}, facet=True)
plugin.field("sheet_names", type="multi", name={"de": "Blätter"})

@plugin.node(kind="properties", input_type="mpa/file", attributes=True)
def properties(step, item):
    doc = load(step.fetch(item))
    return Result(attributes={"author": doc.author,
                              "sheet_names": [s.name for s in doc.sheets]})
```

Four things that would otherwise surprise you:

- **Bare names.** You say `author`, `docx/author` is stored. The core assigns
  the namespace, as with `kind` and `content_type` — so that two plugins do not
  claim the same fact and none claims one of the core's fields (`doc_type`,
  `mpa_no`, `year_guess`). Those are **columns** the search filters on in SQL.
- **Declare, then say.** A fact for which there is no `field()` is refused: it
  would have no name in any language, no type a UI can draw, and no place where
  it could be seen.
- **Complete, not additive.** What you return **is** this step's statement
  about this file. A field you leave out, the core takes away. `{}` means
  "looked, found nothing"; `None` means "not my business" and leaves the
  previous statement standing.
- **Only on `mpa/file`.** A step over the **parts** of a file may not do it,
  and the manifest is refused otherwise: the core replaces the whole set per
  (file, step), so each part would delete what the previous one said.

For those asking about competition: if two steps say something about the same
field, the **later one in the graph** wins. That is the topology and not a
list of names, and you do not have to do anything for it.

## What a handler may return

| Return | Meaning |
| --- | --- |
| `Result(...)` | complete: output, text, locator, produced items, rendition, attributes |
| `str` | text on the default output |
| `Made` / `list[Made]` | produced items |
| `None` | not done — the item stays open |

If a handler throws, **this** item drops out via the `error` output; the rest
of the slice keeps running.

If the second parameter is called `items` instead of `item`, the handler is
called **once per slice** and returns `{item_id: Result}` — what a step wants
that bundles everything into one model call. Recognized by the name and not by
a switch, because the name is what is there when reading the signature.

## Several plugins in one service

`asgi_app(a, b, c)` mounts each under its own path (`/a/`, `/a/run`, …), so
that a third party can bundle five plugins in one deliverable. A single plugin
is additionally at the root. Our own plugins each ship as a service of their
own — that is a delivery decision, not a limit of this SDK.

The SDK's core (`dispatch`) is framework-free: a request as a `dict` in, a
response as a `dict` out. FastAPI is an extra (`mpa-plugin-sdk[asgi]`),
because a plugin SDK should not force a web framework on a third party.
