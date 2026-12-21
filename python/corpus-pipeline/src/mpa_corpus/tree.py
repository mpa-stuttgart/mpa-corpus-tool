"""The project and its file tree — the shape the corpus has since stage 1.

A project is a unit of work with a MULTI-LEVEL tree of files below it. A folder
is a `files` row with `content_type = FOLDER` and no storage, so the tree has
one kind of node and one kind of parenthood; nothing here special-cases a
directory except the absence of bytes.

Two keys describe the same edge on purpose. `parent_id` is the structure —
what a move changes, what a listing walks. `path_in_project` is that structure
flattened to a string, and it carries the UNIQUE constraint, because "no two
siblings share a name" is a statement about a path and SQLite cannot express it
over a recursive parent chain. They are kept in step here and nowhere else:
every write in this module that changes a name or a parent repaths the subtree
below it in the same transaction.

A node may also be PLACED among its siblings (`sort_index`, stage 9). Zero
means nobody has said, and then the natural order decides — folders first, then
by path, which is what every listing looked like before and what most of them
still look like. Placing one node numbers its whole sibling group 1..n: a
half-ordered group cannot answer "is this one above that one" for every pair,
and a listing that cannot answer that is not an order.

`primary_file_id` is the file that stands for its project — the one the surface
opens, and whose extracted metadata is read as the project's. It is a hint for
people, never an identity: a citation names a file, never a project, because
the primary file may change and a quotation may not.
"""
from __future__ import annotations

import time

from mpa_corpus import storage

#: A folder is a file row without bytes. The IANA type for a directory, so a
#: content-type registry (stage 2) needs no separate concept for it.
FOLDER = "inode/directory"

#: What a storage provider is called when the host holds the bytes itself —
#: `storage.HOST_PROVIDER`, named here too because a file row is written from
#: this module. One definition: the value is in `files.storage_plugin` on every
#: existing row, so the two spellings drifting apart is a corpus whose bytes
#: nobody can find.
BUILTIN_STORAGE = storage.HOST_PROVIDER


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _join(parent_path: str | None, name: str) -> str:
    return f"{parent_path}/{name}" if parent_path else name


def _row(conn, file_id: int):
    return conn.execute(
        "SELECT id, project_id, parent_id, name, path_in_project, content_type,"
        " sort_index FROM files WHERE id = ?", (file_id,)).fetchone()


#: How siblings sort, written once because three queries read it and a listing
#: that disagrees with itself is worse than either order. `sort_index` first —
#: it is the only one of the three that somebody stated on purpose — and 0 for
#: everything nobody placed, which is why an untouched project looks exactly as
#: it did before placements existed.
_ORDER = "sort_index, content_type <> ?, {}"


def _touch(conn, project_id: int) -> None:
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?",
                 (_now(), project_id))


# --- projects ----------------------------------------------------------------

def create_project(conn, name: str, description: str | None = None,
                   aspects: list[str] | None = None,
                   analysis_enabled: bool = True) -> int:
    """A new, empty project. Its primary file is set once a file is in it.

    `aspects` is the BASE set every file in it is analysed for
    (`mpa_corpus.aspects`). None is not the same as `[]`: none means nobody has
    chosen, which is how every project made before aspects existed reads, and
    then only the steps no aspect gates run. A project created with a base set
    has nothing to resolve yet — it holds no files — so the resolution happens
    as files arrive (`_insert`).

    `analysis_enabled` is whether the regular runs pick the project up at all
    (`aspects.paused_sql`).
    """
    now = _now()
    cur = conn.execute(
        "INSERT INTO projects (name, description, primary_file_id,"
        " created_at, updated_at, aspects, analysis_enabled)"
        " VALUES (?,?,NULL,?,?,?,?)",
        (name, description, now, now, _aspects_json(aspects),
         1 if analysis_enabled else 0))
    return int(cur.lastrowid)


def set_project_analysis(conn, project_id: int, enabled: bool) -> None:
    """Switch the regular runs on or off for a project.

    Nothing to resolve and nothing to delete: the gate reads the column
    directly, so what was computed stays and switching it back on makes the
    open work visible again by itself.
    """
    conn.execute("UPDATE projects SET analysis_enabled = ?, updated_at = ?"
                 " WHERE id = ?",
                 (1 if enabled else 0, _now(), int(project_id)))


