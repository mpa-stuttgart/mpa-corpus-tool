# Architecture

MPA-Corpus is a small set of services around one backend. The backend holds the
holdings, runs the analysis engine and the research agent, and is the only component that
talks to the database, the blob store and the model services. Everything else — plugins,
helpers, directory agents, the browser — reaches the data through it.

## Components

```text
  browser (Vue app)                     directory agent (Rust, on another machine)
        |                                        |
        | HTTPS  /  /api/...                     | WebSocket /api/connect/{plugin_id}
        v                                        v
  +------------------------------------------------------------+
  | gateway (nginx): serves the built bundle, proxies /api     |
  |   UI port: everything except /api/connect/                 |
  |   agent port: only /api/connect/                           |
  +-----------------------------+------------------------------+
                                |
                                v
  +------------------------------------------------------------+
  | backend (FastAPI, python/app)                              |
  |   API routes + sign-in gate        research agent          |
  |   search (FTS + vector arms)       counts, methods report  |
  |   mpa_corpus engine: scheduler, backlog, runner            |
  +----+---------------+--------------+-------------+----------+
       |               |              |             |
       v               v              v             v
   database        blob store     plugins       model services
   SQLite (dev)    local dir      pdf, image,   vLLM (OpenAI-compatible),
   Postgres        or S3          office, ...   Ollama for unmapped names,
                                    |           woken via the GPU control service
                                    v
                                 helpers (no network)
```

### Gateway

The gateway image (`deploy/Dockerfile.gateway`) builds the Vite app and serves it with nginx;
`/api/…` is proxied to the backend. When the app is served under a path prefix,
`MPA_BASE_PATH` is Vite's `base`, the import map's prefix and the path of the session cookie
— one setting for all three, because a bundle, an API and a cookie that disagree about the
path break sign-in in ways that are hard to see. Directory agents dial in through a separate
port that accepts only `/api/connect/`; the UI port refuses that path.

### Backend

`python/app/backend` is a FastAPI application:

| Area | Where |
|---|---|
| API routes | `backend/api/routes/*.py`; the gate in front of every route is `backend/api/gate.py` |
| Access control | `backend/data/access.py` (groups, members, shares, the current group) |
| Database adapters | `backend/data/store/db_sqlite.py`, `db_postgres.py` |
| Blob storage | `backend/data/store/blobs/` (`MPA_BLOB_BACKEND = local \| s3`) |
| Search | `backend/data/search/` (keyword ladder, FTS adapters), `backend/data/embeddings.py` (vector arms, fusion) |
| Research agent | `backend/services/agentgraph/` (LangGraph) |
| Engine wiring | `backend/services/corpus/` (ports, plugins, mirrors, uploads) |
| Counting | `backend/data/counts.py` (one thread answers every number a page shows) |

Everything needs a sign-in. The gate rejects any request without a session unless the route
is explicitly open (health, sign-in, plugin modules, requests carrying a plugin secret,
token-protected import). A test walks every route to keep it that way
(`test_everything_needs_a_sign_in.py`). See [Access and sign-in](./access-and-auth).

### Database

| Setting | Development | Production |
|---|---|---|
| `MPA_DB_BACKEND` | `sqlite` (`data/mpa.db`, FTS5) | `postgres` (full-text via `pg_textsearch`) |

Both are first-class: the search ladder is written once (`search/shared.py`) and calls
backend-specific primitives through an adapter (`search/adapters/sqlite.py`,
`search/adapters/postgres.py`). There is no migration chain; `ensure_schema()` creates what is
missing at every start. See [Data model](./data-model).

### Blob storage

Original files and every derived byte (renditions such as a searchable PDF copy, rendered
crops on demand) live in a blob store: a local directory (`MPA_BLOB_DIR`) or an S3-compatible
bucket (`MPA_S3_*`). Ranges are read as ranges (`stream_range`), so a viewer can open a large
file without downloading it whole. Which database and which store a deployment reads is a
property of the deployment's environment; the UI neither shows nor changes it.

### Plugins and helpers

