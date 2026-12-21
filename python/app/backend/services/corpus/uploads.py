"""A file put into a chat belongs to that chat, and is analysed when the agent
needs it.

The composer's paperclip used to reduce a file to 6 000 characters of text and
forget it: no pages, no figures, no citation with a place in it, a scan refused
as "no text", a presentation refused as an unknown format, and nothing the
agent could ask to have analysed. Everything a project file has, an attached
one did not (2026-10-06).

So an attached file is stored the way a project upload is (`projects
.store_file`), in one project the deployment keeps for them — "Chat-Uploads" —
and from then on it is a file the agent's tools read like any report. Two
things set it apart (2026-10-14):

* **It is not a holding.** The project is private (`projects.private`): no
  project list, no search, no Bestand shows its files. Each upload gets a
  folder of its own named by a random token (`<person>/<token>/<file>`, the
  person by account id since 2026-10-14 — a name can be registered again, an
  id cannot), and
  the file is seen only by the conversation whose `#` references carry that
  path — the engine turns them into the conversation's own files
  (`chat_files`, carried on the turn's filters as `shared.CHAT_FILES`). Another
  chat, the same person's included, cannot name what it was never given.
* **It has no scope.** The project is out of the runs (`analysis_enabled = 0`,
  no aspects): nothing analyses an upload in the background, and storing it
  waits for nothing. What the question needs, the agent asks for while it
  works (`request_analysis`, a demand — which passes a project that is out of
  the runs and goes ahead of the background).

What no plugin claims stays what it was: plain text is its own content and
rides along as a quote (`routes.attachments`).
"""
from __future__ import annotations

import logging
import secrets

from backend.data import app_settings, connect
from backend.i18n import t

_log = logging.getLogger("backend.uploads")

#: `app_settings` key holding the uploads project's id. By id, so a rename
#: does not orphan it.
PROJECT_SETTING = "uploads_project_id"


def _keep_out(conn, project: int) -> None:
    """Private, out of the runs, no scope — whatever it was made with. One
    made before 2026-10-14 was a project like any other, at the lowest level,
    and its files were holdings the background analysed."""
    conn.execute("UPDATE projects SET private = 1, analysis_enabled = 0,"
                 " aspects = NULL WHERE id = ? AND (private = 0"
                 " OR analysis_enabled <> 0 OR aspects IS NOT NULL)",
                 (int(project),))
    conn.commit()


def project_id(conn, lang: str) -> int:
    """The uploads project, made on first use — and made again if somebody
    deleted it (or the delete of its last file took it along)."""
    from mpa_corpus import tree

    raw = app_settings.get_setting(PROJECT_SETTING, conn)
    if raw.isdigit() and conn.execute(
            "SELECT 1 FROM projects WHERE id = ?", (int(raw),)).fetchone():
        _keep_out(conn, int(raw))
        return int(raw)
    created = tree.create_project(conn, t("uploads.project_name", lang),
                                  t("uploads.project_description", lang))
    _keep_out(conn, created)
    app_settings.set_setting(PROJECT_SETTING, str(created), conn)
    conn.commit()
    _log.info("uploads project created: %s", created)
    return created


def _owner(user: dict | None) -> str:
    """The folder a person's uploads are kept in: their account id.

    Not their name: a name is not an identity, and an account deleted and
    registered again under the same name would inherit every file the first
    one put into a chat."""
    return str((user or {}).get("id") or "").strip()


def chat_files(conn, names: list[str] | None, user: dict | None) -> list[int]:
    """The ids of the uploads a conversation's `#` references name — the
    files it may see although they are not holdings.

    By the exact path an upload was given (`<project>/<person>/<token>/<file>`
    or the path in the project): the token is what only the conversation it
    was put into has. And only under the person's own folder, so a path that
    travelled anyway does not open somebody else's file."""
    folder = _owner(user)
    wanted = [n.strip().strip("/") for n in names or () if n and n.strip()]
    if not folder or not wanted:
        return []
    prefix = f"{folder}/"
    out: set[int] = set()
    for name in wanted:
        for row in conn.execute(
                "SELECT d.id FROM files d JOIN projects p ON p.id = d.project_id"
                " WHERE p.private = 1"
                " AND substr(d.path_in_project, 1, ?) = ?"
                " AND (d.path_in_project = ?"
                " OR p.name || '/' || d.path_in_project = ?)",
                (len(prefix), prefix, name, name)):
            out.add(int(row["id"]))
    return sorted(out)


def with_chat_files(filters: dict | None, ids) -> dict | None:
    """The turn's filters with these chat files added to the ones it has."""
    from backend.data.search import shared

    have = {int(i) for i in (filters or {}).get(shared.CHAT_FILES) or ()}
    have |= {int(i) for i in ids or ()}
    if not have:
        return filters
    return {**(filters or {}), shared.CHAT_FILES: sorted(have)}


def readable(conn, file_id: int, user: dict | None) -> bool:
    """May this person's browser open the file? A holding: when it lies in a
    project they see (`access.visible_projects`, 2026-10-14). A file put into
    a chat: only the person who put it there — the routes that serve bytes,
    pictures and parts by id are open by id, and ids count up. Per person and
    not per chat because a browser carries no conversation; the agent's tools
    are per chat (`chat_files`)."""
    from backend.data import access

    row = conn.execute(
        "SELECT d.path_in_project, d.project_id, p.private FROM files d"
        " LEFT JOIN projects p ON p.id = d.project_id WHERE d.id = ?",
        (int(file_id),)).fetchone()
    if row is None:
        return True
    if not row["private"]:
        # The request's asker; outside any request (a caller in this
        # process) the user handed in, and nobody handed in is trusted.
        viewer = access.current()
        visible = (viewer.projects() if viewer is not None
                   else None if user is None
                   else access.visible_projects(conn, user))
        return visible is None or int(row["project_id"]) in set(visible)
    folder = _owner(user)
    return bool(folder) and (row["path_in_project"] or "").startswith(f"{folder}/")


def item_readable(conn, item_type: str, item_id: int, user: dict | None) -> bool:
    """`readable` for the file an item belongs to."""
    row = conn.execute("SELECT file_id FROM items WHERE id = ? AND type = ?",
                       (int(item_id), item_type)).fetchone()
    return row is None or row["file_id"] is None \
        or readable(conn, int(row["file_id"]), user)


def attach(user: dict, name: str, data: bytes, content_type: str,
           lang: str) -> dict:
    """Store one attached file for `user`, in a folder of its own.

    Returns what the composer needs to refer to it: the path the tools resolve
    (`file`, with the token that makes it this conversation's) and the tree
    id. Nothing is analysed here and nothing is waited for."""
    from backend.api.routes import projects as project_routes

    folder = _owner(user)
    token = secrets.token_urlsafe(9)
    conn = connect()
    try:
        project = project_id(conn, lang)
        project_name = conn.execute("SELECT name FROM projects WHERE id = ?",
                                    (project,)).fetchone()["name"]
    finally:
        conn.close()
    node = project_routes.store_file(project, [folder, token, name], data,
                                     content_type, lang)
    file_id = int(node["id"])
    _log.info("chat upload stored: %s/%s/%s (file %s, %d bytes)", folder,
              token, name, file_id, len(data))
    return {"name": name, "file": f"{project_name}/{folder}/{token}/{name}",
            "file_id": file_id, "project_id": project}


__all__ = ["attach", "chat_files", "item_readable", "project_id", "readable",
           "with_chat_files", "PROJECT_SETTING"]
