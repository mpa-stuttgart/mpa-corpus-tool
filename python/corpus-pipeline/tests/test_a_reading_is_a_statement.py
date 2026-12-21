"""One item, and no longer two of everything around it (2026-08-24).

The storage had already become one — one `items`, one `item_text`, one
`item_vectors`. What had not was everything that reasons ABOUT an item, and it
was split by whether the item was a "part" or a "picture":

    where the candidates live      part_text            item_statements
    which step wins                store.page_text      store.figure
    the precedence helper          work.text_pick_sql   visuals.statement_pick_sql
    who says something upstream    work.text_step_keys  work.statement_steps
    embedding                      embed.pages          embed.figures
    the facet on the node          ANY_PART             ANY_DESCRIBED
    "may a vector be read"         hangs off a file     described

The first two pairs were nearly literally the same code: the same key, the same
one-text-per-step shape, and two embedding kinds agreeing on completion, tier,
model parameter, default model and batch size — differing in which of the two
tables they read from.

What the split asserted is not true. A page's transcription and a crop's
description are both one step's answer to "what does this item say", both are
candidates, and exactly one is published. Tested here is what the merge had to
keep and what it had to fix.
"""
from __future__ import annotations


from mpa_corpus import content, statements, testing, work
from mpa_corpus import nodes as node_types
from mpa_corpus.testing import (create_pipeline, seed_document, seed_figure,
                                seed_page_text, seed_statement)


# --- one table ----------------------------------------------------------------

def test_a_reading_and_a_description_are_rows_of_the_same_shape(db):
    """`part_text` and `item_statements` were keyed identically and held one
    text per step. A reading is now a statement with `role='read'`."""
    conn = db.connect()
    p, by_id = create_pipeline(conn, advanced=True)
    pages = seed_document(conn, pages=1)
    seed_figure(conn, 1, pages[0], by_id["detect"]["step_key"])

    seed_page_text(conn, pages[0], by_id["transcribe"]["step_key"], "Seite eins")
    seed_statement(conn, 1, by_id["describe"]["step_key"], "interpret",
                   "Eine Zugprobe")
    conn.commit()

    rows = {(r["item_type"], r["role"]): r["text"] for r in conn.execute(
        "SELECT item_type, role, text FROM item_statements")}
    assert rows[(content.PAGE, statements.ROLE_READ)] == "Seite eins"
    assert rows[(testing.FIGURE, "interpret")] == "Eine Zugprobe"
    conn.close()


def test_where_a_reading_goes_is_the_types_own_declaration(db):
    """`content.PartStorage` said it for a part and `DerivedStorage` for a
    picture. There is one declaration, and every type answers the same."""
    conn = db.connect()
    content.register(content.ContentType(id="xl/sheet", parent=content.FILE))
    try:
        assert content.derived("xl/sheet").statements \
            == content.derived(content.PAGE).statements
        statements.put_reading(conn, "xl/sheet", 7, "abc", "Summe 12,40")
        conn.commit()
        assert statements.text_of(conn, "xl/sheet", 7, "abc") == "Summe 12,40"
        # The type is beside the id, so sheet 7 is not page 7.
        assert statements.text_of(conn, content.PAGE, 7, "abc") == ""
    finally:
        content.reset()
        conn.close()


# --- one precedence -----------------------------------------------------------

def test_a_step_with_nothing_to_say_does_not_shadow_the_one_below_it(db):
    """One rule for readings and descriptions, and it is the descriptions' one.

    A rejected human decision stores a verdict and NO text, and the description
    under it has to keep showing. Readings picked by ROW EXISTENCE instead, so
    that a blank page from the branch that handled it did not fall through to
    another branch's version; routed producers cover disjoint items, so the two
    rules differ only where two branches read the same item and the nearer came
    back empty — and there the text is the better answer.
    """
    conn = db.connect()
    p, by_id = create_pipeline(conn, advanced=True)
    pages = seed_document(conn, pages=1)
    seed_figure(conn, 1, pages[0], by_id["detect"]["step_key"])
    seed_statement(conn, 1, by_id["describe"]["step_key"], "interpret",
                   "Erstfassung")
    # The human rejected: a verdict, no text.
    statements.put(conn, testing.FIGURE, 1, by_id["human"]["step_key"],
                   "human", text=None, verdict="rejected")
    conn.commit()

    steps = work.statement_steps(p, "figure_store")
    assert steps[0] == by_id["human"]["step_key"]
    assert statements.of_record(conn, testing.FIGURE, 1, steps) == "Erstfassung"

    joins, wanted, params = statements.pick_sql(testing.FIGURE, steps)
    got = conn.execute(
        f"SELECT {wanted} AS text FROM items u{joins} WHERE u.id = 1",
        params).fetchone()
    assert got["text"] == "Erstfassung"
    conn.close()


