"""A published text says whose words it is (`item_text.source_step`).

The row a search reads sits under the step that PUBLISHED it, and the
publisher's gate is the cheapest one the text passed. In the seed that is the
page projection, gated `minimal` — while the text of a scanned page on it is a
vision model's transcription, gated `full`, which reached it through the merge.
Asked "which aspects did this row need", the publisher answers `minimal` and is
wrong for every scan.

So a published row carries the step whose words it is, followed through any
merge, and the aspects a row needed are read off that step's gate — per step
and not per row, which is why no aspect and no level is stored with the data
and no order among aspects is assumed (`aspects.open_steps`).
"""
from __future__ import annotations

import pytest

from mpa_corpus import aspects, content, items, plugins, projection, runner
from mpa_corpus import statements
from mpa_corpus import graph as pipelines
from mpa_corpus import testing, work
from mpa_corpus.testing import seed_document, seed_page_text

EVERY_TIER = ["minimal", "standard", "full"]


def _graph(conn):
    """source → divide → {compose, transcribe → compose} → publish.

    The divider's text layer and a transcription capped `full`, both offered to
    one merge — the seed's page spine without its router."""
    testing.enable_pdf_plugin()
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "transcribe", "kind": "pdf:transcribe",
         "params": {"model": "vlm"}, "aspects": ["full"]},
        {"node_id": "compose", "kind": "text.compose", "params": {}},
        {"node_id": "publish", "kind": "store.item", "params": {"embed": False},
         "aspects": {"text": EVERY_TIER}},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "divide",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": "transcribe",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": "compose",
         "to_port": "text"},
        {"from_node": "transcribe", "from_port": "out", "to_node": "compose",
         "to_port": "text"},
        {"from_node": "compose", "from_port": "out", "to_node": "publish",
         "to_port": "text"},
    ]
    created = pipelines.create(conn, "Spine", nodes, edges)
    return pipelines.get_pipeline(conn, created["id"])


@pytest.fixture
def corpus(db):
    """Page 101 has a text layer; page 102 is a scan the divider found nothing
    on and the vision model read. Both pages pass both readers (the seed routes
    each page one way; this graph has no router), and the vision model has
    nothing to add to page 101."""
    conn = db.connect()
    pipeline = _graph(conn)
    seed_document(conn, doc_id=1, pages=2, name="A.pdf", aspects=["full"])
    # The divider is done with the file: its pages arrive downstream.
    conn.execute(
        "INSERT INTO step_results (step_key, target_kind, target_id, outcome,"
        " created_at) VALUES (?,?,1,'out','2026-09-28T00:00:00Z')",
        (_key(pipeline, "divide"), content.target_kind(content.FILE)))
    seed_page_text(conn, 101, _key(pipeline, "divide"), "Seite eins")
    seed_page_text(conn, 101, _key(pipeline, "transcribe"), "")
    seed_page_text(conn, 102, _key(pipeline, "divide"), "")
    seed_page_text(conn, 102, _key(pipeline, "transcribe"), "Transkribiert")
    conn.commit()
    yield conn, pipeline
    conn.close()
    plugins.reset()


def _node(pipeline, node_id):
    return next(n for n in pipeline["nodes"] if n["node_id"] == node_id)


def _key(pipeline, node_id):
    return _node(pipeline, node_id)["step_key"]


def _publish(conn, pipeline):
    for node_id in ("compose", "publish"):
        node = _node(pipeline, node_id)
        runner.run(conn, pipeline, node, work.pending_items(conn, pipeline,
                                                            node))
    conn.commit()


def _source(conn, pipeline, page_id):
    return conn.execute(
        "SELECT source_step FROM item_text WHERE item_type = ? AND item_id = ?"
        " AND step_key = ?",
        (content.PAGE, page_id, _key(pipeline, "publish"))).fetchone()[0]


def test_a_text_layer_is_the_divider_s_words(corpus):
    conn, pipeline = corpus
    _publish(conn, pipeline)
    assert _source(conn, pipeline, 101) == _key(pipeline, "divide")


def test_a_transcription_is_reached_through_the_merge(corpus):
    """The case the column exists for: published under the merge's cheap gate,
    and the vision model's words all the same."""
    conn, pipeline = corpus
    _publish(conn, pipeline)
    assert _source(conn, pipeline, 102) == _key(pipeline, "transcribe")


