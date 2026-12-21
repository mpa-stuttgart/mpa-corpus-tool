"""Making items — the one door a subdivision comes into being through.

A file is divided into units and the units are what everything downstream works
on (`mpa_corpus.content.is_part`). Until now the only code that knew how to
create one lived inside `executors/remote.py`, the executor that talks to a
plugin over HTTP — so "a subdivision exists" was a side effect of a transport.
That is the wrong shape for two reasons. The rules below are not rules about
HTTP, and the day something in the host legitimately needs to make items — a
container unpacking, a backfill, a fixture — it would have had to grow a second
door, and a second door is how the two come to disagree.

So this module owns the act, `remote.py` is its first caller, and the checks
happen once for whoever calls.

**Four guarantees, none of which a producer can be trusted to keep.** They did
not exist while `mpa/page` was the only subdivision there was, because the
index thread counted a PDF's pages up front and the question never arose. Once
a third party in another process decides how many parts a file has, all four
are live:

1. **A set of parts is complete or it is not written.** A producer that answers
   with five parts of a seven-part file is indistinguishable, afterwards, from
   a five-part file. So a `make` REPLACES everything the same step made for the
   same parent, in one transaction: never appends, never leaves a mixture of an
   old run and a new one. This is the dir-plugin's "only a complete listing may
   delete", one level down.

2. **The ordinal is the host's.** It is a position — `rebuild_file_text` orders
   the whole-file text by it — and a position that is not dense and unique is
   not a position. A producer says what order it wants by the ordinals it
   sends; the host sorts by them and then numbers 0..n-1. Where a part sits in
   its file (page 7, sheet "Kosten") is an ADDRESS and belongs in the locator,
   which is the thing a viewer reads and the host does not parse.

3. **A file is subdivided once.** Two part types over one file means the same
   sentence enters the passage index twice — once as the page it is printed on
   and once as whatever else claimed the file — and a search would offer both,
   with no error anywhere. `passage_types()` searches every indexable type that
   hangs off a file, so this is not a policy but a consequence.

4. **A subdivision that is already there is adopted, never remade.** Two
   STEPS of the same type divide a file twice, exactly as two types do, and
   guarantee 3 does not see them: it asks about the OTHER types. So a producer
   arriving at a file that is already divided the way it would divide it takes
   the rows over, ids and all. This used to be a property of `pages` — a table
   with no producer column keeps one set per file, whoever made it — and it
   read as a concession to history. It is not: sharing one set of parts across
   two graphs is what a second pipeline over a live corpus needs, and
   renumbering is what the ids of a corpus cannot survive.

`parent_id` and `file_version` are set by the host from the topology for the
same reason a plugin's `file_version` is not believed: the producer knows what
it made, the host knows where it sits. A producer that could name a parent
could hang its items off another file's.
"""
from __future__ import annotations

import json
import time

from mpa_corpus import content, projection, retention, statements
from mpa_corpus.spelling import spell


class ItemError(ValueError):
    """The host will not write this. Raised before anything is written."""


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def check_locator(type_id: str, locator: dict, where: str) -> None:
    """The keys have to be the ones the content type said it would use.

    Not a parse — the host never reads a locator, that belongs to the viewer
    that declared the shape. This is the check that keeps the viewer from being
    handed an address it cannot read."""
    if not locator:
        return
    if not content.known(type_id):
        return
    declared = set(content.get(type_id).locator)
    if not declared:
        return
    unknown = sorted(set(locator) - declared)
    if unknown:
        raise ItemError(
            f"{where}: locator carries {unknown}, but {type_id} declares "
            f"{sorted(declared)}")


