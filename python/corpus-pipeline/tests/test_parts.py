"""A file is divided into UNITS, and a page is one kind of unit.

A PDF is divided into pages, a picture into the single unit that is the whole
file, a spreadsheet into its sheets. While there was one kind of file, "a part
of a file" and "a row in `pages`" were the same sentence, and the whole text
spine said so — in its input types, in the table its versions live in, and in
the derivation that decides when a file's step may wait for its parts.

The same shape stage 9 gave `visual`: the fact is DECLARED on the type and the
machinery asks. What is tested here is that asking works for a type nobody had
written down, and — the part that has no error message — that the crossing
between a file and its parts delivers items at all.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph as pipelines, runner, testing, tree, work
from mpa_corpus import nodes as node_types

SHEET = "xlsx/sheet"


@pytest.fixture(autouse=True)
def _a_second_kind_of_part():
    """A spreadsheet's sheets: a subdivision of a file that is not a page."""
    content.register(content.ContentType(
        id=SHEET, parent=content.FILE,
        name={"de": "Tabellenblatt"}, locator={"sheet": "string"},
        label={"de": "Blatt {sheet}"}))
    nt = node_types.NodeType(
        kind="xlsx.sheets", group="ingest", input_type=content.FILE,
        output_type=SHEET, completion=node_types.C_GENERIC,
        writes=(node_types.Write(node_types.W_ITEMS, node_types.T_DERIVED),))
    node_types.NODE_TYPES[nt.kind] = nt
    read = node_types.NodeType(
        kind="xlsx.read", group="ingest", input_type=SHEET,
        completion=node_types.C_STATEMENT,
        writes=(node_types.Write(node_types.W_TEXT, node_types.T_DERIVED),))
    node_types.NODE_TYPES[read.kind] = read
    try:
        yield
    finally:
        for k in ("xlsx.sheets", "xlsx.read"):
            node_types.NODE_TYPES.pop(k, None)
        content.reset()


def test_a_sheet_is_a_part_and_a_figure_is_not():
    """The test is structural: a part hangs directly off the file and knows
    which file. A crop hangs off a page and reaches the file through it."""
    assert content.is_part(SHEET)
    assert content.is_part(content.PAGE)
    assert not content.is_part(testing.FIGURE)
    assert not content.is_part(content.FILE)
    assert set(content.part_types()) == {content.PAGE, SHEET}


def test_the_text_table_is_the_types_own_business():
    """One table for every kind of part, keyed by (type, id) because page 7 and
    sheet 7 are different things.

    `mpa/page` kept `page_text` — a table whose single type WAS its name, so it
    needed no `item_type` column and every reader of it carried a flag saying
    so. That flag was the shape of the assumption: one subdivision, known in
    advance, spelled into the schema."""
    assert content.derived(content.PAGE).statements == ("item_statements",
                                                        "item_id")
    assert content.derived(SHEET).statements == ("item_statements",
                                                 "item_id")


def _graph(conn):
    nodes = [{"node_id": "src", "kind": "source.documents", "params": {}},
             {"node_id": "sheets", "kind": "xlsx.sheets", "params": {}},
             {"node_id": "read", "kind": "xlsx.read", "params": {}},
             {"node_id": "project", "kind": "store.item",
              "params": {"embed": False}},
             {"node_id": "meta", "kind": "llm.extract", "params": {}}]
    edges = [("src", "sheets"), ("sheets", "read"), ("read", "project"),
             ("project", "meta")]
    edges = [{"from_node": a, "from_port": "out", "to_node": b, "to_port": "in"}
             for a, b in edges]
    p = pipelines.create(conn, "Tabellen", nodes, edges)
    return p, {n["node_id"]: n for n in p["nodes"]}


def _sheet(conn, file_id, step_key, name, ordinal=0):
    cur = conn.execute(
        "INSERT INTO items (file_id, file_version, type, ordinal, locator,"
        " step_key, meta_json, created_at) VALUES (?,1,?,?,?,?,'{}',"
        " '2026-08-23T00:00:00Z')",
        (file_id, SHEET, ordinal, '{"sheet": "%s"}' % name, step_key))
    conn.commit()
    return int(cur.lastrowid)


def test_the_text_spine_resolves_to_the_part_the_graph_feeds_it(db):
    """`store.item`, `text.compose` and `store.item` declare a FACET now.
    Which subdivision they work on is the topology's answer, the same way a
    describe step's picture type is."""
    conn = db.connect()
    p, by_id = _graph(conn)
    assert work.item_type(p, by_id["read"]) == SHEET
    assert work.item_type(p, by_id["project"]) == SHEET
    conn.close()


