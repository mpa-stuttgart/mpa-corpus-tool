"""What an operator has switched off.

A piece of a file takes part in an answer in three places: the published
reading a keyword search matches, the vector a dense arm ranks, and the visual
vector a picture search ranks. Every one of them is derived, and derived badly
often enough — a transcription of a smeared scan, a description of a picture
the model misread, an embedding of either. There was no way to say so. The
choices were to leave it in the corpus or to recompute the whole step, and
neither is "this one is wrong".

`item_exclusions` is the third answer, and it is deliberately narrow:

- **It stops the corpus OFFERING the row, not holding it.** An address still
  reads it — the division of its file draws it, a citation that names it opens
  it, `read_page` returns it. Excluded means "not found", not "not there".
- **It belongs to one data set.** The key is (item, step, channel), so
  switching off what one pipeline published leaves the other pipeline's reading
  of the same item alone. That is the same key everything derived has carried
  since 2026-08-26.
- **The three channels are independent.** Each switch takes exactly its own row
  out of exactly its own index. A bad visual embedding over a good description
  is a real thing to want to turn off, and coupling them would make that
  impossible to say.

It survives the step running again, because nothing but this module writes the
table. It does not survive a recompute that drops the rows — that is the rule
the rest of the derivation lives by: a re-made answer has not been judged.

The read paths ask through `absent_sql`, which is one clause both dialects take
and which the two places that decide what is retrievable already had a shape
for: `shared.scope_sql` for the projection, `_load_matrix` for the vectors.
"""
from __future__ import annotations

import time

#: The published reading — `item_text`, and `items_fts` over it.
TEXT = "text"
#: The vector of that reading — `item_vectors`.
VECTOR = "vector"
#: The vector of the PICTURE — `item_visual_vectors`.
VISUAL = "visual"

CHANNELS = (TEXT, VECTOR, VISUAL)

#: Where each channel's row lives, for the check that there is one to switch
#: off. Excluding a row that does not exist is a no-op that looks like it
#: worked, which is the failure this whole surface is against.
TABLES = {TEXT: "item_text", VECTOR: "item_vectors",
          VISUAL: "item_visual_vectors"}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def absent_sql(alias: str, channel: str, step_alias: str | None = None) -> str:
    """The clause a read path adds: this row is not switched off.

    `alias` is the table holding item_type/item_id, `step_alias` the one
    holding `step_key` where that is a different table — the vector matrix
    joins `items` for the maker and reads the step off the vector row.

    NOT EXISTS rather than a LEFT JOIN: it is never NULL, so it composes with
    whatever else the caller has built without a wrapper around the result.
    """
    step = step_alias or alias
    return (" AND NOT EXISTS (SELECT 1 FROM item_exclusions x"
            f" WHERE x.item_type = {alias}.item_type"
            f" AND x.item_id = {alias}.item_id"
            f" AND x.step_key = {step}.step_key"
            f" AND x.channel = '{channel}')")


def set_excluded(conn, item_type: str, item_id: int, step_key: str,
                 channel: str, excluded: bool, by: str | None = None) -> bool:
    """Switch one channel of one item's answer off or on. Returns the state.

    An empty `step_key` is refused: it means "no step claims this row", and no
    data state reads such a row anyway (`shared.scope_sql`), so switching it
    off would be a button that does nothing.
    """
    if channel not in CHANNELS:
        raise ValueError(f"unknown channel {channel!r}")
    if not step_key:
        raise ValueError("an unclaimed row is not retrievable to begin with")
    if excluded:
        conn.execute(
            "INSERT OR REPLACE INTO item_exclusions (item_type, item_id,"
            " step_key, channel, excluded_by, excluded_at)"
            " VALUES (?,?,?,?,?,?)",
            (item_type, int(item_id), step_key, channel, by, _now()))
    else:
        conn.execute(
            "DELETE FROM item_exclusions WHERE item_type = ? AND item_id = ?"
            " AND step_key = ? AND channel = ?",
            (item_type, int(item_id), step_key, channel))
    conn.commit()
    return excluded


def exists(conn, channel: str, item_type: str, item_id: int,
           step_key: str) -> bool:
    """Is there a row of this channel to switch off at all?"""
    table = TABLES[channel]
    return conn.execute(
        f"SELECT 1 FROM {table} WHERE item_type = ? AND item_id = ?"
        f" AND step_key = ? LIMIT 1",
        (item_type, int(item_id), step_key)).fetchone() is not None


def of_item(conn, item_type: str, item_id: int, step_key: str) -> set[str]:
    """Which channels of one item's answer under one step are switched off.

    Beside `of_file`, which asks the same question for a whole division in one
    query. This one is for a surface that already has exactly one item in its
    hand — a trace — and would otherwise read five hundred rows to use three.
    """
    return {r[0] for r in conn.execute(
        "SELECT channel FROM item_exclusions"
        " WHERE item_type = ? AND item_id = ? AND step_key = ?",
        (item_type, int(item_id), step_key or ""))}


def of_file(conn, file_id: int, file_version: int = 1) -> dict:
    """Every exclusion over this file's items, as {(type, id, step): {channel}}.

    One query for the whole tree: the division of a 400-page report is 500
    rows, and a question apiece would be the page that takes a minute to draw.
    """
    out: dict[tuple[str, int, str], set[str]] = {}
    for r in conn.execute(
            """SELECT x.item_type, x.item_id, x.step_key, x.channel
               FROM item_exclusions x JOIN items i
                 ON i.type = x.item_type AND i.id = x.item_id
               WHERE i.file_id = ? AND i.file_version = ?""",
            (int(file_id), int(file_version))):
        out.setdefault(
            (r["item_type"], int(r["item_id"]), r["step_key"]), set()
        ).add(r["channel"])
    return out
