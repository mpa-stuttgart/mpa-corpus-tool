"""What more than one module of the project routes needs: the router they
all register on, the admission checks, a project's rights and resolved
aspects, and the shapes a project and a tree node are answered in."""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.data import access
from backend.i18n import t
from backend.services.corpus import channel
from mpa_corpus import graph as pipelines
from mpa_corpus import tree


#: The one router every module of this package registers on. `backend.api`
#: mounts it as before, so every URL, and the order they match in, stays.
router = APIRouter()


def _package():
    """The package, whose admission checks every route module goes through:
    the routes live in several modules, and one stand-in on the package (a
    test's) has to answer for all of them."""
    from backend.api.routes import projects as package
    return package


def require_admin(*args, **kwargs):
    """`backend.api.deps.require_admin`, looked up on the package at call time."""
    return _package().require_admin(*args, **kwargs)


def require_machine(*args, **kwargs):
    """`backend.api.deps.require_machine`, looked up on the package at call time."""
    return _package().require_machine(*args, **kwargs)


def require_project(*args, **kwargs):
    """`backend.api.deps.require_project`, looked up on the package at call time."""
    return _package().require_project(*args, **kwargs)


def require_user(*args, **kwargs):
    """`backend.api.deps.require_user`, looked up on the package at call time."""
    return _package().require_user(*args, **kwargs)

#: What may stand in one segment of `path_in_project`. A name is part of a
#: storage key and, on a directory agent's machine, of a file system path —
#: so the separators and the Windows-reserved characters are out, and so is a name
#: that walks upwards.
_BAD_NAME = re.compile(r'[/\\:*?"<>|\x00-\x1f]')
_NAME_MAX = 200


def _check_name(name: str, lang: str) -> str:
    name = (name or "").strip()
    if not name or name in (".", "..") or _BAD_NAME.search(name) \
            or len(name) > _NAME_MAX:
        raise HTTPException(400, t("err.project.bad_name", lang))
    return name


def _project_or_404(conn, project_id: int, lang: str):
    row = conn.execute("SELECT * FROM projects WHERE id = ?",
                       (project_id,)).fetchone()
    if row is None:
        raise HTTPException(404, t("err.project.unknown", lang))
    return row


def _file_or_404(conn, file_id: int, lang: str):
    row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        raise HTTPException(404, t("err.file.unknown", lang))
    return row


def _rights(conn, project_id: int) -> dict:
    """What may be done to this project's tree, and who decided it.

    For a project that lives here the answer is everything: the host owns the
    shape of the tree and the bytes under it.

    For one bound to a holder the tree is a reflection of somebody's directory,
    and every gesture is a question for the machine that holds it. Until
    2026-09-09 the answer was always no, and for a good reason: a row deleted
    here came back as a new file at the next listing, and a row renamed here
    came back under its old name AND was removed as unseen — both operations
    were lies with a delay on them. The way to make them true is not to hide
    them but to FORWARD them, and whether they may be forwarded is the
    holder's to say: a source in the agent's configuration file names what it
    allows (`write = ["upload", "delete", "rename"]`), one permission per
    gesture, because a read-only archive and somebody's working folder can be
    mirrored by one agent and are not the same amount of trust.

    An agent that is not connected permits nothing. Not because its files are
    gone — they are not, and nothing here removes them — but because a change
    nobody can carry out must not be recorded as though somebody had.

    Asked of the PROJECT and not of the file: a folder in a mirrored tree is
    the holder's folder too, and a file uploaded into a mirrored project lands
    under the bound directory like everything else there."""
    row = conn.execute(
        "SELECT source_plugin, source_instance, source_path FROM projects"
        " WHERE id = ?", (project_id,)).fetchone()
    instance_id = str(row["source_instance"] or "") if row else ""
    if not instance_id:
        return {"mirror": False, "connected": True, "offered": True,
                "upload": True, "delete": True, "rename": True}
    connection = channel.get(instance_id)
    if connection is None:
        return {"mirror": True, "connected": False, "offered": None,
                "upload": False, "delete": False, "rename": False}
    path = str(row["source_path"] or "")
    instance = connection.instance
    return {"mirror": True, "connected": True,
            # Connected and NOT offering this directory any more: it was
            # renamed, moved away, or taken out of the agent's configuration.
            # The files stay — this platform keeps what it needs and is not a
            # second copy of that share — and nothing more arrives from it.
            "offered": instance.offer(path) is not None,
            "upload": instance.permits(path, "upload"),
            "delete": instance.permits(path, "delete"),
            "rename": instance.permits(path, "rename")}


