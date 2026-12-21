# Plugins

A plugin teaches the platform a new kind of file, a new analysis step or a new
way of looking at something. Every file format the tool reads today — PDF,
images, Word/PowerPoint/Excel — arrives through a plugin, and the core engine
opens no file format of its own. A plugin you write goes through exactly the
same doors as the ones that ship with the tool.

This section is for third parties writing a plugin. You need two packages, and
neither depends on the engine or the backend:

| Package | Language | What it is for |
| --- | --- | --- |
| `mpa_plugin_sdk` (`python/plugin-sdk`) | Python | The service: manifest, nodes, handlers, `POST /run`, helpers |
| `@mpa/plugin-sdk` (`js/plugin-sdk`) | TypeScript | Types and build helpers for an optional browser module |

## What a plugin is

A plugin is a **separate HTTP service** that answers two questions: *what do
you contribute* (`GET /`, the manifest) and *how is a slice of work done*
(`POST /run`). Everything else — addresses, credentials, scheduling, retries,
fingerprints, storage — belongs to the core (called host in the SDK).

What a plugin can contribute, each part optional:

- **File types** — which media types and extensions it claims
  (`plugin.file_type`), with an icon, and what a file of that kind is divided
  into (`subdivides=`).
- **Content types** — kinds of addressable parts, such as a page, a slide or a
  figure crop (`plugin.content_type`). Every part becomes an *Item* in the
  corpus and can be searched and cited.
- **Pipeline nodes** — step kinds that appear in the pipeline editor next to
  the built-in ones (`@plugin.node`).
- **Renditions** — the whole file again in another form: a searchable PDF of a
  scan, the `.docx` of an old `.doc` (`node(renditions=)`,
  `plugin.rendition`).
- **Fields** — facts about a file, such as an author or a sheet list
  (`plugin.field` together with `node(attributes=True)`).
- **Drawings** — a picture of an item, computed on demand (`@plugin.media`).
- **A browser UI** — a viewer for its files and an embed for its items in a
  chat answer (`plugin.ui`).
- **Storage** — holding bytes under a declared policy (`plugin.storage`; see
  `examples/smallfiles`).

## How the core finds it

The deployment names each plugin and its secret in two environment variables
of the backend:

```bash
MPA_PLUGINS="pdf=http://pdf-plugin:8091,wordcount=http://wordcount:8090"
MPA_PLUGIN_SECRETS="pdf=…,wordcount=…"
```

Two variables on purpose: the inventory is reviewable configuration, the
secrets belong in the deployment's secret store. The plugin itself reads two
variables of its own:

| Variable | Meaning |
| --- | --- |
| `MPA_HOST` | Where the core serves content, models and renditions back to the plugin |
| `MPA_PLUGIN_SECRET` | The shared secret; checked on every call except `/healthz`, and presented by the plugin when it calls the core |

No plugin reads a variable of the core, and the core reads none of the plugin's.

## Lifecycle

```text
 core start                      while running
 ----------                      -------------
 GET /  (manifest)  ---------->  POST /run      slices of work (NDJSON stream)
   check contract major          GET /ready     what the plugin can do now (every 30 s)
   compare digest with cache     POST /media    a drawing of one item
   namespace kinds and types     POST /rendition a whole-file form for a viewer
   enable, or refuse with reason GET /ui.js ... the browser module, proxied
```

1. **Startup.** The core fetches each manifest once, checks the contract
   version (a different major is refused), compares the manifest's digest with
   the cached one, and registers the contributions. Node kinds become
   `<plugin>:<kind>` (`pdf:transcribe`), content types `<plugin>/<type>`
   (`pdf/figure`). The core does the prefixing, so no plugin can claim a
   built-in name.
2. **Cached manifest.** The manifest is stored in the database. A plugin that
   is down does not take the corpus down: pipelines stay openable and
   fingerprintable from the cached manifest; only running its steps waits.
3. **Readiness.** If the manifest says `readiness`, the core polls
   `GET /ready` (at most every 30 s). A step that `requires` a capability the
   plugin reports as missing is held with the reason `not_ready`.
4. **Work.** The scheduler sends slices to `POST /run`. The plugin fetches the
   bytes it needs back through the core and answers per item.
5. **Refusal.** A manifest the core does not believe — changed under an
   unchanged version, a contract mismatch, a missing dependency — is not
   enabled, and the reason is recorded where an operator can see it.

## Declare, then do

The rule that runs through the whole contract: **anything a plugin does must
first be declared in its manifest, and anything undeclared is refused.**

| You do | You must have declared |
| --- | --- |
| Return an item through port `empty` | `outputs=("out", "empty", "error")` on the node |
| Produce an item of type `paragraph` | `content_type(id="paragraph", …)` and `output_type="paragraph"` |
| Give an item a locator | the locator keys on its content type |
| Write a rendition | `renditions=("searchable",)` on the node |
| State a fact about a file | `plugin.field("author")` and `attributes=True` on the node |
| Offer a reading of a part | `text=True` on the node |
| Spend a model | `model_param=` on the node |
| Need an installed binary | `requires=` on the node and a `@plugin.readiness` report |

The reason is always the same: the core has to be able to say, *before
anything runs*, what a graph will do — draw it, fingerprint it, warn about a
missing branch, hold it with a stated reason. A step that does something it
did not declare is something the operator cannot see, stop or explain.

## Principles worth knowing early

- **Bytes never travel in a request.** A run carries ids and a `content_url`;
  `step.fetch(item)` fetches the file through the core with the plugin's own
  secret. The core is the one place where access to a confidential corpus is
  decided.
- **Models only through the core.** A step spends a model with `step.chat()`,
  never with an endpoint of its own. See [Core services](./host-services).
- **The version is part of the fingerprint.** Change what a step does, change
  its version. See [The plugin contract](./contract#versions-and-fingerprints).
- **The core divides no file.** Whoever claims a file type divides it, and a
  file is divided exactly once.
- **Not reachable is not failed.** A plugin that is restarting holds its step;
  it never marks items as permanently failed.

## Reference plugins

Four plugins ship with the tool and follow exactly the rules a third party
follows. They are the best examples to copy from:

| Plugin | Claims | Highlights |
| --- | --- | --- |
| `pdf` | `application/pdf` | pages, figure crops, OCR rendition, layout blocks, model transcription, the PDF reader UI |
| `image` | PNG, JPEG, TIFF, BMP, GIF, SVG | the smallest useful plugin UI; a picture is read by looking at it |
| `office` | `.docx`, `.docm`, `.doc`, `.pptx`, `.ppt`, `.xlsx`, `.xls` | sections, slides, sheets; old formats converted by a network-less helper |
| `plaintext` | `.txt`, `.md`, `.markdown` | sections addressed by line range; a reader that fetches a large file by byte range |

See [Reference plugins](./reference-plugins).

## Where to go next

- [Quickstart](./quickstart) — build and register the `wordcount` example.
- [The plugin contract](./contract) — every declaration and the `/run`
  protocol.
- [Core services](./host-services) — fetching content, models, renditions,
  probes.
- [Helpers](./helpers) — running untrusted converters without a network.
- [Plugin UIs](./ui) — viewers and embeds in the browser.
