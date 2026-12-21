"""Blob-storage adapter for the original PDFs -- base interface.

Two backends behind this interface (MPA_BLOB_BACKEND), each in its own file,
selected via build_blobs() in the package __init__:
  local  - one directory, key = relpath (default; = the previous Berichte-PDF/)
  s3     - an S3-compatible object store (rustfs in the deploy), key = relpath

The object store is NEVER exposed directly to the user: uploads and reads run
exclusively over our backend (/api/import, /api/content). No pre-signed URLs. The
S3 client (boto3) is imported lazily only in the s3 path -- local development
stays dependency-light.

key = files.storage_ref (already stored in the index) -- no schema change.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import PurePosixPath
from typing import BinaryIO, Iterable, Iterator


class BlobStore(ABC):
    @abstractmethod
    def read(self, key: str) -> bytes:
        """Whole file as bytes. PDFs are ≤ ~30 MB -- deliberately no streaming."""

    @abstractmethod
    def put(self, key: str, data: bytes) -> None:
        ...

    @abstractmethod
    def exists(self, key: str) -> bool:
        ...

    @abstractmethod
    def iter_keys(self, prefix: str = "") -> Iterable[str]:
        ...

    @abstractmethod
    def delete(self, key: str) -> None:
        ...

    # -- Large objects ------------------------------------------------------
    # For blobs too big to read whole into the process just to hand them to a
    # client (a searchable copy of a large scan, a rendition). Concrete rather
    # than abstract, and implemented over read():
    # a backend that has nothing better still works, it just holds the object
    # in memory the way it always did.

    def put_file(self, key: str, handle: BinaryIO) -> None:
        """Store what `handle` holds, read from its current position. For a
        large object — a searchable copy of a 2 GB scan — that a backend can
        take as a stream; one that cannot reads it whole, as `put` would."""
        self.put(key, handle.read())

    def size(self, key: str) -> int | None:
        """Byte length without transferring the object; None if it is absent."""
        try:
            return len(self.read(key))
        except Exception:   # noqa: BLE001 -- absent is the only answer needed
            return None

    def stream(self, key: str, chunk: int = 1 << 20) -> Iterator[bytes]:
        """The object in chunks, so a download does not size the process to the
        file. Raises like read() when the key is absent."""
        yield self.read(key)

    def iter_sizes(self, prefix: str = "") -> Iterator[tuple[str, int]]:
        """Every key under `prefix` with its byte length — what the usage
        snapshot measures the stored renditions and crops with
        (`backend.data.usage.storage`). A backend that can list sizes in one
        pass (S3's LIST, a directory walk) says so; this one asks per key."""
        for key in self.iter_keys(prefix):
            size = self.size(key)
            if size is not None:
                yield key, size

    def head(self, key: str) -> dict | None:
        """`{"size": int, "revision": str}`, or None when the key is absent.

        The revision is what reconciliation compares (mpa_corpus.reconcile), and
        it is CONTENT-DERIVED on purpose. A timestamp would be free here and
        wrong: restoring a backup, re-syncing a share or touching a directory
        moves every mtime at once, and adopting that as a change would drop the
        derived data of the whole corpus — hours of model work destroyed to
        learn that nothing had changed.

        This default streams the object and hashes it. A backend that can name
        the content for free overrides it (S3: the ETag).
        """
        import hashlib
        digest = hashlib.sha256()
        size = 0
        try:
            for piece in self.stream(key):
                digest.update(piece)
                size += len(piece)
        except Exception:   # noqa: BLE001 -- absent is the only answer needed
            return None
        return {"size": size, "revision": digest.hexdigest()[:32]}


def _norm(key: str) -> str:
    """Unify relpath to POSIX separators (Windows ingest yields '\\'). The key
    is always relative -- leading separators/'..' are removed."""
    p = PurePosixPath(str(key).replace("\\", "/"))
    parts = [t for t in p.parts if t not in ("", "/", "..")]
    return "/".join(parts)