def _refuse_unless(rights: dict, permission: str, lang: str) -> None:
    """The one refusal, worded once — and worded differently for the three
    reasons it happens, because "the holder is not connected" and "this
    directory is read-only" send a person to two different places."""
    if rights[permission]:
        return
    if not rights["connected"]:
        raise HTTPException(409, t("err.source.gone", lang))
    if rights["offered"] is False:
        raise HTTPException(409, t("err.source.not_offered", lang))
    raise HTTPException(409, t(f"err.mirror.no_{permission}", lang))


def _resolved_aspects(conn, project_id: int, *, level: bool = False,
                      parent_id: int | None = None) -> dict[int, list[str]]:
    """What every file of this project ends up analysed for, by id.

    Read from `file_aspects` — the resolved answer the derivation itself uses —
    and in one query, because the tree has a row per file and asking per row is
    the shape that makes a two-hundred-file project slow for a display.

    The DIFFERENCE from a row's own `aspects` is what the surface needs: one is
    editable there, the other is the conclusion (the project's base, plus every
    folder above it). Drawing only the conclusion makes an inherited aspect look
    like something a person could clear on that file, and clearing it would
    appear to do nothing.
    """
    out: dict[int, list[str]] = {}
    # `level` narrows it to what `parent_id` holds (`None` = the root): a page
    # that reads a level at a time asks for the rows it draws.
    where, params = " WHERE f.project_id = ?", [int(project_id)]
    if level and parent_id is None:
        where += " AND f.parent_id IS NULL"
    elif level:
        where += " AND f.parent_id = ?"
        params.append(int(parent_id))
    for row in conn.execute(
            "SELECT a.file_id, a.aspect FROM file_aspects a"
            " JOIN files f ON f.id = a.file_id" + where +
            " ORDER BY a.file_id, a.aspect", tuple(params)):
        out.setdefault(int(row["file_id"]), [])
        if row["aspect"] not in out[int(row["file_id"])]:
            out[int(row["file_id"])].append(str(row["aspect"]))
    return out


def _unpublished(conn, project_id: int) -> int:
    """How many files of this project have no text in the corpus at all.

    A NUMBER instead of a feeling, and it is the one figure that makes a bad
    annotation visible. A file nobody asked for text about is not in the
    publish step's scope, so it is in no progress bar and no backlog: the run
    says done, every counter is right, and the report is simply not there. That
    is the accepted cost of letting a person choose (§6.2 of the design) — on
    condition that they can SEE it.

    The live projection's row (`step_key = ''`, the primary pipeline's copy),
    because that is what a read naming no data state finds. Folders are not
    files and a file with an empty text counts as unpublished: an empty string
    is what "nothing published" looks like in that table.
    """
    row = conn.execute(
        "SELECT COUNT(*) FROM files f WHERE f.project_id = ?"
        " AND f.content_type <> ?"
        " AND NOT EXISTS (SELECT 1 FROM file_text t WHERE t.file_id = f.id"
        "                 AND t.file_version = f.content_version"
        "                 AND t.step_key = '' AND t.char_count > 0)",
        (int(project_id), tree.FOLDER)).fetchone()
    return int(row[0]) if row else 0


def _source_scoped(conn, project_id: int) -> int:
    """How many files of this project take their scope from their source
    (`files.source_aspects`) — and so do not follow the project's. Said beside
    the project's scope, because changing it does nothing to them, and a
    person lowering it for a share of logs should see that the logs were
    never on it."""
    row = conn.execute(
        "SELECT COUNT(*) FROM files WHERE project_id = ?"
        " AND source_aspects IS NOT NULL", (int(project_id),)).fetchone()
    return int(row[0]) if row else 0


def _project_pipeline(conn, project_id: int) -> dict | None:
    """The primary pipeline of the group that holds a project — whose
    analysis its scope is (`mpa_corpus.domains`)."""
    row = conn.execute("SELECT group_id FROM projects WHERE id = ?",
                       (int(project_id),)).fetchone()
    group = row["group_id"] if row is not None else None
    domain = access.domain_of_group(conn, group)
    return pipelines.active_pipeline_or_none(conn, domain) \
        or pipelines.active_pipeline_or_none(conn)