def test_a_step_over_sheets_writes_and_reads_the_general_table(db):
    """End to end on a type nobody had written down: the text version lands in
    `item_statements`, the projection publishes it, and the search carries
    the address the type declared."""
    conn = db.connect()
    p, by_id = _graph(conn)
    project_id = tree.create_project(conn, "Vorhaben A")
    file_id = tree.add_file(conn, project_id, "messreihe.xlsx",
                            "application/vnd.ms-excel", tree.BUILTIN_STORAGE,
                            "p/messreihe.xlsx")
    first = _sheet(conn, file_id, by_id["sheets"]["step_key"], "Zugversuch")
    conn.execute("INSERT INTO step_results (step_key, target_kind, target_id,"
                 " outcome, created_at) VALUES (?,?,?,'out','x')",
                 (by_id["sheets"]["step_key"], SHEET, first))
    conn.commit()

    ctx = runner.Ctx(conn, p, by_id["read"])
    runner._write_page_text(ctx, first, "Rm 512 MPa; A 22 %")
    conn.commit()
    row = conn.execute(
        "SELECT text FROM item_statements WHERE item_type = ? AND item_id = ?"
        " AND step_key = ?",
        (SHEET, first, by_id["read"]["step_key"])).fetchone()
    assert row["text"] == "Rm 512 MPa; A 22 %"
    # ...under its own type, and under nobody else's.
    assert conn.execute("SELECT COUNT(*) FROM item_statements WHERE role = 'read' AND item_type != ?",
                        (SHEET,)).fetchone()[0] == 0

    # The projection is derived, runs, and publishes into the general index.
    # Only the ACTIVE pipeline projects — a projection is the live state, and
    # two of them writing it would be two answers to the same question.
    pipelines.set_active(conn, p["id"])
    assert work.next_items(conn, p, by_id["project"], 10, active=True) == [first]
    runner.run(conn, p, by_id["project"], [first])
    published = conn.execute(
        "SELECT text, locator FROM item_text WHERE item_type = ? AND item_id = ?",
        (SHEET, first)).fetchone()
    assert published["text"] == "Rm 512 MPa; A 22 %"
    assert '"sheet": "Zugversuch"' in published["locator"]
    # Once published, the projection owes nothing more.
    assert work.next_items(conn, p, by_id["project"], 10, active=True) == []
    conn.close()


def test_a_file_step_waits_for_every_one_of_its_parts(db):
    """The crossing that used to spell `FROM pages bp WHERE bp.doc_id = ?` and
    therefore delivered nothing at all for any other subdivision — silently,
    which is the whole reason it is a declaration now."""
    conn = db.connect()
    p, by_id = _graph(conn)
    project_id = tree.create_project(conn, "Vorhaben A")
    file_id = tree.add_file(conn, project_id, "messreihe.xlsx",
                            "application/vnd.ms-excel", tree.BUILTIN_STORAGE,
                            "p/messreihe.xlsx")
    a = _sheet(conn, file_id, by_id["sheets"]["step_key"], "Zugversuch", 0)
    b = _sheet(conn, file_id, by_id["sheets"]["step_key"], "Härte", 1)

    ctx = runner.Ctx(conn, p, by_id["read"])
    runner._write_page_text(ctx, a, "Rm 512 MPa")
    conn.commit()
    # One sheet read, one still open: the document step must not start.
    assert work.next_items(conn, p, by_id["meta"], 10) == []

    runner._write_page_text(ctx, b, "HV10 195")
    conn.commit()
    assert work.next_items(conn, p, by_id["meta"], 10) == [file_id]
    conn.close()


