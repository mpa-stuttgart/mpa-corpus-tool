"""Upload: bytes into a project's tree, stored and not analysed."""
from __future__ import annotations

import os

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from backend.data import connect
from backend.i18n import normalize, t
from backend.services.corpus import mirrors
from mpa_corpus import plugins as contract
from mpa_corpus import storage, tree

from ._common import (
    _check_name,
    _file_or_404,
    _nodes,
    _project_or_404,
    _refuse_unless,
    _rights,
    require_project,
    router,
)


# --- upload ------------------------------------------------------------------

def _placement(conn, project_id: int, path_in_project: str,
               content_type: str, size: int, name: str):
    """Who takes this upload, and under which key.

    Two answers, and which one applies is a property of the PROJECT rather
    than of the file:

    * A project bound to a holder keeps its files where that holder keeps
      them — a file uploaded into a mirrored directory lands in the directory,
      beside the ones already listed from it, and comes back on the next
      listing as an ordinary member of the tree. The key is the holder's, made
      by the one function that makes them (`mirrors.ref_prefix`); an upload
      that spelled it differently from a listing would store a file the next
      listing cannot recognise as the one it just wrote.
    * A project that lives here asks `storage.place`, which decides on the
      file's type, size and name — and never on a holder. A holder's keys
      begin with an INSTANCE, a host-owned project names none, so a holder
      that won a placement here would be handed a key it cannot resolve.
      `accepts` in a holder's manifest means "a person may put files into this
      one", which is a question about a binding and not about placement.

    Returns (provider, ref); the provider is None when nobody takes the file,
    which is a legitimate answer (`.exe` goes into the tree and never into the
    platform) and leaves the row without bytes.
    """
    holder = mirrors.holder_of(conn, project_id)
    if holder is not None:
        plugin_id, instance_id = holder
        prefix = mirrors.ref_prefix(conn, project_id, instance_id)
        try:
            provider = storage.get(plugin_id)
        except LookupError as exc:
            # The plugin this project is bound to is not registered — switched
            # off, renamed, or refused at startup. The corpus's own store is
            # NOT a fallback here: the file would land beside a reflection of
            # somebody's directory and vanish from the tree at the next
            # listing, which is worse than not taking it.
            raise HTTPException(502, str(exc)) from exc
        return provider, f"{prefix}/{path_in_project}"
    provider = storage.place(content_type, size, name)
    if provider is not None and provider.id != storage.HOST_PROVIDER \
            and mirrors.is_holder(provider.id):
        provider = storage.get(storage.HOST_PROVIDER)
    if provider is None:
        return None, None
    # The key stays readable and collision-free: project, then the path inside
    # it. A blob store is flat, and two projects both holding `bericht.pdf`
    # must not be one blob.
    return provider, f"p{project_id}/{path_in_project}"


@router.put("/api/projects/{project_id}/files/{path:path}")
async def api_upload_file(project_id: int, path: str, request: Request,
                          lang: str | None = None) -> dict:
    """Put one file into the tree at `path`, creating the folders it names.

    The raw body is the file. `path` is the path INSIDE the project, so an
    upload of `kapitel/anhang/scan.pdf` makes both folders on the way — which is
    what lets a whole directory be dropped onto a project without the client
    ordering the calls.

    Placement is asked, not assumed: `storage.place` names the provider that
    takes a file of this type and size, and a file nobody accepts is stored
    nowhere and recorded as a tree entry with no bytes. That path is unreachable
    today (the built-in provider accepts everything) and is written out anyway,
    because stage 4 makes it the normal case for `.exe` and for files that stay
    on a departmental server."""
    lang = normalize(lang)
    await run_in_threadpool(_may_write, project_id, request, lang)
    segments = [s for s in path.replace("\\", "/").split("/") if s]
    if not segments:
        raise HTTPException(400, t("err.project.bad_name", lang))
    segments = [_check_name(s, lang) for s in segments]
    data = await request.body()
    if not data:
        raise HTTPException(400, t("err.import.empty_body", lang))

    content_type = request.headers.get("content-type") or ""
    content_type = content_type.split(";")[0].strip() or "application/octet-stream"
    # The extension decides where a plugin has declared one, because a browser
    # drag-and-drop, a `curl -T` and a departmental share send three different
    # headers for the same file. Until 2026-08-24 the one extension that could
    # overrule a header was `.pdf`, with the media type it should mean spelled
    # into this route — which made the upload door know one format in a host
    # whose whole point is that it knows none.
    declared = contract.declared_media_type(
        os.path.splitext(segments[-1])[1])
    if declared:
        content_type = declared

    return await run_in_threadpool(store_file, project_id, segments, data,
                                   content_type, lang)


