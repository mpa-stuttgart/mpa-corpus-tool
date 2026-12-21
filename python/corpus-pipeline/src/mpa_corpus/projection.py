"""The searchable state of the corpus, in the two shapes retrieval needs.

What a step SAYS about an item — the candidates a projection chooses between —
is not here: it is `mpa_corpus.statements`, one table for readings and
descriptions alike. This module holds only what has been CHOSEN.

**Whose projection.** Every row carries the `step_key` of the step that
published it, so each pipeline holds its own answer beside the others — the
same shape `item_statements`, `item_vectors` and `file_attributes` have had
since they existed. It was the one derived surface that did not, and that was
the whole reason only the primary pipeline was allowed to run a projection at
all: two of them would have overwritten each other's single row every slice.
A read scopes itself by step, exactly as it scopes itself to a vector channel.

The EMPTY key is a key: it means no step claimed the row — what a maker found
where the graph has no projection step to choose between readings. Such a row
belongs to no pipeline and is read by all of them, which is also what makes a
corpus written before this change readable by every data state.

**Parts.** `item_text` holds one row per item PER STEP, whatever kind it is,
with the file, the ordinal and the LOCATOR beside the text. A hit is therefore
self-describing: it resolves back to "page 7 of this report" without the reader
knowing which table the item came from, which is exactly what a fourth kind of
item — a sheet, an image region, a plugin's own — would otherwise force every
reader to learn.

Two texts, not one, and they come from different places. `text` is what the
CORPUS says the item contains — a page's transcription, the statement of record
about a picture — and it is what a projection step publishes and republishes.
`label` is what whoever MADE the item already knew: a crop's caption, a table's
exact cell text, a sheet's name. Both are searched; only `text` is projected.

They were one column, and the seam showed when the crops stopped having a table
of their own: `figures_fts` had held caption, description and cell content as
three columns, so a table was findable by its numbers before a model had said
anything about it and stayed findable afterwards. Folded into one text, either
the caption vanished the moment a description arrived, or the projection step
could no longer tell whether what it wanted to publish was already published.

**The whole file.** `file_text` is the ordered concatenation of a file's DIRECT
parts, as ONE step published them. Direct is the load-bearing word: a page
hangs off the file and a figure hangs off a page, so a document's text is its
pages, in order, and a figure description is part of the page it sits on.
Concatenating every descendant would put the same statement in twice and
scramble the reading order.

These two ARE the search. They were written beside `pages.text`/`pages_fts`
for a stage, because filling the general shape first and moving the readers
later is how a corpus that must stay up gets a new index; since the pages
became items there is nothing beside them.

The FTS index is external-content over `item_text`, which carries one rule that
is easy to get wrong and silent when you do: a row must be removed from the
index WITH THE TEXT IT WAS INDEXED UNDER before that text changes. Delete with
the new text and the index keeps a phantom entry; SQLite reports it much later
as "database disk image is malformed". `_reindex` is the only place that knows
this, and every write goes through it.

The same rule has a second half: a row that never went INTO the index must
never be taken out of it. Whether it went in is `item_text.indexed`, written
once when the row is inserted and obeyed by everything after — because the
question "is this type indexable" is answerable only while its plugin's
manifest is registered in THIS process, and a row written with the plugin up
and dropped with it disabled would otherwise be unindexed out of an index it
was never in. Indexability belongs to the row, not to whoever happens to be
asking.
"""
from __future__ import annotations

import json
import time

from mpa_corpus import content


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _reindex(conn, row_id: int, old: tuple[str, str] | None,
             new: tuple[str, str]) -> None:
    """Move one row in the external-content FTS index. Old values first, always.

    BOTH columns go in every statement. FTS5 unindexes an external-content row
    from the values it is handed, so a delete that named only `text` would
    leave the label's terms in the index — matching a caption of a picture that
    no longer says it."""
    if old and any(old):
        conn.execute("INSERT INTO items_fts (items_fts, rowid, text, label)"
                     " VALUES ('delete', ?, ?, ?)", (row_id, old[0], old[1]))
    if any(new):
        conn.execute("INSERT INTO items_fts (rowid, text, label)"
                     " VALUES (?, ?, ?)", (row_id, new[0], new[1]))


def decode_locator(raw) -> dict:
    """A stored locator as a dict. A broken one is an empty address rather than
    an exception: it is JSON a plugin wrote, and a citation with no address is
    recoverable where a failed projection is not."""
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


_NOT_READ = object()


def current_rows(conn, item_type: str, item_ids: list[int], step_key: str) -> dict:
    """Read the publisher's existing rows once for a bounded write batch."""
    rows = {}
    for start in range(0, len(item_ids), 400):
        chunk = item_ids[start:start + 400]
        marks = ",".join("?" for _ in chunk)
        for row in conn.execute(
                f"SELECT * FROM item_text WHERE item_type=? AND step_key=?"
                f" AND item_id IN ({marks})", (item_type, step_key, *chunk)):
            rows[row["item_id"]] = dict(row)
    return rows


