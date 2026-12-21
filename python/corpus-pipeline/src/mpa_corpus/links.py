"""One item related to another, and the step that says so.

This was `block_links`, and the word `block` in its name was the whole
problem: a table that can only relate the one kind of item a built-in step
happened to produce. A caption belongs to a figure, a paragraph refers to a
table, a table row quantifies a claim — none of those are facts about PDF
layout blocks, they are facts about ITEMS, and a plugin that contributes its
own kind of part had no way to state one.

Three properties, all of them the same ones the tables around this one have:

  * **Step-keyed.** A link is something a step SAID, so two pipelines may
    disagree and the fingerprint invalidates a link when the prompt behind it
    changes. `graph.gc()` cleans it by the same rule as everything else.
  * **Typed at both ends.** `(type, id)` and not a bare id, because ids are
    per type: block 7 and page 7 both exist.
  * **Directed, with a kind.** `caption_of` is not symmetric, and the reverse
    lookup is an index rather than a second row.
"""
from __future__ import annotations

import json


def put(conn, step_key: str, links: list[dict]) -> None:
    """Replace this step's links with `links`.

    The complete statement of the step, not an addition — same rule as
    `attributes.put` and for the same reason: a step that has stopped seeing a
    relation has to be able to remove it, and a merge could only ever add.

    Each entry: `{from_type, from_id, to_type, to_id, kind, detail?}`.
    """
    conn.execute("DELETE FROM item_links WHERE step_key = ?", (step_key,))
    rows = []
    for link in links:
        detail = link.get("detail")
        rows.append((step_key, link["from_type"], int(link["from_id"]),
                     link["to_type"], int(link["to_id"]), link["kind"],
                     json.dumps(detail, ensure_ascii=False) if detail else None))
    if rows:
        conn.executemany(
            "INSERT OR IGNORE INTO item_links (step_key, from_type, from_id,"
            " to_type, to_id, kind, detail) VALUES (?,?,?,?,?,?,?)", rows)


def add(conn, step_key: str, links: list[dict]) -> None:
    """Add links without touching the ones this step drew elsewhere.

    The per-document half of `put`. A step that says everything it has to say
    in one pass replaces the lot; a step that runs per file says it one file at
    a time, and a wholesale delete would then leave only the last document's
    links standing. What the earlier run of THIS document said is already gone
    by the time this is called — the items it said it about were replaced, and
    `drop_items` cleans both ends of every link touching them.
    """
    rows = [(step_key, link["from_type"], int(link["from_id"]),
             link["to_type"], int(link["to_id"]), link["kind"],
             json.dumps(link["detail"], ensure_ascii=False)
             if link.get("detail") else None)
            for link in links]
    if rows:
        conn.executemany(
            "INSERT OR IGNORE INTO item_links (step_key, from_type, from_id,"
            " to_type, to_id, kind, detail) VALUES (?,?,?,?,?,?,?)", rows)


#: How many ids one statement names. Each is named twice (either end), and a
#: Postgres statement takes at most 65,535 parameters: one PDF of 35,288 items
#: could not be purged at all (2026-12-19).
DROP_CHUNK = 500


def drop_items(conn, item_type: str, item_ids: list[int]) -> None:
    """Every link touching these items, either end. What the retention path
    calls when the items themselves go."""
    for start in range(0, len(item_ids), DROP_CHUNK):
        piece = list(item_ids[start:start + DROP_CHUNK])
        marks = ",".join("?" for _ in piece)
        conn.execute(
            f"DELETE FROM item_links WHERE (from_type = ? AND from_id IN ({marks}))"
            f" OR (to_type = ? AND to_id IN ({marks}))",
            (item_type, *piece, item_type, *piece))
