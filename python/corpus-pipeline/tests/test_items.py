"""The generic item table, and the seam that makes it reachable.

The interesting claim of this slice is not that a table exists — it is that the
derivation no longer knows there are exactly three kinds of item. A content type
declares where its items are enumerated from; the three built-ins name their own
narrow tables and everything else names `items`. So the test that matters is:
register a type nobody wrote code for, hang a node off it, and let the
derivation find its open work.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import content, graph, testing, tree, work
from mpa_corpus import nodes as node_types

SHEET = "xlsx/sheet"


@pytest.fixture()
def sheet_kind(db):
    """A content type and a node kind that exist only for this test — the shape
    a plugin will contribute in stage 3, minus the network."""
    content.register(content.ContentType(
        id=SHEET, parent=content.FILE,
        name={"de": "Tabellenblatt", "en-US": "Sheet"},
        locator={"sheet": "string", "range": "string"}))
    nt = node_types.NodeType(
        kind="test.sheet_summary", group="model", input_type=SHEET,
        completion=node_types.C_GENERIC)
    node_types.NODE_TYPES[nt.kind] = nt
    try:
        yield nt
    finally:
        node_types.NODE_TYPES.pop(nt.kind, None)
        content.reset()


def _file_with_sheets(conn, count: int) -> tuple[int, list[int]]:
    project_id = tree.create_project(conn, "Vorhaben A")
    file_id = tree.add_file(
        conn, project_id, "messreihen.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        tree.BUILTIN_STORAGE, "p1/messreihen.xlsx")
    ids = []
    for n in range(count):
        cur = conn.execute(
            "INSERT INTO items (file_id, file_version, type, ordinal, locator,"
            " created_at) VALUES (?, 1, ?, ?, ?, '2026-08-21T00:00:00Z')",
            (file_id, SHEET, n, json.dumps({"sheet": f"Blatt{n + 1}"})))
        ids.append(int(cur.lastrowid))
    conn.commit()
    return file_id, ids


def test_a_type_nobody_wrote_code_for_enumerates_from_items(db, sheet_kind):
    conn = db.connect()
    _, sheet_ids = _file_with_sheets(conn, 3)
    # A second type in the same table must not be counted with them.
    conn.execute("INSERT INTO items (file_id, type, ordinal) VALUES"
                 " (1, 'xlsx/chart', 0)")
    conn.commit()

    node = {"node_id": "s", "kind": "test.sheet_summary", "params": {},
            "step_key": "deadbeef"}
    pipeline = {"nodes": [node], "edges": []}

    assert work.scope_total(conn, pipeline, node) == 3
    assert sorted(work.next_items(conn, pipeline, node, limit=10)) == sorted(sheet_ids)


def test_only_the_file_still_comes_from_a_table_of_its_own(db):
    """A file IS its row and there is nothing to enumerate it from; everything
    else is an item.

    Both of the others moved, and for the same reason. What a table of their
    own bought was a bare id; what it cost was every reader having to know
    which kind of thing it was holding before it could ask a question about
    it.

    `files` still needs a narrowing, and it is the one thing that table holds
    besides documents: a folder is a row here too (`mpa_corpus.tree`), and
    handing one to a step is handing it an item with no bytes."""
    from mpa_corpus import tree

    assert content.storage(content.FILE).table == "files"
    assert content.storage(content.FILE).where == "{alias}.content_type != ?"
    assert content.storage(content.FILE).params == (tree.FOLDER,)
    for type_id in (content.PAGE, testing.FIGURE):
        assert content.storage(type_id).table == "items"
        assert content.storage(type_id).where == "{alias}.type = ?"


def test_a_new_type_is_narrowed_by_its_type_column(db):
    store = content.storage("anything/new") if content.known("anything/new") \
        else None
    assert store is None
    content.register(content.ContentType(id="anything/new"))
    try:
        store = content.storage("anything/new")
        assert store.table == "items"
        assert store.where == "{alias}.type = ?"
        assert store.params == ("anything/new",)
    finally:
        content.reset()


def test_an_item_of_the_previous_file_version_is_not_an_item_of_this_one(db, sheet_kind):
    """What makes drift work: the version rises, the old items are not in
    scope, and the derivation finds the new ones open without anybody marking
    anything stale."""
    conn = db.connect()
    file_id, _ = _file_with_sheets(conn, 2)
    conn.execute("UPDATE items SET file_version = 1")
    conn.execute(
        "INSERT INTO items (file_id, file_version, type, ordinal) VALUES"
        " (?, 2, ?, 0)", (file_id, SHEET))
    conn.commit()

    versions = [r[0] for r in conn.execute(
        "SELECT file_version FROM items WHERE type = ? ORDER BY id", (SHEET,))]
    assert versions == [1, 1, 2]
    # Nothing filters by version YET — that is the projection's job, and this
    # test exists to fail the day it silently stops being recorded.
    assert conn.execute("SELECT COUNT(*) FROM items WHERE file_version = 2"
                        ).fetchone()[0] == 1


def test_a_structural_item_carries_no_step_key(db, sheet_kind):
    """NULL means the item exists because the file has that shape, not because
    a model found it — a page is structural, a figure crop is not."""
    conn = db.connect()
    _file_with_sheets(conn, 1)
    assert conn.execute("SELECT step_key FROM items").fetchone()[0] is None


def test_the_locator_is_stored_and_not_parsed(db, sheet_kind):
    """The host stores the address and hands it back; the shape belongs to the
    content type and the reading of it to the viewer that declared it."""
    conn = db.connect()
    _file_with_sheets(conn, 1)
    raw = conn.execute("SELECT locator FROM items").fetchone()[0]
    assert json.loads(raw) == {"sheet": "Blatt1"}
    assert set(content.get(SHEET).locator) == {"sheet", "range"}


def test_the_step_fingerprint_does_not_move_when_a_type_is_added(db, sheet_kind):
    """A content type is not fingerprint input. If it ever became one, adding a
    plugin would re-key the whole corpus."""
    before = graph.step_key("vision.describe", {}, [])
    content.register(content.ContentType(id="another/type"))
    assert graph.step_key("vision.describe", {}, []) == before


def test_a_plugin_kind_settles_its_work_through_step_results(db, sheet_kind):
    """The general completion mechanism, which is the one every kind added from
    here on uses: the step records an outcome and the item stops being pending.

    The twelve narrow completion tables are legacy fast paths for the three
    built-ins — see the note on `work._COMPLETION` for the measurement that
    settled why they stay.
    """
    conn = db.connect()
    _, sheet_ids = _file_with_sheets(conn, 3)
    node = {"node_id": "s", "kind": "test.sheet_summary", "params": {},
            "step_key": "deadbeef"}
    pipeline = {"nodes": [node], "edges": []}
    assert work.pending_count(conn, pipeline, node) == 3

    conn.execute(
        "INSERT INTO step_results (step_key, target_kind, target_id, outcome,"
        " created_at) VALUES ('deadbeef', ?, ?, 'out', '2026-08-21')",
        (content.target_kind(SHEET), sheet_ids[0]))
    conn.commit()
    assert work.pending_count(conn, pipeline, node) == 2

    # An 'attempt' row is a stumble, not a settlement — the item stays open.
    conn.execute(
        "INSERT INTO step_results (step_key, target_kind, target_id, outcome,"
        " created_at) VALUES ('deadbeef', ?, ?, 'attempt', '2026-08-21')",
        (content.target_kind(SHEET), sheet_ids[1]))
    conn.commit()
    assert work.pending_count(conn, pipeline, node) == 2

    # A final 'error' settles it: failed is not pending, or the scheduler
    # would offer the same poisoned item forever.
    conn.execute(
        "UPDATE step_results SET outcome = 'error' WHERE target_id = ?",
        (sheet_ids[1],))
    conn.commit()
    assert work.pending_count(conn, pipeline, node) == 1


def test_the_planner_stops_counting_at_its_cap(db, sheet_kind):
    """The scheduler counts every node of every run before it dispatches, and
    a backlog only ranks (`scheduler.PLAN_COUNT_CAP`). Below the cap the count
    is exact — the cold-start guard compares it to a minimum batch."""
    conn = db.connect()
    _file_with_sheets(conn, 3)
    node = {"node_id": "s", "kind": "test.sheet_summary", "params": {},
            "step_key": "deadbeef"}
    pipeline = {"nodes": [node], "edges": []}
    assert work.pending_count(conn, pipeline, node, cap=2) == 2
    assert work.pending_count(conn, pipeline, node, cap=10) == 3
    assert work.pending_count(conn, pipeline, node) == 3


def test_the_discriminator_a_plugin_kind_records_under_is_its_own(db, sheet_kind):
    """A literal 'page'/'figure'/'document' at a record site would be right for
    exactly the three kinds that existed when it was written."""
    from mpa_corpus import runner

    conn = db.connect()
    node = {"node_id": "s", "kind": "test.sheet_summary", "params": {},
            "step_key": "deadbeef"}
    ctx = runner.Ctx(conn, {"nodes": [node], "edges": []}, node)
    assert ctx.target_kind == SHEET
    assert runner.Ctx(
        conn, {"nodes": [], "edges": []},
        {"node_id": "p", "kind": "store.item", "params": {},
         "step_key": "x"}).target_kind == content.PAGE


def test_an_edge_between_unrelated_types_is_refused_before_activation(db):
    """Validation, not a runtime surprise: the graph is publishable or it says
    why. The failure this prevents has no error message of its own — items on
    one side simply never arrive on the other."""
    content.register(content.ContentType(id=SHEET, parent=content.FILE))
    sheet_node = node_types.NodeType(
        kind="test.sheet_read", group="ingest", input_type=SHEET,
        inputs=(), completion=node_types.C_GENERIC)
    sheet_sink = node_types.NodeType(
        kind="test.sheet_sink", group="model", input_type=SHEET,
        completion=node_types.C_GENERIC)
    for nt in (sheet_node, sheet_sink):
        node_types.NODE_TYPES[nt.kind] = nt
    try:
        nodes = [
            {"node_id": "sheets", "kind": "test.sheet_read", "params": {},
             "pos_x": 0, "pos_y": 0},
            {"node_id": "pages", "kind": "pdf:transcribe",
             "params": {"model": "m"}, "pos_x": 100, "pos_y": 0},
            {"node_id": "sink", "kind": "test.sheet_sink", "params": {},
             "pos_x": 200, "pos_y": 0},
        ]
        # sheets -> sink is fine: same type.
        ok = graph.validate(nodes, [{"from_node": "sheets", "from_port": "out",
                                     "to_node": "sink", "to_port": "in"}])
        assert ok == []

        # sheets -> pages is not: a sheet and a page are both parts of a file
        # and neither contains the other.
        bad = graph.validate(nodes, [{"from_node": "sheets", "from_port": "out",
                                      "to_node": "pages", "to_port": "in"}])
        assert any("cannot feed" in p for p in bad), bad
    finally:
        for nt in (sheet_node, sheet_sink):
            node_types.NODE_TYPES.pop(nt.kind, None)
        content.reset()
