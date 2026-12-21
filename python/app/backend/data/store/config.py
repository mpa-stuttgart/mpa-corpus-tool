"""Central configuration of the storage seams (DB + blob).

One place for the paths and env switches that used to be scattered across db.py
-- without imports from the rest of the store package, so db_sqlite/blobs/__init__
can freely access here (no cycle).

DB backend:   MPA_DB_BACKEND = sqlite (default) | postgres
              MPA_SQLITE_PATH  (default data/mpa.db)
              MPA_PG_DSN       (postgres only -- follow-up stage)
Blob backend: MPA_BLOB_BACKEND = local (default) | s3
              local: MPA_BLOB_DIR  (default Berichte-PDF/ -- backward compatible)
              s3:    MPA_S3_ENDPOINT / _BUCKET / _ACCESS_KEY / _SECRET_KEY / _REGION
Import:       MPA_IMPORT_TOKEN  (protects the mutating /api/import endpoints)
"""
from __future__ import annotations

import os
from pathlib import Path

# The repository root, where data/ and Berichte-PDF/ live — six levels above
# python/app/backend/data/store/config.py. Those directories stay at the
# root; only the modules moved into python/.
PROJECT_ROOT = Path(__file__).resolve().parents[5]

# --- Database ----------------------------------------------------------------
DB_BACKEND = os.environ.get("MPA_DB_BACKEND", "sqlite").strip().lower()
SQLITE_PATH = Path(os.environ.get("MPA_SQLITE_PATH")
                   or PROJECT_ROOT / "data" / "mpa.db")

PG_DSN = os.environ.get("MPA_PG_DSN", "")

# --- Reference sources (JSON exports from MDB/DOC) ---------------------------
# Storage of the uploaded reference JSONs; in the container point it at the
# data volume (default = repo layout data/quellen).
QUELLEN_DIR = Path(os.environ.get("MPA_QUELLEN_DIR")
                   or PROJECT_ROOT / "data" / "quellen")

# --- Blob storage ------------------------------------------------------------
BLOB_BACKEND = os.environ.get("MPA_BLOB_BACKEND", "local").strip().lower()
# Default = the previous Berichte-PDF directory: an existing local deploy runs
# on without reconfiguration.
BLOB_DIR = Path(os.environ.get("MPA_BLOB_DIR") or PROJECT_ROOT / "Berichte-PDF")
S3_ENDPOINT = os.environ.get("MPA_S3_ENDPOINT", "")
S3_BUCKET = os.environ.get("MPA_S3_BUCKET", "mpa-corpus")
S3_ACCESS_KEY = os.environ.get("MPA_S3_ACCESS_KEY", "")
S3_SECRET_KEY = os.environ.get("MPA_S3_SECRET_KEY", "")
S3_REGION = os.environ.get("MPA_S3_REGION", "us-east-1")

# Display name of the report holdings for error messages (formerly BERICHTE_DIR).
BERICHTE_DIR = BLOB_DIR

# --- Import ------------------------------------------------------------------
IMPORT_TOKEN = os.environ.get("MPA_IMPORT_TOKEN", "")
