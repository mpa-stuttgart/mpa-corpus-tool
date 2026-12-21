"""What a step SAYS about an item — the one place a candidate text comes from.

An item is a page, a crop, a sheet, a photograph. Several steps may have
something to say about the same one: the text layer read it, an OCR pass read
it again, a vision model described it, a review corrected that description, a
person endorsed the correction. Every one of those is a CANDIDATE. Exactly one
is published, and which one is a question about the graph — the nearest step
upstream that has something to say wins (`work.statement_steps`).

That was two subsystems until 2026-08-24, split by whether the item was a
"part" or a "picture":

    part_text (item_type, item_id, step_key) -> text
    item_statements (item_type, item_id, step_key) -> role, text, verdict, …

Identical keys, identical purpose, and two of everything above them — two pick
helpers, two projection nodes, two embedding nodes, two facets, two halves of
`content.retrievable`. The distinction they encoded is real but it is not about
kind: a page's transcription and a crop's description are both one step's
answer to "what does this item say". The published text of a page is not a
different sort of fact from the published description of the figure printed on
it, and the moment a plugin contributes a third kind of item the split needs a
third column rather than answering the question.

So there is one table. A READING is a statement whose role is `read`; a
description, a review and a human decision are statements with roles of their
own; and a statement that is deliberately never published (`llm.crosscheck`'s
independent probe, `vision.structure`'s raw structure) is one whose producing
node does not declare `W_TEXT`. Which steps count is read off the node
declaration and never off a list of kinds — that list was `_STATEMENT_KINDS`,
and a plugin's describing step could not join it.

One rule for an empty answer, and it changed with the merge: a step that ran
and has NO TEXT does not shadow a step below it that has one. That is what a
rejected human decision has always needed — it stores a verdict and no text,
and the description under it must still show. Readings used to pick by ROW
EXISTENCE instead, so a blank reading from the nearest producer won; in a
routed graph the branches cover disjoint items and the two rules agree, and
where they do not, the text is better than the blank.
"""
from __future__ import annotations

import json
import time

from mpa_corpus import content

#: The role of a statement that is a plain READING of the item — the text
#: layer, an OCR pass, a transcription, the text a divider found while
#: dividing. Distinguished from a description or a review because the roles are
#: shown to a person in the run view, not because anything branches on it.
ROLE_READ = "read"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _table(item_type: str) -> tuple[str, str]:
    return content.derived(item_type).statements if content.known(item_type) \
        else content.GENERIC_DERIVED.statements


def put(conn, item_type: str, item_id: int, step_key: str, role: str,
        text: str | None = None, verdict: str | None = None,
        detail: dict | None = None) -> None:
    """Record ONE step's statement about one item — a candidate, not the
    published text.

    One row per (item, step): a step has one thing to say about an item, and
    saying it again replaces what it said before. Where the row goes is the
    type's own declaration (`content.DerivedStorage`); every type answers
    `item_statements` today, and the declaration stays because a host that
    overrides a built-in type is how a deployment adapts one."""
    table, id_col = _table(item_type)
    payload = json.dumps(detail, ensure_ascii=False) if detail else None
    conn.execute(
        f"""INSERT OR REPLACE INTO {table} (item_type, {id_col}, step_key,
                role, text, verdict, detail, created_at)
            VALUES (?,?,?,?,?,?,?,?)""",
        (item_type, item_id, step_key, role, text, verdict, payload, _now()))


def put_reading(conn, item_type: str, item_id: int, step_key: str,
                text: str) -> None:
    """One step's READING of an item — the same door, with the role filled in.

    Kept as its own name because the callers are the text spine and read
    better for it, and because a reading is the one statement a producer may
    write about an item it has just made — or about the row standing at that
    address, which it adopted rather than remade (`items._adopt`) and has read
    all the same."""
    put(conn, item_type, item_id, step_key, ROLE_READ, text or "")


def text_of(conn, item_type: str, item_id: int, step_key: str) -> str:
    """One stored statement's text, "" where the step has said nothing."""
    table, id_col = _table(item_type)
    row = conn.execute(
        f"SELECT text FROM {table} WHERE item_type = ? AND {id_col} = ?"
        f" AND step_key = ?", (item_type, item_id, step_key)).fetchone()
    return (row["text"] if row else "") or ""


def detail_of(conn, item_type: str, item_id: int, step_key: str) -> dict | None:
    """One stored statement's structured half, None where there is none.

    The counterpart of `text_of` for a statement that carries no text at all —
    what `docgraph.link` says about a part is a graph of block ids, and the
    table has held a `detail` column for exactly that since it was written."""
    import json as _json

    table, id_col = _table(item_type)
    row = conn.execute(
        f"SELECT detail FROM {table} WHERE item_type = ? AND {id_col} = ?"
        f" AND step_key = ?", (item_type, item_id, step_key)).fetchone()
    if row is None or not row["detail"]:
        return None
    try:
        return _json.loads(row["detail"])
    except ValueError:
        return None


def reading_of(conn, item_type: str, item_id: int,
               step_key: str) -> str | None:
    """One step's READING of an item, None where it read none — unlike
    `text_of`, which cannot tell a step that read nothing from one that read
    the empty string."""
    table, id_col = _table(item_type)
    row = conn.execute(
        f"SELECT text FROM {table} WHERE item_type = ? AND {id_col} = ?"
        f" AND step_key = ? AND role = ?",
        (item_type, item_id, step_key, ROLE_READ)).fetchone()
    return None if row is None else (row["text"] or "")