def _aspects_json(names) -> str | None:
    """A wanted set for storage. NULL when nothing was chosen — distinct from an
    empty array, which would say "analysed for nothing at all"."""
    import json
    clean = sorted({str(n).strip() for n in (names or ()) if str(n).strip()})
    return json.dumps(clean, ensure_ascii=False) if clean else None


def set_project_aspects(conn, project_id: int, names) -> int:
    """Change a project's base set and re-resolve every file in it.

    Returns how many files were touched, which is what the interface reports —
    changing a base is the one gesture here that can put thousands of items into
    the backlog, and it should say so before and after.
    """
    from mpa_corpus import aspects as aspect_gates
    conn.execute("UPDATE projects SET aspects = ?, updated_at = ?"
                 " WHERE id = ?",
                 (_aspects_json(names), _now(), int(project_id)))
    return aspect_gates.resolve_project(conn, int(project_id))


def set_file_aspects(conn, file_id: int, names) -> int:
    """Change what one row ADDS, and re-resolve it and everything under it.

    The subtree, because a folder hands its set down: annotating `Anlagen/` has
    to reach the reports inside it, and nothing else would notice.
    """
    from mpa_corpus import aspects as aspect_gates
    row = _row(conn, file_id)
    if row is None:
        raise ValueError(f"no such file: {file_id}")
    conn.execute("UPDATE files SET aspects = ? WHERE id = ?",
                 (_own_json(conn, int(file_id), names), int(file_id)))
    _touch(conn, int(row["project_id"]))
    return aspect_gates.resolve_subtree(conn, int(file_id))


def _own_json(conn, file_id: int, names) -> str | None:
    """A row's own set for storage. On a file whose source set its scope the
    own set REPLACES that scope (`aspects.base_of`), so there `[]` ("analysed
    for nothing") and NULL ("follow the source") are two answers and both are
    kept. Everywhere else an empty set adds nothing, and is stored as NULL as
    it always was."""
    if names is None:
        return None
    row = conn.execute("SELECT source_aspects FROM files WHERE id = ?",
                       (int(file_id),)).fetchone()
    if row is not None and row["source_aspects"] is not None:
        return scope_json(names)
    return _aspects_json(names)


def scope_json(names) -> str:
    """A set where empty is an answer: `[]` and not NULL."""
    import json
    return json.dumps(sorted({str(n).strip() for n in (names or ())
                              if str(n).strip()}), ensure_ascii=False)


def set_source_aspects(conn, file_id: int, names) -> bool:
    """Set the scope a file's SOURCE says it has (`None`: no rule said one),
    and re-resolve the file. Returns whether it changed.

    Only the mirror calls this (`mpa_corpus.mirror`): it is the source's word,
    carried over at every listing. What a person chose on the file
    (`files.aspects`) is not touched — it replaces the source's scope for as
    long as it is set, whatever the source says next."""
    from mpa_corpus import aspects as aspect_gates
    stored = None if names is None else scope_json(names)
    row = conn.execute("SELECT source_aspects FROM files WHERE id = ?",
                       (int(file_id),)).fetchone()
    if row is None or row["source_aspects"] == stored:
        return False
    conn.execute("UPDATE files SET source_aspects = ? WHERE id = ?",
                 (stored, int(file_id)))
    aspect_gates.resolve_file(conn, int(file_id))
    return True


def set_primary(conn, project_id: int, file_id: int | None) -> None:
    """Name the file that stands for the project, or clear it with None.

    Refuses a file from another project and refuses a folder: both would make
    the surface open something that is not the project's content."""
    if file_id is not None:
        row = _row(conn, file_id)
        if row is None or int(row["project_id"]) != int(project_id):
            raise ValueError(f"file {file_id} is not in project {project_id}")
        if row["content_type"] == FOLDER:
            raise ValueError(f"file {file_id} is a folder")
    conn.execute("UPDATE projects SET primary_file_id = ?, updated_at = ?"
                 " WHERE id = ?", (file_id, _now(), project_id))


# --- nodes -------------------------------------------------------------------

def add_folder(conn, project_id: int, name: str,
               parent_id: int | None = None) -> int:
    return _insert(conn, project_id, name, FOLDER, parent_id,
                   storage_plugin=None, storage_ref=None, fields={})


