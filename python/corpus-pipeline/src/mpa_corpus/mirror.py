"""A tree somebody else owns, reflected in this one.

Until now every file in the corpus arrived by being GIVEN to the corpus: an
upload, a bulk import, a fabricated demo. A file store on somebody's machine
works the other way round — it is already arranged, it keeps changing while
nobody is looking, and copying 200 GB of it into the blob store to be able to
show a tree would be the wrong trade in every direction.

So the STRUCTURE is mirrored and the BYTES are not. A file gets a row, a path,
a place in the project, a size and a revision; what it does not get is its
content, until somebody opens it and the holder is asked for it. That is the
same split the storage plugins already make — `files.storage_plugin` says who
holds the bytes — applied to a holder that is a directory somewhere else.

Three rules, all learned from the reconciliation loop next door:

  * **What arrives is a statement about a moment.** `apply_inventory` takes the
    WHOLE list of what the holder has, and only a complete one may delete: a
    partial listing (a walk that was cut short, a share that unmounted halfway)
    would otherwise empty the project. Hence `final`. A listing too long for one
    message arrives as several, and what decides what is gone is everything
    they said together (`listed`), never the last message alone.
  * **A revision is opaque and is not a timestamp.** The host compares it and
    never interprets it. Whoever mirrors decides how to compute one; what
    matters here is that an unchanged file keeps its revision, so that
    reflecting a tree twice derives nothing twice.
  * **A changed file starts a new generation** rather than being edited in
    place — `content_version` goes up and `mpa_corpus.retention` drops what the
    previous bytes produced. Same rule as an adopted upload; a mirror is not a
    reason to make an exception.
  * **A file's source scope is not its bytes.** An entry may say what a rule
    of its source set the file's scope to (`Entry.aspects`,
    `files.source_aspects`, `aspects.base_of`). When only that moved, the
    file is re-resolved and nothing else happens: no generation, no fetch.

This module is deliberately transport-free. It takes rows and a connection and
returns what it did; whether they arrived over a socket, a share or a test
fixture is the host's business.
"""
from __future__ import annotations

import posixpath
import time
from dataclasses import dataclass, field

from mpa_corpus import tree

#: What one file of a mirrored tree looks like on the wire. `path` is relative
#: to whatever the project is bound to, always with forward slashes — a mirror
#: of a Windows share is still a tree in this corpus and not a set of names
#: with backslashes in them.
@dataclass(frozen=True)
class Entry:
    path: str
    size: int | None = None
    revision: str | None = None
    content_type: str = "application/octet-stream"
    #: The scope a rule of the holder's source set for this file
    #: (`files.source_aspects`), None where no rule did. Not about the bytes:
    #: a change of it alone re-resolves the file and fetches nothing.
    aspects: tuple[str, ...] | None = None


@dataclass
class Result:
    added: list[int] = field(default_factory=list)
    changed: list[int] = field(default_factory=list)
    removed: list[int] = field(default_factory=list)
    unchanged: int = 0
    #: Files whose bytes did not move but whose source scope did — a rule
    #: changed, or a file crossed a size a rule names. Re-resolved, nothing
    #: else: no new generation, nothing fetched again.
    rescoped: list[int] = field(default_factory=list)
    #: (path, why) of every entry that could not be written. Left out, not
    #: fatal: the rest of the message is applied (see `apply_inventory`).
    refused: list[tuple[str, str]] = field(default_factory=list)

    def touched(self) -> bool:
        return bool(self.added or self.changed or self.removed or self.rescoped)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _clean(path: str) -> str:
    """A relative POSIX path, or "" for anything that tries to leave.

    A holder is not trusted with a path: `../` and an absolute path are the two
    ways a mirrored name could reach out of its project, and both are refused
    here rather than at the four places that use one."""
    text = (path or "").replace("\\", "/").strip("/")
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return ""
    return posixpath.join(*parts) if parts else ""


_COLUMNS = """id, path_in_project, content_type, storage_ref, file_size,
               content_revision, content_version, source_aspects"""

#: How many paths one lookup names. Below SQLite's oldest limit on bound
#: parameters (999) with room for the project id.
_LOOKUP_CHUNK = 500


