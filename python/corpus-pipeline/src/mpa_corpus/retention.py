"""What a file's bytes are worth once they are no longer the file's bytes.

A file that changes fifty times must cost one generation of derived data, not
fifty. This module is the single place that knows what "derived from this
file's bytes" means — what hangs off the file itself, what hangs off its parts,
and the generic projection — and it is used by three callers:

  * the reconciliation loop, when it adopts a changed file (`reconcile.adopt`),
  * the retention sweep, when a new generation's projection has finished,
  * the delete path in the host, which is the same question with no successor.

**Two halves, and they behave differently on purpose.**

The generic projection (`items`, `item_text`, `file_text`) carries a
`file_version` on every row, so two generations can sit side by side. There the
plan's rule holds exactly: the new generation is derived while the old one is
still readable and citable, and the completed swap drops the old one.

What is left of the unversioned half — the file's attributes, the document
graph, the rest — hangs off the FILE and not off a part, so it carries no
version and cannot be held twice. For those the drop happens when the change is
ADOPTED, not when the successor is finished, and the window between the two is
a window in which that much of the file's derived data is gone. That is not a
design preference, it is what the tables permit.

The window used to cover the file's TEXT as well, and that was the expensive
part: `pages` was UNIQUE (doc_id, page_no), so a report's pages could not be
held in two generations at once and a changed file stopped being searchable the
moment its change was adopted. The plan's rule — derive the new generation
while the old one is still readable and citable — held for everything a plugin
contributed and not for the corpus's own thirteen thousand pages. Since the
pages became items (2026-08-24) it holds for them too, and nothing a reader
cites falls before its successor stands.

**Why `step_results` has to go with them.** Work is derived: open is what has no
result row for the step. A result row is keyed `(step_key, target_kind,
target_id)` and a target id is an item id or a file id. SQLite hands out rowids
as max+1, so deleting the last item of a file and inserting a new one can hand
the new item the id the old one had — and the completion predicate would then
read "already done" for something nothing has ever looked at. Leaving those
rows behind does not waste space, it makes the corpus quietly wrong.
"""
from __future__ import annotations

from typing import Callable

from mpa_corpus import attributes, projection, renditions

#: Tables keyed by the id of a PART, unversioned, and belonging to a STEP
#: rather than to a content type. EMPTY since 2026-08-25, and that is the
#: point: it held `page_semantics`, and above it stood a hand-written cleanup
#: for `page_blocks` and `block_links`. All three were tables about one kind of
#: item that one built-in step produced. A block is an item now, so it is
#: cleaned by the same recursion as a crop; what a step says about a part is a
#: statement, so `content.DerivedStorage` answers for it; and a link between
#: two items is `item_links`, cleaned by type and id like everything else.
#:
#: Kept as the seam. A table that belongs to a STEP rather than to a type and
#: is keyed by a bare item id would go here — and the fact that there is no
#: longer one is worth being able to see.
_BY_PART: tuple[tuple[str, str], ...] = ()

#: Tables keyed by file id.
#: `doc_meta` and `doc_tags` stood at the head of this list until 2026-08-25.
#: What a step says about a FILE is `file_attributes` now, and it goes through
#: `attributes.drop_file` in `drop_narrow` — one call, because the projection
#: (`file_field_values`) has to go with it and that module is the one place
#: that knows both.
_BY_DOC = (
    ("doc_graphs", "file_id"),
    ("doc_evidence_vectors", "file_id"),
)