def test_what_was_said_about_a_dropped_item_goes_with_it(db):
    """An id is not a name: `items.id` is a rowid and SQLite hands the highest
    one out again. A statement left behind is the one the NEXT item of that
    type inherits — with a step_key that makes it look already done."""
    from mpa_corpus import retention

    conn = db.connect()
    p, by_id = _graph(conn)
    project_id = tree.create_project(conn, "Vorhaben A")
    file_id = tree.add_file(conn, project_id, "messreihe.xlsx",
                            "application/vnd.ms-excel", tree.BUILTIN_STORAGE,
                            "p/messreihe.xlsx")
    old = _sheet(conn, file_id, by_id["sheets"]["step_key"], "Zugversuch")
    ctx = runner.Ctx(conn, p, by_id["read"])
    runner._write_page_text(ctx, old, "Aus alten Bytes")
    conn.execute(
        "INSERT INTO item_statements (item_type, item_id, step_key, role,"
        " text, created_at) VALUES (?,?, 'k', 'description', 'alt', 'x')",
        (SHEET, old))
    conn.commit()

    conn.execute("UPDATE files SET content_version = 2 WHERE id = ?", (file_id,))
    retention.drop_generations(conn, file_id, 2)
    conn.commit()

    assert conn.execute("SELECT COUNT(*) FROM item_statements WHERE role = 'read'").fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM item_statements").fetchone()[0] == 0
    conn.close()


def test_a_part_that_arrives_with_its_text_is_embeddable(db):
    """A plugin returns its parts' text and the host projects it there and
    then, so there is no text-version step to point at. The scope used to fall
    back to `pages.char_count` — a column a part in `items` does not have, and
    the step failed on the query rather than on the data."""
    conn = db.connect()
    nodes = [{"node_id": "src", "kind": "source.documents", "params": {}},
             {"node_id": "sheets", "kind": "xlsx.sheets", "params": {}},
             {"node_id": "embed", "kind": "store.item",
              "params": {"min_chars": 5}}]
    edges = [{"from_node": a, "from_port": "out", "to_node": b, "to_port": "in"}
             for a, b in (("src", "sheets"), ("sheets", "embed"))]
    p = pipelines.create(conn, "Blätter", nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}
    assert work.item_type(p, by_id["embed"]) == SHEET

    project_id = tree.create_project(conn, "Vorhaben A")
    file_id = tree.add_file(conn, project_id, "messreihe.xlsx",
                            "application/vnd.ms-excel", tree.BUILTIN_STORAGE,
                            "p/messreihe.xlsx")
    from mpa_corpus import projection
    full = _sheet(conn, file_id, by_id["sheets"]["step_key"], "Zugversuch", 0)
    empty = _sheet(conn, file_id, by_id["sheets"]["step_key"], "Leer", 1)
    # Under the PUBLISHER's key, which is what a divider does: it projects on
    # behalf of the step that owes the row (`Ctx.publisher`), and since the
    # merge that step is the one embedding it.
    publisher = by_id["embed"]["step_key"]
    projection.put_item_text(conn, SHEET, full, file_id, "Rm 512 MPa",
                             ordinal=0, locator={}, step_key=publisher)
    projection.put_item_text(conn, SHEET, empty, file_id, "",
                             ordinal=1, locator={}, step_key=publisher)
    for item in (full, empty):
        conn.execute("INSERT INTO step_results (step_key, target_kind,"
                     " target_id, outcome, created_at)"
                     " VALUES (?,?,?,'out','x')",
                     (by_id["sheets"]["step_key"], SHEET, item))
    conn.commit()

    # The one with text is work; the blank one is out of reach rather than a
    # permanent backlog.
    assert work.next_items(conn, p, by_id["embed"], 10) == [full]
    conn.close()


def test_a_document_step_waits_for_the_parts_this_graph_actually_reads(db):
    """A metadata step asks "do my file's parts have text yet?" — and which
    parts those are is the topology's answer, not the word `pages`.

    Measured on the dev corpus before this was generalised: a graph over a
    plugin's pages claimed all thirty PDFs as work, because it counted `pages`
    rows that belonged to a different branch entirely, and then read nothing.
    """
    conn = db.connect()
    p, by_id = _graph(conn)
    project_id = tree.create_project(conn, "Vorhaben A")
    with_text = tree.add_file(conn, project_id, "messreihe.xlsx",
                              "application/vnd.ms-excel", tree.BUILTIN_STORAGE,
                              "p/messreihe.xlsx")
    without = tree.add_file(conn, project_id, "leer.xlsx",
                            "application/vnd.ms-excel", tree.BUILTIN_STORAGE,
                            "p/leer.xlsx")
    sheet = _sheet(conn, with_text, by_id["sheets"]["step_key"], "Zugversuch")
    _sheet(conn, without, by_id["sheets"]["step_key"], "Leer")
    ctx = runner.Ctx(conn, p, by_id["read"])
    runner._write_page_text(ctx, sheet, "Rm 512 MPa")
    conn.commit()

    assert work.next_items(conn, p, by_id["meta"], 10) == [with_text]
    conn.close()
