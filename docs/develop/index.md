# Core platform overview

This section is for people who work on the platform itself: the analysis engine, the
backend, the web app and the services around them. If you want to add support for a file
type or a new analysis step without touching the core, start with
[Plugin development](../plugins/) instead.

MPA-Corpus is a research assistant over a holdings of documents (test reports, office
files, images). It divides every file into addressable pieces, reads and describes them
with local models, indexes the results for keyword and vector search, and lets a research
agent answer questions with page-exact citations. Everything runs in-house: no model call,
search request or byte of a document leaves the deployment.

## One repository, several packages

| Package | Path | Import / package name | What it is |
|---|---|---|---|
| Analysis engine | `python/corpus-pipeline` | `mpa_corpus` | Node catalogue, fingerprints, derivation of open work, runner, executors, run register, scheduler. Opens no file format. |
| Application backend | `python/app` | `backend` | FastAPI app: API routes, sign-in and access control, search, the research agent (`backend.services.agentgraph`), the wiring of the engine (`backend.services.corpus`). |
| Web app | `js/app` | `app` (npm workspace) | Vue 3 single-page app: workbench, chat, sources, project pages, administration. |
| Pipeline editor | `js/corpus-pipeline-editor` | `@mpa/corpus-pipeline-editor` | Graph editor, run view and their stores. The core is injected (`EditorHost`), the package has no routes of its own. |
| Plugin SDKs | `python/plugin-sdk`, `js/plugin-sdk` | `mpa_plugin_sdk`, `@mpa/plugin-sdk` | What a third party needs to write a plugin. Depend on neither `mpa_corpus` nor `backend`. |
| First-party plugins | `python/pdf-plugin`, `python/image-plugin`, `python/office-plugin`, `python/plaintext-plugin` (+ `js/*-plugin-ui`) | `mpa_pdf_plugin`, … | PDF, image, office and plain text support, each a separate HTTP service with an optional browser module. |
| Office converter | `python/office-convert` | `mpa_office_convert` | A *helper* of the office plugin: LibreOffice behind `POST /doc-to-docx`, `/ppt-to-pptx`, `/xls-to-xlsx`, without network. |
| Directory agent | `rust/dir-agent` | `dir-agent` | Mirrors directories on another machine into the holdings; dials the core over a WebSocket. See [Directory agent](./dir-agent). |

The Python packages form one uv workspace (`pyproject.toml` at the root, members
`python/*`); the JavaScript packages form one npm workspace under `js/`.

## How they depend on each other

```text
                 +------------------+        +---------------------------+
   browser  ---> |  js/app          | -----> | js/corpus-pipeline-editor |
                 |  (Vue, Vite)     |        |  (EditorHost injected)    |
                 +--------+---------+        +---------------------------+
                          | HTTP /api, SSE
                          v
                 +------------------+  ports (Store, Blobs, Chat, Embed, ...)
                 |  python/app      | ----------------------------+
                 |  backend         |                             v
                 +--------+---------+                  +--------------------+
                          |                            | python/corpus-     |
                          |  HTTP (POST /run, ...)     | pipeline mpa_corpus|
                          v                            +--------------------+
     +----------------------------------------------+
     | plugins (pdf, image, office, third party)    |  built on mpa_plugin_sdk
     |   -> helpers (office-convert), no network    |
     +----------------------------------------------+
```

Arrows point from the user of a package to the package it uses. Three rules keep the
picture this simple:

1. **No `backend` import in the engine.** `mpa_corpus` never imports the application.
   Everything outside the engine (database, blob store, chat and embedding models, settings,
   tracing, the plugin transport) arrives as a protocol from `mpa_corpus.ports` and is wired
   once, in `python/app/backend/services/corpus/`, through `runtime.configure()`. Probe:
   `grep -rn "backend" python/corpus-pipeline/`.
2. **No environment variables in the engine.** The core (`host` in the code) reads its `MPA_*`
   variables and hands the engine an `EngineConfig` (`mpa_corpus.config`). The engine can
   therefore be embedded, tested and reasoned about without a process environment.
