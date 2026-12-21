"""A copy is analysed once, within its owner (2026-12-18).

An archive mirrored from file shares holds many byte-identical copies — a
report filed under its order, its customer and its year — and every copy paid
the whole pipeline again: fetched, converted, OCR'd, divided, embedded. A step's answer
for an item is a function of its key and of what it reads; for a step that
reads nothing but the bytes, a copy's answer is already in the corpus.

So a step that says so (`NodeType.answers_the_bytes`) is not run for an item
whose TWIN — the item at the same address in a copy of the same file — has
already settled at the same step key. The twin's answer is recalled and
written for the copy through the step's own door, as if it had just come back
(`executors.remote.recall`): every file keeps its own items, ids, readings and
renditions, and a citation into a copy resolves into the copy. It skips the
computation, never the record. A slice that holds two copies at once computes
one and recalls it for the other.

**Within one owner, never across.** Which files may share an answer is the
host's word (`Runtime.owner`: SQL naming a project's owner — the host's access
group). A copy in another group is not a twin even where it is the same bytes:
an answer that arrived at once would tell a group that some other group holds
the file, in the run view and in its usage. A file whose owner is NULL (a chat
upload) has no twin, and a host that names no owner shares nothing.

**A revision is a candidate, never a proof.** `files.content_revision` is the
holder's own word for its bytes, and the directory agent's default reads only
the size and the first and last 64 KiB (`rust/dir-agent/src/scan.rs`). Two
files with the same owner, revision and media type are hashed whole (blake2b,
once per generation, `file_digests`), and only an equal digest makes them
copies. The media type takes part because it is not in the bytes and a plugin
divides by it: the same text is Markdown as `.md` and plain as `.txt`.

A twin is found by ADDRESS, not by id: an item's path is the chain of
(type, position, locator) from the file down to it, and the same bytes divided
by the same steps give the same chains. Where the paths differ, there is no
twin and the step runs.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field

from mpa_corpus import content, runtime, storage

_log = logging.getLogger(__name__)

#: The key a recalled row's `detail` names the file its answer came from by.
COPY_OF = "copy_of"

#: Outcomes that are not an answer to recall: a stumble, and a final failure
#: — a copy is given its own chance rather than a twin's error.
NOT_AN_ANSWER = ("attempt", "error")

_Path = tuple


@dataclass
class Plan:
    """What a slice does about its copies (`plan`)."""
    #: item -> (its twin's item id, the twin's file): recall, do not compute.
    twins: dict[int, tuple[int, int]] = field(default_factory=dict)
    #: item -> the item of this slice it is a copy of: recall after that one
    #: is computed.
    later: dict[int, int] = field(default_factory=dict)
    #: What has to be computed.
    rest: list[int] = field(default_factory=list)


def owner_sql(alias: str) -> str | None:
    """The host's SQL for the owner of the project `alias`; None for none."""
    rt = runtime.current() if runtime.configured() else None
    fn = getattr(rt, "owner", None)
    return None if fn is None else fn(alias)


def candidates(conn, file_ids: list[int]) -> dict[int, list[int]]:
    """file -> the other files of the same owner, revision and media type —
    candidates, to be proven by `digest`. Empty where no host names owners."""
    mine, theirs = owner_sql("pf"), owner_sql("pd")
    if mine is None or not file_ids:
        return {}
    out: dict[int, list[int]] = {}
    for start in range(0, len(file_ids), 500):
        chunk = file_ids[start:start + 500]
        marks = ",".join("?" for _ in chunk)
        for row in conn.execute(
                "SELECT f.id AS file_id, d.id AS twin FROM files f"
                " JOIN projects pf ON pf.id = f.project_id"
                " JOIN files d ON d.content_revision = f.content_revision"
                "  AND d.id <> f.id AND d.content_type = f.content_type"
                "  AND d.state = 'ready'"
                " JOIN projects pd ON pd.id = d.project_id"
                f" WHERE f.id IN ({marks}) AND f.content_revision <> ''"
                f" AND {mine} IS NOT NULL AND {theirs} = {mine}"
                " ORDER BY d.id", chunk):
            out.setdefault(int(row["file_id"]), []).append(int(row["twin"]))
    return out