def test_a_merge_that_has_not_caught_up_is_its_own_source(corpus):
    """Where the merge holds a text none of its inputs offers, it is the only
    step that said it — the honest answer rather than a guess below it."""
    conn, pipeline = corpus
    statements.put_reading(conn, content.PAGE, 101, _key(pipeline, "compose"),
                           "Eine ältere Fassung")
    text, said_by = statements.origin_of(
        conn, content.PAGE, 101, work.statement_steps(pipeline, "publish"),
        work.merges(pipeline))
    assert (text, said_by) == ("Eine ältere Fassung", _key(pipeline, "compose"))


def test_the_aspects_a_row_needed_are_its_source_s(corpus):
    """Both rows are published under the same step, and only one of them exists
    for a file that wants `minimal`."""
    conn, pipeline = corpus
    _publish(conn, pipeline)
    minimal = aspects.open_steps(pipeline, {"minimal"})
    assert _key(pipeline, "publish") in minimal
    assert _source(conn, pipeline, 101) in minimal
    assert _source(conn, pipeline, 102) not in minimal
    assert _source(conn, pipeline, 102) in aspects.open_steps(pipeline, {"full"})


def test_a_maker_publishing_on_behalf_names_itself(corpus):
    """A crop is in the index from the moment it is cut, under the publisher's
    key and in its maker's words (its caption)."""
    conn, pipeline = corpus
    made = items.make(
        conn, type_id=testing.FIGURE, file_id=1, file_version=1,
        step_key="0f0f0f0f0f0f0f0f", parent_id=101,
        entries=[{"ordinal": 0, "label": "Bild 1",
                  "locator": {"page_no": 1, "x0": 0.0, "y0": 0.0,
                              "x1": 10.0, "y1": 10.0}}],
        publish_step="1e1e1e1e1e1e1e1e")
    row = conn.execute(
        "SELECT step_key, source_step FROM item_text WHERE item_type = ?"
        " AND item_id = ?", (testing.FIGURE, made[0])).fetchone()
    assert tuple(row) == ("1e1e1e1e1e1e1e1e", "0f0f0f0f0f0f0f0f")


def test_a_publisher_with_nothing_to_say_leaves_the_maker_named(corpus):
    """A crop nobody described is in the index under its caption, and the
    caption is its maker's words — which is also what ties the row to a request
    that cut it (`item_demands` names the maker)."""
    conn, pipeline = corpus
    projection.put_item_text(conn, content.PAGE, 101, 1, "", label="Deckblatt",
                             step_key=_key(pipeline, "publish"),
                             source_step=_key(pipeline, "divide"))
    seed_page_text(conn, 101, _key(pipeline, "divide"), "")
    conn.commit()
    runner.run(conn, pipeline, _node(pipeline, "publish"), [101])
    assert _source(conn, pipeline, 101) == _key(pipeline, "divide")


def test_aspects_need_no_order(db):
    """Two publishers for two unrelated aspects: each set opens its own, and
    neither contains the other."""
    testing.enable_pdf_plugin()
    conn = db.connect()
    try:
        nodes = [
            {"node_id": "source", "kind": "source.documents", "params": {}},
            {"node_id": "divide", "kind": "pdf:extract", "params": {}},
            {"node_id": "text", "kind": "store.item",
             "params": {"model": "a"}, "aspects": ["minimal"]},
            {"node_id": "tables", "kind": "store.item",
             "params": {"model": "b"}, "aspects": ["tables"]},
        ]
        edges = [
            {"from_node": "source", "from_port": "out", "to_node": "divide",
             "to_port": "in"},
            {"from_node": "divide", "from_port": "out", "to_node": "text",
             "to_port": "text"},
            {"from_node": "divide", "from_port": "out", "to_node": "tables",
             "to_port": "text"},
        ]
        created = pipelines.create(conn, "Zwei", nodes, edges)
        pipeline = pipelines.get_pipeline(conn, created["id"])
        text, tables = _key(pipeline, "text"), _key(pipeline, "tables")
        assert text != tables

        def opened(*names):
            found = aspects.open_steps(pipeline, set(names))
            return {text, tables} & found

        assert opened("minimal") == {text}
        assert opened("tables") == {tables}
        assert opened("minimal", "tables") == {text, tables}
        assert opened("*") == {text, tables}
    finally:
        conn.close()
        plugins.reset()