3. **The engine opens no file format.** Dividing a file into pages, slides or sections is the
   job of the plugin that claims the file type. The guard
   `tests/test_the_engine_reads_no_format.py` fails if a format library creeps into the
   engine.

The plugin SDKs depend on neither the engine nor the backend, so a plugin can be written,
tested and shipped without the platform's source.

```python
from mpa_corpus import runtime
from mpa_corpus.store import SqliteStore

store = SqliteStore("corpus.db")
store.ensure_schema()
runtime.configure(runtime.Runtime(
    store=store, blobs=my_blobs, chat=my_chat, embed=my_embedder,
    settings=my_settings, tracer=my_tracing, config=EngineConfig(...)))
```

## Where to start reading

| If you want to understand … | Read |
|---|---|
| how the pieces talk to each other | [Architecture](./architecture) |
| how analysis is described and executed | [Pipeline engine](./pipeline-engine) — then `mpa_corpus/graph.py`, `nodes.py`, `work.py`, `scheduler.py` |
| what is stored where | [Data model](./data-model) — then `mpa_corpus/store/schema_sqlite.sql` |
| how a question finds pages | [Search and retrieval](./retrieval) — then `backend/data/embeddings.py`, `backend/data/search/shared.py` |
| how the agent researches | [Research agent](./research-agent) — then `backend/services/agentgraph/graph.py` |
| how tests guard invariants | [Testing and code quality](./testing) |

Many modules open with a long docstring that explains *why* they are shaped the way they
are. Read those first; they are the design rationale in the place where it applies.

## Running a development instance

A development instance runs directly on your machine, without containers:

```bash
scripts/dev.sh        # start, or attach to the running tmux session
scripts/dev-stop.sh   # stop
```

`scripts/dev.sh` needs `tmux`, `uv`, `npm`, `node` and `cargo` on `PATH`. On first start it

- adds what it needs to `.env` (gitignored; existing keys are never overwritten),
- fabricates an invented corpus to look at (`tools/fabricate_corpus.py`),
- builds the plugin browser modules once,
- then starts, in one tmux window: the four plugins as separate services, the backend
  (`uv run dev`), the Vite dev server, a watcher per plugin UI and a directory agent.

The order is fixed because the core reads each plugin's manifest once, at startup: plugins
come up before the backend. If a LibreOffice is available (`soffice` on `PATH`, or
`MPA_CONVERT_SOFFICE`), the office converter helper starts as well; without it a legacy
`.doc` becomes an error item that says so.

Sign in with `admin` / `admin` (a weak password accepted only for this bootstrapped account
on a development instance).

| Variable | Meaning | Default |
|---|---|---|
| `MPA_PORT` | API port of the backend | `8040` |
| `MPA_WEB_PORT` | Vite dev server port | `5173` |
| `MPA_WEB_HOST` | Vite bind address | localhost only |
| `MPA_PDF_PLUGIN_PORT`, `MPA_IMAGE_PLUGIN_PORT`, `MPA_OFFICE_PLUGIN_PORT`, `MPA_OFFICE_CONVERT_PORT` | plugin and helper ports (first start only; afterwards `.env` counts) | `8091`–`8094` |
| `MPA_DEV_SESSION` | tmux session name | `mpa-dev` |

`uv run dev` forces local SQLite and file-based blob storage even if an operations
environment is set; `uv run serve` respects `MPA_DB_BACKEND` and friends.

::: tip
A plugin that shows as "unreachable" right after start usually lost the race with the
backend. Restart only the backend pane; the core re-reads the manifests.
:::

## Language in the code

Code is English: identifiers, comments, docstrings, tests, commit messages, SQL, logs, and
so are the READMEs and every other Markdown file outside these docs, which exist in both
languages. German appears only as content: the localisation catalogues, LLM prompts, corpus
vocabulary and the query language's German keywords. See [Testing and code quality](./testing) for the
conventions that tests enforce.
