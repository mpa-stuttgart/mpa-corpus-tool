"""Routes: /api/groups/* and /api/people — the access groups (2026-10-14).

A group holds projects; its members read them, its admins change them and
manage who is in it (`backend.data.access`). Who may do what here:

* the global admin (`users.is_admin`): everything — create, rename and delete
  groups, and every group's members;
* a group's admin: that group's members (add an existing account, set the
  role, remove), its name and description (since 2026-12-14), its prompts,
  rings and whether its members compare — never making or deleting it;
* a member: sees the groups they are in (`GET /api/groups`), nothing more —
  and compares the group's data states once its admins opened the direct
  comparison to its members (`/api/groups/{id}/comparison`, 2026-12-14);
* anybody signed in: the names of all groups (`GET /api/groups/names`), the
  list a share is picked from — a group admin hands a project to another
  department without being in it. Names and ids only: no members, no counts.

A group is deleted with explicit consent only: when it still holds projects
the request names the group they move to (`move_to`) — never nowhere, and
never to everybody. Every group can be deleted; there is no default group
(2026-11-13), and the standard pipeline belongs to the installation.

Accounts are made elsewhere (`/api/admin/users`, the global admin) and joined
here; `/api/people` is the list a group admin picks from, names only.
"""
from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Request

from backend.api.deps import require_admin, require_user
from backend.api.models import (AspectPreviewRequest, GroupComparisonIn,
                                GroupIn, GroupPatch, GroupPromptsIn,
                                HoldingsIn, MemberIn, SearchRingsIn)
from backend.data import access, connect
from backend.data.search import rings as search_rings
from backend.i18n import normalize, t
from mpa_corpus import graph as pipelines

from backend.services.agentgraph import research_prompts
from backend.services.corpus import group_analysis

router = APIRouter()

_NAME_MAX = 80


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _name(raw: str | None, lang: str) -> str:
    name = (raw or "").strip()
    if not name or len(name) > _NAME_MAX:
        raise HTTPException(400, t("err.group.bad_name", lang))
    return name


def _group_or_404(conn, group_id: int, lang: str):
    row = conn.execute("SELECT * FROM access_groups WHERE id = ?",
                       (int(group_id),)).fetchone()
    if row is None:
        raise HTTPException(404, t("err.group.unknown", lang))
    return row


def _may_manage(conn, user: dict, group_id: int, lang: str) -> None:
    """The global admin or an admin of this group — else 403, or 404 for
    somebody who is not even in it (a group one is not in does not exist for
    one)."""
    role = access.group_role(conn, user, group_id)
    if role is None:
        raise HTTPException(404, t("err.group.unknown", lang))
    if role != access.ADMIN:
        raise HTTPException(403, t("err.group.forbidden", lang))


def _summary(conn, row, user: dict) -> dict:
    gid = int(row["id"])
    role = access.group_role(conn, user, gid)
    members = conn.execute("SELECT COUNT(*) FROM group_members"
                           " WHERE group_id = ?", (gid,)).fetchone()[0]
    projects = conn.execute(
        "SELECT COUNT(*) FROM projects WHERE private = 0 AND group_id = ?",
        (gid,)).fetchone()[0]
    return {"id": gid, "name": row["name"],
            "description": row["description"],
            "created_at": row["created_at"],
            "role": role,
            "can_manage": role == access.ADMIN,
            "member_count": int(members), "project_count": int(projects)}