def check_address(type_id: str, locator: dict, where: str) -> None:
    """An item BEING MADE that has an address at all.

    The other half of `check_locator`, and only at creation: that one refuses a
    field the type never declared, this one refuses an item of an addressable
    type with no address whatever. A type that declares a locator says an item
    of this kind SITS somewhere; one arriving without it can never be cited,
    drawn or opened, and nothing downstream reports that — it simply never
    appears in an answer.

    Some of the address, and not all of it, because which fields are essential
    is the type's business and the contract has no way to say so: a sheet may
    or may not carry a range, and refusing the one without would refuse a
    legitimate item. A type that declares no locator (a picture that IS its
    file) has nothing to be missing and passes.

    It used to be one line in the writer for `pages` — a page without a
    `page_no` was refused because the column had to be filled — and the rule
    was never about a column.
    """
    if not content.known(type_id):
        return
    declared = set(content.get(type_id).locator)
    if not declared or set(locator or {}) & declared:
        return
    raise ItemError(
        f"{where}: no address in the locator, but {type_id} declares"
        f" {sorted(declared)} — where an item sits is the producer's to give"
        f" and the host does not invent one from the position")


def subdivided_by(conn, file_id: int, file_version: int,
                  except_type: str = "") -> str:
    """Which part type already divides this file, empty for none.

    Asked of every registered part type through its own declared storage, and
    per GENERATION: two generations of a file coexist while the newer one is
    being derived, so the parts of the old bytes are not a second division of
    the new ones.
    """
    for type_id in content.part_types():
        if type_id == except_type:
            continue
        store = content.storage(type_id)
        if not store.file_column:
            continue
        where = f" AND {store.where.format(alias='u')}" if store.where else ""
        row = conn.execute(
            f"SELECT 1 FROM {store.table} u WHERE u.{store.file_column} = ?"
            f" AND u.file_version = ?{where} LIMIT 1",
            [file_id, file_version, *store.params]).fetchone()
        if row is not None:
            return type_id
    return ""


def make(conn, *, type_id: str, file_id: int, file_version: int,
         step_key: str, entries: list[dict], parent_id: int | None = None,
         where: str = "", publish_step: str = "") -> list[int]:
    """Create the items one step made for one parent. Returns their ids.

    `entries` are the producer's own dicts — `text`, `label`, `locator`,
    `ordinal`, `meta`, `blob_ref`. Everything else about an item is the host's
    and is not read from them.

    `text` and `label` are not the same claim. `text` is a READING of the item
    and is a candidate the projection may later replace — a page's text layer,
    which an OCR pass or a transcription can outbid. `label` is what the maker
    KNOWS and nothing supersedes: a crop's caption, a table's exact cell text,
    a sheet's name. Both are searched; only the first is a version of anything.

    Nothing is written until every entry has been checked, and what the same
    step made for the same parent before is removed in the same transaction —
    so the items of this parent are what this call says they are, or they are
    what they were.

    `publish_step` is whose projection the first reading goes into — the
    branch's `store.item`, not this maker (`work.projection_step`). The maker
    writes the row because the item did not exist a moment ago and nothing else
    has read it; the step that OWES the row is the one that later chooses
    between readings, and it must find the same row rather than a second one.
    """
    where = where or f"{step_key[:8]} -> {type_id}"
    _check_entries(type_id, entries, where)
    entries = spelled(entries)
    if entries:
        _refuse_second_division(conn, type_id, file_id, file_version, where)

    # Guarantee 2 first, because guarantee 4 compares against the result: the
    # producer's ordinals are a sort key, the host's are a position. A stable
    # sort, so entries that gave no ordinal at all keep the order they arrived
    # in.
    ordered = sorted(enumerate(entries),
                     key=lambda pair: (_sort_key(pair[1], pair[0]), pair[0]))

    # Guarantee 4: a subdivision ANOTHER step already made is adopted, not
    # remade. Its own, this step replaces — that is guarantee 1, and a producer
    # correcting itself is not two producers disagreeing.
    standing = _standing(conn, type_id, file_id, file_version, parent_id,
                         step_key)
    if standing is not None:
        return _adopt(conn, type_id, file_id, standing,
                      [e for _, e in ordered], step_key, where)

    _drop_previous(conn, type_id, file_id, file_version, step_key, parent_id)
    made = [_write_entry(conn, type_id, file_id, file_version, parent_id,
                         position, entry, step_key, publish_step)
            for position, (_, entry) in enumerate(ordered)]
    if content.is_part(type_id) and parent_id is None:
        _measure(conn, file_id, type_id, [e for _, e in ordered])
    return made