def add_file(conn, project_id: int, name: str, content_type: str,
             storage_plugin: str | None, storage_ref: str | None,
             parent_id: int | None = None, **fields) -> int:
    """One file in the tree. `fields` carries whatever the ingest already knows
    about it (filename, mpa_no, parts, file_size, …) — the columns that stage 2
    moves into extracted metadata and that no caller should have to name
    positionally in the meantime."""
    return _insert(conn, project_id, name, content_type, parent_id,
                   storage_plugin, storage_ref, fields)


_FIELDS = ("filename", "mpa_no", "doc_type", "title_guess",
           "parts", "part_type", "native_chars", "file_size", "order_no",
           "project",
           "inserted_at", "state", "content_version",
           "content_revision", "content_checked_at", "content_changed_at",
           "source_aspects")


def _insert(conn, project_id: int, name: str, content_type: str,
            parent_id: int | None, storage_plugin: str | None,
            storage_ref: str | None, fields: dict) -> int:
    unknown = set(fields) - set(_FIELDS)
    if unknown:
        raise ValueError(f"unknown file fields: {sorted(unknown)}")
    if parent_id is not None:
        parent = _row(conn, parent_id)
        if parent is None or int(parent["project_id"]) != int(project_id):
            raise ValueError(f"parent {parent_id} is not in project {project_id}")
        if parent["content_type"] != FOLDER:
            raise ValueError(f"parent {parent_id} is not a folder")
        path = _join(parent["path_in_project"], name)
    else:
        path = name

    cols = ["project_id", "parent_id", "name", "path_in_project",
            "content_type", "storage_plugin", "storage_ref", "sort_index"]
    vals = [project_id, parent_id, name, path, content_type,
            storage_plugin, storage_ref,
            _arrival_index(conn, project_id, parent_id)]
    for key in _FIELDS:
        if key in fields:
            cols.append(key)
            vals.append(fields[key])
    placeholders = ",".join("?" for _ in cols)
    cur = conn.execute(
        f"INSERT INTO files ({','.join(cols)}) VALUES ({placeholders})",
        tuple(vals))
    file_id = int(cur.lastrowid)
    # A row that has just arrived inherits: its project's base, and every folder
    # it landed under. Resolved HERE rather than by whoever calls this, because
    # a file whose set was never resolved is a file no gated step will ever
    # compute — and it would look exactly like a file nobody wants anything
    # from.
    from mpa_corpus import aspects as aspect_gates
    aspect_gates.resolve_file(conn, file_id)
    _touch(conn, project_id)
    return file_id


def _sibling_ids(conn, project_id: int, parent_id: int | None) -> list[int]:
    """One sibling group in the order it is shown, ids only."""
    if parent_id is None:
        sql = ("SELECT id FROM files WHERE project_id = ? AND parent_id IS NULL"
               " ORDER BY " + _ORDER.format("name"))
        args: tuple = (project_id, FOLDER)
    else:
        sql = ("SELECT id FROM files WHERE project_id = ? AND parent_id = ?"
               " ORDER BY " + _ORDER.format("name"))
        args = (project_id, parent_id, FOLDER)
    return [int(r[0]) for r in conn.execute(sql, args)]


def _arrival_index(conn, project_id: int, parent_id: int | None) -> int:
    """What a node joining this group is numbered.

    At the END if the group is placed, and 0 if it is not — which is the whole
    rule in one line: an upload into an arranged folder goes last, because that
    is where a new thing goes; an upload into an unarranged one changes
    nothing, because there was nothing to change."""
    if parent_id is None:
        row = conn.execute(
            "SELECT MAX(sort_index) FROM files WHERE project_id = ?"
            " AND parent_id IS NULL", (project_id,)).fetchone()
    else:
        row = conn.execute(
            "SELECT MAX(sort_index) FROM files WHERE project_id = ?"
            " AND parent_id = ?", (project_id, parent_id)).fetchone()
    highest = int(row[0]) if row and row[0] else 0
    return highest + 1 if highest else 0


