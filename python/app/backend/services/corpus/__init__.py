"""This tool as a host of the corpus engine.

`mpa_corpus` computes the analysis; it owns no database, no blob store, no
model endpoint. This package is the other side of that seam: it assembles the
objects the engine asks for out of what this application already has, and hands
them over once at process start.

    from backend.services import corpus
    corpus.configure()

After that every engine module — the node catalogue, the scheduler, the
executors — works against this deployment: its Postgres or its SQLite, its
rustfs or its local directory, its orchestrator proxy, its MLflow, its
`app_settings` table.

Two switches stay this tool's, because they are deployment decisions and not
the engine's: MPA_ANALYSIS_WORKER says whether this process may schedule (see
`EngineConfig.scheduler_enabled` — exactly one process in a deployment may),
and the model/tesseract/parser addresses come from the environment here and
travel over as configuration rather than being read inside the package.
MPA_RECONCILE rides beside the first: it says whether this process may adopt a
changed file, which is the one background write that DELETES derived data.
"""
from __future__ import annotations

import json
import os

from mpa_corpus import runtime
from mpa_corpus.config import EngineConfig
from mpa_corpus.store import SqlStore

from backend import tracing
from backend.data import QUELLEN_DIR, access, app_settings, connect, get_blobs
from backend.data.store import config as store_config
from backend.data.usage import slices as usage_slices
from backend.services.corpus import plugins as plugin_host
from backend.services.corpus.models import Embedder, OllamaChat


def _flag(name: str, default: str = "1") -> bool:
    return os.environ.get(name, default).strip().lower() \
        not in ("0", "false", "no", "off")


def engine_config() -> EngineConfig:
    """The deployment's facts, read from this tool's environment.

    Defaults are the values the analysis has been running with, so a bare
    installation behaves exactly as before."""
    return EngineConfig(
        meta_num_ctx=int(os.environ.get("MPA_META_NUM_CTX", "16384")),
        embed_model=os.environ.get("MPA_EMBED_MODEL", "qwen3-embedding:4b"),
        embed_num_ctx=int(os.environ.get("MPA_EMBED_NUM_CTX", "8192")),
        scheduler_enabled=_flag("MPA_ANALYSIS_WORKER"),
        scheduler_workers=max(1, int(os.environ.get("MPA_SCHEDULER_WORKERS", "1"))),
        scheduler_cpu_slots=max(1, int(os.environ.get("MPA_SCHEDULER_CPU_SLOTS", "1"))),
        scheduler_step_slices=max(1, int(os.environ.get("MPA_SCHEDULER_STEP_SLICES", "1"))),
        backlog_sweep_threads=max(1, int(os.environ.get("MPA_BACKLOG_SWEEP_THREADS", "2"))),
        scheduler_models=tuple(x.strip() for x in os.environ.get(
            "MPA_SCHEDULER_MODELS", "").split(",") if x.strip()),
        scheduler_resource_groups=tuple((str(k), str(v)) for k, v in json.loads(
            os.environ.get("MPA_SCHEDULER_RESOURCE_GROUPS", "{}")).items() if v),
        scheduler_service_slices=tuple((str(k), max(1, int(v))) for k, v in json.loads(
            os.environ.get("MPA_SCHEDULER_SERVICE_SLICES", "{}")).items()),
        scheduler_fairness_s=max(0, float(os.environ.get('MPA_SCHEDULER_FAIRNESS_SECONDS', '0'))),
        bulk_count_kinds=tuple(x.strip() for x in os.environ.get(
            'MPA_BULK_COUNT_KINDS', '').split(',') if x.strip()),
        priority_file_ids=tuple(int(x) for x in os.environ.get(
            "MPA_PRIORITY_FILE_IDS", "").split(",") if x.strip()),
        step_parallelism=tuple((k, max(1, int(v))) for k, v in json.loads(
            os.environ.get("MPA_STEP_PARALLELISM", "{}")).items()),
        step_batch_sizes=tuple((k, max(1, min(4096, int(v)))) for k, v in json.loads(
            os.environ.get("MPA_STEP_BATCH_SIZES", "{}")).items()),
        step_priorities=tuple((k, float(v)) for k, v in json.loads(
            os.environ.get("MPA_STEP_PRIORITIES", "{}")).items()),
        embedding_batch_size=max(1, int(os.environ.get("MPA_EMBED_BATCH_SIZE", "16"))),
        embedding_prefetch=max(1, min(16, int(os.environ.get("MPA_EMBED_PREFETCH", "1")))),
        reconcile_enabled=_flag("MPA_RECONCILE"),
        reconcile_batch=int(os.environ.get("MPA_RECONCILE_BATCH", "25")),
        reconcile_interval_s=int(os.environ.get("MPA_RECONCILE_INTERVAL", "300")),
    )


def build() -> runtime.Runtime:
    """The engine's host, assembled out of this application.

    The store hands out connections but brings no schema of its own: this
    tool lays the corpus tables itself (`db_sqlite.SCHEMA` / `PG_SCHEMA`), and
    two owners of one schema is exactly the failure this arrangement exists to
    avoid."""
    return runtime.Runtime(
        store=SqlStore(connect, dialect=store_config.DB_BACKEND),
        blobs=get_blobs(),
        chat=OllamaChat(),
        embed=Embedder(),
        settings=app_settings,
        plugin_transport=plugin_host.transport(),
        tracer=tracing,
        config=engine_config(),
        sources_dir=QUELLEN_DIR,
        # A group analyses its own holdings (`mpa_corpus.domains`).
        domain_scope=access.domain_scope,
        # ... and its pipeline prompts may say what they are (`{holdings}`).
        holdings=_holdings_of_domain,
        # ... and its search rings spell its vocabulary values
        # (`mpa_corpus.vocabulary`).
        rings=_rings_of_domain,
        # ... and what each slice spent is a group's (`backend.data.usage`).
        usage=usage_slices.PORT,
        # ... and a copy of a file shares an answer only within its group
        # (`mpa_corpus.copies`): one group must not learn from a step that
        # finished at once which files another group holds.
        owner=lambda alias: f"{alias}.group_id",
    )


def _holdings_of_domain(domain: int | None) -> str:
    """`{holdings}` in a pipeline prompt: the description of the group a
    domain belongs to, the installation's for domain None
    (`research_prompts.pipeline_sentence`)."""
    from backend.services.agentgraph import research_prompts
    return research_prompts.pipeline_sentence(
        access.group_of_domain(None, domain))


def _rings_of_domain(conn, domain: int | None) -> list[dict]:
    """The search rings a domain's queries read: its group's own, else the
    installation's, else the shipped ones (`backend.data.search.rings`)."""
    from backend.data.search import rings
    return rings.read(conn, access.group_of_domain(conn, domain))["rings"]


def configure() -> None:
    """Install the host. Called once at process start, before anything reaches
    into the engine."""
    runtime.configure(build())


def load_plugins() -> dict[str, str]:
    """Bring the deployment's plugins up, after the engine has its host.

    Separate from `configure()` because it needs a database connection and
    because it can take as long as somebody else's service does to answer.
    Never raises: every outcome is a recorded state with a reason, and a start
    that died because a plugin was restarting would make this tool exactly as
    available as its least available plugin."""
    from backend.data import connect
    from backend.services.corpus import plugins

    conn = connect()
    try:
        return plugins.load(conn)
    finally:
        conn.close()