def _aspect_choice(conn) -> dict:
    """What the scope control draws: the catalogue, the words and order of the
    aspects in it (the levels), and the pipeline a preview of "what runs" is
    asked of."""
    from mpa_corpus import aspects as aspect_gates

    # The group the page reads in analyses its projects (`mpa_corpus.domains`).
    domain = access.current_domain(conn)
    pipeline = pipelines.active_pipeline_or_none(conn, domain) \
        or pipelines.active_pipeline_or_none(conn)
    if pipeline is None:
        return {"aspect_catalog": [], "aspect_levels": [],
                "aspect_pipeline_id": None}
    catalog = aspect_gates.catalog(pipeline.get("nodes") or [])
    defined = aspect_gates.configured_levels(conn, pipelines.SEED_LEVELS, domain)
    return {"aspect_catalog": pipelines.aspect_order(catalog),
            "aspect_levels": aspect_gates.levels(defined, catalog),
            "aspect_pipeline_id": int(pipeline["id"])}


class AspectLevelsIn(BaseModel):
    """The whole list, in order. `null` forgets the operator's list and the
    seed's apply again."""
    levels: list[dict] | None


class AspectChangeIn(BaseModel):
    """A proposed annotation: the project's base, or what `file_id` says.
    `aspects: null` with a `file_id` proposes "follow the source again" on a
    file whose source set its scope (`aspects.base_of`)."""
    aspects: list[str] | None
    file_id: int | None = None


def _levels_payload(conn, pipeline_id: int | None) -> dict:
    """What the levels dialog edits, and against which graph it is read.

    Every level, served or not: the dialog is where one that the graph cannot
    serve is SEEN (and why the picker hides it) — dropping it here as the
    picker does would make it look deleted. `served` is asked of the pipeline
    the dialog was opened from, the active one by default."""
    from mpa_corpus import aspects as aspect_gates
    domain = access.current_domain(conn)
    pipeline = (pipelines.get_pipeline(conn, pipeline_id)
                if pipeline_id is not None
                else pipelines.active_pipeline_or_none(conn, domain))
    catalog = aspect_gates.catalog((pipeline or {}).get("nodes") or [])
    defined = aspect_gates.configured_levels(conn, pipelines.SEED_LEVELS, domain)
    return {
        "levels": [{**level, "served": aspect_gates.servable(level, catalog)}
                   for level in defined],
        # What "back to the defaults" would give, so the dialog can show it
        # before anybody commits to it.
        "defaults": aspect_gates.as_levels(pipelines.SEED_LEVELS),
        "customized": aspect_gates.levels_customized(conn, domain),
        "catalog": pipelines.aspect_order(catalog),
        "pipeline_id": int(pipeline["id"]) if pipeline else None,
    }


def _nodes(rows, rights: dict | None = None,
           resolved: dict[int, list[str]] | None = None) -> list[dict]:
    """Tree nodes in the shape the surface reads. `is_folder` is derived rather
    than sent as a raw content type: the client should branch on the fact, not
    on a string whose spelling it would have to know.

    Takes both a `tree.tree()` node (a dict, with `children`) and a plain row,
    so a single created file and a whole tree come back looking the same.

    `can_rename` and `can_delete` travel with the node rather than being worked
    out in the browser, because the answer is the holder's and the client has
    no way to ask: it would have to know that a `storage_plugin` of a certain
    spelling means the platform's own store. Two flags because they are two
    questions, and since 2026-09-09 two answers — an agent's source may allow
    a delete and no rename, and the interface must draw exactly what the
    holder allows and nothing beside it."""
    out = []
    for row in rows:
        row = dict(row)
        node = {
            "id": row["id"],
            "parent_id": row["parent_id"],
            "name": row["name"],
            "path": row["path_in_project"],
            "content_type": row["content_type"],
            "is_folder": row["content_type"] == tree.FOLDER,
            "storage_plugin": row["storage_plugin"],
            "content_version": row["content_version"],
            "state": row["state"],
            "size": row["file_size"],
            "parts": row["parts"],
            "part_type": row["part_type"],
            # What this row ADDS, and not what it ends up with. The two are
            # different questions and the surface needs both: this one is
            # editable, the resolved set is not. Shown as `null` when the row
            # adds nothing, so an inherited aspect never looks like an
            # annotation somebody could clear here.
            "aspects": _aspect_list(row.get("aspects")),
            # And what it ends up with, which is the other question: the
            # project's base plus every folder above this row. Not editable
            # here, and the surface has to be able to tell the two apart.
            "aspects_resolved": (resolved or {}).get(int(row["id"]), []),
            # The scope the file's SOURCE set (a rule of a directory agent),
            # `null` where none did. Where it is set it is this file's base in
            # place of the project's, and the row's own set replaces it rather
            # than adding to it (`aspects.base_of`) — `[]` and `null` are two
            # answers there, and the surface draws them apart.
            "source_aspects": _scope_list(row.get("source_aspects")),
            # The name the file ARRIVED under, which is not `name`: a rename
            # changes the leaf in the tree and deliberately leaves this alone
            # (the report number is parsed from it). It is what a citation has
            # always named and what a download should be called — not how
            # anything is addressed, which is the id beside it.
            "filename": row["filename"],
            "can_rename": rights is None or bool(rights["rename"]),
            "can_delete": rights is None or bool(rights["delete"]),
        }
        if "children" in row:
            node["children"] = _nodes(row["children"], rights, resolved)
        out.append(node)
    return out


