"""Facade of the data layer -- one import point for the storage seam.

The actual logic lives in the package `backend.data.store`:
  - store.db_sqlite  -- SQLite backend (schema, connect)
  - store.db_postgres -- Postgres backend (pg_textsearch for the full text)
  - store.blobs      -- blob-storage adapter (base | local | s3/rustfs)
  - store.config     -- env switches and paths

This module passes on the names used by the service and controller layers, so
`from backend.data import connect` / `BERICHTE_DIR` / `SCHEMA`
suffices. connect() follows the active backend (MPA_DB_BACKEND).
The search lives beside it in `backend.data.search`, the query log in
`backend.data.query_log`, the embeddings in `backend.data.embeddings`.
"""
from __future__ import annotations

from .store import (  # noqa: F401
    BERICHTE_DIR, DB_PATH, PROJECT_ROOT, QUELLEN_DIR, SCHEMA,
    backend_name, connect, get_blobs)


def ensure_schema() -> None:
    """Bring the schema up at process start (in a release: every backend start).

    Called from the FastAPI lifespan so a freshly started container has its
    tables before it serves requests. Idempotent: the whole schema is
    `CREATE ... IF NOT EXISTS`, laid by the first connect of the active backend.

    There was a go-forward migration chain beside this once, sixty of them,
    driven by yoyo. It went empty with the deployment reset and stayed empty:
    every one carried a database from a shape that exists nowhere any more.
    A schema change goes into the three places that lay one
    (`db_sqlite.SCHEMA`, `db_postgres.PG_SCHEMA`,
    `mpa_corpus/store/schema_sqlite.sql`); a chain comes back the day there is
    a deployed database to carry forward instead of build.
    """
    import logging

    log = logging.getLogger("backend.data.schema")
    connect().close()
    log.info("startup schema ensured (%s)", backend_name())


def ensure_pipelines(log=None) -> None:
    """Draw the default pipeline on an instance that has none.

    A STEP OF ITS OWN, and deliberately not the tail of the schema step: the
    seed graph asks the plugin registry who divides which kind of file, so it
    has to happen AFTER the plugins are loaded — and the schema has to happen
    before them, because the registry is written into a table the schema
    creates. Called from the lifespan after
    backend.services.corpus.load_plugins().

    It was the last line of ensure_schema() once, and that produced
    an instance where everything ran and nothing worked: the graph was seeded
    with no divider and no analysis, once and for good, and nothing downstream
    could notice.

    Loud but not fatal. Runs before the analysis worker starts, so its first
    pass cannot race the rows.
    """
    import logging

    from mpa_corpus import graph
    log = log or logging.getLogger("backend.data.schema")
    try:
        graph.ensure_seeded()
    except Exception:      # noqa: BLE001 -- never keep the app from starting
        log.exception("the default pipeline could not be seeded — the tool "
                      "will answer, but nothing will be analysed")