def put_item_text(conn, item_type: str, item_id: int, file_id: int,
                  text: str, ordinal: int = 0, locator: dict | None = None,
                  file_version: int = 1, label: str | None = None,
                  step_key: str = "", source_step: str | None = None,
                  *, existing_row=_NOT_READ) -> bool:
    """Project one item's text UNDER ONE STEP. Returns whether anything changed.

    An item of a type that is not `indexable` is stored but kept out of the
    index — a layout block is real and addressable and has no business being a
    search hit of its own.

    `label` is the maker's own words about the item and is written ONCE, by
    whoever made it. `None` means "leave it alone", which is what every
    projection step passes: a caption is not something a description replaces.

    `step_key` is the step that PUBLISHES this reading, which for a maker's
    first projection is not the maker but the projection step of its branch
    (`work.projection_step`): it is the same row, written early by whoever got
    there first and rewritten by the step that owes it. Empty means no step
    claims it — see the module docstring.

    `source_step` is whose WORDS the text is, which is a different step from the
    one publishing them: a divider's text layer, or a vision model's
    transcription published through a merge. It is what a question about the
    row's analysis scope has to ask, because the publisher's gate is the
    cheapest one the text passed and not the one it needed. `None` leaves it
    alone, like `label`; it is not a change of the text and is not reported as
    one.
    """
    text = text or ""
    row = existing_row
    if row is _NOT_READ:
        row = conn.execute(
            "SELECT * FROM item_text"
            " WHERE item_type = ? AND item_id = ? AND step_key = ?",
            (item_type, item_id, step_key)).fetchone()
    payload = json.dumps(locator, sort_keys=True) if locator else None

    if row is None:
        return _insert_item_text(conn, item_type, item_id, file_id, text,
                                 ordinal, payload, file_version, label,
                                 step_key, source_step)
    return _update_item_text(conn, row, file_id, text, ordinal, payload,
                             file_version, label, source_step)


def _insert_item_text(conn, item_type: str, item_id: int, file_id: int,
                      text: str, ordinal: int, payload: str | None,
                      file_version: int, label: str | None, step_key: str,
                      source_step: str | None) -> bool:
    """The first row of this item under this step."""
    if label is None:
        # What the MAKER knew is not this step's to invent and not this
        # step's to lose: a second pipeline ADOPTS a subdivision rather
        # than remaking it (`items` guarantee 4), so its projection is the
        # first row it writes for an item whose caption another step
        # recorded. Inherited rather than blanked — a table findable by its
        # cell text under one graph and not under the next is the same item
        # answering two ways.
        found = conn.execute(
            "SELECT label FROM item_text WHERE item_type = ?"
            " AND item_id = ? AND label != '' LIMIT 1",
            (item_type, item_id)).fetchone()
        label = (found["label"] if found else "") or ""
    # Asked ONCE, here, and written down: whether this row went into the
    # index is a fact about the row from now on, not a question to be put
    # to the registry again when it comes out. See `indexed()`.
    indexable = indexed(item_type)
    cur = conn.execute(
        "INSERT INTO item_text (item_type, item_id, step_key, file_id,"
        " file_version, ordinal, locator, text, label, char_count,"
        " indexed, source_step, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (item_type, item_id, step_key, file_id, file_version, ordinal,
         payload, text, label or "", len(text), 1 if indexable else 0,
         source_step or "", _now()))
    if indexable:
        _reindex(conn, int(cur.lastrowid), None, (text, label or ""))
    if step_key:
        # A step has just taken this item's projection, so it is not
        # unclaimed any more. An unclaimed row is unreadable (no data
        # state scopes itself to the empty key, see `shared.scope_sql`),
        # so leaving it would keep a row nobody answers from and nobody
        # collects.
        drop_item_text(conn, item_type, item_id, "")
    return True