def derived_blobs(conn, file_id: int, below: int | None = None) -> list[str]:
    """Blob keys that exist only because of this file's bytes: the bytes of
    every ITEM that has some of its own — a crop, a rendered frame, whatever a
    plugin extracted — and every rendition, the searchable OCR variant among
    them. NOT the original: that is the file itself, and a caller who wants it
    gone says so.

    Asked of `items.blob_ref` and of no table named after a format. It used to
    read `figures.image_key`, so a delete removed the report and left the
    crops of anything else behind — bytes nothing points at and nothing will
    ever collect.

    `below` narrows it to the generations that are going. Without it the answer
    is every generation, which is what the delete path wants and what a caller
    retiring ONE generation must not have: the newest one's bytes are what a
    reader is being served."""
    generation = " AND file_version < ?" if below is not None else ""
    bound: list = [file_id, *([below] if below is not None else [])]
    keys = [r["blob_ref"] for r in conn.execute(
        f"SELECT blob_ref FROM items WHERE file_id = ?{generation}"
        " AND blob_ref IS NOT NULL AND blob_ref != ''", bound)]
    # Every rendition of every kind and every step — a plugin's PDF preview is
    # as much a thing that exists only because of these bytes as a crop is.
    keys.extend(renditions.blobs_of(conn, file_id, below=below))
    return list(dict.fromkeys(k for k in keys if k))


def drop_narrow(conn, file_id: int) -> dict:
    """Every unversioned artefact derived from this file's bytes.

    Order is the whole point. The FTS5 external-content indexes have to lose a
    row WITH the text it was indexed under, before that row goes; getting it
    wrong reports "database disk image is malformed" on some later search,
    nowhere near the cause. Does not commit, and does not touch the `files`
    row: what stays is the file, what goes is everything read out of it.

    Returns a small tally, because this deletes model work and an operator is
    entitled to see how much of it in the log."""
    _drop_step_results(conn, file_id)

    # The section tree. Evidence units stood beside it here, with their
    # vectors and their block membership deleted first by id; they are ITEMS
    # since 2026-08-25, so the item path below takes all three.
    conn.execute("DELETE FROM doc_sections WHERE file_id = ?", (file_id,))

    for table, column in _BY_DOC:
        conn.execute(f"DELETE FROM {table} WHERE {column} = ?", (file_id,))

    # What any step said about the FILE, and the live values projected from it.
    # This was `doc_meta` and `doc_tags` at the head of `_BY_DOC` and nothing
    # else — so from the day the extraction started stating attributes as well
    # (2026-08-25) until the day the twins fell, an adoption dropped one copy
    # of the model's answer about bytes that are gone and left the other one
    # live, where it could be filtered on. A filename rule's statement goes
    # with it: the machinery does not distinguish, and the step that made it
    # is cheap and runs again on the next tick.
    attributes.drop_file(conn, file_id)
    # A step over the whole file that ran on request is marked under the file.
    from mpa_corpus import content
    conn.execute("DELETE FROM item_demands WHERE item_type = ? AND item_id = ?",
                 (content.FILE, file_id))
    return {}


def _drop_derived(conn, items: list[tuple[str, int]]) -> None:
    """Everything said or computed ABOUT items that are going.

    An id is not a name. `items.id` is a rowid, SQLite hands the highest one
    out again after a delete, and the general tables are keyed by (type, id) —
    so a description left behind is not clutter, it is the description the NEXT
    picture of that type inherits, complete with a step_key that makes it look
    already done. The corpus would show a caption from bytes that no longer
    exist, and nothing anywhere would be red.

    Which tables those are is the type's declaration
    (`content.DerivedStorage`), plus the handful in `_BY_PART` that belong to a
    STEP rather than to a type and are keyed by a bare item id.
    """
    from mpa_corpus import content

    from mpa_corpus import links

    ids_all = [i for _, i in items]
    for table, column in _BY_PART:
        _delete_in(conn, table, column, ids_all)

    by_type: dict[str, list[int]] = {}
    for item_type, item_id in items:
        by_type.setdefault(item_type, []).append(item_id)
    for item_type, ids in by_type.items():
        # Both ends, and for EVERY type — a link is cleaned even for a type
        # nothing else here knows, because it names ids and an id comes back.
        links.drop_items(conn, item_type, ids)
        # And what a PERSON decided about it. An exclusion names (type, id,
        # step) and an id comes back, so a stale one would silence the next
        # item of that type under that step — invisibly, which is the failure
        # this whole paragraph is about. For every type, like a link.
        _delete_in(conn, "item_exclusions", "item_id", ids,
                   extra=" AND item_type = ?", params=(item_type,))
        # And that a request computed it — the same (type, id, step) shape, and
        # the same reason: an id comes back, and a stale mark would call the
        # next item's regular answer a requested one.
        _delete_in(conn, "item_demands", "item_id", ids,
                   extra=" AND item_type = ?", params=(item_type,))
        # A type this process does not know right now — its plugin not yet
        # registered, a tool run beside the server — still has rows in the
        # general tables, which every type uses. Skipping it left 1,136,278
        # statements and 566,658 vectors of purged items behind on the house
        # installation (2026-12-19), each under an id that comes back.
        derived = (content.derived(item_type) if content.known(item_type)
                   else content.GENERIC_DERIVED)
        for table, id_col in (derived.statements, derived.vectors,
                              derived.visual_vectors):
            _delete_in(conn, table, id_col, ids,
                       extra=" AND item_type = ?", params=(item_type,))


