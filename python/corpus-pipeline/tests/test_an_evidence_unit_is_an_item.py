"""An evidence unit is an item, and its place is the part it sits on.

`evidence_units` was the last thing built beside the type system (inventory
item 6): no `ContentType`, a vector table of its own, its own name in the
matrix loader and its own arm in the fusion. It had one more property that was
worse than any of those — it recorded a page RANGE, `page_from`/`page_to`, and
a retrieval hit was resolved back through the number in it. That made the one
deterministic fold in the engine a fold over a PDF.

What is checked here is the shape: units come in through `items.make` like
everything else, they hang off the part they begin on, their membership is a
link, and nothing in the engine counts a page to arrange it.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import content, runner, testing
from mpa_corpus import graph as pipelines

from test_docgraph import _docgraph_graph, _doc, _semantics   # noqa: F401


@pytest.fixture(autouse=True)
def _plugin():
    testing.enable_pdf_plugin()
    yield


def _blocks(conn, page_id, step_key, texts):
    """Layout blocks under one part — items of a plugin's type, not indexable,
    with their verbatim text in `item_text.label`, which is what the assembly
    reads."""
    from mpa_corpus import items, projection

    made = items.make(
        conn, type_id=testing.BLOCK, file_id=1, file_version=1,
        step_key=step_key, parent_id=page_id,
        entries=[{"label": text, "ordinal": i,
                  "locator": {"page_no": 1, "kind": "text",
                              "x0": 0.0, "y0": float(i * 10),
                              "x1": 100.0, "y1": float(i * 10 + 9)}}
                 for i, text in enumerate(texts)])
    _ = projection
    conn.commit()
    return made


def _assemble(conn, pipeline, nodes, doc_id=1):
    return runner.run(conn, pipeline, nodes["assemble"], [doc_id])


def test_a_unit_hangs_off_the_part_it_begins_on(db):    # noqa: F811
    conn = db.connect()
    p, nodes = _pipeline_with_blocks(conn)
    _assemble(conn, p, nodes)

    rows = conn.execute(
        "SELECT id, type, parent_id, ordinal, locator, step_key FROM items"
        " WHERE type = ? ORDER BY id", (content.EVIDENCE,)).fetchall()
    assert rows, "the assembly produced no units"
    pages = [r["id"] for r in conn.execute(
        "SELECT id FROM items WHERE type = ? ORDER BY ordinal",
        (content.PAGE,))]
    assert all(r["parent_id"] in pages for r in rows)
    # No address of its own. Where a unit sits is where its part sits, and how
    # THAT reads belongs to whoever owns the part — the engine cannot spell it.
    assert all(r["locator"] is None for r in rows)
    assert all(r["step_key"] == nodes["assemble"]["step_key"] for r in rows)
    conn.close()


def test_the_text_is_verbatim_and_the_context_rides_beside_it(db):  # noqa: F811
    conn = db.connect()
    p, nodes = _pipeline_with_blocks(conn)
    _assemble(conn, p, nodes)

    rows = conn.execute(
        """SELECT i.meta_json, it.text, it.label
           FROM items i JOIN item_text it
             ON it.item_type = i.type AND it.item_id = i.id
           WHERE i.type = ? ORDER BY i.id""",
        (content.EVIDENCE,)).fetchall()
    by_kind = {json.loads(r["meta_json"] or "{}").get("kind"): r for r in rows}
    # Three kinds come out of one assembly and all three are the same kind of
    # ITEM — what a unit IS is its maker's word, in `meta`, where a table of
    # its own used to keep a `kind` column.
    assert "unit" in by_kind and "section" in by_kind
    row = by_kind["unit"]
    assert "Vickers" in row["text"]
    meta = json.loads(row["meta_json"] or "{}")
    # The semantic enrichment is stored SEPARATELY, as it always was — in the
    # item's meta rather than in a `context` column, and never mixed into the
    # text a person is shown as the source.
    assert "Abschnitt" in (meta.get("context") or "")
    assert "Abschnitt" not in row["text"]
    conn.close()


def test_a_unit_is_neither_published_nor_cited(db):     # noqa: F811
    """`indexable=False`: its text is a slice of what its part already
    publishes, so indexing it would offer the same sentence twice, and citing
    it would point at an address the engine cannot name."""
    conn = db.connect()
    p, nodes = _pipeline_with_blocks(conn)
    _assemble(conn, p, nodes)

    assert not content.is_passage(content.EVIDENCE)
    assert content.EVIDENCE not in content.passage_types()
    assert not content.is_part(content.EVIDENCE)
    assert content.is_item(content.EVIDENCE)
    # Stored in the projection — that is where the retrieval reads it from —
    # and out of the keyword index. "Vickers" is in the blocks and in the units
    # assembled from them, and in nothing the corpus publishes: the parts of
    # this fixture say "Seitentext".
    in_text = conn.execute(
        "SELECT COUNT(*) FROM item_text WHERE item_type = ?",
        (content.EVIDENCE,)).fetchone()[0]
    assert in_text > 0
    assert conn.execute("SELECT COUNT(*) FROM items_fts"
                        " WHERE items_fts MATCH 'Vickers'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM items_fts"
                        " WHERE items_fts MATCH 'Seitentext'").fetchone()[0] > 0
    conn.close()


def test_the_membership_is_a_link_at_both_ends(db):     # noqa: F811
    conn = db.connect()
    p, nodes = _pipeline_with_blocks(conn)
    _assemble(conn, p, nodes)

    key = nodes["assemble"]["step_key"]
    rows = conn.execute(
        "SELECT from_type, to_type, kind, detail FROM item_links"
        " WHERE step_key = ?", (key,)).fetchall()
    assert rows, "no membership recorded"
    assert {r["kind"] for r in rows} == {"member_of"}
    assert {r["from_type"] for r in rows} == {testing.BLOCK}
    assert {r["to_type"] for r in rows} == {content.EVIDENCE}
    # `evidence_unit_blocks` carried a `seq`; a link carries its detail.
    assert json.loads(rows[0]["detail"])["seq"] == 0
    conn.close()


def test_a_second_run_replaces_its_own_units(db):       # noqa: F811
    """Guarantee 1, which the assembly used to keep with a delete run of its
    own — old units, their memberships, their vectors and the document marker,
    in the right order. `items.make` is the one door that knows it."""
    conn = db.connect()
    p, nodes = _pipeline_with_blocks(conn)
    _assemble(conn, p, nodes)
    first = [r["id"] for r in conn.execute(
        "SELECT id FROM items WHERE type = ?", (content.EVIDENCE,))]
    _assemble(conn, p, nodes)
    second = [r["id"] for r in conn.execute(
        "SELECT id FROM items WHERE type = ?", (content.EVIDENCE,))]

    assert len(second) == len(first)
    assert not set(first) & set(second), "the old set was not replaced"
    # And nothing of the first run is left hanging off ids that are gone.
    stale = conn.execute(
        "SELECT COUNT(*) FROM item_text WHERE item_type = ?"
        " AND item_id NOT IN (SELECT id FROM items)",
        (content.EVIDENCE,)).fetchone()[0]
    assert stale == 0
    conn.close()


def test_the_channel_says_which_type_it_holds(db):      # noqa: F811
    """`embed.evidence` works over a FILE, so its own item type is `mpa/file`
    — which is not an item and holds no vectors. The type it embeds is the one
    the maker above it declares, and the graph reads that structurally rather
    than by the node's name."""
    conn = db.connect()
    p, nodes = _pipeline_with_blocks(conn)
    channels = pipelines.vector_channels(p)
    conn.close()

    evidence = [c for c in channels if c["item_type"] == content.EVIDENCE]
    assert len(evidence) == 1
    assert evidence[0]["vector_step"] == nodes["embed_evidence"]["step_key"]
    assert evidence[0]["source_step"] == nodes["assemble"]["step_key"]


