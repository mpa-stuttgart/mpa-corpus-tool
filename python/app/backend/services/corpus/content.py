"""Resolving a file id to the bytes behind it — once, for every door.

There is ONE door to a byte: `GET /api/content/{id}`, whether the caller is the
browser, a first-party plugin or a third party's. What it decides is *access to
a confidential corpus*, and the surest way to keep that decision honest is to
leave it nowhere to be copied to. A plugin that could be handed bytes some
shorter way would be a plugin reading files this resolver might have refused,
and nobody would find out from the outside.

So the deciding lives here and the route only turns a `ContentError` into a
status code.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from mpa_corpus import renditions, storage, tree

#: The provider that holds a rendition's bytes. A rendition is derived HERE,
#: by a step of this platform, and lands in this platform's own store — see
#: `PUT /api/content/{id}/rendition/{kind}`, which is the only way in.
#:
#: The engine's constant and not a second spelling of the same word: this
#: module and `tree` both write the value into rows, and a corpus whose two
#: writers disagree about what the host's own store is called is a corpus whose
#: bytes nobody can find.
BUILTIN = storage.HOST_PROVIDER


class ContentError(Exception):
    """A file that cannot be served, with the reason as a code the caller maps
    to whatever its medium says: `unknown`, `not_stored`, `version`."""

    def __init__(self, code: str, **detail) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Resolved:
    """A file, and who holds its bytes."""
    file_id: int
    provider: object
    ref: str
    media: str
    name: str
    size: int | None
    version: int
    #: What else names these bytes: the holder's own revision and when they
    #: last moved, empty where nobody said (`ETag` of the content door).
    revision: str = ""
    #: Which RENDITION these bytes are, empty for the file itself.
    #:
    #: Always answered, never assumed. A caller that asked for `searchable` and
    #: got the original back must be able to tell — a viewer that believes it
    #: is showing an OCR'd scan will offer a search that silently finds
    #: nothing, and a person will conclude the corpus is empty rather than that
    #: this one file was never read.
    rendition: str = ""


def resolve(conn, file_id: int, version: int | None = None,
            rendition: str = "") -> Resolved:
    """Which provider holds this file, refusing what must not be answered.

    A folder and a file the platform only references are both `not_stored` —
    legitimate states, and not something to fake bytes for. A `version` that is
    not the current one is refused rather than answered with the current bytes:
    the version is part of what a citation names, and quietly serving a
    different generation under it answers a question nobody asked.

    `rendition` asks for the file said AGAIN, in the form a step made of it —
    the searchable copy of a scan, the PDF preview of a format the browser
    cannot draw (`mpa_corpus.renditions`). It resolves through here and not
    through a door of its own for the reason this module exists: the decision
    about who may read a confidential corpus is the same decision whichever
    form of the bytes is asked for, and a second door is a second place for it
    to be made differently.

    A rendition that does not exist is answered with the FILE, and the result
    says so (`Resolved.rendition` is then empty). That is the behaviour
    the retired `/api/pdf` had for the one rendition the platform used to know: a scan
    nobody has OCR'd yet still shows, unsearchable, rather than 404ing in a
    viewer. What is new is that the caller is told which it got."""
    row = conn.execute(
        "SELECT id, storage_plugin, storage_ref, content_version, content_type,"
        " name, file_size, content_revision, content_changed_at"
        " FROM files WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        raise ContentError("unknown", file_id=file_id)
    if row["content_type"] == tree.FOLDER or not row["storage_plugin"] \
            or not row["storage_ref"]:
        raise ContentError("not_stored", file_id=file_id)
    current = int(row["content_version"])
    if version is not None and int(version) != current:
        raise ContentError("version", asked=int(version), have=current)
    provider = storage.get(row["storage_plugin"])
    found = Resolved(
        file_id=int(row["id"]),
        provider=provider,
        ref=row["storage_ref"],
        media=row["content_type"] or "application/octet-stream",
        name=row["name"],
        size=row["file_size"] if row["file_size"] is not None
        else _stored_size(provider, row["storage_ref"]),
        version=current,
        revision=f"{row['content_revision'] or ''}"
                 f"@{row['content_changed_at'] or ''}",
    )
    return _as_rendition(conn, found, rendition) if rendition else found


def _stored_size(provider, ref: str) -> int | None:
    """The size the holder says, for a row that recorded none: without it a
    file is served without ranges, and a large one cut on the way could only
    be read again from its first byte."""
    if not hasattr(provider, "size"):
        return None
    try:
        return provider.size(ref)
    except Exception:       # noqa: BLE001 -- a size is a courtesy, not a read
        return None


def _as_rendition(conn, found: Resolved, kind: str) -> Resolved:
    """The live rendition of this kind over the file it belongs to.

    The bytes of a rendition are in the platform's own store — they were put
    there by `PUT /api/content/{id}/rendition/{kind}`, whoever derived them —
    so the provider is the built-in one and not whichever holder keeps the
    original. A file on a colleague's machine has its searchable copy here.
    """
    live = renditions.live(conn, found.file_id, kind,
                          file_version=found.version)
    if live is None:
        return found
    provider = storage.get(BUILTIN)
    size = provider.size(live["blob_ref"]) if hasattr(provider, "size") else None
    return replace(
        found,
        provider=provider,
        ref=live["blob_ref"],
        media=live["media_type"] or found.media,
        size=size,
        rendition=kind,
    )
