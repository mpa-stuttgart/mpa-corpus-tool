"""Projects: listing, creating, reading, changing and deleting one, and the
places a project's files may come from."""
from __future__ import annotations

import threading
import time

from fastapi import HTTPException, Query, Request
from pydantic import BaseModel

from backend.api.deps import optional_user
from backend.data import access, connect, get_blobs
from backend.i18n import normalize, t
from backend.services.corpus import channel, mirrors
from backend.services.corpus import files as corpus_files
from mpa_corpus import tree

from ._common import (
    _aspect_choice,
    _check_name,
    _nodes,
    _project,
    _project_or_404,
    _resolved_aspects,
    _rights,
    _source_scoped,
    _unpublished,
    require_project,
    require_user,
    router,
)


# --- projects ----------------------------------------------------------------

class ProjectSource(BaseModel):
    """Where a project's files come from, when they do not live here.

    `plugin` is the KIND of holder, `instance` the connected agent that holds
    this one, `path` the directory inside it. All three together, or none of
    them and the project is an ordinary one whose files this deployment
    stores."""
    plugin: str
    instance: str
    path: str = ""


class ProjectIn(BaseModel):
    name: str
    description: str | None = None
    source: ProjectSource | None = None
    #: The BASE set of aspects every file in this project is analysed for
    #: (`mpa_corpus.aspects`). Absent means nobody chose, which is not the same
    #: as `[]`: a graph with no annotations runs everything either way, and one
    #: WITH them runs only what no aspect gates. Worth asking for at creation —
    #: it is the answer that decides what the whole project costs.
    aspects: list[str] | None = None
    #: Whether the regular pipeline runs pick this project up at all.
    analysis_enabled: bool = True
    #: The access group it goes into. Absent: the group the asker reads in. The
    #: asker has to administer the group either way.
    group_id: int | None = None


class ProjectPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    #: Sent as an explicit null to clear the primary, absent to leave it alone —
    #: which is why this is not merely `int | None`.
    primary_file_id: int | None = None
    #: The project's base aspect set, replaced wholesale. Absent leaves it
    #: alone; `[]` clears it. Changing this re-resolves every file in the
    #: project and can put thousands of items into the backlog, so the response
    #: says how many files it touched.
    aspects: list[str] | None = None
    #: Switch the regular runs off or on again. Nothing computed is removed,
    #: and a demand for one thing in the project runs either way.
    analysis_enabled: bool | None = None
    #: Move the project to another access group — one the asker administers.
    group_id: int | None = None


def _visible_clause(alias: str = "p") -> tuple[str, list]:
    """`AND …` over `projects {alias}`: the projects the asker sees."""
    visible = access.visible_of()
    if visible is None:
        return "", []
    if not visible:
        return " AND 1 = 0", []
    return (f" AND {alias}.id IN ({','.join('?' for _ in visible)})",
            list(visible))


def _creatable_groups(conn, user: dict | None) -> list[dict]:
    """The groups the asker may create a project in: the group they read in,
    when they administer it (2026-10-15 — a new project goes where its maker
    is). Outside a request every group."""
    if user is None and access.current() is None:
        group_ids = None
    else:
        viewer = access.current()
        current = viewer.group() if viewer is not None \
            else access.current_group(conn, user)
        group_ids = [current] if current is not None and access.group_role(
            conn, user, current) == access.ADMIN else []
    rows = conn.execute("SELECT id, name FROM access_groups ORDER BY name")
    return [{"id": int(r["id"]), "name": r["name"]}
            for r in rows if group_ids is None or int(r["id"]) in group_ids]


@router.get("/api/projects")
def api_list_projects(limit: int = 200, offset: int = 0,
                      request: Request = None) -> dict:
    """The projects the asker sees (`access.visible_projects`), each with
    its group and what the asker may do to it."""
    user = optional_user(request) if request is not None else None
    conn = connect()
    try:
        seen, seen_params = _visible_clause()
        # Not a private one: the chat uploads are no project anybody keeps,
        # and their files are no holdings (`shared.holdings_sql`).
        total = conn.execute(
            f"SELECT COUNT(*) FROM projects p WHERE p.private = 0{seen}",
            seen_params).fetchone()[0]
        rows = conn.execute(
            f"""SELECT p.*, (SELECT COUNT(*) FROM files f
                            WHERE f.project_id = p.id
                              AND f.content_type <> ?) AS file_count
               FROM projects p WHERE p.private = 0{seen}
               ORDER BY p.id DESC LIMIT ? OFFSET ?""",
            (tree.FOLDER, *seen_params, limit, offset)).fetchall()
        # Here too, because this is the page the CREATE dialog stands on: the
        # base of a new project has to be offerable before any project is open.
        choice = _aspect_choice(conn)
        projects = [_project(r, r["file_count"], conn, user) for r in rows]
        groups = _creatable_groups(conn, user)
    finally:
        conn.close()
    return {"projects": projects, "total": total,
            # Where a new project may go; empty = the asker creates none.
            "creatable_groups": groups, **choice}