@router.get("/api/groups")
def api_list_groups(request: Request, lang: str | None = None) -> dict:
    """The groups the asker is in, with their role — every group for the
    global admin."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        if user.get("isAdmin"):
            rows = conn.execute(
                "SELECT * FROM access_groups ORDER BY name").fetchall()
        else:
            # In person or through a directory group (`access.memberships`).
            mine = [g["id"] for g in access.memberships(conn, user["id"])]
            rows = conn.execute(
                "SELECT * FROM access_groups WHERE id IN"
                f" ({','.join('?' for _ in mine) or 'NULL'}) ORDER BY name",
                tuple(mine)).fetchall() if mine else []
        return {"groups": [_summary(conn, r, user) for r in rows],
                "can_create": bool(user.get("isAdmin"))}
    finally:
        conn.close()


@router.get("/api/groups/names")
def api_group_names(request: Request, lang: str | None = None) -> dict:
    """Every group by name — what a share is picked from. Names and ids
    only: who is in a group and what it holds stay with who manages it.
    Declared before `/api/groups/{group_id}`, which would take the word."""
    lang = normalize(lang)
    require_user(request, lang)
    conn = connect()
    try:
        return {"groups": [{"id": int(r["id"]), "name": r["name"]}
                           for r in conn.execute(
                               "SELECT id, name FROM access_groups"
                               " ORDER BY name")]}
    finally:
        conn.close()


@router.post("/api/groups")
def api_create_group(body: GroupIn, request: Request,
                     lang: str | None = None) -> dict:
    lang = normalize(lang)
    user = require_admin(request, lang)
    name = _name(body.name, lang)
    conn = connect()
    try:
        if access.group_by_name(conn, name) is not None:
            raise HTTPException(409, t("err.group.name_taken", lang))
        cur = conn.execute(
            "INSERT INTO access_groups (name, description, created_at)"
            " VALUES (?, ?, ?)", (name, body.description, _now()))
        conn.commit()
        # No pipeline of its own: a new group inherits the default pipeline
        # until its admins make their own (`group_analysis`).
        row = _group_or_404(conn, int(cur.lastrowid), lang)
        return _summary(conn, row, user)
    finally:
        conn.close()


@router.get("/api/groups/{group_id}")
def api_get_group(group_id: int, request: Request,
                  lang: str | None = None) -> dict:
    """A group with its members and its projects — for who manages it."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        row = _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        members = [{"user_id": r["user_id"], "username": r["username"],
                    "display_name": r["display_name"] or r["username"],
                    "kind": r["kind"] or "person", "source": r["source"] or "local",
                    "role": r["role"], "added_at": r["added_at"],
                    "is_global_admin": bool(r["is_admin"])}
                   for r in conn.execute(
                       "SELECT m.user_id, m.role, m.added_at, u.username,"
                       " u.display_name, u.kind, u.source,"
                       " u.is_admin FROM group_members m"
                       " JOIN users u ON u.id = m.user_id"
                       " WHERE m.group_id = ? ORDER BY u.username",
                       (int(group_id),))]
        # Who a directory group stands for, as far as the tool knows: the
        # people who were in it at their last sign-in (2026-11-06).
        for member in members:
            if member["kind"] != "group":
                continue
            member["members"] = [
                {"user_id": r["id"], "username": r["username"],
                 "display_name": r["display_name"] or r["username"]}
                for r in conn.execute(
                    "SELECT u.id, u.username, u.display_name FROM directory_members dm"
                    " JOIN users u ON u.id = dm.user_id"
                    " WHERE dm.group_user_id = ? ORDER BY u.username",
                    (member["user_id"],))]
        projects = [{"id": int(r["id"]), "name": r["name"]}
                    for r in conn.execute(
                        "SELECT id, name FROM projects WHERE private = 0"
                        " AND group_id = ? ORDER BY name", (int(group_id),))]
        return {**_summary(conn, row, user),
                "members": members, "projects": projects}
    finally:
        conn.close()


@router.post("/api/groups/{group_id}/aspects/runs")
def api_group_aspect_runs(group_id: int, body: AspectPreviewRequest,
                          request: Request, lang: str | None = None) -> dict:
    """What a set of aspects would keep running, asked while a project is
    being made in this group — by who may make one there, its admins. The
    active graph only, and no corpus row (`graph.aspect_runs`)."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        # The group's own analysis (`mpa_corpus.domains`).
        pipeline = pipelines.active_pipeline_or_none(
            conn, access.domain_of_group(conn, group_id))
    finally:
        conn.close()
    return pipelines.aspect_runs(pipeline or {}, body.aspects)


@router.get("/api/groups/{group_id}/prompts")
def api_group_prompts(group_id: int, request: Request,
                      lang: str | None = None) -> dict:
    """What the group tells its research agent (2026-10-21): per prompt the
    catalogue's text and the group's own, and its description of its
    holdings — for who manages the group."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        return research_prompts.page(conn, int(group_id))
    finally:
        conn.close()