def _existing(conn, project_id: int,
              paths: set[str] | None = None) -> dict[str, dict]:
    """The project's rows by path: all of them, or only those at `paths`.

    A message reads only the paths it names (and their folders). It read the
    whole project once, and a listing is hundreds of messages: 125,000 files in
    500-entry messages loaded some 31 million rows for one listing, more with
    every message (2026-12-16). Reading what the message touches, from the
    database and at the moment it is applied, also needs no snapshot to keep
    current: what an earlier message, an upload or a change report wrote in
    between is simply what the lookup finds."""
    if paths is None:
        rows = conn.execute(
            f"SELECT {_COLUMNS} FROM files WHERE project_id = ?",
            (project_id,)).fetchall()
        return {r["path_in_project"]: dict(r) for r in rows}
    wanted = sorted(paths)
    found: dict[str, dict] = {}
    for start in range(0, len(wanted), _LOOKUP_CHUNK):
        chunk = wanted[start:start + _LOOKUP_CHUNK]
        marks = ",".join("?" for _ in chunk)
        for r in conn.execute(
                f"SELECT {_COLUMNS} FROM files WHERE project_id = ?"
                f" AND path_in_project IN ({marks})", (project_id, *chunk)):
            found[r["path_in_project"]] = dict(r)
    return found


def _folder_for(conn, project_id: int, path: str, folders: dict[str, int],
                made: list[str]) -> int | None:
    """The folder a path belongs in, creating the ones that are missing.
    Every path it puts into `folders` goes into `made`, so a write that is
    rolled back can take them out again."""
    parent_path, _, _ = path.rpartition("/")
    if not parent_path:
        return None
    if parent_path in folders:
        return folders[parent_path]
    parent_id = None
    walked = ""
    for part in parent_path.split("/"):
        walked = f"{walked}/{part}" if walked else part
        if walked in folders:
            parent_id = folders[walked]
            continue
        row = conn.execute(
            "SELECT id, content_type FROM files WHERE project_id = ?"
            " AND path_in_project = ?", (project_id, walked)).fetchone()
        if row is not None and row["content_type"] == tree.FOLDER:
            parent_id = int(row["id"])
        else:
            parent_id = tree.add_folder(conn, project_id, part, parent_id)
        folders[walked] = parent_id
        made.append(walked)
    return parent_id


def apply_inventory(conn, project_id: int, storage_plugin: str, ref_prefix: str,
                    entries, final: bool = True,
                    listed: set[str] | None = None) -> Result:
    """Reflect what a holder says it has into the project's tree.

    `ref_prefix` is what a `storage_ref` starts with for this binding — the
    instance and the bound directory — so that two mirrors of two machines
    cannot produce the same key for two different files.

    `listed` is what the earlier messages of the SAME listing named, kept by
    the caller from one message to the next; this one's paths are added to it.
    A listing of twenty thousand files travels as forty messages, and the last
    one alone is not the listing: judged by itself it said the rest was gone,
    and every restart of an agent emptied its projects down to the last five
    hundred files (2026-10-04). Without it the message is the whole listing.

    Returns what changed. The CALLER decides what a change costs: this module
    raises the generation and never deletes derived data, because dropping a
    file's pages is the retention module's job and doing it from here would put
    the decision in two places.

    One entry that cannot be written costs that entry and nothing else: each
    write runs in a savepoint of its own and a refused one is rolled back to it
    and reported (`Result.refused`). On Postgres a failed statement aborts the
    whole transaction, so before this one file of 2 GiB in an int4 column
    failed every message that named it, and an agent never registered a single
    file of its share — the only trace a warning per message (2026-10-27). A
    refused path still counts as listed: it is there at the holder, and a
    complete listing must not take it away for having been unwritable.

    Opens a savepoint over the whole message and leaves it to the caller's
    commit: on SQLite the release of an outermost savepoint is a commit, and
    without one around them every entry would be a transaction of its own.
    """
    result = Result()
    named = [(entry, path) for entry in entries if (path := _clean(entry.path))]
    touched = {path for _, path in named}
    for _, path in named:
        touched.update(_ancestors(path))
    # Only what this message touches, read now: see `_existing`.
    known = _existing(conn, project_id, touched)
    folders: dict[str, int] = {
        path: int(row["id"]) for path, row in known.items()
        if row["content_type"] == tree.FOLDER}
    seen: set[str] = listed if listed is not None else set()
    seen.update(touched)

    conn.execute("SAVEPOINT mirror_message")
    for entry, path in named:
        _apply_entry(conn, project_id, storage_plugin, ref_prefix, entry, path,
                     known, folders, result)

    if final:
        # The one read of the whole project a listing makes: what is gone is
        # what the project holds and the listing never named, and only the
        # final message may say so. Read after this message's own writes and
        # at this moment, so a row another path added meanwhile is judged by
        # the listing like any other — as before, when every message read it.
        result.removed.extend(_gone(_existing(conn, project_id), seen))
    return result