@router.post("/api/projects")
def api_create_project(body: ProjectIn, request: Request,
                       lang: str | None = None) -> dict:
    """A new project — here, or bound to a holder somewhere else.

    Without a source this is what it always was: an empty project whose files
    this deployment stores. With one, the project is bound to a connected agent
    and a directory inside it, and the listing is asked for immediately — the
    tree is what a person expects to see after pressing create, not after
    waiting for a sweep."""
    lang = normalize(lang)
    user = require_user(request, lang)
    name = _check_name(body.name, lang)
    conn = connect()
    try:
        group_id = access.group_for_new_project(conn, body.group_id, user)
        if group_id is None or conn.execute(
                "SELECT 1 FROM access_groups WHERE id = ?",
                (group_id,)).fetchone() is None:
            raise HTTPException(404, t("err.group.unknown", lang))
        role = access.group_role(conn, user, group_id)
        if role != access.ADMIN:
            raise HTTPException(403 if role else 404,
                                t("err.group.forbidden" if role
                                  else "err.group.unknown", lang))
        if body.source is not None and not user.get("isAdmin"):
            # A directory on somebody's machine is the deployment's, not a
            # group's: binding it decides what the corpus mirrors.
            raise HTTPException(403, t("err.source.admin_only", lang))
        connection = None
        if body.source is not None:
            connection = channel.get(body.source.instance)
            if connection is None:
                raise HTTPException(409, t("err.source.gone", lang))
        project_id = tree.create_project(conn, name, body.description,
                                         aspects=body.aspects,
                                         analysis_enabled=body.analysis_enabled)
        conn.execute("UPDATE projects SET group_id = ? WHERE id = ?",
                     (group_id, project_id))
        if body.source is not None:
            mirrors.bind(conn, project_id, body.source.plugin,
                         body.source.instance, body.source.path)
            # Binding by hand is a person answering the question a deleted
            # auto-project answered the other way. The refusal goes, so the
            # agent's configuration means what it says here again.
            mirrors.undecline(conn, body.source.plugin, body.source.instance,
                              body.source.path)
        conn.commit()
        row = conn.execute("SELECT * FROM projects WHERE id = ?",
                           (project_id,)).fetchone()
    finally:
        conn.close()
    if connection is not None:
        # The agent answers with inventory events, which the socket applies as
        # they arrive; this returns as soon as it has ASKED, so binding a
        # 50 000-file share does not hold the request open.
        threading.Thread(target=_ask_for_listing, name="mirror-sync",
                         args=(connection, project_id, body.source.path),
                         daemon=True).start()
    conn = connect()
    try:
        return _project(row, 0, conn, user)
    finally:
        conn.close()


def _ask_for_listing(connection, project_id: int, path: str) -> None:
    try:
        connection.call("sync", {"project_id": project_id, "path": path})
    except Exception:      # noqa: BLE001 -- the state lands in the tree, not here
        pass


@router.get("/api/project-sources")
def api_project_sources(request: Request, lang: str | None = None) -> dict:
    """What kinds of project can be created right now.

    Always the built-in one, plus one entry per plugin that has agents
    connected — with their instances and the directories each offers, because
    what a person may bind is what an agent listed and never what the host
    guessed. A plugin with no agent connected is absent rather than greyed out:
    it is not a thing that can be chosen, and a disabled row invites a support
    question about how to enable it."""
    lang = normalize(lang)
    user = require_user(request, lang)
    sources = [{
        "id": "builtin",
        "kind": "builtin",
        "name": t("projects.source.builtin", lang),
        "hint": t("projects.source.builtinHint", lang),
        "uploads": True,
        "instances": [],
    }]
    if not user.get("isAdmin"):
        # Binding a directory is the global admin's (`api_create_project`);
        # a group's admin creates projects whose files live here.
        return {"sources": sources}
    by_plugin: dict[str, list[dict]] = {}
    conn = connect()
    try:
        for instance in channel.instances():
            _annotate(conn, instance)
            by_plugin.setdefault(instance["plugin_id"], []).append(instance)
    finally:
        conn.close()
    for plugin_id, found in sorted(by_plugin.items()):
        sources.append({
            "id": plugin_id,
            "kind": "connector",
            "name": t("projects.source.connector", lang).replace("{plugin}", plugin_id),
            "hint": t("projects.source.connectorHint", lang),
            "uploads": any(i["uploads"] for i in found),
            "instances": found,
        })
    return {"sources": sources}