def drop_items(conn, rows: list[tuple[str, int]]) -> int:
    """Remove these items and everything that hangs off them, by id.

    The counterpart of `mpa_corpus.items.make`, and the reason it is here
    rather than there: taking an item away is retention's subject, and doing it
    in two places is how one of them comes to forget a table. An id is not a
    name (see `_drop_derived`), so the order matters — what was SAID about the
    item goes before the item does.
    """
    if not rows:
        return 0
    _drop_results(conn, rows)
    for item_type, item_id in rows:
        projection.drop_item_text(conn, item_type, item_id)
    _drop_derived(conn, rows)
    _delete_in(conn, "items", "id", [i for _, i in rows])
    return len(rows)


def drop_generations(conn, file_id: int, below: int) -> dict:
    """The versioned half: items, everything said about them, and their
    projection, from generations older than `below`. This is the deferred drop
    — safe to call only once the generation at `below` stands on its own.

    The tally carries `keys`, the blobs those generations owned. Handed back
    rather than deleted here for the reason the delete path does the same: the
    database has to be consistent first, and a blob store briefly out of reach
    must not undo a completed swap."""
    keys = derived_blobs(conn, file_id, below=below)
    items = [(r["type"], int(r["id"])) for r in conn.execute(
        "SELECT id, type FROM items WHERE file_id = ? AND file_version < ?",
        (file_id, below))]
    _drop_results(conn, items)
    _drop_derived(conn, items)
    parts = projection.drop_generations(conn, file_id, below)
    conn.execute("DELETE FROM items WHERE file_id = ? AND file_version < ?",
                 (file_id, below))
    # A rendition is derived from a GENERATION of bytes, so a rendition of an
    # older one is a searchable copy of a report that has been replaced — the
    # exact thing a reader must not be served.
    dropped = renditions.drop_generations(conn, file_id, below)
    return {"items": len(items), "parts": parts, "renditions": dropped,
            "keys": keys}


def purge(conn, file_id: int) -> list[str]:
    """Everything derived from this file, of every generation — the delete
    path, which is retention with no successor to keep. Returns the blob keys
    to remove after the commit; the `files` row itself is the caller's."""
    keys = derived_blobs(conn, file_id)
    drop_narrow(conn, file_id)
    # `below` above every generation there could be: no successor is kept.
    top = conn.execute("SELECT COALESCE(MAX(file_version), 0) + 1 AS n"
                       " FROM items WHERE file_id = ?", (file_id,)).fetchone()
    drop_generations(conn, file_id, int(top["n"]) if top else 1)
    projection.drop_file(conn, file_id)
    # Whatever `drop_generations` could not reach because it was ON the top
    # generation. Same reason as above: the ids come back.
    _drop_derived(conn, [(r["type"], int(r["id"])) for r in conn.execute(
        "SELECT id, type FROM items WHERE file_id = ?", (file_id,))])
    conn.execute("DELETE FROM items WHERE file_id = ?", (file_id,))
    renditions.drop_file(conn, file_id)
    conn.execute("DELETE FROM file_digests WHERE file_id = ?", (file_id,))
    return keys


