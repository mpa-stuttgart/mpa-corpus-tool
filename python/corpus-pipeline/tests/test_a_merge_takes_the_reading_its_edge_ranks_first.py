"""Two readings of the same page, equally near a merge: the edge says which.

The cascade of a scanned page reads every page with Tesseract and the weak
ones again with a model. Both arms sit one edge from `text.compose`, so
breadth-first distance cannot rank them; until 2026-11-03 the order the edges
were loaded in did, which is their node ids sorted, and renaming a card changed
the text of the holdings. An edge carries a `precedence` now.

It is in no step key. A merge compares what it holds with what its arms offer
(`C_COMPOSED`), so a changed precedence re-composes exactly the pages whose
winner changed — which is what lets a graph move it without a bill.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, graph as pipelines, plugins, runs, statements, work
from mpa_corpus.testing import seed_document

#: Named so that the edge order alone would pick the cheap one: "ocr" < "vlm".
CHEAP, BETTER, COMPOSE = "ocr", "vlm", "compose"


@pytest.fixture
def plugin():
    plugins.reset()
    content.reset()
    plugins.enable(plugins.parse({
        "id": "pdf", "contract": "1.0", "version": "2026-11-03.1",
        "presentation": {"file_types": [
            {"content_type": "application/pdf", "extensions": [".pdf"],
             "subdivides": content.PAGE}]},
        "analysis": {"nodes": [
            {"kind": "extract", "input_type": content.FILE,
             "output_type": content.PAGE, "group": "ingest", "text": True},
            {"kind": "ocr", "input_type": content.PAGE, "group": "ingest",
             "text": True},
            {"kind": "vlm", "input_type": content.PAGE, "group": "model",
             "text": True},
        ]},
    }))
    try:
        yield
    finally:
        plugins.reset()
        content.reset()


def graph(precedence: int | None = None):
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": CHEAP, "kind": "pdf:ocr", "params": {}},
        {"node_id": BETTER, "kind": "pdf:vlm", "params": {}},
        {"node_id": COMPOSE, "kind": "text.compose", "params": {}},
    ]
    better = {"from_node": BETTER, "from_port": "out", "to_node": COMPOSE,
              "to_port": "text"}
    if precedence is not None:
        better["precedence"] = precedence
    edges = [
        {"from_node": "source", "to_node": "divide"},
        {"from_node": "divide", "to_node": CHEAP},
        {"from_node": "divide", "to_node": BETTER},
        {"from_node": CHEAP, "from_port": "out", "to_node": COMPOSE,
         "to_port": "text"},
        better,
    ]
    return nodes, edges


@pytest.fixture
def conn(db, plugin):
    c = db.connect()
    seed_document(c, doc_id=1, pages=2, name="Scan.pdf")
    yield c
    c.close()


def _node(pipeline, node_id):
    return next(n for n in pipeline["nodes"] if n["node_id"] == node_id)


def _say(conn, pipeline, node_id, page, text):
    node = _node(pipeline, node_id)
    statements.put_reading(conn, content.PAGE, page, node["step_key"], text)
    conn.execute(
        "INSERT OR REPLACE INTO step_results (step_key, target_kind, target_id,"
        " outcome, created_at) VALUES (?,?,?, 'out', '2026-11-03T00:00:00Z')",
        (node["step_key"], content.target_kind(content.PAGE), page))
    conn.commit()


def _pending(conn, pipeline):
    sql, params = work.pending_sql(pipeline, _node(pipeline, COMPOSE))
    return {r[0] for r in conn.execute(sql, params)}


def _order(pipeline):
    by_key = {n["step_key"]: n["node_id"] for n in pipeline["nodes"]}
    return [by_key[k] for k in work.statement_steps(pipeline, COMPOSE)]


def test_without_a_precedence_the_tie_is_broken_by_the_edges_as_before(conn):
    pipeline = pipelines.get_pipeline(conn, pipelines.create(conn, "P", *graph())["id"])
    assert _order(pipeline)[:2] == [CHEAP, BETTER]


def test_the_edge_with_the_higher_precedence_comes_first(conn):
    pipeline = pipelines.get_pipeline(
        conn, pipelines.create(conn, "P", *graph(precedence=1))["id"])
    assert _order(pipeline)[:2] == [BETTER, CHEAP]


def test_the_precedence_is_kept_and_read_back(conn):
    pipeline = pipelines.get_pipeline(
        conn, pipelines.create(conn, "P", *graph(precedence=1))["id"])
    kept = [e for e in pipeline["edges"] if e["from_node"] == BETTER
            and e["to_node"] == COMPOSE]
    assert kept[0]["precedence"] == 1
    # An edge without one reads back without one, so a graph that sets none
    # is what it was.
    assert all("precedence" not in e for e in pipeline["edges"]
               if e["from_node"] != BETTER)


def test_it_moves_the_version_of_the_graph_and_no_step_key(plugin):
    plain, ranked = graph(), graph(precedence=1)
    assert pipelines.compute_keys(*plain) == pipelines.compute_keys(*ranked)
    assert runs.graph_key(plain[0], plain[1]) != runs.graph_key(ranked[0], ranked[1])
    # And an edge with no precedence keys the graph exactly as before edges
    # could carry one.
    zero = graph(precedence=0)
    assert runs.graph_key(*zero) == runs.graph_key(*plain)


def test_ranking_an_arm_first_recomposes_only_the_pages_it_changes(conn):
    """Page 101 has both readings, page 102 only Tesseract's. Composed while
    the edges said nothing, both settle on Tesseract. Ranking the model first
    owes page 101 again, and nothing about page 102."""
    created = pipelines.create(conn, "P", *graph())
    pipeline = pipelines.get_pipeline(conn, created["id"])
    _say(conn, pipeline, CHEAP, 101, "Tesseract liest die Tabelle schlecht")
    _say(conn, pipeline, BETTER, 101, "Das Modell liest die Tabelle")
    _say(conn, pipeline, CHEAP, 102, "Tesseract liest die Seite gut")
    _say(conn, pipeline, COMPOSE, 101, "Tesseract liest die Tabelle schlecht")
    _say(conn, pipeline, COMPOSE, 102, "Tesseract liest die Seite gut")
    assert _pending(conn, pipeline) == set()

    nodes, edges = graph(precedence=1)
    pipelines.save_graph(conn, created["id"], nodes, edges)
    ranked = pipelines.get_pipeline(conn, created["id"])
    assert _node(ranked, COMPOSE)["step_key"] == _node(pipeline, COMPOSE)["step_key"]
    assert _pending(conn, ranked) == {101}