def _annotate(conn, instance: dict) -> None:
    """What the corpus already thinks about each directory an agent offers.

    Three states worth drawing differently, and none of them is a property of
    the agent: this one is already a project (so binding it again would make a
    second one over the same files), this one asks for a project of its own,
    and this one had one that somebody deleted — which is an offer a person may
    take up again by hand, and the only way back from a decline."""
    plugin_id = str(instance.get("plugin_id") or "")
    instance_id = str(instance.get("instance_id") or "")
    refused = mirrors.declined(conn, plugin_id, instance_id)
    for root in instance.get("roots") or ():
        path = str(root.get("path") or "")
        root["bound_project_id"] = mirrors.project_at(
            conn, plugin_id, instance_id, path)
        root["declined"] = path in refused


def _browsable_or_404(conn, project_id: int, user, lang: str):
    """The project row, for one who may browse its tree — else the refusal.

    The chat uploads are no project anybody browses: its tree is every
    person's folder (`uploads`). A project read in another group (2026-10-15)
    answers 409 so the page can offer to go there; one the asker may not see
    anywhere does not exist for them."""
    row = _project_or_404(conn, project_id, lang)
    if row["private"]:
        raise HTTPException(404, t("err.project.unknown", lang))
    visible = access.visible_of()
    if visible is not None and int(project_id) not in set(visible):
        elsewhere = access.group_of_project(conn, user, project_id) \
            if user is not None else None
        if elsewhere is not None:
            name = conn.execute("SELECT name FROM access_groups WHERE id = ?",
                                (elsewhere,)).fetchone()
            raise HTTPException(409, {
                "reason": "other_group", "group_id": elsewhere,
                "group_name": name["name"] if name else "",
                "message": t("err.project.other_group", lang,
                             group=name["name"] if name else "")})
        raise HTTPException(404, t("err.project.unknown", lang))
    return row


@router.get("/api/projects/{project_id}")
def api_get_project(project_id: int, lang: str | None = None,
                    request: Request = None,
                    whole: bool = Query(True, alias="tree")) -> dict:
    """The project, and with `tree` its whole tree.

    The projects page asks without it (2026-11-02) and reads a level at a time
    (`/children`), as the holdings list does: the whole tree of a mirrored
    directory, with every file's resolved aspects, was the wait before its
    first row. Whole is for whoever wants all of it at once."""
    lang = normalize(lang)
    user = optional_user(request) if request is not None else None
    conn = connect()
    try:
        row = _browsable_or_404(conn, project_id, user, lang)
        nodes = _nodes(tree.tree(conn, project_id),
                       _rights(conn, project_id),
                       _resolved_aspects(conn, project_id)) if whole else None
        choice = _aspect_choice(conn)
        unpublished = _unpublished(conn, project_id)
        source_scoped = _source_scoped(conn, project_id)
        project = _project(row, None, conn, user)
    finally:
        conn.close()
    # The catalogue travels with the project rather than being a route of its
    # own: the page needs it to draw a single control, and a second request for
    # a list of six names would be a second thing that can fail.
    return {"project": project, **({"tree": nodes} if whole else {}),
            **choice, "unpublished": unpublished,
            "source_scoped": source_scoped}


@router.get("/api/projects/{project_id}/children")
def api_project_children(project_id: int, parent_id: int | None = None,
                         lang: str | None = None,
                         request: Request = None) -> dict:
    """One level of a project's tree: the root, or what one folder holds.

    The holdings list opens a project to read it, and a mirrored directory
    holds thousands of files: the whole tree (`GET /api/projects/{id}`, with
    every file's resolved aspects) took long enough to read as a hang. The
    list asks for the level it draws and fetches a folder when it opens. A
    folder says how many entries it holds (`child_count`), so the surface can
    tell an empty folder from one not opened yet without asking, and every
    row what it ends up analysed for (`aspects_resolved`), which the projects
    page draws beside the selected one."""
    lang = normalize(lang)
    user = optional_user(request) if request is not None else None
    conn = connect()
    try:
        _browsable_or_404(conn, project_id, user, lang)
        if parent_id is not None:
            parent = conn.execute(
                "SELECT project_id, content_type FROM files WHERE id = ?",
                (int(parent_id),)).fetchone()
            if (parent is None or int(parent["project_id"]) != int(project_id)
                    or parent["content_type"] != tree.FOLDER):
                raise HTTPException(404, t("err.file.unknown", lang))
        rows = tree.children(conn, int(project_id), parent_id)
        nodes = _nodes(rows, _rights(conn, project_id),
                       _resolved_aspects(conn, project_id, level=True,
                                         parent_id=parent_id))
        folders = [n["id"] for n in nodes if n["is_folder"]]
        counts: dict[int, int] = {}
        if folders:
            marks = ",".join("?" * len(folders))
            for r in conn.execute(
                    f"SELECT parent_id, COUNT(*) AS n FROM files"
                    f" WHERE parent_id IN ({marks}) GROUP BY parent_id",
                    tuple(folders)):
                counts[int(r["parent_id"])] = int(r["n"])
        for node in nodes:
            if node["is_folder"]:
                node["child_count"] = counts.get(int(node["id"]), 0)
    finally:
        conn.close()
    return {"nodes": nodes}


