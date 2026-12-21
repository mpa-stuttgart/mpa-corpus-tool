"""HTTP API (only /api/*). Processing fully local (GDPR line); nothing leaves
the house (2026-10-14: no external models, no web search).

Controller layer: builds the FastAPI app and wires in the routers separated by
domain (routes/*). The route logic lives there, shared building blocks in
deps.py, the Ollama status helpers in ollama_status.py, the request models in
models.py.

Since the deploy rebuild the gateway container (web) serves the static UI —
this backend no longer serves any HTML/JS/image files. The original PDFs come
from the BlobStore (MPA_BLOB_BACKEND: local directory in dev, S3/rustfs in the
deploy), no longer from a mounted directory.

Start (dev, watch):
  uvicorn backend.api:app --reload --reload-dir backend --host 127.0.0.1 --port 8040
  (more convenient: uv run serve)
Endpoints:
  PUT  /api/import/document/{relpath}   upload a PDF, blob only (token) — the
                                        internal worker indexes and analyses it
  PUT  /api/import/reference/{name}     upload reference JSON (token)
  POST /api/import/reference-reload     reload register/vocabulary (token)
  POST /api/agent       agentic research, followup flow via session_id
  GET  /api/speech      whether dictation is configured
  POST /api/feedback    a note from the rail's feedback dialog, with where it
                        was written (the global admin reads them under
                        /api/admin/feedback)
  POST /api/transcribe  one recording (16-kHz mono WAV) into its words, in-house
  POST /api/auth/register|login|logout   optional session sign-in (HttpOnly cookie)
  GET  /api/auth/me     current user (401 when signed out)
  PUT  /api/auth/password   change the current user's password
  (sign-in is optional — the tool works without an account; see
   backend.services.auth for hashing/session details and the MPA_AUTH_* env)
  (lang: de | en-US on /api/agent and as ?lang= on the GET
   routes drives prompts, chat language, tool texts and error messages via
   backend.i18n; the agent session keeps the language chosen at its start.)
  GET  /api/search      ?q=...&limit=20&order=relevance&material_group=Al,Cu...
                        BM25 search or metadata listing (no LLM). Without q AND
                        without filter it lists the whole corpus. order =
                        relevance|date|name|length (relevance search-only, list
                        default date). Cursor pagination via ?cursor=... (the
                        opaque next_cursor of the previous response — carries the
                        resolved query incl. computed variants). doc_type/
                        material_group/standard comma-separated = multi-select (OR)
  GET  /api/filters     available filter values with document counters
  GET  /api/doc         ?file=... — document info (path, page count, metadata)
                        Default = searchable variant (OCR'd text layer for the
                        old scans, original otherwise); original=1 = untouched
                        original (download / open in new tab). No baked-in
                        highlighting — the frontend marks terms itself.
  GET  /api/figure/{id} figure/table crop (knowledge-graph node) for inline chat
  GET  /api/configs     the data states a research can retrieve against (the
                        runs of the pipelines and which one is adopted)
  GET  /api/health      liveness (gateway/compose/k8s probe)
  GET  /api/models      chat models of the cluster Ollama (cold-start-proof)
  (the corpus as projects — a project is a multi-level file tree, reading is
   open, every write is admin-only:)
  (what a plugin contributes to the browser — proxied so the page keeps one
   origin, one credential and one cache; see routes/plugins.py:)
  GET    /api/plugins                   enabled plugins: module, ui_sdk, file
                                        types with sanitized icons
  GET    /api/plugins/{id}/ui.js        that plugin's browser module
  GET    /api/plugins/{id}/ui.css       its stylesheet, if it declares one
  GET    /api/items/{type}/{id}/media   a rendering of one item, drawn on
                                        demand by the plugin whose type it is
                                        (a page image, a crop) — nothing is
                                        stored, and the address carries the
                                        file generation the item belongs to
  GET    /api/content/{id}              a file's bytes, from whoever stores them —
                                        the ONE way to a byte, for the browser
                                        and for a plugin alike; ranged
  GET    /api/projects                  list projects + how many files each holds
  POST   /api/projects                  create one
  GET    /api/projects/{id}             the project and its whole tree
  PATCH  /api/projects/{id}             rename, redescribe, set the primary file
  DELETE /api/projects/{id}             the project and everything in it
  POST   /api/projects/{id}/folders     one folder
  PUT    /api/projects/{id}/files/{path}  upload into the tree at `path`,
                                        creating the folders it names
  PATCH  /api/files/{id}                move and/or rename, subtree follows
  DELETE /api/files/{id}                one file with its derived data; a
                                        non-empty folder is refused
  GET    /api/admin/documents           list documents + per-stage status
  GET    /api/files/{id}/hierarchy          how a file was divided, with text + vectors
  DELETE /api/admin/documents/{id}      remove a document + its derived data
  GET/PUT /api/admin/analysis-settings  models_paused — the one brake that
                                        belongs to no pipeline
  GET    /api/admin/analysis-status     worker state + pending-work counts
  GET    /api/admin/analysis-stream     same state as SSE, pushed on change
                                        (server-throttled to 1/s, shared snapshot)
  GET    /api/admin/users               list accounts
  PUT/DELETE /api/admin/users/{id}      grant/revoke admin, delete an account
  (the document upload PUT /api/import/document also accepts an admin session,
   not only the import token — the admin Documents page uploads via the cookie)

The joining-technology configurator (/konfigurator, /api/konfigurator/*) was
removed 2026-07-10 on department feedback — the focus is research.

Every search/question request is logged in query_log (data/query_log.py) — the
data basis of the retrieval evaluation, not user tracking.
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend.api.routes import (admin_users, agent, analysis, auth,
                                chat_history, comparisons, configs, content,
                                feedback, groups,
                                documents, evals, evidence,
                                connect, import_, methods, models, pipelines,
                                plugins, projects, search, attachments,
                                transcribe, usage)
from backend.data import ensure_pipelines, ensure_schema

_log = logging.getLogger("backend.api")


#: The logger trees whose lines this process prints: its own, and the
#: pipeline engine's, which runs inside it (the scheduler, every step, a
#: plugin slice's notes about itself).
LOGGED_TREES = ("backend", "mpa_corpus")


def _log_level() -> int:
    """`MPA_LOG_LEVEL` (a level name, default INFO); an unknown name is INFO
    rather than a process that does not start over its log."""
    name = (os.environ.get("MPA_LOG_LEVEL") or "INFO").strip().upper()
    level = logging.getLevelName(name)
    return level if isinstance(level, int) else logging.INFO


def _log_backend_info() -> None:
    """Let the INFO lines of this process reach the server log.

    uvicorn configures its own loggers and nothing else, so a line from
    `backend.*` went to Python's last-resort handler, which prints warnings
    and drops everything below: the comparison's time per answer, the catalog
    worker's time per item, the swarm's decisions — written to be read, and
    never seen. A handler of its own on each tree (propagating, so a test's
    capture still sees it), unless something configured one already.

    The engine's tree is one of them since 2026-12-17. It had none, so a
    plugin slice's progress notes (`executors.remote._note`, INFO) were
    produced, kept the slice alive and were dropped at the last step, while
    the scheduler's warnings beside them got through: the log looked as if
    the notes never came."""
    level = _log_level()
    for name in LOGGED_TREES:
        tree = logging.getLogger(name)
        if tree.handlers:
            continue
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:  %(name)s: %(message)s"))
        tree.addHandler(handler)
        tree.setLevel(level)


_log_backend_info()


def _bootstrap_groups() -> None:
    """The access groups (no default group since 2026-11-13): a retired
    default group becomes an ordinary one, and a fresh instance gets its first
    group. BEFORE the default admin, so "fresh" still means "no account yet"
    and that admin becomes the first group's admin
    (`auth._first_into_first_group`)."""
    from backend.data import access, connect
    from backend.i18n import DEFAULT, t
    conn = connect()
    try:
        access.ensure_groups(conn, t("groups.first_name", DEFAULT))
    finally:
        conn.close()


def _load_plugins(corpus) -> None:
    """The deployment's plugins, BEFORE the scheduler: a plugin contributes
    node kinds, and a scheduler that started first would look at a pipeline
    whose steps it does not know yet and find nothing to do. Never raises —
    every outcome is a recorded state with a reason."""
    states = corpus.load_plugins()
    if states:
        _log.info("plugins: %s", ", ".join(f"{k}={v}"
                                           for k, v in sorted(states.items())))


def _warm_vectors() -> None:
    """Pre-load the vector matrices in the background: the first dense search
    or vector view after a restart must not pay the cold read."""
    import threading

    from backend.data import embeddings
    threading.Thread(target=embeddings.warm_matrices,
                     name="vector-warmup", daemon=True).start()


def _carry_on(step, what: str) -> None:
    """Run one start-up step; a failure is logged and the start goes on."""
    try:
        step()
    except Exception:   # noqa: BLE001 -- a hiccup must not crash the start
        _log.exception("%s failed — carrying on anyway", what)


#: Threads for the API's synchronous routes (`MPA_API_THREADS`). Starlette's
#: default is 40 and nothing raised it: at 99 slices every plugin's call to a
#: host door queued for those forty while the fleet idled (2026-12-18). Each
#: may hold a Postgres connection while it runs, so the chart's
#: `postgres.maxConnections` has to carry this beside the scheduler's slices.
API_THREADS = int(os.environ.get("MPA_API_THREADS") or 128)


def _widen_the_thread_pool() -> None:
    import anyio.to_thread

    anyio.to_thread.current_default_thread_limiter().total_tokens = API_THREADS


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Process start: hand the analysis engine its host, ensure the schema
    (compose/k8s), then start the internal workers — the analysis scheduler
    and the comparison lab's worker. Both are shut down cleanly."""
    from mpa_corpus import scheduler as analysis_worker

    from backend.services import auth, corpus, eval_worker

    # First of all, and before any engine module is touched: the pipeline is a
    # package (mpa_corpus) and knows nothing about this deployment until it is
    # told. Everything after this line — the schema, the scheduler, an executor
    # in a worker thread — depends on it having happened.
    corpus.configure()
    _widen_the_thread_pool()
    _carry_on(ensure_schema, "the startup schema")
    _carry_on(_bootstrap_groups, "access groups bootstrap")
    # Create the default admin from MPA_AUTH_ADMIN_* (idempotent, a no-op
    # without a password or when the account already exists). After the
    # schema, so the users table is definitely there.
    _carry_on(auth.ensure_default_admin, "default-admin bootstrap")
    # Whether new accounts in no group are announced by mail, and if asked to
    # but not configured, why not (services/mail.py).
    from backend.services import mail
    mail.report_configuration()
    _carry_on(lambda: _load_plugins(corpus), "plugin load")
    # AFTER the plugins and before the scheduler: the seed graph asks the
    # registry who divides which kind of file — seeded before the plugins are
    # known, it has no divider and no analysis, for good.
    _carry_on(ensure_pipelines, "pipeline seeding")
    _carry_on(analysis_worker.start, "analysis worker start")
    # What a group uses: the flusher of tokens and slices, and in the process
    # that schedules the daily snapshot of what each group holds.
    from backend.data.usage import flush as usage_flush
    _carry_on(lambda: usage_flush.start(
        scheduling=corpus.engine_config().scheduler_enabled), "usage flusher")
    _carry_on(_warm_vectors, "vector warm-up start")
    # The comparison-lab worker: answers catalog runs with full agent turns
    # overnight, then judges them (MPA_EVAL_WORKER=0 disables).
    _carry_on(eval_worker.start, "eval worker start")
    try:
        yield
    finally:
        analysis_worker.stop()
        eval_worker.stop()
        usage_flush.stop()


app = FastAPI(title="MPA-Corpus", docs_url="/api/docs",
              openapi_url="/api/openapi.json", lifespan=lifespan)

# Every /api request is somebody's (2026-10-14): the gate refuses what is not
# open and says who is asking for the rest (`backend.api.gate`).
from backend.api.gate import LoginGate  # noqa: E402

app.add_middleware(LoginGate)

for _mod in (models, agent, attachments, transcribe, search, import_, auth,
             chat_history,
             comparisons, admin_users, configs, documents, analysis, pipelines,
             evals, evidence, feedback, methods,
             projects, groups, usage, content, plugins, connect):
    app.include_router(_mod.router)