@router.put("/api/groups/{group_id}/prompts")
def api_set_group_prompts(group_id: int, body: GroupPromptsIn,
                          request: Request, lang: str | None = None) -> dict:
    """Store what the group tells its research agent, whole. A text equal
    to the catalogue's is stored as none, so a later default reaches it; a
    placeholder its prompt does not fill is refused (422)."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        raw = body.model_dump()
        if raw["holdings"] is None:
            raw["holdings"] = research_prompts.read(conn, int(group_id))[
                research_prompts.HOLDINGS]
        try:
            clean = research_prompts.check(raw)
        except research_prompts.Invalid as exc:
            raise HTTPException(422, t(f"err.prompts.{exc.reason}", lang,
                                       **exc.detail))
        # A changed description re-keys the group's pipelines whose prompts
        # carry `{holdings}` (2026-11-30); the page asks first, through
        # the holdings routes below.
        research_prompts.store_holdings(conn, int(group_id), clean["holdings"])
        research_prompts.write(conn, int(group_id), clean)
        return research_prompts.page(conn, int(group_id))
    finally:
        conn.close()


@router.get("/api/groups/{group_id}/comparison")
def api_group_comparison(group_id: int, request: Request,
                         lang: str | None = None) -> dict:
    """Whether the group's members may use the direct comparison
    (2026-12-14) — for who manages the group. Its admins always may."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        return {"members": access.members_compare(conn, int(group_id))}
    finally:
        conn.close()


@router.put("/api/groups/{group_id}/comparison")
def api_set_group_comparison(group_id: int, body: GroupComparisonIn,
                             request: Request, lang: str | None = None) -> dict:
    """Open the direct comparison to the group's members, or close it."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        access.set_members_compare(conn, int(group_id), body.members)
        return {"members": access.members_compare(conn, int(group_id))}
    finally:
        conn.close()


def _holdings(body: HoldingsIn, lang: str) -> dict:
    try:
        return research_prompts.check({"holdings": body.holdings})["holdings"]
    except research_prompts.Invalid as exc:
        raise HTTPException(422, t(f"err.prompts.{exc.reason}", lang, **exc.detail))


def _holdings_page(conn, group: int | None) -> dict:
    return {"holdings": research_prompts.read(conn, group)["holdings"]}


@router.post("/api/groups/{group_id}/holdings/preview")
def api_group_holdings_preview(group_id: int, body: HoldingsIn, request: Request,
                               lang: str | None = None) -> dict:
    """Which steps of the group's pipelines a description would compute
    again (2026-11-30): those whose prompt carries `{holdings}`. Writes
    nothing."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        steps = research_prompts.holdings_preview(conn, int(group_id),
                                                  _holdings(body, lang))
        return {"steps": steps}
    finally:
        conn.close()


@router.put("/api/groups/{group_id}/holdings")
def api_set_group_holdings(group_id: int, body: HoldingsIn, request: Request,
                           lang: str | None = None) -> dict:
    """Store the group's description and re-key its pipelines where a prompt
    carries it; its other prompts stay as they are."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        moved = research_prompts.store_holdings(conn, int(group_id),
                                                _holdings(body, lang))
        return {**_holdings_page(conn, int(group_id)), "rekeyed": moved["steps"]}
    finally:
        conn.close()


@router.get("/api/holdings")
def api_installation_holdings(request: Request, lang: str | None = None) -> dict:
    """The installation's description, which the standard pipeline's
    prompts carry as `{holdings}` — the global admin's."""
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        return _holdings_page(conn, None)
    finally:
        conn.close()


@router.post("/api/holdings/preview")
def api_installation_holdings_preview(body: HoldingsIn, request: Request,
                                      lang: str | None = None) -> dict:
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        return {"steps": research_prompts.holdings_preview(conn, None,
                                                           _holdings(body, lang))}
    finally:
        conn.close()


@router.put("/api/holdings")
def api_set_installation_holdings(body: HoldingsIn, request: Request,
                                  lang: str | None = None) -> dict:
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        moved = research_prompts.store_holdings(conn, None, _holdings(body, lang))
        return {**_holdings_page(conn, None), "rekeyed": moved["steps"]}
    finally:
        conn.close()


def _store_rings(conn, group: int | None, body: SearchRingsIn, lang: str) -> dict:
    try:
        clean = search_rings.check(body.rings) if body.own else None
    except search_rings.Invalid as exc:
        raise HTTPException(422, t(f"err.rings.{exc.reason}", lang, **exc.detail))
    search_rings.write(conn, group, clean)
    return search_rings.page(conn, group)