def stale_files(conn, limit: int = 100) -> list[tuple[int, int]]:
    """Files holding a generation older than the one they are on now, as
    `(file_id, current_version)`. What the retention sweep works through."""
    return [(int(r["file_id"]), int(r["content_version"])) for r in conn.execute(
        "SELECT DISTINCT i.file_id, f.content_version FROM items i"
        " JOIN files f ON f.id = i.file_id"
        " WHERE i.file_version < f.content_version"
        " ORDER BY i.file_id LIMIT ?", (limit,))]


def sweep(conn, limit: int = 100) -> dict:
    """Drop every superseded generation whose successor is finished.

    This is the deferred half — the one the plan describes: the new generation
    is derived while the old one is still readable and citable, and only a
    projection that stands on its own displaces it. A file whose new generation
    is still being derived is left alone and picked up by a later sweep, which
    is why this is a sweep and not a step in the adoption.

    Does NOT commit, and the blob keys it hands back are the caller's to remove
    after it does."""
    dropped: dict = {"files": 0, "items": 0, "parts": 0, "waiting": 0,
                     "keys": []}
    for file_id, version in stale_files(conn, limit):
        if not projection.projected(conn, file_id, version):
            dropped["waiting"] += 1
            continue
        tally = drop_generations(conn, file_id, version)
        dropped["files"] += 1
        dropped["items"] += tally["items"]
        dropped["parts"] += tally["parts"]
        dropped["keys"].extend(tally["keys"])
    return dropped


# --- rows whose item is gone --------------------------------------------------

#: The tables of rows ABOUT an item, keyed by (type column, id column), and the
#: column naming the row within its table. `step_results` names its item as a
#: target; a target of kind `document` is a file and goes with the file.
_ABOUT_ITEMS = (
    ("item_statements", "item_type", "item_id", "id"),
    ("item_vectors", "item_type", "item_id", "step_key"),
    ("item_visual_vectors", "item_type", "item_id", "step_key"),
    ("step_results", "target_kind", "target_id", "step_key"),
)


def _orphaned(table: str, type_col: str, id_col: str) -> str:
    """The WHERE of the rows of `table` whose item no longer exists: an item
    of the file type is a file, any other an `items` row of that type."""
    from mpa_corpus import content
    return (f" WHERE ({type_col} NOT IN ('document', '{content.FILE}')"
            f" AND NOT EXISTS (SELECT 1 FROM items i WHERE i.id = t.{id_col}"
            f" AND i.type = t.{type_col})"
            f" OR {type_col} = '{content.FILE}' AND NOT EXISTS"
            f" (SELECT 1 FROM files f WHERE f.id = t.{id_col}))")


def orphans(conn, apply: bool = False, batch: int = 20_000,
            say: Callable[[str], None] | None = None) -> dict[str, int]:
    """Rows about items that no longer exist, per table; with `apply`, taken
    away, `batch` rows per statement, committed after each.

    Nothing in the engine reaches them otherwise: every path that drops an
    item drops what hangs off it BY THE ITEM, so a row whose item went without
    it is unreachable for ever — and its id comes back (`_drop_derived`). A
    purge that skipped the types its process did not know left 1,136,278
    statements and 566,658 vectors so on the house installation (2026-12-19),
    and item-scoped `step_results` the day before; they were deleted by hand.
    """
    counts: dict[str, int] = {}
    for table, type_col, id_col, row_col in _ABOUT_ITEMS:
        where = _orphaned(table, type_col, id_col)
        if not apply:
            counts[table] = int(conn.execute(
                f"SELECT COUNT(*) AS n FROM {table} t{where}").fetchone()["n"])
            continue
        key = f"{type_col}, {id_col}, {row_col}"
        total = 0
        while True:
            gone = conn.execute(
                f"DELETE FROM {table} WHERE ({key}) IN (SELECT {key}"
                f" FROM {table} t{where} LIMIT ?)", (batch,)).rowcount
            conn.commit()
            total += max(0, gone or 0)
            if say is not None and gone:
                say(f"{table}: {total} rows whose item is gone")
            if not gone or gone < batch:
                break
        counts[table] = total
    return counts


