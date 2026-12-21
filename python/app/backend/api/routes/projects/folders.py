"""The tree: folders, a file's parts and local copies, moving, renaming and
deleting a file."""
from __future__ import annotations

from fastapi import HTTPException, Request
from pydantic import BaseModel

from backend.api.deps import readable_or_404
from backend.data import connect, get_blobs
from backend.i18n import normalize, t
from backend.services.corpus import channel, mirrors
from backend.services.corpus import files as corpus_files
from mpa_corpus import graph as pipelines
from mpa_corpus import projection, storage, tree
from mpa_corpus import plugins as contract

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


# --- the tree ----------------------------------------------------------------

class FolderIn(BaseModel):
    name: str
    parent_id: int | None = None


class FilePatch(BaseModel):
    """What a move may say. Every field is three-valued through
    `exclude_unset`: absent leaves it alone, present changes it, and present
    with `null` is itself an instruction — `parent_id: null` moves to the
    project root, `before_id: null` places last among the siblings."""
    name: str | None = None
    parent_id: int | None = None
    before_id: int | None = None
    #: What this row ADDS to its project's base (`mpa_corpus.aspects`). Set on a
    #: FOLDER it reaches everything beneath it, which is the only way annotating
    #: a project of hundreds of files stays something a person does. `[]` clears
    #: the row's own addition and leaves what it inherits. On a file whose
    #: SOURCE set its scope (`files.source_aspects`) the row's own set replaces
    #: that scope instead (`aspects.base_of`): `[]` is analysed for nothing
    #: there, and `null` follows the source again.
    aspects: list[str] | None = None


