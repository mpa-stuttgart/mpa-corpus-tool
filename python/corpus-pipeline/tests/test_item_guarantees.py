"""What the host guarantees about a subdivision, whoever produced it.

None of these questions arose while `mpa/page` was the only subdivision there
was: the index thread opened the PDF, counted the pages and wrote them all in
one go, so a file could not be half-divided, an ordinal could not be a
duplicate, and there was nothing else a file could be divided into. Every one
of them is live the moment a third party in another process decides how many
parts a file has.

So they are checked in `mpa_corpus.items`, which is the one door an item comes
into being through — not in the executor that happens to speak HTTP.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, items, plugins, projection, runner, runtime, tree

MANIFEST = {
    "id": "sheets",
    "contract": "1.0",
    "version": "2026-08-23.1",
    "presentation": {"content_types": [
        {"id": "sheet", "parent": "mpa/file", "locator": {"sheet": "string"}},
        # Hangs off a SHEET, not off the file: a part of a part, which is not a
        # subdivision of the file and must not be counted as one.
        {"id": "cell", "parent": "sheet", "locator": {"row": "int"}},
    ]},
    "analysis": {"nodes": [
        {"kind": "read", "input_type": "mpa/file", "output_type": "sheet",
         "outputs": ["out", "error"]},
        {"kind": "cells", "input_type": "sheet", "output_type": "cell",
         "outputs": ["out", "error"]},
    ]},
}

SHEET = "sheets/sheet"


class Transport:
    def __init__(self):
        self.response = {"results": []}

    def manifest(self, plugin_id):
        return MANIFEST

    def invoke(self, plugin_id, path, payload, timeout=None, on_progress=None):
        return self.response

    def available(self, plugin_id):
        return True


@pytest.fixture()
def wired(db):
    plugins.enable(plugins.parse(MANIFEST))
    transport = Transport()
    current = runtime.current()
    runtime.configure(runtime.Runtime(
        store=db, blobs=current.blobs, chat=current.chat, embed=current.embed,
        settings=current.settings, plugin_transport=transport))
    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben A")
    file_id = tree.add_file(conn, project_id, "messreihen.xlsx",
                            "application/vnd.ms-excel", tree.BUILTIN_STORAGE,
                            "p1/messreihen.xlsx")
    conn.commit()
    yield conn, transport, file_id
    plugins.reset()
    content.reset()


def _run(conn, kind, item_ids, step_key="deadbeef"):
    node = {"node_id": "n", "kind": kind, "params": {}, "step_key": step_key}
    return runner.run(conn, {"nodes": [node], "edges": []}, node, item_ids)


def _sheets(file_id, count, first=1):
    return [{"ordinal": i, "locator": {"sheet": f"Blatt {i}"},
             "text": f"Inhalt {i}"} for i in range(first, first + count)]


def _ids(conn, item_type=SHEET):
    return [int(r["id"]) for r in conn.execute(
        "SELECT id FROM items WHERE type = ? ORDER BY ordinal", (item_type,))]


# --- 1. a set of parts is complete or it is not written -----------------------

def test_a_second_run_replaces_the_parts_it_does_not_append(wired):
    """A producer that answers with five parts of a seven-part file leaves a
    corpus that reads exactly like a five-part file. The only defence is that
    the set is the set: what the step made before is gone before the new one
    lands, in the same transaction."""
    conn, transport, file_id = wired
    transport.response = {"results": [
        {"item_id": file_id, "outcome": "out", "items": _sheets(file_id, 7)}]}
    _run(conn, "sheets:read", [file_id])
    assert len(_ids(conn)) == 7

    transport.response = {"results": [
        {"item_id": file_id, "outcome": "out", "items": _sheets(file_id, 5)}]}
    _run(conn, "sheets:read", [file_id])

    assert len(_ids(conn)) == 5
    # And the projection went with them — a passage nobody can reach any more
    # is still a search hit until someone deletes it.
    assert len(projection.parts_of(conn, file_id, SHEET)) == 5
    assert "Inhalt 6" not in projection.file_text(conn, file_id)


def test_two_steps_over_the_same_file_share_one_subdivision(wired):
    """A file is divided once and not once per graph (guarantee 4). A second
    divider — another pipeline's, or the same one under a new fingerprint —
    finds the file divided the way it would divide it and takes the rows over,
    ids and all.

    Two sets would be the same file said twice: both are indexable and hang off
    the file, so `passage_types()` searches both and every sentence of the
    report is offered under two addresses, with no error anywhere. It is
    exactly what guarantee 3 forbids across types, and its own type is no
    different."""
    conn, transport, file_id = wired
    transport.response = {"results": [
        {"item_id": file_id, "outcome": "out", "items": _sheets(file_id, 3)}]}
    _run(conn, "sheets:read", [file_id], step_key="aaaaaaaa")
    before = _ids(conn)
    _run(conn, "sheets:read", [file_id], step_key="bbbbbbbb")

    assert _ids(conn) == before
    keys = [r["step_key"] for r in conn.execute(
        "SELECT step_key FROM items ORDER BY step_key")]
    assert keys == ["aaaaaaaa"] * 3


def test_a_divider_that_adopts_still_says_what_it_read(wired):
    """Taking the rows over is not declining to speak.

    A divider under a new fingerprint — a parameter of its own moved, or a
    router above it was renamed — finds the file already divided and keeps the
    ids, which is the guarantee above. What it read while dividing is a
    different question, and it is asked under ITS key: `text.compose`, the
    projection and every router downstream look for a reading by the step_key
    of the step they are wired to, and an absent reading is not an error
    anywhere. It is the empty string, forever, for every part of every file
    that existed before the graph was redrawn.

    That is what happened to a live corpus on 2026-09-08: eleven thousand
    pages with a good text layer, a divider reporting `with_text: 174`, and a
    composed text of nothing at all under the arm that never touched a model.
    """
    conn, transport, file_id = wired
    transport.response = {"results": [
        {"item_id": file_id, "outcome": "out", "items": _sheets(file_id, 3)}]}
    _run(conn, "sheets:read", [file_id], step_key="aaaaaaaa")
    _run(conn, "sheets:read", [file_id], step_key="bbbbbbbb")

    said = {(r["step_key"], r["text"]) for r in conn.execute(
        "SELECT step_key, text FROM item_statements WHERE item_type = ?"
        " AND role = 'read'", (SHEET,))}
    for key in ("aaaaaaaa", "bbbbbbbb"):
        assert {text for k, text in said if k == key} == \
            {"Inhalt 1", "Inhalt 2", "Inhalt 3"}, f"{key} read nothing"


def test_replacing_one_parents_items_leaves_its_siblings_alone(wired):
    """The scope is the PARENT, not the file. A step over the parts of a file
    is asked about each of them separately, and a file-wide replace would have
    each answer delete the one before it — leaving only the last part's items,
    which reads exactly like a file whose other parts contain nothing."""
    conn, transport, file_id = wired
    transport.response = {"results": [
        {"item_id": file_id, "outcome": "out", "items": _sheets(file_id, 2)}]}
    _run(conn, "sheets:read", [file_id])
    first, second = _ids(conn)

    transport.response = {"results": [
        {"item_id": first, "outcome": "out",
         "items": [{"ordinal": 0, "locator": {"row": 1}, "text": "A1"}]},
        {"item_id": second, "outcome": "out",
         "items": [{"ordinal": 0, "locator": {"row": 9}, "text": "B9"}]},
    ]}
    _run(conn, "sheets:cells", [first, second])

    parents = sorted(int(r["parent_id"]) for r in conn.execute(
        "SELECT parent_id FROM items WHERE type = ?", ("sheets/cell",)))
    assert parents == sorted([first, second])


# --- 2. the ordinal is the host's --------------------------------------------

def test_the_ordinal_is_a_position_the_host_assigns(wired):
    """A producer says what ORDER it wants; where a part sits in its file is an
    address and lives in the locator. `rebuild_file_text` orders by the ordinal,
    so an ordinal that is not dense and unique is not a position."""
    conn, transport, file_id = wired
    transport.response = {"results": [{"item_id": file_id, "outcome": "out", "items": [
        {"ordinal": 11, "locator": {"sheet": "C"}, "text": "dritte"},
        {"ordinal": 3, "locator": {"sheet": "A"}, "text": "erste"},
        {"ordinal": 7, "locator": {"sheet": "B"}, "text": "zweite"},
    ]}]}
    _run(conn, "sheets:read", [file_id])

    rows = [dict(r) for r in conn.execute(
        "SELECT ordinal, locator FROM items ORDER BY ordinal")]
    assert [r["ordinal"] for r in rows] == [0, 1, 2]
    assert projection.file_text(conn, file_id) == "erste\n\nzweite\n\ndritte"


def test_a_repeated_ordinal_does_not_produce_two_of_the_same_position(wired):
    conn, transport, file_id = wired
    transport.response = {"results": [{"item_id": file_id, "outcome": "out", "items": [
        {"ordinal": 1, "locator": {"sheet": "A"}, "text": "eins"},
        {"ordinal": 1, "locator": {"sheet": "B"}, "text": "zwei"},
    ]}]}
    _run(conn, "sheets:read", [file_id])

    assert [int(r["ordinal"]) for r in conn.execute(
        "SELECT ordinal FROM items ORDER BY ordinal")] == [0, 1]


# --- 3. a file is subdivided once --------------------------------------------

def test_a_file_already_divided_into_pages_refuses_a_second_division(wired):
    """The failure this prevents leaves no trace of its own: both types are
    indexable and hang off the file, so `passage_types()` searches both and the
    same sentence is offered twice, once per type."""
    from mpa_corpus import content, items as items_door

    conn, transport, file_id = wired
    items_door.make(conn, type_id=content.PAGE, file_id=file_id,
                    file_version=1, step_key="pdfpdfpd",
                    entries=[{"text": "Seite eins", "ordinal": 1,
                              "locator": {"page_no": 1}}])
    conn.commit()

    transport.response = {"results": [
        {"item_id": file_id, "outcome": "out", "items": _sheets(file_id, 2)}]}
    _run(conn, "sheets:read", [file_id])

    assert conn.execute("SELECT COUNT(*) FROM items WHERE type = ?",
                        (SHEET,)).fetchone()[0] == 0
    detail = conn.execute(
        "SELECT detail FROM step_results WHERE target_id = ?",
        (file_id,)).fetchone()["detail"]
    assert "subdivided once" in (detail or "")


def test_a_part_of_a_part_is_not_a_second_subdivision(wired):
    """A sheet and a cell of that sheet are two levels of one file. Only a type
    that hangs off the FILE is a subdivision, which is the same structural test
    `content.is_part` makes."""
    conn, transport, file_id = wired
    transport.response = {"results": [
        {"item_id": file_id, "outcome": "out", "items": _sheets(file_id, 1)}]}
    _run(conn, "sheets:read", [file_id])
    [sheet_id] = _ids(conn)

    transport.response = {"results": [{"item_id": sheet_id, "outcome": "out", "items": [
        {"ordinal": 0, "locator": {"row": 1}, "text": "A1"}]}]}
    _run(conn, "sheets:cells", [sheet_id])

    assert len(_ids(conn, "sheets/cell")) == 1


# --- the door itself ----------------------------------------------------------

def test_the_primitive_is_callable_without_a_plugin(wired):
    """The point of moving this out of the remote executor: the rules are not
    rules about HTTP. Anything in the host that legitimately makes items takes
    the same door and gets the same three guarantees."""
    conn, _transport, file_id = wired

    made = items.make(conn, type_id=SHEET, file_id=file_id, file_version=1,
                      step_key="cafe0000",
                      entries=[{"ordinal": 5, "locator": {"sheet": "X"},
                                "text": "Inhalt"}])

    assert len(made) == 1
    row = conn.execute("SELECT ordinal, parent_id, file_version, step_key"
                       " FROM items WHERE id = ?", (made[0],)).fetchone()
    assert (row["ordinal"], row["parent_id"]) == (0, None)
    assert (row["file_version"], row["step_key"]) == (1, "cafe0000")


def test_explicit_completion_preserves_ids_readings_and_children(wired):
    conn, _transport, file_id = wired
    full = _sheets(file_id, 3)
    before = items.make(conn, type_id=SHEET, file_id=file_id, file_version=1,
                        step_key="original", entries=[full[0], full[2]])
    child = items.make(conn, type_id="sheets/cell", file_id=file_id,
                       file_version=1, step_key="child", parent_id=before[1],
                       entries=[{"locator": {"row": 1}, "text": "kept"}])[0]
    after = items.complete_subdivision(conn, type_id=SHEET, file_id=file_id,
                                       file_version=1, step_key="complete",
                                       entries=full)
    assert [after[0], after[2]] == before
    assert conn.execute("SELECT parent_id FROM items WHERE id = ?",
                        (child,)).fetchone()[0] == before[1]
    assert [r["ordinal"] for r in projection.parts_of(conn, file_id, SHEET)] == [0, 2]
    assert items.complete_subdivision(conn, type_id=SHEET, file_id=file_id,
                                      file_version=1, step_key="complete",
                                      entries=full) == after
    assert items.make(conn, type_id=SHEET, file_id=file_id, file_version=1,
                      step_key="next", entries=full) == after
    assert conn.execute("SELECT parts FROM files WHERE id = ?",
                        (file_id,)).fetchone()[0] == 3


@pytest.mark.parametrize("positions", [[0], [2, 1, 0], [0, 1, 1, 2]])
def test_completion_refuses_removal_reordering_or_duplicate_addresses(wired, positions):
    conn, _transport, file_id = wired
    full = _sheets(file_id, 3)
    before = items.make(conn, type_id=SHEET, file_id=file_id, file_version=1,
                        step_key="original", entries=[full[0], full[2]])
    entries = [{**full[index], "ordinal": order}
               for order, index in enumerate(positions)]
    with pytest.raises(items.ItemError, match="preserve"):
        items.complete_subdivision(conn, type_id=SHEET, file_id=file_id,
                                    file_version=1, step_key="complete",
                                    entries=entries)
    assert _ids(conn) == before


def test_a_locator_the_type_did_not_declare_is_refused_before_anything_is_written(wired):
    conn, _transport, file_id = wired

    with pytest.raises(items.ItemError):
        items.make(conn, type_id=SHEET, file_id=file_id, file_version=1,
                   step_key="cafe0000",
                   entries=[{"locator": {"sheet": "X"}, "text": "gut"},
                            {"locator": {"seite": 2}, "text": "falsch"}])

    assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