#: Outcomes of a divider that say the file holds no parts, rightly.
_NO_PARTS = ("attempt", "error", "empty")


def hollow_divisions(conn, dividers: dict[str, set[str]], apply: bool = False,
                     chunk: int = 2000,
                     say: Callable[[str], None] | None = None) -> dict[str, int]:
    """A divider's answer for a file that holds none of its parts, per step
    key; with `apply`, the answer taken away, so the step divides the file
    again.

    `dividers` is part type -> live step keys (`graph.live_dividers`). An
    answer other than `empty` or a failure says the file was divided, so a
    file with no part of that type at its current version is a contradiction
    nothing else repairs: the backlog counts the file done, and a copy of it
    recalls the empty answer. The cleanup made 1,521 of them on 2026-12-20 by
    collecting a division a live divider had adopted (`graph._gc_items`).
    """
    from mpa_corpus import content
    target = content.target_kind(content.FILE)
    bad = ",".join("?" for _ in _NO_PARTS)
    counts: dict[str, int] = {}
    for type_id, keys in sorted(dividers.items()):
        for key in sorted(keys):
            hollow = [int(r["target_id"]) for r in conn.execute(
                f"SELECT r.target_id FROM step_results r JOIN files f"
                f" ON f.id = r.target_id WHERE r.step_key = ?"
                f" AND r.target_kind = ? AND r.outcome NOT IN ({bad})"
                f" AND NOT EXISTS (SELECT 1 FROM items i"
                f" WHERE i.file_id = r.target_id AND i.type = ?"
                f" AND i.parent_id IS NULL"
                f" AND i.file_version = f.content_version)",
                (key, target, *_NO_PARTS, type_id))]
            if not hollow:
                continue
            counts[key] = len(hollow)
            if say is not None:
                say(f"{type_id} at {key[:16]}: {len(hollow)} files answered"
                    f" as divided with no parts")
            if apply:
                for start in range(0, len(hollow), chunk):
                    _delete_in(conn, "step_results", "target_id",
                               hollow[start:start + chunk], chunk=chunk,
                               extra=" AND step_key = ? AND target_kind = ?",
                               params=(key, target))
                    conn.commit()
    return counts


# --- helpers -----------------------------------------------------------------

def _delete_in(conn, table: str, column: str, ids: list[int],
               chunk: int = 500, extra: str = "", params: tuple = ()) -> None:
    """`DELETE ... WHERE column IN (...)`, in chunks. A report can carry a few
    thousand blocks and SQLite has a limit on how many parameters one statement
    may name — reaching it would raise, in the middle of a delete.

    `extra` narrows it further — what a table shared by every content type
    needs and a narrow one does not."""
    for start in range(0, len(ids), chunk):
        piece = ids[start:start + chunk]
        marks = ",".join("?" for _ in piece)
        conn.execute(
            f"DELETE FROM {table} WHERE {column} IN ({marks}){extra}",
            [*piece, *params])


def _drop_results(conn, items: list[tuple[str, int]]) -> None:
    """What every step recorded against these items, a chunk per statement
    rather than a statement per item: a file of 35,288 items was as many
    deletes, each looking through `step_results` without its step key."""
    by_type: dict[str, list[int]] = {}
    for item_type, item_id in items:
        by_type.setdefault(item_type, []).append(item_id)
    for item_type, ids in by_type.items():
        _delete_in(conn, "step_results", "target_id", ids,
                   extra=" AND target_kind = ?", params=(item_type,))


def _drop_step_results(conn, file_id: int) -> None:
    """The completion record of every step that ever touched this FILE. See the
    module docstring for why leaving these behind is worse than leaving rows
    behind. What a step recorded against an ITEM goes with the item, in
    `drop_items` — which is now every step that ran over a part, because a page
    is an item like any other."""
    conn.execute("DELETE FROM step_results WHERE target_kind = 'document'"
                 " AND target_id = ?", (file_id,))