def _update_item_text(conn, row, file_id: int, text: str, ordinal: int,
                      payload: str | None, file_version: int,
                      label: str | None, source_step: str | None) -> bool:
    """The row this step already has, rewritten where it changed."""
    was = (row["text"] or "", row["label"] or "")
    now = (text, was[1] if label is None else label)
    source = row["source_step"] if source_step is None else source_step
    if was == now:
        if (row["file_id"], row["file_version"], row["ordinal"], row["locator"],
                row["source_step"]) == (file_id, file_version, ordinal, payload, source):
            return False
        # Still refresh the address: a page may be renumbered by a reprocess
        # without its text changing, and a stale locator cites the wrong place.
        conn.execute(
            "UPDATE item_text SET file_id = ?, file_version = ?, ordinal = ?,"
            " locator = ?, source_step = ? WHERE id = ?",
            (file_id, file_version, ordinal, payload, source, row["id"]))
        return False

    if row["indexed"]:
        _reindex(conn, int(row["id"]), was, now)
    conn.execute(
        "UPDATE item_text SET file_id = ?, file_version = ?, ordinal = ?,"
        " locator = ?, text = ?, label = ?, char_count = ?, source_step = ?,"
        " updated_at = ? WHERE id = ?",
        (file_id, file_version, ordinal, payload, now[0], now[1], len(now[0]),
         source, _now(), row["id"]))
    return True


def indexed(item_type: str) -> bool:
    """Whether a NEW row of this type belongs in `items_fts`.

    The write path's question, and only the write path's. A type that is not
    `indexable` is stored and kept out of the index — a layout block is real
    and addressable and has no business being a search hit of its own.

    The answer is written into `item_text.indexed` and read from there
    afterwards, because this one is a question about the PROCESS and not about
    the row: a plugin's type is `known` only while its manifest is registered
    here, so the same row could be written with the plugin up (not indexed) and
    dropped with it disabled (unknown, and unknown used to mean indexed). Then
    the drop unindexes a row that was never indexed, which is how an
    external-content FTS5 table comes to report "database disk image is
    malformed" on some later search, nowhere near the cause.

    Unknown types are indexed. That is a guess, and it is confined to the one
    moment where a guess is recoverable: the row records what was guessed, and
    every path that follows obeys the row.

    An indexable type BELOW the passage level that RESTATES its part is kept
    out as well (`ContentType.restates`: `mpa/passage`, 2026-09-28): every word
    of it is in the index already, under the part that holds it, and a keyword
    row for the slice would offer the same sentence twice. The row is still
    stored — the dense arm reads the words it matched out of `item_text` —
    and marked not indexed. A crop is below the passage level too and STAYS
    in: it is cited at its own rectangle, and the picture search finds it by
    what was said about it. So does a deep reading (`mpa/analysis`): it says
    what the part's text does not, and a number only a diagram carries is
    found by the number itself only through its row.
    """
    if not content.known(item_type):
        return True
    declared = content.get(item_type)
    if not declared.indexable:
        return False
    return not declared.restates


def drop_item_text(conn, item_type: str, item_id: int,
                   step_key: str | None = None) -> None:
    """Take an item out of the projection and the index.

    `step_key=None` takes it out of EVERY pipeline's projection, which is what
    the delete paths want: the item itself is going, so no step's answer about
    it survives. A step key takes out only that step's row."""
    sql = ("SELECT id, text, label, indexed FROM item_text"
           " WHERE item_type = ? AND item_id = ?")
    params: list = [item_type, item_id]
    if step_key is not None:
        sql += " AND step_key = ?"
        params.append(step_key)
    rows = conn.execute(sql, params).fetchall()
    if not rows:
        return
    for row in rows:
        if row["indexed"]:
            _reindex(conn, int(row["id"]), (row["text"], row["label"] or ""),
                     ("", ""))
    marks = ",".join("?" for _ in rows)
    conn.execute(f"DELETE FROM item_text WHERE id IN ({marks})",
                 [int(r["id"]) for r in rows])


def drop_file(conn, file_id: int) -> None:
    """Everything projected from one file — its parts and its whole text."""
    for row in conn.execute(
            "SELECT id, item_type, text, label, indexed FROM item_text"
            " WHERE file_id = ?", (file_id,)):
        if row["indexed"]:
            _reindex(conn, int(row["id"]), (row["text"], row["label"] or ""),
                     ("", ""))
    conn.execute("DELETE FROM item_text WHERE file_id = ?", (file_id,))
    conn.execute("DELETE FROM file_text WHERE file_id = ?", (file_id,))


def drop_generations(conn, file_id: int, below: int) -> int:
    """Everything projected from generations of this file older than `below`.

    The projection is the one part of the corpus where two generations of a
    file CAN sit side by side — every row carries the `file_version` it belongs
    to. That is what makes the swap safe: the new generation is built while the
    old one is still readable, and only a finished new generation displaces it.
    Returns how many projected parts went.
    """
    rows = conn.execute(
        "SELECT id, item_type, text, label, indexed FROM item_text"
        " WHERE file_id = ? AND file_version < ?",
        (file_id, below)).fetchall()
    for row in rows:
        if row["indexed"]:
            _reindex(conn, int(row["id"]), (row["text"], row["label"] or ""),
                     ("", ""))
    conn.execute("DELETE FROM item_text WHERE file_id = ? AND file_version < ?",
                 (file_id, below))
    conn.execute("DELETE FROM file_text WHERE file_id = ? AND file_version < ?",
                 (file_id, below))
    return len(rows)