def of_record(conn, item_type: str, item_id: int, steps: list[str]) -> str:
    """The live text of one item by a given precedence — what a projection
    publishes, an embedding embeds and a router reads. `steps` is nearest
    first (`work.statement_steps`)."""
    for step in steps:
        text = text_of(conn, item_type, item_id, step)
        if text:
            return text
    return ""


def origin_of(conn, item_type: str, item_id: int, steps: list[str],
              merges: dict[str, list[str]] | None = None) -> tuple[str, str]:
    """(text of record, the step whose words it is) — `of_record`, plus who said it.

    A merge (`text.compose`) holds a COPY of an upstream reading, so the step it
    is stored under is not where the words came from: a page a vision model
    transcribed is published through the merge, and a question about which
    aspects that text needed has to reach the transcription and not stop at the
    merge, whose gate is the cheapest one the text passed.

    `merges` maps a merge's step key to its own candidates, nearest first
    (`work.merges`). The walk takes the nearest candidate holding exactly the
    merge's text; where none does — a merge that has not caught up with its
    inputs yet — it stops at the merge, which is then the honest answer.
    """
    return _origin_from(lambda step: text_of(conn, item_type, item_id, step),
                        steps, merges or {})


def origins_of(conn, item_type: str, item_ids: list[int], steps: list[str],
               merges: dict[str, list[str]] | None = None) -> dict[int, tuple[str, str]]:
    """Resolve a batch with the same precedence and provenance as origin_of."""
    merged = merges or {}
    keys = list(dict.fromkeys([*steps, *merged,
                              *(key for below in merged.values() for key in below)]))
    if not item_ids or not keys:
        return {item_id: ("", "") for item_id in item_ids}
    table, id_col = _table(item_type)
    readings: dict[int, dict[str, str]] = {}
    for offset in range(0, len(item_ids), 400):
        chunk = item_ids[offset:offset + 400]
        marks, key_marks = ",".join("?" for _ in chunk), ",".join("?" for _ in keys)
        for row in conn.execute(
                f"SELECT {id_col} AS item_id,step_key,text FROM {table}"
                f" WHERE item_type=? AND {id_col} IN ({marks}) AND step_key IN ({key_marks})",
                (item_type, *chunk, *keys)):
            readings.setdefault(row["item_id"], {})[row["step_key"]] = row["text"] or ""
    return {item_id: _origin_from(lambda step, r=readings.get(item_id, {}): r.get(step, ""),
                                  steps, merged) for item_id in item_ids}


def _origin_from(read, steps, merges) -> tuple[str, str]:
    text, said_by = "", ""
    for step in steps:
        found = read(step)
        if found:
            text, said_by = found, step
            break
    seen: set[str] = set()
    while said_by in merges and said_by not in seen:
        seen.add(said_by)
        below = next((step for step in merges[said_by]
                      if read(step) == text), None)
        if below is None:
            break
        said_by = below
    return text, said_by


def pick_sql(item_type: str, steps: list[str], alias: str = "u",
             keyed: bool = False) -> tuple[str, str, list]:
    """(joins, wanted-text expression, params) resolving the TEXT OF RECORD for
    a row of this type, in SQL.

    Ordered LEFT JOINs, one per candidate step, COALESCEd nearest-first — the
    precedence the graph's topology gave. Empty texts fall through: a step that
    ran and has nothing to say must not shadow the one below it.

    `keyed` resolves the `text_key` of the text of record instead, for a
    comparison against another `text_key` that never needs the text itself.
    The pending counts compared the texts: on Postgres that detoasted three
    readings per candidate row on every planning pass (2026-10-27). The key is
    NULL for an empty text, so it falls through the same way.
    """
    if not steps:
        return "", "''", []
    table, id_col = _table(item_type)
    joins, coalesce, params = [], [], []
    for i, key in enumerate(steps):
        joins.append(f" LEFT JOIN {table} s{i}"
                     f" ON s{i}.item_type = ? AND s{i}.{id_col} = {alias}.id"
                     f" AND s{i}.step_key = ?")
        params.extend([item_type, key])
        coalesce.append(f"s{i}.text_key" if keyed else f"NULLIF(s{i}.text, '')")
    return "".join(joins), f"COALESCE({', '.join(coalesce)}, '')", params


def embedded_text(conn, item_type: str, item_id: int, steps: list[str],
                  publish_step: str = "") -> str:
    """EXACTLY what `store.item` feeds its model for one item.

    One function because there are two callers and they must never disagree:
    the embedding step, and the trace view that shows a person what went in.
    Rebuilding the string a second time in the view is how the view comes to
    show something the corpus was never embedded from — which it did, in two
    places, one per embedding node.
    """
    from mpa_corpus import embed as embeddings
    row = conn.execute(
        "SELECT text, label FROM item_text WHERE item_type = ? AND item_id = ?"
        " AND step_key = ?", (item_type, item_id, publish_step)).fetchone()
    record = of_record(conn, item_type, item_id, steps) \
        or ((row["text"] if row else "") or "")
    return embeddings.item_text((row["label"] if row else "") or "", record)