def spelled(entries: list[dict]) -> list[dict]:
    """The producer's words in the one spelling (`mpa_corpus.spelling`).

    Here because this is where a step's own words come in: whatever reads them
    later — a merge, the projection, an embedding — copies them, and a copy is
    never respelled (it would never again equal its source)."""
    out = []
    for entry in entries:
        if isinstance(entry, dict) and (entry.get("text") or entry.get("label")):
            entry = dict(entry)
            for key in ("text", "label"):
                if entry.get(key):
                    entry[key] = spell(entry[key])
        out.append(entry)
    return out


def _check_entries(type_id: str, entries: list[dict], where: str) -> None:
    """Every entry is checked before anything is written."""
    if not content.known(type_id):
        raise ItemError(f"{where}: no content type {type_id!r} is registered")
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ItemError(f"{where}: produced item {index} is not an object")
        check_locator(type_id, entry.get("locator") or {},
                      f"{where}: produced item {index}")
        check_address(type_id, entry.get("locator") or {},
                      f"{where}: produced item {index}")


def _refuse_second_division(conn, type_id: str, file_id: int,
                            file_version: int, where: str) -> None:
    # Guarantee 3, and only for a subdivision: a page and a figure of that page
    # are two levels of one file and coexist by design; two subdivisions are
    # the same file said twice.
    if not content.is_part(type_id):
        return
    other = subdivided_by(conn, file_id, file_version, except_type=type_id)
    if other:
        raise ItemError(
            f"{where}: file {file_id} is already divided into {other} — a"
            f" file is subdivided once, or the same passage enters the"
            f" index under both types and a search offers it twice"
            f"{_expected(conn, file_id)}")


def _drop_previous(conn, type_id: str, file_id: int, file_version: int,
                   step_key: str, parent_id: int | None) -> None:
    # Guarantee 1: what this step made for this parent, gone, before the new
    # set goes in. Scoped to the PARENT and not to the file, because a step
    # over the parts of a file makes items for each of them separately and
    # they must not delete each other.
    scope = " AND parent_id IS NULL" if parent_id is None else " AND parent_id = ?"
    params: list = [file_id, file_version, type_id, step_key]
    if parent_id is not None:
        params.append(parent_id)
    previous = [(r["type"], int(r["id"])) for r in conn.execute(
        "SELECT id, type FROM items WHERE file_id = ? AND file_version = ?"
        f" AND type = ? AND step_key = ?{scope}", params)]
    retention.drop_items(conn, previous)


def _write_entry(conn, type_id: str, file_id: int, file_version: int,
                 parent_id: int | None, position: int, entry: dict,
                 step_key: str, publish_step: str) -> int:
    """One item written, and its first reading or label published."""
    locator = entry.get("locator") or {}
    item_id = _write(conn, type_id=type_id, file_id=file_id,
                     file_version=file_version, parent_id=parent_id,
                     position=position, locator=locator,
                     step_key=step_key, entry=entry)
    label = entry.get("label") or ""
    text = entry.get("text")
    if label and not text:
        # Nothing has read it yet and there may be nothing to read: a crop
        # is not a part and has no text version. It still belongs in the
        # index from this moment, under what its maker called it.
        projection.put_item_text(conn, type_id, item_id, file_id, "",
                                 ordinal=position, locator=locator,
                                 file_version=file_version, label=label,
                                 step_key=publish_step,
                                 source_step=step_key)
    elif text:
        # The first reading of this part, and the published one. First
        # because nothing else has read it — the part did not exist a
        # moment ago — so the projection is written here rather than left
        # to a `store.*` node: a part is a search hit as soon as it exists.
        # A candidate all the same, so a later branch can compete with it
        # and `store.item` can pick between them.
        if content.is_part(type_id):
            statements.put_reading(conn, type_id, item_id, step_key, text)
        projection.put_item_text(conn, type_id, item_id, file_id, text,
                                 ordinal=position, locator=locator,
                                 file_version=file_version,
                                 label=label or None,
                                 step_key=publish_step,
                                 source_step=step_key)
    return item_id


