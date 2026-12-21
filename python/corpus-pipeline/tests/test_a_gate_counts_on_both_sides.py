"""An aspect gate reaches the numerator AND the denominator.

`pending_sql` is the numerator of every progress bar, `scope_sql` is the
denominator, and `progress` reports `done = total - pending`. Gate only the
first and a switched-off file stays in the denominator for ever: the run reads
40 %, closes at 40 %, and no count in the interface can be trusted again.

So the gate goes into ONE function that both call (`work._aspect_clause`), and
this file is the reason it is one function. The last test here is the property
the whole design rests on: granting an aspect can only ever ADD work.
"""
from __future__ import annotations

import pytest

from mpa_corpus import aspects, content, graph as pipelines, work
from mpa_corpus.testing import seed_document


def _pipeline(conn, node_aspects=None, kind="attr.regex"):
    """A two-node graph: the documents, and one file-level step over them.

    A file-level step keeps the arithmetic legible — its unit is the file, so
    `total` is the number of reports and nothing about parts or arrival can
    make a count move for a reason this test is not about.
    """
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "step", "kind": kind, "params": {},
         "aspects": node_aspects},
    ]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "step", "to_port": "in"}]
    p = pipelines.create(conn, "Test", nodes, edges)
    return pipelines.get_pipeline(conn, p["id"])


def _node(pipeline, node_id="step"):
    return next(n for n in pipeline["nodes"] if n["node_id"] == node_id)


def _grant(conn, file_id, *names):
    conn.execute("UPDATE files SET aspects = ? WHERE id = ?",
                 ('["' + '","'.join(names) + '"]' if names else None, file_id))
    aspects.resolve_file(conn, file_id)
    conn.commit()


@pytest.fixture
def two_reports(db):
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=2, name="A.pdf")
    seed_document(conn, doc_id=2, pages=2, name="B.pdf")
    yield conn
    conn.close()


def test_an_unannotated_step_sees_every_file(two_reports):
    """The migration, asserted: with no annotation the numbers are what they
    have always been."""
    conn = two_reports
    pipeline = _pipeline(conn)
    node = _node(pipeline)
    assert work.scope_total(conn, pipeline, node) == 2
    assert work.pending_count(conn, pipeline, node) == 2


def test_a_gated_step_sees_only_the_files_that_want_it(two_reports):
    conn = two_reports
    pipeline = _pipeline(conn, node_aspects=["metadata"])
    node = _node(pipeline)

    # Nobody has granted anything yet.
    assert work.scope_total(conn, pipeline, node) == 0
    assert work.pending_count(conn, pipeline, node) == 0

    _grant(conn, 1, "metadata")
    assert work.scope_total(conn, pipeline, node) == 1
    assert work.pending_count(conn, pipeline, node) == 1

    _grant(conn, 2, "metadata")
    assert work.scope_total(conn, pipeline, node) == 2


def test_the_gate_is_an_or_over_the_granted_set(two_reports):
    """A step serving two aspects runs for a file that wants either."""
    conn = two_reports
    pipeline = _pipeline(conn, node_aspects=["metadata", "text"])
    node = _node(pipeline)
    _grant(conn, 1, "text")
    _grant(conn, 2, "something-else")
    assert work.scope_total(conn, pipeline, node) == 1


def test_progress_never_reports_work_that_was_not_owed(two_reports):
    """The failure this file exists for. One report wants the aspect, the other
    does not — so the denominator is 1, and a finished step reads 1 of 1 rather
    than 1 of 2 for ever."""
    conn = two_reports
    pipeline = _pipeline(conn, node_aspects=["metadata"])
    node = _node(pipeline)
    _grant(conn, 1, "metadata")

    before = work.progress(conn, pipeline, node)
    assert before == {"total": 1, "done": 0, "pending": 1}

    # Settle the one item that was owed, the way the runner would.
    conn.execute(
        "INSERT INTO step_results (step_key, target_kind, target_id, outcome,"
        " created_at) VALUES (?, ?, 1, 'out', '2026-09-13T00:00:00Z')",
        (node["step_key"], content.target_kind(content.FILE)))
    conn.commit()

    after = work.progress(conn, pipeline, node)
    assert after == {"total": 1, "done": 1, "pending": 0}


def test_a_gate_nobody_can_open_is_empty_not_universal(two_reports):
    """An empty declared set is a gate nothing opens — as distinct from ALWAYS,
    which everything opens. A step drawn with an aspect nobody grants computes
    nothing, and `graph.warnings` is what says so on the canvas."""
    conn = two_reports
    pipeline = _pipeline(conn, node_aspects=["nobody-grants-this"])
    node = _node(pipeline)
    assert work.scope_total(conn, pipeline, node) == 0


def test_granting_only_ever_adds(two_reports):
    """Monotonicity over a real derivation, not just over the algebra: the
    pending set under a larger granted set is a superset of the smaller one.

    This is the licence for the whole dynamic half — a finished run may reopen
    (`runs.reconcile`) because a grant cannot invalidate anything.
    """
    conn = two_reports
    pipeline = _pipeline(conn, node_aspects=["metadata"])
    node = _node(pipeline)

    def pending():
        built = work.pending_sql(pipeline, node)
        sql, params = built
        return {r[0] for r in conn.execute(sql, params)}

    empty = pending()
    _grant(conn, 1, "metadata")
    one = pending()
    _grant(conn, 2, "metadata")
    both = pending()

    assert empty <= one <= both
    assert both == {1, 2}


def test_the_gate_reaches_a_part_through_its_file(db):
    """A step over PARTS is gated by the aspects of the part's FILE.

    The column that reaches the file is a declaration
    (`ItemStorage.file_column`), never spelled in the derivation — which is the
    lesson `_bridge_clause` already carries, and the reason this works for a
    contributed type nobody here has heard of.
    """
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=3, name="A.pdf")
    seed_document(conn, doc_id=2, pages=2, name="B.pdf")
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "compose", "kind": "text.compose", "params": {},
         "aspects": ["text"]},
    ]
    edges = [{"from_node": "source", "to_node": "divide", "to_port": "in"},
             {"from_node": "divide", "to_node": "compose", "to_port": "text"}]
    p = pipelines.create(conn, "Teilen", nodes, edges)
    pipeline = pipelines.get_pipeline(conn, p["id"])
    node = _node(pipeline, "compose")

    _grant(conn, 1, "text")
    # Three parts of report 1 are in scope, the two of report 2 are not.
    assert work.scope_total(conn, pipeline, node) == 3
    conn.close()