def projected(conn, file_id: int, file_version: int) -> bool:
    """Has this generation's projection finished — is there a whole-file text
    for it with parts in it? The question the retention pass asks before it
    drops the generation before this one.

    ANY step is enough. What this establishes is that the new bytes proved
    readable, and one pipeline reading them proves it as well as three do; the
    alternative would be to hold a generation for as long as the slowest graph
    on the instance has not caught up with it."""
    row = conn.execute(
        "SELECT 1 FROM file_text WHERE file_id = ? AND file_version = ?"
        " AND parts > 0 LIMIT 1", (file_id, file_version)).fetchone()
    return row is not None


#: What separates two parts in the whole-file text. A blank line, because the
#: readers of `file_text` are models and a page boundary that reads as a
#: sentence boundary changes what they extract.
JOIN = "\n\n"


def _direct_part_types() -> list[str]:
    """Content types whose items hang off a FILE. Their text, in order, IS the
    file's text; everything deeper belongs to one of them."""
    return [t.id for t in content.all_types()
            if t.parent == content.FILE and t.indexable]


def rebuild_file_text(conn, file_id: int, file_version: int = 1,
                      step_key: str = "") -> int:
    """Reassemble one file's whole text from its direct parts, AS ONE STEP
    published them. Returns the number of parts that went into it.

    Out of that step's rows and no others: a whole-file text mixed out of two
    pipelines' readings would be a document that exists in neither."""
    types = _direct_part_types()
    if not types:
        return 0
    placeholders = ",".join("?" for _ in types)
    rows = conn.execute(
        f"SELECT text FROM item_text WHERE file_id = ? AND file_version = ?"
        f" AND step_key = ? AND item_type IN ({placeholders}) AND text != ''"
        f" ORDER BY ordinal, item_id",
        (file_id, file_version, step_key, *types)).fetchall()
    text = JOIN.join(r["text"] for r in rows)
    conn.execute(
        "INSERT OR REPLACE INTO file_text (file_id, file_version, step_key,"
        " text, char_count, parts, updated_at) VALUES (?,?,?,?,?,?,?)",
        (file_id, file_version, step_key, text, len(text), len(rows), _now()))
    return len(rows)


def rebuild_files(conn, file_ids, step_key: str = "") -> None:
    """Rebuild several at once — what a projection step calls at the end of its
    slice rather than after every page, which would rebuild a 42-page report
    forty-two times."""
    for file_id in sorted(set(int(f) for f in file_ids)):
        rebuild_file_text(conn, file_id, 1, step_key)


# --- reading -----------------------------------------------------------------

def file_text(conn, file_id: int, file_version: int = 1,
              step_key: str | None = None) -> str:
    """One file's whole text, as one step published it.

    `step_key=None` takes the longest of whatever steps have one. A caller with
    a data state in hand names its step; one without is asking "what does this
    corpus say this report contains", and the fullest answer is the honest one
    where a second graph has read half of it."""
    sql = "SELECT text FROM file_text WHERE file_id = ? AND file_version = ?"
    params: list = [file_id, file_version]
    if step_key is not None:
        sql += " AND step_key = ?"
        params.append(step_key)
    sql += " ORDER BY char_count DESC LIMIT 1"
    row = conn.execute(sql, params).fetchone()
    return row["text"] if row else ""


def parts_of(conn, file_id: int, item_type: str | None = None,
             file_version: int = 1,
             step_key: str | list[str] | None = None) -> list[dict]:
    """A file's projected parts in reading order, each with its address.

    `step_key` is one step, or a LIST of them — a data state publishes once per
    part type, so "this pipeline's parts" is a list and the unclaimed rows come
    with it. `None` reads every step's rows, which for a corpus with more than
    one projecting pipeline means the same part more than once; that default is
    for the callers asking what is in the table at all, not for the ones showing
    a file to somebody."""
    sql = ("SELECT item_type, item_id, step_key, ordinal, locator, text,"
           " char_count FROM item_text WHERE file_id = ? AND file_version = ?")
    params: list = [file_id, file_version]
    if item_type is not None:
        sql += " AND item_type = ?"
        params.append(item_type)
    if isinstance(step_key, str):
        sql += " AND step_key = ?"
        params.append(step_key)
    elif step_key is not None:
        keys = [*step_key, ""]
        sql += f" AND step_key IN ({','.join('?' for _ in keys)})"
        params.extend(keys)
    sql += " ORDER BY ordinal, item_id"
    out = []
    for r in conn.execute(sql, params):
        row = dict(r)
        row["locator"] = json.loads(row["locator"]) if row["locator"] else {}
        out.append(row)
    return out