def _may_write(project_id: int, request: Request, lang: str) -> None:
    conn = connect()
    try:
        _project_or_404(conn, project_id, lang)
        require_project(conn, request, project_id, "write", lang)
    finally:
        conn.close()


def store_file(project_id: int, segments: list[str], data: bytes,
               content_type: str, lang: str) -> dict:
    """The upload door behind the route: one file into the tree, its bytes to
    whoever takes them, and the tree node back. The chat's paperclip comes in
    through here too (`backend.services.corpus.uploads`), so an attached file
    is stored exactly as a project upload is — and analysed like one.

    Run off the event loop as a whole. A holder is asked over its socket and
    waited for from a THREAD (`channel.Connection.call`): the answer arrives on
    the event loop, so a call made on the loop waits for a frame the loop
    cannot read, and every upload into a mirrored project would take the full
    call timeout and then fail. The built-in store is a file write and belongs
    off the loop just as much."""
    conn = connect()
    try:
        _project_or_404(conn, project_id, lang)
        rights = _rights(conn, project_id)
        # Asked before the folders on the way are made: a refusal that had
        # already written half a path would leave a mirrored tree with rows for
        # directories the holder does not have.
        _refuse_unless(rights, "upload", lang)
        parent_id = _ensure_folders(conn, project_id, segments[:-1])
        name = segments[-1]
        path_in_project = "/".join(segments)
        if conn.execute("SELECT 1 FROM files WHERE project_id = ?"
                        " AND path_in_project = ?",
                        (project_id, path_in_project)).fetchone():
            raise HTTPException(409, t("err.file.name_taken", lang))

        provider, storage_ref = _placement(conn, project_id, path_in_project,
                                           content_type, len(data), name)
        if provider is not None:
            try:
                provider.put(storage_ref, data)
            except Exception as exc:      # noqa: BLE001
                # A holder that is offline, read-only, or out of room. The tree
                # row is NOT written: a file recorded as `ready` whose bytes
                # nobody has is a row every reader believes and no reader can
                # open.
                raise HTTPException(502, str(exc)) from exc

        file_id = tree.add_file(
            conn, project_id, name=name, content_type=content_type,
            storage_plugin=provider.id if provider else None,
            storage_ref=storage_ref, parent_id=parent_id,
            filename=name, file_size=len(data),
            state="ready" if provider else "missing")
        # The first file of a project becomes its primary, so a project made by
        # one upload opens on something without a second call.
        primary = conn.execute("SELECT primary_file_id FROM projects"
                               " WHERE id = ?", (project_id,)).fetchone()[0]
        if primary is None and content_type != tree.FOLDER:
            tree.set_primary(conn, project_id, file_id)
        conn.commit()
        row = _file_or_404(conn, file_id, lang)
    finally:
        conn.close()
    return _nodes([row], rights)[0]


def _ensure_folders(conn, project_id: int, segments: list[str]) -> int | None:
    """Walk (and create) the folders an upload path names. Returns the id of
    the folder the file itself goes into, or None for the project root."""
    parent_id = None
    path = ""
    for segment in segments:
        path = f"{path}/{segment}" if path else segment
        row = conn.execute(
            "SELECT id, content_type FROM files WHERE project_id = ?"
            " AND path_in_project = ?", (project_id, path)).fetchone()
        if row is None:
            parent_id = tree.add_folder(conn, project_id, segment, parent_id)
        elif row["content_type"] != tree.FOLDER:
            raise HTTPException(409, f"{path} is a file, not a folder")
        else:
            parent_id = row["id"]
    return parent_id
