"""Storage seam: DB backend + blob storage each behind one selection.

- connect()   -> DB connection by MPA_DB_BACKEND (sqlite default; postgres
                 is the follow-up stage, see db_postgres/search.adapters.postgres)
- get_blobs() -> process singleton of the BlobStore by MPA_BLOB_BACKEND

db.py re-exports connect + the path/vocabulary constants so all callers use
`from backend.data import connect`.
"""
from __future__ import annotations

from . import config
from .blobs import BlobStore, build_blobs

# Constants that db.py passes on (backward compatibility of the callers).
from .config import (  # noqa: F401
    BERICHTE_DIR, PROJECT_ROOT, QUELLEN_DIR)
from .db_sqlite import (  # noqa: F401
    DB_PATH, SCHEMA)

DB_BACKEND = config.DB_BACKEND


def backend_name() -> str:
    """Active DB backend ('sqlite' | 'postgres'). backend.data.search selects
    the search adapter over it (search.adapters.sqlite|postgres), because FTS5
    and pg_textsearch need different queries."""
    return DB_BACKEND


def connect(db_path=None):
    """DB connection of the active backend. db_path/dsn applies only to the
    respective backend (tests/CLI with a differing file resp. DSN)."""
    if DB_BACKEND == "sqlite":
        from .db_sqlite import connect as _connect
        return _connect(db_path)
    if DB_BACKEND == "postgres":
        from .db_postgres import connect as _connect
        return _connect(db_path)
    raise RuntimeError(f"Unbekanntes MPA_DB_BACKEND: {DB_BACKEND!r} "
                       "(erlaubt: sqlite | postgres)")


_blobs: BlobStore | None = None


def get_blobs() -> BlobStore:
    """BlobStore as a process singleton (S3 client is built only once)."""
    global _blobs
    if _blobs is None:
        _blobs = build_blobs()
    return _blobs
