"""Download: a project or one of its folders as a zip archive."""
from __future__ import annotations

import os
import tempfile
import zipfile

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from backend.data import connect
from backend.i18n import normalize, t
from backend.services.corpus import content as content_service
from mpa_corpus import tree

from ._common import (
    _BAD_NAME,
    _project_or_404,
    require_project,
    router,
)


# --- download ------------------------------------------------------------------

def _subtree(conn, project_id: int, folder_id: int | None) -> list[dict]:
    """Every FILE at or below a folder, with the path it should have inside an
    archive: relative to that folder, so unzipping gives back the folder and
    not the whole project around it."""
    rows = [dict(r) for r in conn.execute(
        "SELECT id, name, path_in_project, content_type FROM files"
        " WHERE project_id = ? ORDER BY path_in_project", (project_id,))]
    prefix = ""
    if folder_id is not None:
        holder = next((r for r in rows if int(r["id"]) == int(folder_id)), None)
        if holder is None or holder["content_type"] != tree.FOLDER:
            return []
        prefix = holder["path_in_project"] + "/"
    out = []
    for row in rows:
        if row["content_type"] == tree.FOLDER:
            continue
        path = row["path_in_project"]
        if prefix and not path.startswith(prefix):
            continue
        out.append({"id": int(row["id"]),
                    "arcname": path[len(prefix):] if prefix else path})
    return out


@router.get("/api/projects/{project_id}/archive")
def api_archive(project_id: int, request: Request, folder: int | None = None,
                lang: str | None = None):
    """A project, or one folder of it, as a zip.

    For whoever may read the project (2026-10-15): a member, a read share and
    a write share read every file of it one at a time through `/api/content`
    already, and an archive that only its admins could take was the same
    bytes behind a longer way round. What the zip may hold is the project's
    own files and nothing else — `_subtree` reads this project's rows only,
    and a `folder` of another project is 404 — so the archive reaches no
    further than the reads it bundles.

    Written to a temporary file rather than streamed: a zip's directory is
    written at the END, so streaming one means either holding it all in memory
    or promising a length nobody knows yet. A project is tens of files, the
    disk is there, and the file is removed when the response is done.

    A file whose bytes cannot be read does NOT sink the archive — a mirrored
    project whose holder is offline would otherwise download as an error. It
    is named in `FEHLENDE-DATEIEN.txt` instead, which is only there when there
    is something to say."""
    lang = normalize(lang)

    conn = connect()
    try:
        project = _project_or_404(conn, project_id, lang)
        require_project(conn, request, project_id, "read", lang)
        stem = project["name"]
        if folder is not None:
            row = conn.execute(
                "SELECT name, content_type FROM files WHERE id = ?"
                " AND project_id = ?", (folder, project_id)).fetchone()
            if row is None or row["content_type"] != tree.FOLDER:
                raise HTTPException(404, t("err.file.unknown", lang))
            stem = row["name"]
        entries = _subtree(conn, project_id, folder)
        resolved = []
        missing = []
        for entry in entries:
            try:
                resolved.append((entry["arcname"],
                                 content_service.resolve(conn, entry["id"])))
            except content_service.ContentError:
                missing.append(entry["arcname"])
    finally:
        conn.close()

    handle, path = tempfile.mkstemp(suffix=".zip", prefix="mpa-archive-")
    os.close(handle)
    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for arcname, found in resolved:
                try:
                    with archive.open(arcname, "w") as target:
                        for chunk in found.provider.stream(found.ref, 1 << 20):
                            target.write(chunk)
                except Exception:  # noqa: BLE001 - a holder that stopped answering
                    missing.append(arcname)
            if missing:
                archive.writestr("FEHLENDE-DATEIEN.txt",
                                 "\n".join(sorted(set(missing))) + "\n")
    except Exception:
        os.unlink(path)
        raise

    # The name a person recognises, with the characters a file system does not
    # take REPLACED rather than dropped: dropping them turns two different
    # names into one, and two downloads into an overwrite.
    return FileResponse(
        path, media_type="application/zip",
        filename=f"{_BAD_NAME.sub('_', stem).strip() or 'archiv'}.zip",
        background=BackgroundTask(os.unlink, path))
