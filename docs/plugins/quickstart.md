# Quickstart

This page builds the `wordcount` example from
`python/plugin-sdk/examples/wordcount/` step by step. It splits a text file
into paragraphs and counts the words in each — trivial on purpose: what it
demonstrates is the contract, not the work. At the end you will have a plugin
running as its own service, registered with a development backend, with its
two steps in the pipeline editor and a viewer in the browser.

## 1. Layout

```text
examples/wordcount/
  plugin.py   the service: manifest, two nodes, file type, UI registration
  ui.js       the browser module — plain ESM, no build step
  ui.css      its stylesheet, coloured with the host's CSS variables
```

A real plugin is usually a Python package with a `service.py` that exposes
`app`, and a separate npm package for its UI that builds into the Python
package (see [Plugin UIs](./ui)). For the quickstart one file is enough.

Install the SDK with its ASGI extra (FastAPI) and an ASGI server. From a
checkout of the repository:

```bash
uv pip install -e "python/plugin-sdk[asgi]" uvicorn
```

The dispatcher of the SDK (`mpa_plugin_sdk.dispatch`) has no dependencies at all;
FastAPI is only needed for `asgi_app`.

## 2. Identity and version

```python
from pathlib import Path

from mpa_plugin_sdk import Made, Plugin, Result, asgi_app

HERE = Path(__file__).resolve().parent

plugin = Plugin(
    id="wordcount",
    # Bump this whenever what a node DOES changes.
    version="2026-08-22.1",
    name={"de": "Wortzähler", "en-US": "Word count"},
)
```

The `id` may not contain `:`, `/` or `@` — those separate a plugin from what
it contributes, and the core (called host in the SDK) does the separating.
The `version` enters the fingerprint of every step built on this plugin's
nodes (unless a node names its own, see
[Versions and fingerprints](./contract#versions-and-fingerprints)).
A date plus a counter is the convention.

## 3. A content type

```python
plugin.content_type(
    id="paragraph",
    parent="mpa/file",                 # somebody else's type, written in full
    name={"de": "Absatz", "en-US": "Paragraph"},
    locator={"index": "int"},          # the address a viewer navigates to
)
```

`id` is bare; the core registers it as `wordcount/paragraph`. The locator
declares the keys an item's address may have — the core checks every item
against it before writing.

## 4. A node that divides a file

```python
@plugin.node(kind="split", input_type="mpa/file", output_type="paragraph",
             group="ingest",
             params={"min_chars": {"type": "int", "default": 1,
                                   "affects_output": True}})
def split(step, item):
    """One file in, its paragraphs out."""
    text = step.fetch(item).decode("utf-8", errors="replace")
    minimum = int(step.params.get("min_chars") or 1)
    made = [
        Made(text=part.strip(), locator={"index": index},
             meta={"words": len(part.split())})
        for index, part in enumerate(text.split("\n\n"))
        if len(part.strip()) >= minimum
    ]
    return Result(outcome="out", items=made)
```

What to notice:

- `step.fetch(item)` gets the bytes **through the core**, using the item's
  `content_url` and the plugin's secret. The request never carries bytes.
- Each `Made` becomes an Item of type `wordcount/paragraph`. The core assigns
  ids, positions and the parent; the plugin only says text, locator and meta.
- `params` appear on the node card in the editor. `affects_output: True`
  means the parameter enters the step's fingerprint, so changing it
  recomputes.
- `group` places the node in the editor's palette (`ingest`, `detect`,
  `model`, `flow`).

## 5. A node over the parts

```python
@plugin.node(kind="count", input_type="paragraph",
             params={"model": {"type": "model", "default": "",
                               "affects_output": False}})
def count(step, item):
    """One paragraph in, a sentence about it out."""
    words = int((item.get("meta") or {}).get("words") or 0)
    if not words:
        return None            # nothing to say — the host leaves it pending
    return Result(text=f"{words} Wörter", locator=item.get("locator") or {},
                  detail={"words": words})
```

`input_type="paragraph"` is a bare reference to the plugin's own type.
Returning `None` is a legitimate answer: the item stays open rather than being
settled with nothing done.

## 6. File type and UI

```python
plugin.ui(module=HERE / "ui.js", styles=HERE / "ui.css")

plugin.file_type(
    media_type="text/plain",
    extensions=[".txt", ".md"],
    name={"de": "Textdatei", "en-US": "Text file"},
    icon='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" …>…</svg>',
)

app = asgi_app(plugin)
```

`file_type` claims the media type for this plugin. The icon is an SVG string
that the core sanitises before inlining it; use shapes, a `viewBox` and
`currentColor`. A plugin that divides its files should also say into what:
`subdivides="paragraph"` lets the core check before a run that some branch
of the pipeline produces the parts (the example leaves it out for brevity).

`plugin.ui()` points at files on disk; `asgi_app` serves them and the core
proxies them under its own origin. The UI is covered in [Plugin UIs](./ui).

## 7. Run it

```bash
cd python/plugin-sdk/examples/wordcount
MPA_HOST=http://localhost:8040 MPA_PLUGIN_SECRET=s3cret \
    uv run uvicorn plugin:app --port 8090
```

`MPA_HOST` is the backend's API address (8040 is the default port of the
development script). Check the service:

```bash
curl -s localhost:8090/healthz                       # no secret needed
curl -s -H "X-Plugin-Secret: s3cret" localhost:8090/ | python -m json.tool
```

The second call returns the manifest. Look at `analysis.nodes` and
`presentation` — this is all the core will ever know about your plugin.

## 8. Register it with a development backend

Add the plugin to the backend's environment (the development instance keeps
it in `.env`):

```bash
MPA_PLUGINS="pdf=http://127.0.0.1:8091,image=…,office=…,wordcount=http://localhost:8090"
MPA_PLUGIN_SECRETS="pdf=dev,image=dev,office=dev,wordcount=s3cret"
```

Then restart the backend: the core reads manifests at startup. Its log says
whether the plugin was enabled or why it was refused; an admin also sees each
plugin's state, reason and capabilities at `GET /api/plugins/status`.

::: tip Starting order
Start the plugin before the backend. A plugin that has never been reached is
recorded as unreachable and its nodes are absent until the next start; a
plugin whose manifest was cached earlier is enabled from the cache and only
its steps wait.
:::

## 9. See it in the pipeline editor

Open the pipeline editor as an admin. The palette now holds
**`wordcount:split`** and **`wordcount:count`** beside the built-in steps —
the editor draws no difference between them.

To get files flowing:

1. Upload a `.txt` or `.md` file into a project. The upload door asks the
   claimant of the extension, so the file is recorded as `text/plain`.
2. In a pipeline, connect a file source to `wordcount:split`, then
   `wordcount:split` to `wordcount:count`, and publish the paragraphs with a
   `store.item` step if you want them searchable.
3. Save the draft into its run (or start a new run). The scheduler sends
   slices to `POST /run`; the run view shows the counts per step and, for a
   failed item, the sentence from `Result.error`.

Open the uploaded file on the workbench: the viewer from `ui.js` lists its
paragraphs, each with a word count and a quote button.

## 10. Change something

Edit the split handler — for example, split on single newlines — and restart
the plugin **without** changing the version. The backend refuses the manifest
only if the manifest changed; a change to code alone is not detectable, which
is exactly why you must bump the version yourself:

```python
plugin = Plugin(id="wordcount", version="2026-08-22.2", …)
```

On the next backend start, every step on `wordcount` nodes gets a new
fingerprint and is computed again. If you want only the changed step to
recompute, give each node its own `version=` — see
[The plugin contract](./contract#versions-and-fingerprints).

## Testing without the core

A handler is a plain function. Call it with a `Step` and an item dict:

```python
from mpa_plugin_sdk import Step

step = Step(kind="count", step_key="", params={}, input_type="paragraph",
            output_type="")
assert count(step, {"id": 1, "meta": {"words": 3}}).text == "3 Wörter"
```

`plugin.run(request)` runs a whole slice the way `/run` would, and
`dispatch(plugins, plugin_id, path, …)` is the framework-free function behind
every endpoint. The repository's own end-to-end test
(`python/app/tests/test_plugin_end_to_end.py`) starts this example and the core
over real sockets.