@router.get("/api/projects/{project_id}/ancestors")
def api_project_ancestors(project_id: int, file_id: int,
                          lang: str | None = None,
                          request: Request = None) -> dict:
    """The folders above one file of the project, outermost first — what a
    tree read a level at a time opens to show a file it was sent to."""
    lang = normalize(lang)
    user = optional_user(request) if request is not None else None
    conn = connect()
    try:
        _browsable_or_404(conn, project_id, user, lang)
        row = conn.execute("SELECT project_id FROM files WHERE id = ?",
                           (int(file_id),)).fetchone()
        if row is None or int(row["project_id"]) != int(project_id):
            raise HTTPException(404, t("err.file.unknown", lang))
        return {"ancestors": tree.ancestors(conn, int(file_id))}
    finally:
        conn.close()


@router.patch("/api/projects/{project_id}")
def api_update_project(project_id: int, body: ProjectPatch, request: Request,
                       lang: str | None = None) -> dict:
    """Rename, redescribe, or name the primary file. `primary_file_id: null`
    clears it; leaving the field out leaves it as it is.

    The project's admins only (`manage`); `group_id` moves it to another group,
    which the asker has to administer as well."""
    lang = normalize(lang)
    fields = body.model_dump(exclude_unset=True)
    conn = connect()
    try:
        _project_or_404(conn, project_id, lang)
        user = require_project(conn, request, project_id, "manage", lang)
        if fields.get("group_id") is not None:
            target = int(fields["group_id"])
            if conn.execute("SELECT 1 FROM access_groups WHERE id = ?",
                            (target,)).fetchone() is None:
                raise HTTPException(404, t("err.group.unknown", lang))
            if access.group_role(conn, user, target) != access.ADMIN:
                raise HTTPException(403, t("err.group.not_admin_of_target",
                                           lang))
            conn.execute("UPDATE projects SET group_id = ? WHERE id = ?",
                         (target, project_id))
        if "name" in fields:
            conn.execute("UPDATE projects SET name = ? WHERE id = ?",
                         (_check_name(fields["name"], lang), project_id))
        if "description" in fields:
            conn.execute("UPDATE projects SET description = ? WHERE id = ?",
                         (fields["description"], project_id))
        if "primary_file_id" in fields:
            try:
                tree.set_primary(conn, project_id, fields["primary_file_id"])
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        resolved = None
        if "aspects" in fields:
            # Re-resolves every file in the project. Reported back because this
            # is the one gesture here that can put thousands of items into the
            # backlog, and a person pressing it should see the size of what they
            # just started.
            resolved = tree.set_project_aspects(conn, project_id,
                                                fields["aspects"])
        if fields.get("analysis_enabled") is not None:
            tree.set_project_analysis(conn, project_id,
                                      fields["analysis_enabled"])
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?",
                     (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                      project_id))
        conn.commit()
        row = conn.execute("SELECT * FROM projects WHERE id = ?",
                           (project_id,)).fetchone()
        out = _project(row, None, conn, user)
    finally:
        conn.close()
    if resolved is not None:
        out["files_resolved"] = resolved
    return out


@router.delete("/api/projects/{project_id}")
def api_delete_project(project_id: int, request: Request,
                       lang: str | None = None) -> dict:
    """The project and every file in it, with everything the analysis derived.
    Its admins only; a write share changes files, not the project."""
    lang = normalize(lang)
    conn = connect()
    try:
        row = _project_or_404(conn, project_id, lang)
        require_project(conn, request, project_id, "manage", lang)
        if row["source_instance"]:
            # A holder that offers this directory with `create = "auto"` would
            # bind a new project to it on its next reconnect, five seconds
            # later, forever. The row below is what makes a delete a decision
            # rather than a pause. It says nothing about the FILES: they stay
            # where they are, on somebody's disk, untouched.
            mirrors.decline(conn, str(row["source_plugin"] or ""),
                            str(row["source_instance"]),
                            str(row["source_path"] or ""))
        keys = corpus_files.purge_project(conn, project_id)
        conn.execute("DELETE FROM project_shares WHERE project_id = ?",
                     (project_id,))
        conn.commit()
    finally:
        conn.close()
    corpus_files.drop_blobs(get_blobs(), keys)
    return {"ok": True, "id": project_id}