@router.get("/api/groups/{group_id}/search-rings")
def api_group_rings(group_id: int, request: Request,
                    lang: str | None = None) -> dict:
    """The synonyms and material equivalences the group's search expands a
    query with (2026-11-30): its own, else the installation's — for who
    manages the group."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        return search_rings.page(conn, int(group_id))
    finally:
        conn.close()


@router.put("/api/groups/{group_id}/search-rings")
def api_set_group_rings(group_id: int, body: SearchRingsIn, request: Request,
                        lang: str | None = None) -> dict:
    """Store the group's rings, whole, or give them up (`own` false). Query
    time only: nothing is recomputed. A ring that holds two values of one
    vocabulary group is stored and named in `warnings`: it spells none of
    them (`rings.clashes`)."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        return _store_rings(conn, int(group_id), body, lang)
    finally:
        conn.close()


@router.get("/api/search-rings")
def api_installation_rings(request: Request, lang: str | None = None) -> dict:
    """The installation's rings, which every group without its own reads —
    the global admin's, like the standard pipeline."""
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        return search_rings.page(conn, None)
    finally:
        conn.close()


@router.put("/api/search-rings")
def api_set_installation_rings(body: SearchRingsIn, request: Request,
                               lang: str | None = None) -> dict:
    """Store the installation's rings, or go back to the shipped ones."""
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        return _store_rings(conn, None, body, lang)
    finally:
        conn.close()


@router.patch("/api/groups/{group_id}")
def api_update_group(group_id: int, body: GroupPatch, request: Request,
                     lang: str | None = None) -> dict:
    """Rename a group or change its description — the global admin's, and
    since 2026-12-14 its own admins' too (the tab Settings of the group
    page): what a group is called is the group's business. Making and
    deleting groups stay with the global admin."""
    lang = normalize(lang)
    user = require_user(request, lang)
    fields = body.model_dump(exclude_unset=True)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        if "name" in fields:
            name = _name(fields["name"], lang)
            other = access.group_by_name(conn, name)
            if other is not None and other != int(group_id):
                raise HTTPException(409, t("err.group.name_taken", lang))
            conn.execute("UPDATE access_groups SET name = ? WHERE id = ?",
                         (name, int(group_id)))
        if "description" in fields:
            conn.execute("UPDATE access_groups SET description = ? WHERE id = ?",
                         (fields["description"], int(group_id)))
        conn.commit()
        row = _group_or_404(conn, group_id, lang)
        return _summary(conn, row, user)
    finally:
        conn.close()


@router.delete("/api/groups/{group_id}")
def api_delete_group(group_id: int, request: Request,
                     move_to: int | None = None,
                     lang: str | None = None) -> dict:
    """Delete a group. Its memberships and the shares made to it go with it;
    its projects move to the group the request names (`move_to`) — without
    one, a group that still holds projects is 409 naming how many there are,
    which is the number the confirmation shows. An empty group needs none."""
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        held = conn.execute(
            "SELECT COUNT(*) FROM projects WHERE group_id = ?",
            (int(group_id),)).fetchone()[0]
        if held:
            if move_to is None:
                raise HTTPException(409, t("err.group.not_empty", lang,
                                           projects=held))
            if int(move_to) == int(group_id):
                raise HTTPException(400, t("err.group.move_to_itself", lang))
            _group_or_404(conn, move_to, lang)
            conn.execute("UPDATE projects SET group_id = ? WHERE group_id = ?",
                         (int(move_to), int(group_id)))
        # Its analysis goes with it; its projects are analysed where their new
        # group analyses (`mpa_corpus.domains`). So do its prompts.
        research_prompts.write(conn, int(group_id), research_prompts.empty())
        search_rings.write(conn, int(group_id), None)
        # And whether its members compared: a later group that gets the same
        # id starts closed.
        access.set_members_compare(conn, int(group_id), False)
        pipelines.delete_domain(conn, int(group_id))
        conn.execute("DELETE FROM project_shares WHERE group_id = ?",
                     (int(group_id),))
        conn.execute("DELETE FROM group_members WHERE group_id = ?",
                     (int(group_id),))
        conn.execute("DELETE FROM access_groups WHERE id = ?", (int(group_id),))
        conn.commit()
        return {"ok": True, "id": int(group_id), "moved_projects": int(held),
                "moved_to": int(move_to) if held else None}
    finally:
        conn.close()