# --- where a row of this type actually goes -----------------------------------
#
# In `items`, for every type there is. There was a dictionary here — one entry,
# `mpa/page` -> `pages` — and it was the one place that knew how to FILL a
# narrow table, the way `content.ItemStorage` was the one place that knew how
# to read one. Both are gone with the table (2026-08-24).

def _write(conn, *, type_id, file_id, file_version, parent_id, position,
           locator, step_key, entry) -> int:
    cur = conn.execute(
        "INSERT INTO items (file_id, file_version, type, parent_id,"
        " ordinal, locator, step_key, blob_ref, meta_json, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (file_id, file_version, type_id, parent_id, position,
         json.dumps(locator, sort_keys=True) if locator else None,
         step_key, entry.get("blob_ref"),
         json.dumps(entry["meta"], sort_keys=True)
         if entry.get("meta") else None,
         _now()))
    return int(cur.lastrowid)


def _measure(conn, file_id: int, type_id: str, entries: list[dict]) -> None:
    """What the SUBDIVISION says about the file it divided.

    Three facts, and none of them is about PDFs. How many parts a file has,
    what KIND of part those are, and how much text of its OWN each part yields
    — the last is what tells a scan from a report
    (`ingest.carries_own_text`), and it is a measurement rather than a verdict
    for the reason written there.

    The type is here because a bare count cannot be rendered. `files.parts`
    was `files.pages` until 2026-08-25 and half a dozen surfaces read it as
    "how big is this file" and printed the word "Seiten" beside it, so a
    spreadsheet with forty indexed sheets read as forty pages in every one of
    them. Which word it is belongs to the content type that owns the parts,
    and the only place that knows it without a second query is right here.

    Taken from what the producer handed over, so it is re-measured every time
    the file is divided again and cannot drift: reading it back out of the
    rows would read a page a vision model has since rewritten, which is the
    exact trap `needs_ocr` fell into.
    """
    count = len(entries)
    chars = sum(len(e.get("text") or "") for e in entries)
    conn.execute(
        "UPDATE files SET parts = ?, part_type = ?, native_chars = ?"
        " WHERE id = ?",
        (count, type_id, int(chars / max(count, 1)), file_id))


def _standing(conn, type_id: str, file_id: int, file_version: int,
              parent_id: int | None, step_key: str
              ) -> list[tuple[int, dict]] | None:
    """The parts of this type ANOTHER step has already made for this file, or
    None for none.

    A SUBDIVISION of a file — parts that hang off the file itself — and any
    step's, not only this one's. That is the difference between a division and
    an opinion: a step that makes items under a PARENT (crops on a page) is
    one detector among possible others and makes a fresh set each time, while
    the parts a file is divided into are the file's and there is one set of
    them however many graphs want them.

    ANOTHER step's, because a re-run of THIS one is guarantee 1: the producer
    that made the set is entitled to correct it, and a set it replaces is a
    set nothing else was ever offered.

    It used to be narrower — a property of the type's STORAGE, true for a
    table with no `step_column`, which was `pages` and nothing else. Read that
    way it was a concession to a table that predated the idea of a producer,
    and it left every contributed part type without the rule: two pipelines
    with a divider apiece divided the same file twice, into two sets of parts
    of the same type, and guarantee 3 does not look at its own type.
    """
    if parent_id is not None or not content.is_part(type_id):
        return None
    store = content.storage(type_id)
    if not store.file_column:
        return None
    where = f" AND {store.where.format(alias='u')}" if store.where else ""
    # `u.step_key` and not `store.step_column`: the declaration answers "may a
    # READER tell these apart by producer", which for a shared subdivision is
    # no. Who wrote the rows is still recorded, and it is what separates a
    # producer correcting itself from two producers disagreeing.
    rows = conn.execute(
        f"SELECT u.{store.id_column} AS id, u.locator AS address,"
        f" u.step_key AS made_by"
        f" FROM {store.table} u WHERE u.{store.file_column} = ?"
        f" AND u.file_version = ?{where} ORDER BY u.ordinal, u.{store.id_column}",
        [file_id, file_version, *store.params]).fetchall()
    if not rows or all(r["made_by"] == step_key for r in rows):
        return None
    return [(int(r["id"]), _address(r["address"])) for r in rows]