def _source(row) -> dict:
    """Where a project's files come from — which is also who may change them.

    `builtin` is not a plugin and is deliberately not named as one: the bytes
    are in this platform's own store (`mpa_corpus.storage.BlobStorage`, the
    fallback provider the host registers itself), and there is no third party
    between the upload and the disk. A mirror names the plugin that holds it
    and the instance of that plugin — `dir` is a kind of holder, the laptop
    and the file server are two — and says whether that instance is reachable
    right now, because not reachable is not gone but it IS a reason a viewer
    finds no bytes."""
    instance = row["source_instance"]
    if not instance:
        return {"kind": "builtin", "plugin": None, "instance": None,
                "path": None, "connected": True, "offered": True,
                "permissions": ["upload", "delete", "rename"]}
    path = str(row["source_path"] or "")
    connection = channel.get(instance)
    offer = connection.instance.offer(path) if connection is not None else None
    return {"kind": "mirror", "plugin": row["source_plugin"],
            "instance": instance, "path": path,
            "connected": connection is not None,
            # Three values, and the middle one is the point: `None` means the
            # agent is away and nobody can say, `False` that it is here and no
            # longer offers this directory. The second is worth showing — what
            # is in the corpus stays readable, and nothing new will come.
            "offered": None if connection is None else offer is not None,
            "permissions": sorted(str(p) for p in (offer.get("write") or ()))
                           if offer else []}


def _group(conn, row) -> dict | None:
    """The group a project belongs to, by id and name; None for none."""
    gid = row["group_id"]
    if gid is None:
        return None
    found = conn.execute("SELECT id, name FROM access_groups WHERE id = ?",
                         (int(gid),)).fetchone()
    return {"id": int(found["id"]), "name": found["name"]} if found else None


def _permissions(conn, user: dict | None, project_id: int) -> dict:
    """What the asker may do here, for the surface to draw only what works —
    the server refuses the rest anyway (`deps.require_project`). Outside a
    request (a caller in this process) nobody is asking and nothing is held
    back."""
    if user is None and access.current() is None:
        level = "manage"
    else:
        level = access.project_level(conn, user, project_id)
    return {"level": level,
            "write": access.allows(level, "write"),
            "manage": access.allows(level, "manage")}


def _project(row, file_count: int | None = None, conn=None,
             user: dict | None = None) -> dict:
    out = {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "primary_file_id": row["primary_file_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "source": _source(row),
        # The project's base aspect set. `null` and `[]` are different answers —
        # nobody chose, against chosen to be nothing — and the surface has to be
        # able to tell them apart to know whether to ask.
        "aspects": _aspect_list(row["aspects"]),
        # Whether the regular runs pick this project up. Off removes nothing
        # and does not stop a demand for one thing in it.
        "analysis_enabled": bool(row["analysis_enabled"]),
    }
    if file_count is not None:
        out["file_count"] = file_count
    if conn is not None:
        out["group"] = _group(conn, row)
        out["permissions"] = _permissions(conn, user, int(row["id"]))
        out["shared"] = conn.execute(
            "SELECT COUNT(*) FROM project_shares WHERE project_id = ?",
            (int(row["id"]),)).fetchone()[0] > 0
    return out


def _scope_list(raw):
    """A stored scope where empty is an answer: a list, `[]` included, or
    `null` when nothing was said."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, (list, tuple)):
        return sorted(str(n) for n in raw)
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return sorted(str(n) for n in parsed) if isinstance(parsed, list) else None


def _aspect_list(raw):
    """A stored aspect set for the wire: a list, or `null` when nothing was
    chosen. Never raises on a malformed value — a project row is read on every
    listing, and one bad write must not take the whole page down."""
    return _scope_list(raw) if raw else None