def test_the_document_graph_validates_as_a_graph():
    """The miniature of Advanced 2 has to pass `validate`, not merely be
    creatable.

    `create` and `save_graph` do not validate — the seeders, the exporter and
    the editor's check route do. So every test here built the graph through
    `create` and none of them ever asked the question the editor asks, which is
    how the real "Advanced 2" seed came to hold an edge that `validate`
    refuses.

    The edge is `assemble -> embed_evidence`, and it is two FILE-level steps in
    a row: `docgraph.assemble` declares `output_type=mpa/evidence` because that
    is what it MAKES, and `embed.evidence` reads `mpa/file` because that is
    what it works over. Nothing about that is unusual, and it stopped
    validating the day an evidence unit became a type whose parent is a facet.
    """
    testing.enable_pdf_plugin()
    nodes_spec, edges = _docgraph_graph()
    assert pipelines.validate(nodes_spec, edges) == []


def test_a_type_under_a_part_is_still_in_a_file():
    """`ancestors` stops at the `*part` facet, because WHICH part an evidence
    unit hangs on belongs to the branch. It still answers `mpa/file`: every
    part hangs directly off the file, so anything under a part is in one.

    Returning nothing said something else — that the type sits on no branch at
    all — and the only caller reads that as "no relation to follow" and refuses
    the edge."""
    assert content.ancestors(content.EVIDENCE) == [content.FILE]
    assert content.connectable(content.EVIDENCE, content.FILE)
    assert content.connectable(content.FILE, content.EVIDENCE)
    # Which part remains unknowable, and is not invented.
    assert not content.connectable(content.EVIDENCE, content.PAGE)


def _pipeline_with_blocks(conn):
    nodes_spec, edges = _docgraph_graph()
    p = pipelines.create(conn, "Docgraph", nodes_spec, edges)
    nodes = {n["node_id"]: n for n in p["nodes"]}
    pages = _doc(conn)
    for page in pages:
        _blocks(conn, page, nodes["lay_native"]["step_key"],
                ["3 Ergebnisse",
                 "Die Härte wurde nach Vickers gemessen und lag im Mittel bei"
                 " 245 HV10; die Streuung über alle Proben blieb unter fünf"
                 " Prozent und damit innerhalb der Anforderung."])
        # The heading has to READ as one, which is what the link step says.
        _semantics(conn, page, nodes["link"]["step_key"])
    conn.commit()
    _headings(conn, pages, nodes["link"]["step_key"])
    return p, nodes


def _headings(conn, pages, step_key):
    """What the link step said: the first block of each part is a heading."""
    from mpa_corpus import statements

    for page in pages:
        first = conn.execute(
            "SELECT id FROM items WHERE parent_id = ? AND type = ?"
            " ORDER BY ordinal LIMIT 1", (page, testing.BLOCK)).fetchone()
        statements.put(conn, content.PAGE, page, step_key, "structure",
                       detail={"headings": [{"block": int(first["id"]),
                                             "level": 1}],
                               "kinds": [], "links": [], "units": [],
                               "continues_prev": False,
                               "continues_next": False})
    conn.commit()