A plugin is an HTTP service with a manifest. It declares file types it claims, content types
it produces, node types (analysis steps), renditions, fields and an optional browser module.
The backend reads each manifest at startup (`MPA_PLUGINS="pdf=http://…"`, shared secrets in
`MPA_PLUGIN_SECRETS`) and calls the plugin with `POST /run` for a slice of work; the plugin
fetches file bytes back through the core like any third party would. First-party plugins
take the same path — there is no shortcut for being built in, so no fault is hidden from
third parties.

A *helper* is a program a plugin needs but that should not be trusted with the holdings
(LibreOffice, for example). It runs as its own service next to its plugin, with no network
egress and no DNS, reachable only from that plugin. See [Plugins](../plugins/) and
[Helpers](../plugins/helpers).

### Model services

The tool computes on shared, OpenAI-compatible model services (vLLM):

- `MPA_OPENAI_COMPAT_MODELS` maps each model name a pipeline uses to a service, e.g.
  `qwen3-embedding:8b-fp16=rag-text-embed`. A mapped embedder uses `/v1/embeddings`; a
  reranker `/v1/rerank`.
- Names that are not mapped fall back to Ollama.
- A sleeping service is woken through the GPU control service with a bearer token
  (`MPA_GPU_CONTROL_TOKEN`); a ready service is not woken again.
- Only the core hands out models. Plugins ask the core (`step.chat()` →
  `/api/plugins/model/chat`), which applies the model brake (`models_paused`) and payload
  limits.
- Requests carry a priority (`X-Vllm-Priority`): interactive 0, swarm 1, demand 2,
  evaluation 5, batch 10, so a person waiting never queues behind the backlog.

Every model the backend chooses passes `llm.is_external` first; anything outside the house
is refused. Nothing leaves the deployment (`test_nothing_leaves_the_house.py`).

### Scheduler and engine

Exactly one backend process plans analysis work (`MPA_ANALYSIS_WORKER`). The scheduler runs
slices of open work per (run, step), up to `MPA_SCHEDULER_WORKERS` at a time, one resource
per model service, the core's CPU and each plugin. Open work is tracked by the backlog
thread from change triggers rather than counted on each pass. Details in
[Pipeline engine](./pipeline-engine).

### Research agent

The agent (`backend/services/agentgraph`) is a LangGraph state machine: a lead model with
tools (`search`, `search_document`, `read_page`, `find_figures`, `document_info`,
`request_analysis`, …), optional subagent swarms, a background *stand* that folds long
histories, a progress ledger, and a verifier that checks every citing sentence against the
page it cites. See [Research agent](./research-agent).

## The flow of a question

```text
 1. browser   POST /api/agent  {question, settings, group}      (SSE stream back)
 2. gate      session? -> Viewer (person, current group, visible projects)
 3. engine    resolve data state: the group's adopted run (or a pinned run / as_if)
 4. agent     lead model round (vLLM, interactive priority)
 5. tool      search -> keyword ladder + vector arms -> RRF fusion -> cross-encoder
              (all masked to the projects the viewer may see)
 6. tool      read_page / search_document -> item_text of the cited items
 7. agent     answer with [Quelle N] markers, streamed as it becomes an answer
 8. verify    a second model checks each citing sentence against its page;
              unsupported sentences are mended in place (answer/patch)
 9. browser   citation click -> POST /api/evidence -> sentences to highlight
              -> GET /api/content/{id} (range reads) -> plugin viewer draws the page
```

Every read in steps 3–6 goes through the holdings clause (`shared.holdings_sql`): projects of
the current group, projects shared into it, and the person's own chat uploads — nothing else.

## Deployment in one paragraph

Production runs on Kubernetes from one Helm chart, `deploy/helm/mpa-corpus`: a gateway,
the backend, one deployment per plugin and per helper, Postgres and an S3-compatible store.
Images are built by a CI workflow from the Dockerfiles in `deploy/`. A deny-all network
policy covers every pod; only the listed paths are open (backend to database, storage,
plugins and the model proxy; each plugin only to the backend; storage to nowhere). Images run
as non-root with a read-only root filesystem and no capabilities. See
[Deployment](./deployment).
