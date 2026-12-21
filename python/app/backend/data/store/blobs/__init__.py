"""Blob-storage seam: base interface + local/s3 backends behind one selection
(MPA_BLOB_BACKEND). The backend-specific logic lives each in its own file
(base/local/s3) -- no adapter code leaks into other modules.

  build_blobs()  -> BlobStore of the active backend
  BlobStore      -> base interface (importer.py types against it)
"""
from __future__ import annotations

from .base import BlobStore, _norm  # noqa: F401
from .local import LocalBlobStore
from .s3 import S3BlobStore


def build_blobs() -> BlobStore:
    """Build the BlobStore by MPA_BLOB_BACKEND."""
    from .. import config

    if config.BLOB_BACKEND == "s3":
        if not config.S3_ENDPOINT:
            raise RuntimeError("MPA_BLOB_BACKEND=s3, aber MPA_S3_ENDPOINT fehlt")
        return S3BlobStore(config.S3_ENDPOINT, config.S3_BUCKET,
                           config.S3_ACCESS_KEY, config.S3_SECRET_KEY,
                           config.S3_REGION)
    if config.BLOB_BACKEND == "local":
        return LocalBlobStore(config.BLOB_DIR)
    raise RuntimeError(f"Unbekanntes MPA_BLOB_BACKEND: {config.BLOB_BACKEND!r} "
                       "(erlaubt: local | s3)")