def test_who_offers_a_text_is_a_declaration_and_not_a_list_of_names(db):
    """`work._STATEMENT_KINDS` was a tuple of three built-in kind names, so a
    contributed describing step could describe an item all day and no
    projection would consider it — the same failure `completion ==
    C_PAGE_TEXT` caused one subsystem over, on the text side.

    The probes stay out by DECLARING it: `llm.crosscheck` writes `W_STATEMENT`
    and never `W_TEXT`, because its text is comparison material.
    """
    for kind in ("vision.describe", "llm.review", "human.review",
                 "pdf:blocks", "text.compose"):
        assert node_types.writes_text(node_types.get(kind)), kind
    for kind in ("llm.crosscheck", "vision.structure"):
        assert not node_types.writes_text(node_types.get(kind)), kind
    # The projection PUBLISHES a text and is not one of the candidates.
    assert not node_types.writes_text(node_types.get("store.item"))

    conn = db.connect()
    p, by_id = create_pipeline(conn, advanced=True)
    steps = work.statement_steps(p, "figure_store")
    assert by_id["crosscheck"]["step_key"] not in steps
    assert by_id["describe"]["step_key"] in steps
    conn.close()


# --- one node, twice ----------------------------------------------------------

def test_the_projection_and_the_embedding_take_a_page_and_a_crop_alike():
    """Four kinds became two. The facet is `ANY_ITEM` — anything inside a
    file — because publishing a page's reading and publishing a crop's
    description were never two questions."""
    for kind in ("store.item", "store.item"):
        accepted = node_types.accepted_types(kind)
        assert content.PAGE in accepted, kind
        assert testing.FIGURE in accepted, kind
        # Not the file: its text is assembled from its parts, not chosen.
        assert content.FILE not in accepted, kind


def test_one_projection_per_type_and_not_per_pipeline(db):
    """`store.figure` was already singleton per TYPE and `store.page_text` per
    PIPELINE. Merged, the per-pipeline rule would have made a graph that
    publishes a report's pages AND the crops on them illegal."""
    from mpa_corpus import graph as pipelines

    conn = db.connect()
    p, by_id = create_pipeline(conn, advanced=True)
    kinds = [n["kind"] for n in p["nodes"]]
    assert kinds.count("store.item") == 2      # the pages and the crops
    assert not pipelines.validate(p["nodes"], p["edges"])
    conn.close()


# --- one retrievability rule --------------------------------------------------

def test_the_shallowest_indexed_level_of_a_file_is_its_passage_level():
    """The one genuine reason the split existed, as a question about LEVELS.

    Searching a page and the crop printed on it in one list offers the same
    statement twice. That was solved by partitioning the TYPE space — parts
    here, pictures there — which holds while there are exactly two levels and
    needs a third column for the third one.
    """
    content.register(content.ContentType(id="xl/sheet", parent=content.FILE))
    content.register(content.ContentType(id="xl/cell", parent="xl/sheet"))
    content.register(content.ContentType(id="pdf/block", parent=content.PAGE,
                                         indexable=False))
    try:
        assert content.is_passage(content.PAGE)
        assert content.is_passage("xl/sheet")
        # A level under an indexed one is reachable, and not a hit of its own.
        assert not content.is_passage("xl/cell")
        assert not content.is_passage("pdf/block")
        # The file is not a passage: its text is assembled, not chosen.
        assert not content.is_passage(content.FILE)
        assert content.passage_types() == [content.PAGE, "xl/sheet"]
    finally:
        content.reset()


def test_retrievable_is_indexable_and_nothing_else():
    """It was two rules ORed — "hangs off a file" or "is a subject" — and the
    second half existed so a crop's description could be embedded although a
    crop is not a passage. That is the LEVEL question above, not a fact about
    which types are readable."""
    content.register(content.ContentType(id="cam/photo", parent=content.FILE,
                                         visual=content.VISUAL_FILE))
    content.register(content.ContentType(id="pdf/block", parent=content.PAGE,
                                         indexable=False))
    try:
        assert content.retrievable(content.PAGE)
        assert content.retrievable("cam/photo")
        assert not content.retrievable("pdf/block")
        assert not content.retrievable("nobody/knows")
    finally:
        content.reset()