def digest(conn, file_id: int) -> str | None:
    """The blake2b of a file's current bytes, hashed once per generation;
    None where the bytes cannot be read now — no twin then, nothing failed.

    Committed on its own, the moment it is known, and no transaction is open
    while the bytes are read. A copy's twin is a file another slice of the
    same step may hold: hashed in one transaction with the slice's own file,
    two slices whose files were each other's twins wrote the two digest rows
    in opposite order and Postgres killed one of them (2026-12-18, six
    deadlocks in ten minutes at 99 slices). A digest is a fact about bytes;
    nothing it could be rolled back with makes it untrue."""
    row = conn.execute(
        "SELECT f.id, f.content_version, f.storage_plugin, f.storage_ref,"
        " g.digest FROM files f LEFT JOIN file_digests g ON g.file_id = f.id"
        " AND g.file_version = f.content_version WHERE f.id = ?",
        (file_id,)).fetchone()
    if row is None or not row["storage_plugin"] or not row["storage_ref"]:
        return None
    if row["digest"]:
        return str(row["digest"])
    # Reading a gigabyte from a directory agent takes minutes; a transaction
    # held across it holds whatever the caller wrote before, and a snapshot.
    conn.commit()
    hashed = hashlib.blake2b(digest_size=16)
    try:
        for block in storage.stream(row):
            hashed.update(block)
    except Exception as exc:                                  # noqa: BLE001
        _log.info("file %s not hashed, so not taken for a copy: %s",
                  file_id, exc)
        return None
    value = hashed.hexdigest()
    conn.execute("INSERT OR REPLACE INTO file_digests (file_id, file_version,"
                 " digest) VALUES (?,?,?)",
                 (file_id, int(row["content_version"]), value))
    conn.commit()
    return value


def copies_of(conn, file_ids: list[int]) -> dict[int, list[int]]:
    """file -> its proven copies (same owner, media type and digest). Hashes
    only where a candidate stands, so a file nobody copied is never read for
    this."""
    found = candidates(conn, sorted(set(file_ids)))
    digests: dict[int, str] = {}

    def of(file_id: int) -> str | None:
        if file_id not in digests:
            value = digest(conn, file_id)
            if value is None:
                return None
            digests[file_id] = value
        return digests[file_id]

    out: dict[int, list[int]] = {}
    for file_id, others in found.items():
        mine = of(file_id)
        if mine is None:
            continue
        out[file_id] = [o for o in others if of(o) == mine]
    conn.commit()
    return out


# --- addresses ----------------------------------------------------------------

def _locator_key(raw) -> str:
    if not raw:
        return "{}"
    value = raw if isinstance(raw, dict) else json.loads(raw)
    return json.dumps(value, sort_keys=True)


def paths(conn, file_id: int) -> dict[int, _Path]:
    """item -> its path in its file's current generation: the chain of
    (type, position, locator) from the file down to it."""
    rows = {int(r["id"]): r for r in conn.execute(
        "SELECT i.id, i.type, i.parent_id, i.ordinal, i.locator FROM items i"
        " JOIN files f ON f.id = i.file_id"
        " WHERE i.file_id = ? AND i.file_version = f.content_version",
        (file_id,))}
    out: dict[int, _Path] = {}

    def path(item_id: int) -> _Path:
        if item_id not in out:
            row = rows[item_id]
            parent = row["parent_id"]
            above = path(int(parent)) if parent in rows else ()
            out[item_id] = above + ((row["type"], int(row["ordinal"] or 0),
                                     _locator_key(row["locator"])),)
        return out[item_id]

    for item_id in rows:
        path(item_id)
    return out


def files_of(conn, item_type: str, item_ids: list[int]) -> dict[int, int]:
    """item -> its file; a file is its own."""
    if item_type == content.FILE:
        return {int(i): int(i) for i in item_ids}
    out: dict[int, int] = {}
    for start in range(0, len(item_ids), 500):
        chunk = item_ids[start:start + 500]
        marks = ",".join("?" for _ in chunk)
        out.update({int(r["id"]): int(r["file_id"]) for r in conn.execute(
            f"SELECT id, file_id FROM items WHERE id IN ({marks})", chunk)})
    return out