def place(conn, file_id: int, before_id: int | None) -> None:
    """Put a node at a spot among its siblings: directly before `before_id`, or
    last when that is None.

    Numbers the WHOLE group 1..n, not just the node that moved. A group where
    some rows are placed and others are not cannot say which of two rows comes
    first — the placed one would win over a neighbour that was simply never
    touched, which is an order nobody chose. Numbering all of them makes the
    arrangement on screen the arrangement in the database, once, and every
    later question about it has one answer.

    Renumbering from 1 also means 0 keeps meaning "nobody has said": a group
    that has never been arranged is still ordered by folders-first-then-name,
    and this migration-free default is what the whole corpus looks like today.
    """
    row = _row(conn, file_id)
    if row is None:
        raise ValueError(f"no file {file_id}")
    project_id = int(row["project_id"])
    parent_id = row["parent_id"]

    if before_id is not None:
        if int(before_id) == int(file_id):
            raise ValueError("a node cannot be placed before itself")
        anchor = _row(conn, before_id)
        if anchor is None or int(anchor["project_id"]) != project_id:
            raise ValueError(f"no sibling {before_id} in project {project_id}")
        same = (anchor["parent_id"] is None and parent_id is None) or (
            anchor["parent_id"] is not None and parent_id is not None
            and int(anchor["parent_id"]) == int(parent_id))
        if not same:
            raise ValueError(f"{before_id} is not a sibling of {file_id}")

    order = [i for i in _sibling_ids(conn, project_id, parent_id)
             if i != int(file_id)]
    at = order.index(int(before_id)) if before_id is not None else len(order)
    order.insert(at, int(file_id))
    for index, node_id in enumerate(order, start=1):
        conn.execute("UPDATE files SET sort_index = ? WHERE id = ?",
                     (index, node_id))
    _touch(conn, project_id)


def move(conn, file_id: int, parent_id: int | None,
         name: str | None = None) -> None:
    """Move a node, rename it, or both — and repath everything below it.

    Refuses a move into its own subtree; without the check a folder dragged
    into its own child would leave a cycle that no listing terminates on.

    Says nothing about WHERE among its new siblings it lands beyond the
    default — that is `place`, and a drag that means both calls both."""
    row = _row(conn, file_id)
    if row is None:
        raise ValueError(f"no file {file_id}")
    project_id = int(row["project_id"])
    name = name or row["name"]

    if parent_id is not None:
        parent = _row(conn, parent_id)
        if parent is None or int(parent["project_id"]) != project_id:
            raise ValueError(f"parent {parent_id} is not in project {project_id}")
        if parent["content_type"] != FOLDER:
            raise ValueError(f"parent {parent_id} is not a folder")
        if int(parent_id) == int(file_id) or _is_descendant(conn, parent_id, file_id):
            raise ValueError("a node cannot move into its own subtree")
        new_path = _join(parent["path_in_project"], name)
    else:
        new_path = name

    old_path = row["path_in_project"]
    same_parent = (row["parent_id"] is None and parent_id is None) or (
        row["parent_id"] is not None and parent_id is not None
        and int(row["parent_id"]) == int(parent_id))
    # A node that changes folders JOINS a group, and joins it the way anything
    # else does: at the end of an arranged one, unnumbered in an unarranged
    # one. Carrying its old number across would drop it into the middle of a
    # group it has never been in, at whatever position it held in another.
    # Staying put keeps it, because staying put is not a placement.
    sort_index = row["sort_index"] if same_parent \
        else _arrival_index(conn, project_id, parent_id)
    conn.execute(
        "UPDATE files SET parent_id = ?, name = ?, path_in_project = ?,"
        " sort_index = ? WHERE id = ?",
        (parent_id, name, new_path, sort_index, file_id))
    if old_path != new_path:
        # The subtree follows. LIKE with the separator appended, so a sibling
        # named "chapter-2" is not caught by a move of "chapter".
        conn.execute(
            "UPDATE files SET path_in_project = ? || SUBSTR(path_in_project, ?)"
            " WHERE project_id = ? AND path_in_project LIKE ?",
            (new_path, len(old_path) + 1, project_id, old_path + "/%"))
    if not same_parent:
        # A different parent means a different inheritance, for this row and
        # everything under it. Nothing else in the system would notice: the
        # resolved set is keyed by file and says nothing about where the file
        # sits, which is exactly what makes it cheap to ask.
        from mpa_corpus import aspects as aspect_gates
        aspect_gates.resolve_subtree(conn, file_id)
    _touch(conn, project_id)


