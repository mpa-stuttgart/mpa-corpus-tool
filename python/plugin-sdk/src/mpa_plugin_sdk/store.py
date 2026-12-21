"""The storage half of a plugin: holding bytes for the platform.

Whether and where a file is stored is a plugin DECISION, and this is where a
plugin makes it. It declares what it accepts — content types, size bounds, path
patterns, a priority — and the host routes new files by that declaration
WITHOUT asking, which is what makes "PDFs under 50 MB live in the platform,
`.exe` never does" a line of configuration rather than a code path.

The declaration is the default and a `POST /placement` hook is the exception,
for a policy that genuinely cannot be written down. A policy you can read beats
a policy you have to ask about — and a plugin that is momentarily down declines
by default rather than blocking an upload.

`DirectoryStore` is the common case in twenty lines. Anything else — an object
store, a database, a departmental file server the platform only references — is
a `Store` with four methods.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Iterator, Protocol


class Store(Protocol):
    """Where a storage plugin actually keeps things."""

    def write(self, ref: str, data: bytes) -> None: ...

    def read(self, ref: str, chunk: int = 1 << 20) -> Iterator[bytes]:
        """Streamed. A 1.5 GB report has to pass through without becoming a
        1.5 GB string on the way."""

    def head(self, ref: str) -> dict | None:
        """`{"size": int, "revision": str}` or None when it is not there.

        The REVISION is what makes reconciliation cheap: the host asks for it
        periodically and only re-derives when it moved. Anything stable per
        content will do — an mtime, an ETag, a hash."""

    def delete(self, ref: str) -> None: ...


class DirectoryStore:
    """One directory, `ref` as the path below it.

    Refuses a ref that would climb out of the root. That is not paranoia about
    the host: a ref reaches here having been through a name check, a database
    and a URL, and the one place that turns it into a filesystem path is the
    place that has to be sure."""

    def __init__(self, root: str | os.PathLike) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, ref: str) -> Path:
        target = (self.root / ref).resolve()
        if target != self.root and self.root not in target.parents:
            raise ValueError(f"ref {ref!r} points outside the store")
        return target

    def write(self, ref: str, data: bytes) -> None:
        path = self._path(ref)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Written beside and moved into place: a reader that arrives mid-write
        # must not see half a file, and a crash must not leave one.
        staging = path.with_name(path.name + ".part")
        staging.write_bytes(data)
        staging.replace(path)

    def read(self, ref: str, chunk: int = 1 << 20) -> Iterator[bytes]:
        with self._path(ref).open("rb") as handle:
            while True:
                piece = handle.read(chunk)
                if not piece:
                    return
                yield piece

    def head(self, ref: str) -> dict | None:
        try:
            path = self._path(ref)
            stat = path.stat()
        except (OSError, ValueError):
            return None
        # Content-derived, not mtime-derived: a file copied back into place
        # unchanged must not read as a new revision and re-derive the corpus.
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for piece in iter(lambda: handle.read(1 << 20), b""):
                digest.update(piece)
        return {"size": stat.st_size, "revision": digest.hexdigest()[:32]}

    def delete(self, ref: str) -> None:
        try:
            self._path(ref).unlink()
        except (FileNotFoundError, ValueError):
            pass