class _Addresses:
    """Paths per file, read once per slice."""

    def __init__(self, conn, item_type: str):
        self.conn, self.item_type = conn, item_type
        self._paths: dict[int, dict[int, _Path]] = {}
        self._items: dict[int, dict[_Path, int]] = {}

    def path(self, file_id: int, item_id: int) -> _Path | None:
        if self.item_type == content.FILE:
            return ()
        if file_id not in self._paths:
            self._paths[file_id] = paths(self.conn, file_id)
        return self._paths[file_id].get(item_id)

    def at(self, file_id: int, path: _Path) -> int | None:
        if self.item_type == content.FILE:
            return file_id
        if file_id not in self._items:
            if file_id not in self._paths:
                self._paths[file_id] = paths(self.conn, file_id)
            self._items[file_id] = {p: i for i, p in
                                    self._paths[file_id].items()}
        return self._items[file_id].get(path)


# --- the plan of a slice ------------------------------------------------------

def settled(conn, step_key: str, target_kind: str,
            item_ids: list[int]) -> set[int]:
    """The items among `item_ids` that have an answer at the step."""
    out: set[int] = set()
    bad = ",".join("?" for _ in NOT_AN_ANSWER)
    for start in range(0, len(item_ids), 500):
        chunk = item_ids[start:start + 500]
        marks = ",".join("?" for _ in chunk)
        out |= {int(r["target_id"]) for r in conn.execute(
            "SELECT target_id FROM step_results WHERE step_key = ?"
            f" AND target_kind = ? AND target_id IN ({marks})"
            f" AND outcome NOT IN ({bad})",
            (step_key, target_kind, *chunk, *NOT_AN_ANSWER))}
    return out


def plan(conn, step_key: str, item_type: str, target_kind: str,
         item_ids: list[int]) -> Plan:
    """Which items of a slice are recalled from a twin, which after another
    item of the slice, and which are computed."""
    result = Plan()
    file_of = files_of(conn, item_type, item_ids)
    twins_of = copies_of(conn, list(file_of.values()))
    if not twins_of:
        result.rest = list(item_ids)
        return result
    addresses = _Addresses(conn, item_type)
    wanted: dict[int, list[tuple[int, int]]] = {}
    for item_id in item_ids:
        file_id = file_of.get(item_id)
        path = addresses.path(file_id, item_id) if file_id else None
        if path is None:
            continue
        for twin_file in twins_of.get(file_id, ()):
            twin = addresses.at(twin_file, path)
            if twin is not None:
                wanted.setdefault(item_id, []).append((twin, twin_file))
    answered = settled(conn, step_key, target_kind,
                       sorted({t for ts in wanted.values() for t, _ in ts}))
    first: dict[tuple, int] = {}
    for item_id in item_ids:
        found = next(((t, f) for t, f in wanted.get(item_id, ())
                      if t in answered), None)
        if found is not None:
            result.twins[item_id] = found
            continue
        file_id = file_of.get(item_id)
        # The circle of copies the file is in — never two owners' — and the
        # address in it.
        key = ((min([file_id, *twins_of[file_id]]),
                addresses.path(file_id, item_id))
               if file_id in twins_of else None)
        if key is not None and key[1] is not None and key in first:
            result.later[item_id] = first[key]
            continue
        if key is not None and key[1] is not None:
            first[key] = item_id
        result.rest.append(item_id)
    return result


def item_twins(conn, item_type: str, item_ids: list[int]) -> dict[int, int]:
    """item -> its twin in a proven copy (the first by id that has one), for
    a step that compares what it would compute with what the twin holds
    (`store.item`'s vectors)."""
    file_of = files_of(conn, item_type, item_ids)
    twins_of = copies_of(conn, list(file_of.values()))
    if not twins_of:
        return {}
    addresses = _Addresses(conn, item_type)
    out: dict[int, int] = {}
    for item_id in item_ids:
        file_id = file_of.get(item_id)
        path = addresses.path(file_id, item_id) if file_id else None
        if path is None:
            continue
        for twin_file in twins_of.get(file_id, ()):
            twin = addresses.at(twin_file, path)
            if twin is not None:
                out[item_id] = twin
                break
    return out