def remove(conn, file_id: int) -> None:
    """Take one node out of the tree. Refuses a folder that still holds
    something: a recursive delete has to walk the derived artefacts of every
    file below it, and that is the host's business, not this module's."""
    row = _row(conn, file_id)
    if row is None:
        return
    if row["content_type"] == FOLDER:
        held = conn.execute("SELECT COUNT(*) FROM files WHERE parent_id = ?",
                            (file_id,)).fetchone()[0]
        if held:
            raise ValueError(f"folder {file_id} is not empty ({held} entries)")
    # The resolved aspect set goes with the ROW, not with the bytes. It is
    # deliberately not in `retention.purge`, which also runs when a file's bytes
    # move: a new generation of the same file is analysed for the same things,
    # and clearing the set there would silently stop the pipeline computing
    # anything about it. Here the file itself is going, so the rows have nothing
    # left to be about — and `file_aspects.file_id` is a real foreign key, so
    # leaving them would refuse the delete outright.
    conn.execute("DELETE FROM file_aspects WHERE file_id = ?", (file_id,))
    conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
    prune_project(conn, int(row["project_id"]))


def prune_project(conn, project_id: int) -> bool:
    """Bookkeeping after a file left the tree: a primary that points at a file
    that is gone is cleared, and a project with nothing left in it is deleted.

    Returns True when the project itself was removed. An empty project is not
    an error in general — one can be created before anything is uploaded into
    it — but one that became empty by deletion is what "delete this report"
    means, and leaving the husk behind would fill the project list with
    nothing."""
    left = conn.execute("SELECT COUNT(*) FROM files WHERE project_id = ?",
                        (project_id,)).fetchone()[0]
    if not left:
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        return True
    primary = conn.execute("SELECT primary_file_id FROM projects WHERE id = ?",
                           (project_id,)).fetchone()
    if primary is not None and primary[0] is not None:
        alive = conn.execute("SELECT 1 FROM files WHERE id = ?",
                             (primary[0],)).fetchone()
        if alive is None:
            conn.execute("UPDATE projects SET primary_file_id = NULL,"
                         " updated_at = ? WHERE id = ?", (_now(), project_id))
    return False


def _is_descendant(conn, node_id: int, ancestor_id: int) -> bool:
    seen = set()
    current = node_id
    while current is not None and current not in seen:
        seen.add(current)
        row = _row(conn, current)
        if row is None:
            return False
        if row["parent_id"] is not None and int(row["parent_id"]) == int(ancestor_id):
            return True
        current = row["parent_id"]
    return False


# --- reading -----------------------------------------------------------------

def children(conn, project_id: int, parent_id: int | None = None) -> list[dict]:
    """One level, in the order the surface shows it: what somebody placed, then
    folders before files, then by name — so the surface does not have to sort
    what SQL can."""
    if parent_id is None:
        rows = conn.execute(
            "SELECT * FROM files WHERE project_id = ? AND parent_id IS NULL"
            " ORDER BY " + _ORDER.format("name"), (project_id, FOLDER))
    else:
        rows = conn.execute(
            "SELECT * FROM files WHERE project_id = ? AND parent_id = ?"
            " ORDER BY " + _ORDER.format("name"),
            (project_id, parent_id, FOLDER))
    return [dict(r) for r in rows]


def ancestors(conn, file_id: int) -> list[int]:
    """The folders above a file, outermost first — what a tree read a level at
    a time opens to show it. A tree is a few levels deep; the bound is only
    there so a damaged parent chain cannot loop."""
    out: list[int] = []
    row = _row(conn, file_id)
    parent = row["parent_id"] if row is not None else None
    while parent is not None and len(out) < 64:
        out.insert(0, int(parent))
        row = _row(conn, int(parent))
        parent = row["parent_id"] if row is not None else None
    return out


def tree(conn, project_id: int) -> list[dict]:
    """The whole tree as nested dicts, assembled in ONE query.

    A project holds tens of files, not millions, and a walk per level would be
    a round trip per folder for no gain."""
    # Sorted globally although the order only has to hold WITHIN a parent —
    # which it does: a sort of the whole set by these three keys sorts every
    # subset by them too, and the assembly below appends in row order.
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM files WHERE project_id = ?"
        " ORDER BY " + _ORDER.format("path_in_project"), (project_id, FOLDER))]
    by_id = {int(r["id"]): dict(r, children=[]) for r in rows}
    roots = []
    for r in rows:
        node = by_id[int(r["id"])]
        parent = by_id.get(int(r["parent_id"])) if r["parent_id"] is not None else None
        (parent["children"] if parent else roots).append(node)
    return roots