@router.put("/api/groups/{group_id}/members/{user_id}")
def api_set_member(group_id: int, user_id: str, body: MemberIn,
                   request: Request, lang: str | None = None) -> dict:
    """Add an existing account to the group, or change its role there."""
    lang = normalize(lang)
    user = require_user(request, lang)
    if body.role not in access.GROUP_ROLES:
        raise HTTPException(400, t("err.group.role", lang, role=body.role))
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        if conn.execute("SELECT 1 FROM users WHERE id = ?",
                        (user_id,)).fetchone() is None:
            raise HTTPException(404, t("err.user.not_found", lang))
        have = conn.execute(
            "SELECT added_at FROM group_members WHERE group_id = ?"
            " AND user_id = ?", (int(group_id), user_id)).fetchone()
        if have is None:
            conn.execute(
                "INSERT INTO group_members (group_id, user_id, role, added_at)"
                " VALUES (?, ?, ?, ?)", (int(group_id), user_id, body.role,
                                         _now()))
        else:
            conn.execute("UPDATE group_members SET role = ? WHERE group_id = ?"
                         " AND user_id = ?", (body.role, int(group_id), user_id))
        conn.commit()
        return {"group_id": int(group_id), "user_id": user_id,
                "role": body.role}
    finally:
        conn.close()


@router.delete("/api/groups/{group_id}/members/{user_id}")
def api_remove_member(group_id: int, user_id: str, request: Request,
                      lang: str | None = None) -> dict:
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        conn.execute("DELETE FROM group_members WHERE group_id = ?"
                     " AND user_id = ?", (int(group_id), user_id))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@router.get("/api/people")
def api_people(request: Request, lang: str | None = None) -> dict:
    """Every account by name — the list a member or a share is picked from.
    For who manages at least one group; names and ids, nothing else."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        managed = access.administered_groups(conn, user)
        if managed is not None and not managed:
            raise HTTPException(403, t("err.group.forbidden", lang))
        # People and directory groups alike (2026-11-06): a directory group
        # is added like a person and stands for everybody in it.
        return {"people": [{"id": r["id"], "username": r["username"],
                            "display_name": r["display_name"] or r["username"],
                            "kind": r["kind"] or "person",
                            "source": r["source"] or "local"}
                           for r in conn.execute(
                               "SELECT id, username, display_name, kind, source"
                               " FROM users ORDER BY LOWER(username)")]}
    finally:
        conn.close()


# --- the group's analysis: which pipeline, which dataset (2026-10-25) ----------

def _run_row(run: dict, names: dict[int, str]) -> dict:
    return {"id": int(run["id"]), "number": run["number"],
            "status": run["status"], "started_at": run["started_at"],
            "pipeline_id": int(run["pipeline_id"]),
            "pipeline": names.get(int(run["pipeline_id"]), "")}


def _analysis(conn, group_id: int) -> dict:
    """What making or giving up a pipeline of its own answers: whether the
    group inherits the default pipeline, its own pipelines, and the dataset
    its research reads. The editor reloads its list after either; the dataset
    is chosen there with the star (`runs.activate`), like any other."""
    from mpa_corpus import runs

    own = access.own_domain_of_group(conn, group_id)
    inherits = access.inherits(conn, group_id)
    read_in = None if inherits else own
    names = {int(r["id"]): r["name"] for r in conn.execute(
        "SELECT id, name FROM pipelines")}
    mine = [p for p in pipelines.list_pipelines(conn) if p.get("domain") == own]
    used = runs.used(conn, read_in)
    return {"group_id": int(group_id),
            "inherits": inherits,
            "pipelines": [{"id": int(p["id"]), "name": p["name"]} for p in mine],
            "dataset": _run_row(used, names) if used else None}


@router.post("/api/groups/{group_id}/pipeline")
def api_group_own_pipeline(group_id: int, request: Request,
                           lang: str | None = None) -> dict:
    """Give the group a pipeline of its own — a copy of the default one,
    started and adopted, sharing every result the two have in common
    (`group_analysis.start`). From then on edits to the default pipeline no
    longer reach it."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        row = _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        if not access.inherits(conn, group_id):
            raise HTTPException(409, t("err.group.has_pipeline", lang))
        group_analysis.start(conn, int(group_id), row["name"])
        return _analysis(conn, group_id)
    finally:
        conn.close()


@router.delete("/api/groups/{group_id}/pipeline")
def api_group_inherit(group_id: int, request: Request,
                      lang: str | None = None) -> dict:
    """Take the group back to the default pipeline: its own pipelines and runs
    go (`group_analysis.inherit`), and its projects are analysed and read with
    the default pipeline from the next query on."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        group_analysis.inherit(conn, int(group_id))
        return _analysis(conn, group_id)
    finally:
        conn.close()