def _apply_entry(conn, project_id: int, storage_plugin: str, ref_prefix: str,
                 entry: Entry, path: str, known: dict, folders: dict[str, int],
                 result: Result) -> None:
    """One listed entry reflected into the tree, its outcome in `result`."""
    row = known.get(path)
    ref = f"{ref_prefix}/{path}" if ref_prefix else path
    if row is not None and row["content_type"] == tree.FOLDER:
        return
    if row is not None and \
            (row["content_revision"] or "") == (entry.revision or ""):
        # Outside a savepoint: this is nearly every entry of every listing,
        # and a timestamp written to a row that exists does not fail on
        # its own.
        conn.execute("UPDATE files SET content_checked_at = ? WHERE id = ?",
                     (_now(), row["id"]))
        if row.get("source_aspects") != _scope(entry):
            tree.set_source_aspects(conn, int(row["id"]), entry.aspects)
            row["source_aspects"] = _scope(entry)
            result.rescoped.append(int(row["id"]))
        result.unchanged += 1
        return
    made: list[str] = []
    conn.execute("SAVEPOINT mirror_entry")
    try:
        file_id = _write(conn, project_id, storage_plugin, path, ref, entry,
                         row, folders, made)
    except Exception as exc:     # noqa: BLE001 -- one entry, not the message
        conn.execute("ROLLBACK TO SAVEPOINT mirror_entry")
        conn.execute("RELEASE SAVEPOINT mirror_entry")
        for walked in made:
            folders.pop(walked, None)
        result.refused.append((path, str(exc)[:200]))
        return
    conn.execute("RELEASE SAVEPOINT mirror_entry")
    if row is not None:
        result.changed.append(file_id)
        return
    result.added.append(file_id)
    # What was just made is now known. A holder that names one path
    # twice in one message is not a broken holder — a file watcher
    # reports a save as a create and two modifies, and a listing may
    # simply repeat itself — but the second insert of the row the
    # first one made is a UNIQUE violation.
    known[path] = {"id": file_id, "content_type": entry.content_type,
                   "content_revision": entry.revision,
                   "path_in_project": path, "source_aspects": _scope(entry)}


def _gone(known: dict, seen: set[str]) -> list[int]:
    """What a complete listing no longer names, deepest first."""
    gone: list[int] = []
    # Deepest first. What comes back is a list somebody removes one row at
    # a time, and `tree.remove` refuses a folder that still holds
    # something — a folder handed over before its children takes the whole
    # message down with it, and the project keeps files the holder does not
    # have any more. Ordering it here rather than at each caller means
    # every caller gets a list it can simply apply.
    for path, row in sorted(known.items(),
                            key=lambda kv: kv[0].count("/"), reverse=True):
        if path in seen:
            continue
        # Gone at the holder. Only ever on a COMPLETE listing: a walk that
        # stopped halfway would otherwise empty the project, and "not seen"
        # is not "not there".
        gone.append(int(row["id"]))
    return gone


def _write(conn, project_id: int, storage_plugin: str, path: str, ref: str,
           entry: Entry, row: dict | None, folders: dict[str, int],
           made: list[str]) -> int:
    """One entry that is new, or whose bytes are; its file's id."""
    if row is None:
        parent_id = _folder_for(conn, project_id, path, folders, made)
        return tree.add_file(
            conn, project_id, name=path.rsplit("/", 1)[-1],
            content_type=entry.content_type,
            storage_plugin=storage_plugin, storage_ref=ref,
            parent_id=parent_id, filename=path.rsplit("/", 1)[-1],
            file_size=entry.size, content_revision=entry.revision,
            content_checked_at=_now(), state="ready", inserted_at=_now(),
            source_aspects=_scope(entry))
    # A new generation of the same file: the row stays, its place stays,
    # everything a person decided about it stays. What was derived from the
    # previous bytes is the caller's to drop.
    conn.execute(
        """UPDATE files SET content_version = content_version + 1,
               content_revision = ?, content_checked_at = ?,
               content_changed_at = ?, file_size = ?, storage_ref = ?,
               storage_plugin = ?, state = 'ready'
           WHERE id = ?""",
        (entry.revision, _now(), _now(), entry.size, ref, storage_plugin,
         row["id"]))
    tree.set_source_aspects(conn, int(row["id"]), entry.aspects)
    return int(row["id"])


def _scope(entry: Entry) -> str | None:
    """An entry's source scope as `files.source_aspects` stores it."""
    return None if entry.aspects is None else tree.scope_json(entry.aspects)


def _ancestors(path: str) -> list[str]:
    out, walked = [], ""
    for part in path.split("/")[:-1]:
        walked = f"{walked}/{part}" if walked else part
        out.append(walked)
    return out