@router.post("/api/projects/{project_id}/folders")
def api_create_folder(project_id: int, body: FolderIn, request: Request,
                      lang: str | None = None) -> dict:
    lang = normalize(lang)
    name = _check_name(body.name, lang)
    conn = connect()
    try:
        _project_or_404(conn, project_id, lang)
        require_project(conn, request, project_id, "write", lang)
        rights = _rights(conn, project_id)
        if rights["mirror"]:
            # A folder is a directory at the holder, and this platform has no
            # way to ask for an empty one — a write makes the folders on the
            # way to a file, and nothing makes a folder by itself. So a
            # mirrored project grows a folder when somebody puts a file in it,
            # and an empty one here would be a row the next listing removes.
            raise HTTPException(409, t("err.mirror.no_folder", lang))
        try:
            folder_id = tree.add_folder(conn, project_id, name, body.parent_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:            # UNIQUE (project_id, path)
            if "UNIQUE" not in str(exc) and "unique" not in str(exc):
                raise
            raise HTTPException(409, t("err.file.name_taken", lang)) from exc
        conn.commit()
        row = _file_or_404(conn, folder_id, lang)
    finally:
        conn.close()
    return _nodes([row], rights)[0]


def _readable_file_row(conn, file_id: int, request: Request, lang: str,
                       columns: str):
    """The named columns of a file the asker may read; 404 otherwise."""
    readable_or_404(conn, file_id, request, lang)
    row = conn.execute(f"SELECT {columns} FROM files WHERE id = ?",
                       (file_id,)).fetchone()
    if row is None:
        raise HTTPException(404, t("err.file.unknown", lang))
    return row


@router.get("/api/files/{file_id}/items")
def api_file_items(file_id: int, request: Request,
                   type: str | None = None,   # noqa: A002
                   text: bool = False, lang: str | None = None) -> dict:
    """The addressable parts of one file, in reading order.

    A viewer needs this and could not have it before: it is handed a file and
    has to find the pages, the sheets, the slides — whatever ITS plugin made of
    it. `parts_of` has always answered that server-side; this is the same
    answer over HTTP, and it is generic, because the host does not know what a
    page is.

    Only the CURRENT generation. An item of an earlier one is not a part of
    this file any more — it is what the retention sweep is about to drop, and
    a viewer that drew it would be drawing a report that no longer exists.

    `text` is off by default: a 200-page report's text is a megabyte, and a
    viewer that renders pictures has no use for it."""
    lang = normalize(lang)
    conn = connect()
    try:
        row = _readable_file_row(conn, file_id, request, lang,
                                 "content_version")
        version = int(row["content_version"])
        drawable = {m["content_type"]
                    for manifest in contract.enabled().values()
                    for m in manifest.media}
        # The primary pipeline's projection: this is the viewer's list of what
        # is in the file, and every pipeline publishes its own reading since
        # 2026-08-26 — unscoped it would show a 40-page report twice over.
        parts = projection.parts_of(
            conn, file_id, type, version,
            pipelines.active_projection_steps(conn))
    finally:
        conn.close()
    return {
        "file_id": file_id,
        "file_version": version,
        "items": [{
            "id": part["item_id"],
            "type": part["item_type"],
            "ordinal": part["ordinal"],
            "locator": part["locator"],
            "chars": part["char_count"],
            # Whether a picture of this item exists, so a viewer lays out the
            # slot instead of discovering a 404 where one should be.
            "media": part["item_type"] in drawable,
            **({"text": part["text"]} if text else {}),
        } for part in parts],
    }


@router.patch("/api/files/{file_id}")
def api_move_file(file_id: int, body: FilePatch, request: Request,
                  lang: str | None = None) -> dict:
    """Move a node, rename it, place it among its siblings, or all three.
    `parent_id: null` moves it to the project root; the whole subtree below it
    is repathed with it. `before_id` names the sibling it should sit directly
    above, `null` meaning last — sent together with `parent_id` by a drag,
    which is one gesture and therefore one request.

    In a mirrored project the name and the place are the holder's, so this is
    forwarded rather than done here — and only where that holder's source
    allows `rename`. Refused on the server and not merely hidden in the
    surface: a capability the client draws and the server does not enforce is
    decoration, and this one is reachable with a single PATCH.

    The holder moves the file FIRST. A row renamed here whose file did not
    move is a lie the next listing corrects by removing the file and adding it
    back under its old name — worse than a refusal, because it looks like it
    worked."""
    lang = normalize(lang)
    fields = body.model_dump(exclude_unset=True)
    conn = connect()
    try:
        row = _file_or_404(conn, file_id, lang)
        project_id = int(row["project_id"])
        # Moving and renaming is the files' business (`write`); what a file
        # is analysed for is the project's (`manage`), like its base set.
        require_project(conn, request, project_id,
                        "manage" if "aspects" in fields else "write", lang)
        rights = _rights(conn, project_id)
        name = _check_name(fields["name"], lang) if "name" in fields else None
        parent_id = fields["parent_id"] if "parent_id" in fields \
            else row["parent_id"]
        moved = None
        resolved = None
        # The holder is asked about what is the holder's: the name and the
        # place. What a row is analysed FOR is this platform's own business —
        # a read-only share is the commonest kind there is, and refusing a
        # scope change there as an unpermitted rename (until 2026-10-06) left
        # a mirrored project with one scope for every file in it.
        relocates = ((name is not None and name != row["name"])
                     or parent_id != row["parent_id"]
                     or "before_id" in fields)
        if rights["mirror"] and relocates:
            _refuse_unless(rights, "rename", lang)
            moved = _rename_at_holder(conn, row, parent_id, name, lang)
        try:
            tree.move(conn, file_id, parent_id, name)
            if moved is not None:
                _repath_refs(conn, project_id, *moved)
            # After the move, because where among its siblings a node sits is
            # a question about the group it is IN, and the move is what
            # decides which group that is.
            if "before_id" in fields:
                tree.place(conn, file_id, fields["before_id"])
            # After the move as well, and for the same kind of reason: what a
            # row inherits depends on where it sits, so resolving before the
            # move would write the old answer. `set_file_aspects` walks the
            # subtree, which is what makes annotating a FOLDER the useful gesture
            # it is meant to be.
            if "aspects" in fields:
                resolved = tree.set_file_aspects(conn, file_id,
                                                 fields["aspects"])
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            if "UNIQUE" not in str(exc) and "unique" not in str(exc):
                raise
            raise HTTPException(409, t("err.file.name_taken", lang)) from exc
        conn.commit()
        row = _file_or_404(conn, file_id, lang)
    finally:
        conn.close()
    out = _nodes([row], rights)[0]
    if resolved is not None:
        out["files_resolved"] = resolved
    return out


def _holder_ref(conn, row, path_in_project: str) -> tuple[str, str]:
    """(plugin, key) for a node of a mirrored project at a given path.

    Computed from the path rather than read from `storage_ref`, because a
    folder has no ref and a folder is exactly what a rename moves most of. The
    two agree by construction: both are `mirrors.ref_prefix` and the path
    inside the project."""
    project_id = int(row["project_id"])
    holder = mirrors.holder_of(conn, project_id)
    if holder is None:
        raise HTTPException(409, "this project is not bound to a holder")
    plugin_id, instance_id = holder
    prefix = mirrors.ref_prefix(conn, project_id, instance_id)
    return plugin_id, f"{prefix}/{path_in_project}"


def _rename_at_holder(conn, row, parent_id, name, lang: str) -> tuple[str, str]:
    """Move the file or folder at the holder, and return (old key, new key).

    The new path is worked out here rather than read back from `tree.move`,
    because the holder is asked before anything is written — and it is the same
    arithmetic `tree.move` does: the new parent's path, then the leaf."""
    project_id = int(row["project_id"])
    leaf = name or str(row["name"])
    if parent_id is None:
        new_path = leaf
    else:
        parent = conn.execute(
            "SELECT path_in_project, content_type, project_id FROM files"
            " WHERE id = ?", (parent_id,)).fetchone()
        if parent is None or int(parent["project_id"]) != project_id \
                or parent["content_type"] != tree.FOLDER:
            raise HTTPException(400, t("err.file.unknown", lang))
        new_path = f"{parent['path_in_project']}/{leaf}"
    plugin_id, old_ref = _holder_ref(conn, row, str(row["path_in_project"]))
    _, new_ref = _holder_ref(conn, row, new_path)
    if old_ref == new_ref:
        return old_ref, new_ref
    if not mirrors.is_holder(plugin_id):
        # A storage plugin this deployment dials is a blob store with keys, not
        # a directory with names. Nothing to rename there, and a tree that
        # pretended otherwise would drift from it.
        raise HTTPException(409, t("err.mirror.no_rename", lang))
    try:
        channel.TRANSPORT.rename_bytes(plugin_id, old_ref, new_ref)
    except Exception as exc:      # noqa: BLE001 -- refused, offline, or taken
        raise HTTPException(502, str(exc)) from exc
    return old_ref, new_ref


def _repath_refs(conn, project_id: int, old_ref: str, new_ref: str) -> None:
    """A moved node's key, and every key below it.

    The holder's key IS the path, so a move that left the refs behind would
    leave rows pointing at a file that is no longer there — and the reader
    would report "not readable right now", which is the sentence reserved for
    an agent that is away."""
    if old_ref == new_ref:
        return
    conn.execute("UPDATE files SET storage_ref = ? WHERE project_id = ?"
                 " AND storage_ref = ?", (new_ref, project_id, old_ref))
    # The subtree follows, with the separator appended so a sibling whose key
    # merely starts with the same letters is not caught.
    conn.execute(
        "UPDATE files SET storage_ref = ? || SUBSTR(storage_ref, ?)"
        " WHERE project_id = ? AND storage_ref LIKE ?",
        (new_ref, len(old_ref) + 1, project_id, old_ref + "/%"))


@router.delete("/api/files/{file_id}")
def api_delete_file(file_id: int, request: Request,
                    lang: str | None = None) -> dict:
    """One node and everything derived from it. A folder that still holds
    something is refused rather than silently taking its contents with it.

    In a mirrored project the file is deleted at the HOLDER first, and only
    where that holder's source allows `delete`. Removing the row alone would
    put it straight back at the next listing: what a person means by this
    gesture is "take this out of the corpus", and in a mirror the corpus is
    the directory. Where the holder does not allow it, the refusal says so —
    a delete that quietly undoes itself an hour later is the one outcome
    nobody asked for."""
    lang = normalize(lang)
    conn = connect()
    try:
        row = _file_or_404(conn, file_id, lang)
        require_project(conn, request, int(row["project_id"]), "write", lang)
        rights = _rights(conn, int(row["project_id"]))
        if rights["mirror"]:
            _refuse_unless(rights, "delete", lang)
            plugin_id, ref = _holder_ref(conn, row, str(row["path_in_project"]))
            try:
                # First, and outside the transaction: a holder that refuses
                # leaves the corpus exactly as it was, which is the state a
                # person can retry from.
                channel.TRANSPORT.delete_bytes(plugin_id, ref)
            except Exception as exc:      # noqa: BLE001
                raise HTTPException(502, str(exc)) from exc
        try:
            keys = corpus_files.purge_file(conn, file_id)
        except ValueError as exc:
            raise HTTPException(409, t("err.file.folder_not_empty", lang)) from exc
        conn.commit()
    finally:
        conn.close()
    corpus_files.drop_blobs(get_blobs(), keys)
    return {"ok": True, "id": file_id}
