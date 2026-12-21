"""The cost preview prices a step over the files it will run for.

It used to count every item of a step's type in the holdings, gate or no gate,
and priced a deep reading of every page for a corpus whose gates keep that step
to `full` — an upper bound that read as a forecast and misled a real decision.
Now each row carries both: `recompute` in the analysis scope (the clause the
scheduler applies, `work._aspect_clause`), and `recompute_ungated`, the upper
bound, labelled as such on the page.
"""
from __future__ import annotations

from mpa_corpus import aspects, graph as pipelines
from mpa_corpus.testing import seed_document


def _grant(conn, file_id, *names):
    conn.execute("UPDATE files SET aspects = ? WHERE id = ?",
                 ('["' + '","'.join(names) + '"]' if names else None, file_id))
    aspects.resolve_file(conn, file_id)
    conn.commit()


def _moved(nodes, node_id, **params):
    """The draft: the same graph with one node's parameters changed, so its
    fingerprint (and everything below it) moves."""
    out = []
    for n in nodes:
        n = dict(n)
        if n["node_id"] == node_id:
            n["params"] = {**(n.get("params") or {}), **params}
        out.append(n)
    return out


def _row(preview, node_id):
    return next(c for c in preview["changed"] if c["node_id"] == node_id)


def _three_reports(conn):
    for doc_id in (1, 2, 3):
        seed_document(conn, doc_id=doc_id, pages=2, name=f"R{doc_id}.pdf")


def test_an_unannotated_step_is_priced_over_everything(db):
    """No gate anywhere: the estimate and the upper bound are one number."""
    conn = db.connect()
    _three_reports(conn)
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "step", "kind": "attr.regex", "params": {}},
    ]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "step", "to_port": "in"}]
    p = pipelines.create(conn, "Ungated", nodes, edges)

    preview = pipelines.cost_preview(
        conn, p["id"], _moved(nodes, "step", stop_after_match=True), edges)
    row = _row(preview, "step")
    assert row["recompute"] == row["recompute_ungated"] == 3
    assert preview["recompute_total"] == preview["recompute_ungated_total"] == 3
    assert preview["counting"] is False
    conn.close()


def test_a_gated_step_is_priced_over_the_files_that_want_it(db):
    """The case that misled: a step capped at `full`, in a corpus where one
    report of three is analysed at `full`."""
    conn = db.connect()
    _three_reports(conn)
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "step", "kind": "attr.regex", "params": {},
         "aspects": ["full"]},
    ]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "step", "to_port": "in"}]
    p = pipelines.create(conn, "Gated", nodes, edges)
    _grant(conn, 1, "full")
    _grant(conn, 2, "standard")

    preview = pipelines.cost_preview(
        conn, p["id"], _moved(nodes, "step", stop_after_match=True), edges)
    row = _row(preview, "step")
    assert row["recompute"] == 1
    assert row["total"] == 1
    assert row["recompute_ungated"] == 3
    assert row["total_ungated"] == 3
    assert preview["recompute_total"] == 1
    assert preview["recompute_ungated_total"] == 3
    conn.close()


def test_an_undeclared_step_is_priced_by_the_gate_it_inherits(db):
    """The raw `aspects` column of an undeclared node is empty, and that does
    NOT mean it runs always: it inherits the gate of what it feeds
    (`aspects.gates`). The preview prices the effective gate."""
    conn = db.connect()
    _three_reports(conn)
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "upper", "kind": "attr.regex", "params": {}},
        {"node_id": "lower", "kind": "attr.regex", "params": {},
         "aspects": ["full"]},
    ]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "upper", "to_port": "in"},
             {"from_node": "upper", "from_port": "out",
              "to_node": "lower", "to_port": "in"}]
    p = pipelines.create(conn, "Inherited", nodes, edges)
    _grant(conn, 3, "full")

    preview = pipelines.cost_preview(
        conn, p["id"], _moved(nodes, "upper", stop_after_match=True), edges)
    upper = _row(preview, "upper")
    assert upper["recompute"] == 1
    assert upper["recompute_ungated"] == 3
    conn.close()


def test_a_page_step_is_gated_through_its_file(db):
    """A step over pages is priced at the pages of the files that want it — the
    shape of the deep reading that was priced at every page."""
    conn = db.connect()
    _three_reports(conn)
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "analyze", "kind": "vision.analyze", "params": {},
         "aspects": ["full"]},
    ]
    edges = [{"from_node": "source", "to_node": "divide", "to_port": "in"},
             {"from_node": "divide", "to_node": "analyze", "to_port": "in"}]
    p = pipelines.create(conn, "Pages", nodes, edges)
    _grant(conn, 2, "full")

    preview = pipelines.cost_preview(
        conn, p["id"], _moved(nodes, "analyze", dpi=200), edges)
    row = _row(preview, "analyze")
    assert row["recompute"] == 2           # the two pages of report 2
    assert row["recompute_ungated"] == 6   # every page of all three
    assert row["has_model"] is True
    conn.close()


def test_a_paused_project_is_not_priced(db):
    """The scope is the scheduler's whole clause, not only the gate: a project
    taken out of the runs costs nothing either."""
    conn = db.connect()
    _three_reports(conn)
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "step", "kind": "attr.regex", "params": {}},
    ]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "step", "to_port": "in"}]
    p = pipelines.create(conn, "Paused", nodes, edges)
    conn.execute("UPDATE projects SET analysis_enabled = 0 WHERE id = 1")
    conn.commit()

    preview = pipelines.cost_preview(
        conn, p["id"], _moved(nodes, "step", stop_after_match=True), edges)
    row = _row(preview, "step")
    assert row["recompute"] == 2
    assert row["recompute_ungated"] == 3
    conn.close()


def test_a_count_not_ready_says_so(db):
    """Through the host's counter a statement may not be counted yet: the row
    carries None and the answer says `counting`, so the page asks again."""
    conn = db.connect()
    _three_reports(conn)
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "step", "kind": "attr.regex", "params": {}},
    ]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "step", "to_port": "in"}]
    p = pipelines.create(conn, "Counting", nodes, edges)

    preview = pipelines.cost_preview(
        conn, p["id"], _moved(nodes, "step", stop_after_match=True), edges,
        count=lambda sql, params: None)
    row = _row(preview, "step")
    assert row["recompute"] is None
    assert preview["counting"] is True
    assert preview["recompute_total"] == 0
    conn.close()
