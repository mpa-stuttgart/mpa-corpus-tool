"""Local backend of the blob storage (MPA_BLOB_BACKEND=local).

One directory, key = relpath below root (default: Berichte-PDF/). No extra
dependency needed -- local development stays lean.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import BinaryIO, Iterable, Iterator

from .base import BlobStore, _norm


class LocalBlobStore(BlobStore):
    """Directory backend. key = relpath below root."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        return self.root / _norm(key)

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def put(self, key: str, data: bytes) -> None:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def put_file(self, key: str, handle: BinaryIO) -> None:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as out:
            shutil.copyfileobj(handle, out, 1 << 20)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def iter_keys(self, prefix: str = "") -> Iterable[str]:
        base = self.root / _norm(prefix) if prefix else self.root
        root = base if base.is_dir() else self.root
        for p in sorted(root.rglob("*")):
            if p.is_file():
                yield p.relative_to(self.root).as_posix()

    def iter_sizes(self, prefix: str = "") -> Iterator[tuple[str, int]]:
        base = self.root / _norm(prefix) if prefix else self.root
        root = base if base.is_dir() else self.root
        for p in root.rglob("*"):
            if p.is_file():
                yield p.relative_to(self.root).as_posix(), p.stat().st_size

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def size(self, key: str) -> int | None:
        p = self._path(key)
        return p.stat().st_size if p.is_file() else None

    def stream(self, key: str, chunk: int = 1 << 20) -> Iterator[bytes]:
        with self._path(key).open("rb") as fh:
            while True:
                block = fh.read(chunk)
                if not block:
                    return
                yield block

    def stream_range(self, key: str, start: int, length: int,
                     chunk: int = 1 << 20) -> Iterator[bytes]:
        """`length` bytes from `start`, by seeking rather than reading past."""
        with self._path(key).open("rb") as fh:
            fh.seek(start)
            left = length
            while left > 0:
                block = fh.read(min(chunk, left))
                if not block:
                    return
                left -= len(block)
                yield block
