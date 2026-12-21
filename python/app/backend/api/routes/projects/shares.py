"""Shares: who else may read or write a project."""
from __future__ import annotations

import time

from fastapi import HTTPException, Request

from backend.api.models import ShareIn
from backend.data import access, connect
from backend.i18n import normalize, t

from ._common import (
    _project_or_404,
    require_project,
    router,
)


# --- shares --------------------------------------------------------------------

def _share_rows(conn, project_id: int) -> list[dict]:
    return [{"id": int(r["id"]), "role": r["role"],
             "user": ({"id": r["user_id"], "username": r["username"]}
                      if r["user_id"] else None),
             "group": ({"id": int(r["group_id"]), "name": r["group_name"]}
                       if r["group_id"] is not None else None),
             "granted_by": r["granted_by"], "granted_at": r["granted_at"]}
            for r in conn.execute(
                """SELECT s.*, u.username, g.name AS group_name
                   FROM project_shares s
                   LEFT JOIN users u ON u.id = s.user_id
                   LEFT JOIN access_groups g ON g.id = s.group_id
                   WHERE s.project_id = ?
                   ORDER BY COALESCE(g.name, u.username)""", (project_id,))]


@router.get("/api/projects/{project_id}/shares")
def api_list_shares(project_id: int, request: Request,
                    lang: str | None = None) -> dict:
    """Who else this project is handed to, beyond its own group."""
    lang = normalize(lang)
    conn = connect()
    try:
        _project_or_404(conn, project_id, lang)
        require_project(conn, request, project_id, "manage", lang)
        return {"shares": _share_rows(conn, project_id)}
    finally:
        conn.close()


@router.post("/api/projects/{project_id}/shares")
def api_share_project(project_id: int, body: ShareIn, request: Request,
                      lang: str | None = None) -> dict:
    """Hand the project to one person or one group, to read or to write. A
    second share to the same one changes its role. The project's admins only:
    a write share changes files, it does not hand the project on."""
    lang = normalize(lang)
    if (body.user_id is None) == (body.group_id is None):
        raise HTTPException(400, t("err.share.target", lang))
    if body.role not in access.SHARE_ROLES:
        raise HTTPException(400, t("err.share.role", lang))
    conn = connect()
    try:
        row = _project_or_404(conn, project_id, lang)
        if row["private"]:
            raise HTTPException(404, t("err.project.unknown", lang))
        user = require_project(conn, request, project_id, "manage", lang)
        if body.user_id is not None:
            if conn.execute("SELECT 1 FROM users WHERE id = ?",
                            (body.user_id,)).fetchone() is None:
                raise HTTPException(404, t("err.user.not_found", lang))
            column, target = "user_id", body.user_id
        else:
            if conn.execute("SELECT 1 FROM access_groups WHERE id = ?",
                            (int(body.group_id),)).fetchone() is None:
                raise HTTPException(404, t("err.group.unknown", lang))
            column, target = "group_id", int(body.group_id)
        have = conn.execute(
            f"SELECT id FROM project_shares WHERE project_id = ?"
            f" AND {column} = ?", (project_id, target)).fetchone()
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        if have is not None:
            conn.execute("UPDATE project_shares SET role = ?, granted_by = ?,"
                         " granted_at = ? WHERE id = ?",
                         (body.role, user.get("id"), now, int(have["id"])))
        else:
            conn.execute(
                f"INSERT INTO project_shares (project_id, {column}, role,"
                f" granted_by, granted_at) VALUES (?, ?, ?, ?, ?)",
                (project_id, target, body.role, user.get("id"), now))
        conn.commit()
        return {"shares": _share_rows(conn, project_id)}
    finally:
        conn.close()


@router.delete("/api/projects/{project_id}/shares/{share_id}")
def api_revoke_share(project_id: int, share_id: int, request: Request,
                     lang: str | None = None) -> dict:
    lang = normalize(lang)
    conn = connect()
    try:
        _project_or_404(conn, project_id, lang)
        require_project(conn, request, project_id, "manage", lang)
        gone = conn.execute("DELETE FROM project_shares WHERE id = ?"
                            " AND project_id = ?",
                            (share_id, project_id)).rowcount
        if not gone:
            raise HTTPException(404, t("err.share.unknown", lang))
        conn.commit()
        return {"shares": _share_rows(conn, project_id)}
    finally:
        conn.close()