# --- what the merge must not have broken --------------------------------------

def test_a_maker_s_own_words_are_still_not_replaced_by_a_description(db):
    """`item_text` has two columns for a reason that survives the merge: what
    the CORPUS says is projected and republished, what the MAKER knew is
    written once. A caption is not something a description replaces."""
    from mpa_corpus import runner

    conn = db.connect()
    p, by_id = create_pipeline(conn, advanced=True)
    pages = seed_document(conn, pages=1)
    seed_figure(conn, 1, pages[0], by_id["detect"]["step_key"],
                caption="Bild 1: Zugprobe")
    seed_statement(conn, 1, by_id["describe"]["step_key"], "interpret",
                   "Eine gebrochene Zugprobe.")
    conn.commit()

    runner.run(conn, p, by_id["figure_store"], [1])

    row = conn.execute(
        "SELECT text, label FROM item_text WHERE item_type = ? AND item_id = 1",
        (testing.FIGURE,)).fetchone()
    assert row["text"] == "Eine gebrochene Zugprobe."
    assert row["label"] == "Bild 1: Zugprobe"
    conn.close()


# --- what the widest facet exposed -------------------------------------------

def test_a_grounding_edge_does_not_decide_what_a_step_works_on():
    """A graph has two kinds of edge into a describe step and one facet wide
    enough to see both.

    The established wiring runs the page projection into the describe step,
    because a crop is described with the text of the page it was cut from —
    that edge carries GROUNDING, not items. Under `ANY_DESCRIBED` a page did
    not answer "what type is upstream" at all, so the edge was invisible. Under
    `ANY_ITEM` it answers, and in the Advanced graph it answers from exactly
    the same distance as the detection that made the crops:

        describe <- structure <- detect        (makes pdf/figure)
        describe <- project   <- transcribe    (works on mpa/page)

    So distance cannot tell them apart. What can is that `detect` produces a
    type it did not read and `transcribe` does not.
    """
    figure = testing.FIGURE
    nodes = [
        {"node_id": "transcribe", "kind": "pdf:transcribe", "params": {}},
        {"node_id": "project", "kind": "store.item", "params": {}},
        {"node_id": "detect", "kind": "pdf:figures", "params": {}},
        {"node_id": "structure", "kind": "vision.structure", "params": {}},
        {"node_id": "describe", "kind": "vision.describe", "params": {}},
    ]
    edges = [{"from_node": a, "from_port": "out", "to_node": b, "to_port": "in"}
             for a, b in (("transcribe", "project"), ("detect", "structure"),
                          ("structure", "describe"), ("project", "describe"))]
    graph = {"id": 1, "nodes": nodes, "edges": edges}

    by_id = {n["node_id"]: n for n in nodes}
    assert work.upstream_item_types(graph, by_id["describe"]) == [figure]
    assert work.item_type(graph, by_id["describe"]) == figure
    # And the page projection above it still resolves to the page.
    assert work.item_type(graph, by_id["project"]) == content.PAGE


def test_two_makers_are_still_an_ambiguous_graph():
    """The case the rule exists to keep refusing: a describe step fed a
    detection's crops AND a plugin's photographs. Both MADE their type, so
    neither wins, and `graph.validate` says so instead of picking one and
    settling one type's items against the other's ids."""
    from mpa_corpus import graph as pipelines

    content.register(content.ContentType(id="cam/photo", parent=content.FILE,
                                         visual=content.VISUAL_FILE))
    shots = node_types.NodeType(
        kind="cam.shots", group="ingest", input_type=content.FILE,
        output_type="cam/photo", completion=node_types.C_GENERIC)
    node_types.NODE_TYPES[shots.kind] = shots
    try:
        nodes = [
            {"node_id": "detect", "kind": "pdf:figures", "params": {}},
            {"node_id": "shots", "kind": "cam.shots", "params": {}},
            {"node_id": "describe", "kind": "vision.describe", "params": {}},
        ]
        edges = [{"from_node": a, "from_port": "out", "to_node": "describe",
                  "to_port": "in"} for a in ("detect", "shots")]
        graph = {"id": 1, "nodes": nodes, "edges": edges}
        by_id = {n["node_id"]: n for n in nodes}
        assert sorted(work.upstream_item_types(graph, by_id["describe"])) \
            == sorted([testing.FIGURE, "cam/photo"])
        problems = pipelines.validate(nodes, edges)
        assert any("one step works on one type" in p for p in problems)
    finally:
        node_types.NODE_TYPES.pop(shots.kind, None)
        content.reset()