def _address(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {}


def complete_subdivision(conn, *, type_id: str, file_id: int,
                         file_version: int, step_key: str,
                         entries: list[dict]) -> list[int]:
    """Explicit repair of omitted parts, preserving every existing address/id.

    The caller verifies the source generation and commits the transaction.
    Ordinary producers still reject a different subdivision. This maintenance
    operation only inserts missing addresses into the existing order; it may
    neither remove nor reorder old parts, nor overwrite their published text.
    """
    if not content.known(type_id) or not content.is_part(type_id):
        raise ItemError("completion requires a registered subdivision type")
    entries = spelled(entries)
    ordered = [e for _, e in sorted(enumerate(entries),
               key=lambda pair: (_sort_key(pair[1], pair[0]), pair[0]))]
    for entry in ordered:
        check_locator(type_id, entry.get("locator") or {}, "completion")
        check_address(type_id, entry.get("locator") or {}, "completion")
    rows = conn.execute(
        "SELECT id, locator FROM items WHERE file_id = ? AND file_version = ?"
        " AND type = ? AND parent_id IS NULL ORDER BY ordinal, id",
        (file_id, file_version, type_id)).fetchall()
    encode = lambda address: json.dumps(address, sort_keys=True)
    have = [encode(_address(r["locator"])) for r in rows]
    want = [encode(e.get("locator") or {}) for e in ordered]
    if (not have or len(set(have)) != len(have) or len(set(want)) != len(want)
            or any(not e.get("locator") for e in ordered)
            or [address for address in want if address in set(have)] != have):
        raise ItemError("completion must preserve every unique address in order")
    existing = {address: int(row["id"]) for address, row in zip(have, rows)}
    made = []
    for position, (address, entry) in enumerate(zip(want, ordered)):
        item_id = existing.get(address)
        if item_id is None:
            item_id = _write(conn, type_id=type_id, file_id=file_id,
                             file_version=file_version, parent_id=None,
                             position=position, locator=entry["locator"],
                             step_key=step_key, entry=entry)
        else:
            conn.execute("UPDATE items SET ordinal = ? WHERE id = ?",
                         (position, item_id))
            conn.execute("UPDATE item_text SET ordinal = ?"
                         " WHERE item_type = ? AND item_id = ?",
                         (position, type_id, item_id))
        if entry.get("text"):
            statements.put_reading(conn, type_id, item_id, step_key, entry["text"])
        made.append(item_id)
    _measure(conn, file_id, type_id, ordered)
    return made


def _adopt(conn, type_id: str, file_id: int, standing: list[tuple[int, dict]],
           entries: list[dict], step_key: str, where: str) -> list[int]:
    """A subdivision that is already there: take it over, or refuse.

    This is the guarantee that was missing while the host divided files at its
    own door. A file's parts are pointed at from everywhere — figures hang off
    pages, part ids are in `step_results`, in every derived table and in
    citations the MPA has been given — so REMAKING a subdivision is not an
    update, it is a renumbering, and everything that pointed at page 7 now
    points at nothing or at somebody else's page 7.

    So a producer that arrives at a file which is already divided the same way
    keeps the rows. "The same way" is the ADDRESSES and not the text: the
    identity of a part is where it sits, and the text of a page is exactly the
    thing a later step is meant to replace — a transcription rewrites it, and a
    file re-divided after that must not decide the rows are strangers.

    Three situations, one rule, which is why this is not a special case:

      * a second pipeline with a divider of its own. It finds the file divided,
        adopts, and the two pipelines share one set of parts — which is what
        they always did, because a file is divided once and not once per graph.
        It does NOT project them under its own publisher: what a second graph
        publishes is what its own readers make of the parts, and its
        `store.item` writes that a slice later. Projecting the raw reading here
        would overwrite a transcription that graph had already chosen.
      * the same divider under a new fingerprint: a parameter moved, or a step
        above it was re-keyed, so the step is a different step and the parts it
        would make are the same parts.
      * a re-run of the same step. Nothing changed, so nothing is written.

    Adopting the ROWS is not declining to SPEAK, and that distinction cost a
    corpus (2026-09-08). A reading is keyed on (item, step) and can only ever
    replace this step's own, so writing it here is safe in all three cases and
    necessary in the first two: a divider that adopts has read the same text
    out of the same parts, and everything downstream looks for that text under
    ITS key. Without the row a re-keyed divider ran green over an already
    divided corpus, reported the pages it had found, and published nothing —
    and the composer under it composed the empty string for ten thousand
    pages, in silence, because an absent reading is not an error anywhere.

    A set that does NOT match is refused rather than replaced. The only honest
    way to get a different subdivision is to have new bytes, and new bytes go
    through reconciliation, which drops the old generation's parts first
    (`mpa_corpus.reconcile`) — so by the time a legitimate producer gets here,
    there is nothing standing. A mismatch that is not that is a producer
    disagreeing with the corpus, and letting it win costs model work that
    cannot be recomputed from anything left behind.
    """
    have = [address for _, address in standing]
    want = [entry.get("locator") or {} for entry in entries]
    if have != want:
        raise ItemError(
            f"{where}: file {file_id} is already divided into {len(have)}"
            f" {type_id} and this step produced {len(want)} — a subdivision"
            f" that is already there is adopted, never remade, because its ids"
            f" are what figures, derived rows and handed-out citations point"
            f" at. New bytes drop the old parts first (`reconcile`); this is"
            f" not that.")
    _measure(conn, file_id, type_id, entries)
    # The addresses match one for one — that is what was just checked — so the
    # entry at a position is this producer's reading of the standing row at the
    # same position. The projection stays untouched for the reason above.
    for (item_id, _), entry in zip(standing, entries):
        if entry.get("text"):
            statements.put_reading(conn, type_id, item_id, step_key,
                                   entry["text"])
    return [item_id for item_id, _ in standing]


def _expected(conn, file_id: int) -> str:
    """What the manifests say a file of this kind is divided into.

    Only ever an addendum to a refusal: the check above is about the rows that
    ARE there, and this is about which of the two producers had a claim on the
    file in the first place — the difference between "somebody got there first"
    and "you were never the one for this kind of file"."""
    from mpa_corpus import plugins as contract

    row = conn.execute("SELECT content_type, name, filename FROM files"
                       " WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        return ""
    name = row["filename"] or row["name"] or ""
    suffix = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    declared = contract.subdivides(row["content_type"] or "", suffix)
    if not declared:
        return ""
    return (f"; the manifests say a {row['content_type']} is divided into"
            f" {declared}")


def _sort_key(entry: dict, position: int) -> float:
    try:
        return float(entry.get("ordinal"))      # type: ignore[arg-type]
    except (TypeError, ValueError):
        return float(position)
