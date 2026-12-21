"""The invariants the pipeline graph rests on.

These are not incidental properties — each one is a promise the editor makes to
whoever presses save:

  * moving a node or retuning its batch size costs NOTHING,
  * changing a prompt or a model makes a NEW step (the old results survive),
  * a change ripples exactly as far as it really reaches — switching the
    projected page text invalidates the metadata and the descriptions but not
    the detection, which never looked at the text,
  * an item reaches a step only once its predecessor finished it, through the
    port the edge leaves by.

If any of these break, an edit silently destroys GPU-days of analysis or the
scheduler works on items that have not arrived yet.
"""
from __future__ import annotations

import pytest

from mpa_corpus import graph as pipelines
from mpa_corpus import nodes as node_types
from mpa_corpus import work
from mpa_corpus.testing import demo_graph as _graph


def test_layout_and_batch_size_do_not_change_any_fingerprint():
    """Dragging a node across the canvas and retuning its batch size must be
    free. If this fails, the editor becomes unusable: every cosmetic touch would
    threaten to recompute the corpus."""
    nodes, edges = _graph()
    before = pipelines.compute_keys(nodes, edges)

    for n in nodes:
        n["pos_x"] += 137
        n["pos_y"] -= 42
        n["label"] = "umbenannt"
    for n in nodes:
        if "batch_size" in node_types.get(n["kind"]).params:
            n["params"]["batch_size"] = 999
            n["params"]["priority"] = 3.5
            n["params"]["max_attempts"] = 7

    assert pipelines.compute_keys(nodes, edges) == before


def test_changing_a_prompt_makes_a_new_step():
    nodes, edges = _graph()
    before = pipelines.compute_keys(nodes, edges)
    describe = next(n for n in nodes if n["node_id"] == "describe")
    describe["params"]["prompt"] = "Beschreibe die Abbildung in einem Satz."
    after = pipelines.compute_keys(nodes, edges)
    assert after["describe"] != before["describe"]
    # ... and only that one: nothing upstream of it may move.
    for node_id in ("source", "transcribe", "project", "gate", "detect", "meta"):
        assert after[node_id] == before[node_id]


def test_a_text_switch_ripples_to_the_readers_but_not_to_the_detection():
    """The point of putting the predecessors into the fingerprint. Metadata and
    descriptions read the page text, so they must be invalidated; detection
    reads geometry out of the PDF and must NOT be — 13.131 crops would be
    recomputed for nothing."""
    nodes, edges = _graph()
    before = pipelines.compute_keys(nodes, edges)

    # Project the block-composed text instead of the VLM transcription.
    nodes.append({"node_id": "native", "kind": "pdf:blocks", "params": {},
                  "pos_x": 100, "pos_y": 200})
    edges.append({"from_node": "source", "from_port": "out",
                  "to_node": "native", "to_port": "in"})
    edges = [e for e in edges
             if not (e["from_node"] == "transcribe" and e["to_node"] == "project")]
    edges.append({"from_node": "native", "from_port": "out",
                  "to_node": "project", "to_port": "in"})
    after = pipelines.compute_keys(nodes, edges)

    assert after["meta"] != before["meta"]
    assert after["describe"] != before["describe"]
    assert after["detect"] == before["detect"]
    assert after["gate"] == before["gate"]


def test_identical_graphs_in_different_pipelines_share_their_steps():
    """Two pipelines that agree on a step must agree on its fingerprint, or
    adding a pipeline would recompute what already exists."""
    a_nodes, a_edges = _graph()
    b_nodes, b_edges = _graph()
    # A different node id for the same work must not matter to the sharing of
    # everything upstream of it.
    b_nodes = [n for n in b_nodes if n["node_id"] != "meta"]
    b_edges = [e for e in b_edges if e["to_node"] != "meta"]
    a_keys = pipelines.compute_keys(a_nodes, a_edges)
    b_keys = pipelines.compute_keys(b_nodes, b_edges)
    for node_id in ("transcribe", "project", "detect", "describe"):
        assert a_keys[node_id] == b_keys[node_id]


def test_a_cycle_is_rejected():
    nodes, edges = _graph()
    edges.append({"from_node": "describe", "from_port": "out",
                  "to_node": "gate", "to_port": "in"})
    with pytest.raises(ValueError, match="cycle"):
        pipelines.compute_keys(nodes, edges)
    assert any("cycle" in p for p in pipelines.validate(nodes, edges))


def test_an_outcome_wired_nowhere_is_a_problem():
    """The failure this design exists to prevent: items dropping into a port
    with nothing attached and vanishing without a trace."""
    nodes, edges = _graph()
    nodes.append({
        "node_id": "classify", "kind": "llm.classify",
        "params": {"model": "qwen3.6:35b-a3b",
                   "outcomes": [{"id": "einfach", "description": "klar"},
                                {"id": "schwierig", "description": "unklar"}]},
        "pos_x": 400, "pos_y": 100})
    edges.append({"from_node": "describe", "from_port": "out",
                  "to_node": "classify", "to_port": "in"})
    problems = pipelines.validate(nodes, edges)
    assert any("einfach" in p for p in problems)
    assert any("schwierig" in p for p in problems)


def test_an_unknown_prompt_placeholder_is_a_problem():
    """A placeholder the runner does not fill would kill the step on its first
    item — at 3 a.m., halfway through a corpus."""
    nodes, edges = _graph()
    describe = next(n for n in nodes if n["node_id"] == "describe")
    describe["params"]["prompt"] = "Beschreibe {kind_label} für {kunde}."
    problems = pipelines.validate(nodes, edges)
    assert any("{kunde}" in p for p in problems)


def test_outcome_labels_become_ports_in_order():
    spec = {"outcomes": [{"id": "einfach"}, {"id": "zahlenkritisch"}]}
    ports = node_types.outputs_of("llm.classify", spec)
    assert ports[:2] == ["einfach", "zahlenkritisch"]
    # The fallbacks stay, and last — nothing may be unroutable.
    assert "other" in ports and "error" in ports


def test_a_step_only_sees_items_that_arrived_through_its_edge():
    """A cross-check hanging off a quality analysis must not claim the whole
    corpus as pending before the analysis has produced anything."""
    nodes, edges = _graph()
    nodes.append({"node_id": "review", "kind": "llm.review",
                  "params": {"model": "qwen3.8-unsloth:27b-q8_0"},
                  "pos_x": 400, "pos_y": 200})
    edges.append({"from_node": "describe", "from_port": "out",
                  "to_node": "review", "to_port": "in"})
    keys = pipelines.compute_keys(nodes, edges)
    pipeline = {"id": 1, "name": "t",
                "nodes": [{**n, "step_key": keys[n["node_id"]]} for n in nodes],
                "edges": edges}
    review = next(n for n in pipeline["nodes"] if n["node_id"] == "review")
    sql, params = work.pending_sql(pipeline, review)
    # It must ask for the predecessor's results, not just for "any figure".
    assert "item_statements" in sql
    describe_key = keys["describe"]
    assert describe_key in params


def test_routing_an_edge_by_hand_changes_no_fingerprint():
    """Waypoints are drawing, like a node position. Someone dragging a
    connection out of the way of a node must not thereby order a recompute."""
    nodes, edges = _graph()
    before = pipelines.compute_keys(nodes, edges)
    for e in edges:
        e["waypoints"] = [{"x": 120, "y": -80}, {"x": 260, "y": -80}]
    assert pipelines.compute_keys(nodes, edges) == before


def test_waypoints_survive_a_save(db):
    """They live with the edge, and the editor gets them back as it drew
    them — including their order, which IS the route."""
    nodes, edges = _graph()
    edges[0]["waypoints"] = [{"x": 10, "y": 20}, {"x": 30.5, "y": -40}]
    conn = db.connect()
    pipeline = pipelines.create(conn, "Handgezeichnet", nodes, edges)

    saved = {(e["from_node"], e["to_node"]): e for e in pipeline["edges"]}
    assert saved[("source", "transcribe")]["waypoints"] == [
        {"x": 10.0, "y": 20.0}, {"x": 30.5, "y": -40.0}]
    # Every other edge stays on the automatic path.
    assert all(not e["waypoints"] for k, e in saved.items()
               if k != ("source", "transcribe"))
    conn.close()


def test_batch_parameters_are_declared_as_not_output_affecting():
    """The flag the fingerprint reads. A regression here would be silent."""
    for kind, nt in node_types.NODE_TYPES.items():
        for name in ("batch_size", "min_batch", "priority", "max_attempts"):
            if name in nt.params:
                assert not nt.params[name].affects_output, f"{kind}.{name}"
        if nt.model_param:
            assert nt.params[nt.model_param].affects_output, kind


def test_a_markdown_export_imports_back_unchanged(db):
    """The handover format. A graph that leaves the index as Markdown and comes
    back must arrive with the SAME fingerprints — otherwise the import quietly
    orders a full recompute of everything the receiving installation already
    holds."""
    from tools import export_pipeline

    nodes, edges = _graph()
    edges[0]["waypoints"] = [{"x": 10, "y": 20}]
    conn = db.connect()
    original = pipelines.create(conn, "Export", nodes, edges, "hybrid",
                                "Übergabe")

    text = export_pipeline.to_markdown(original)
    doc = export_pipeline.parse_markdown(text)
    copy, drifted = export_pipeline.import_document(conn, doc, name="Import")

    assert not drifted
    assert copy["description"] == "Übergabe"
    assert {(n["node_id"], n["kind"], n["step_key"]) for n in copy["nodes"]} \
        == {(n["node_id"], n["kind"], n["step_key"]) for n in original["nodes"]}
    assert {(e["from_node"], e["from_port"], e["to_node"]) for e in copy["edges"]} \
        == {(e["from_node"], e["from_port"], e["to_node"])
            for e in original["edges"]}
    # Layout travels too: positions and the hand-drawn route of an edge.
    assert {n["node_id"]: (n["pos_x"], n["pos_y"]) for n in copy["nodes"]} \
        == {n["node_id"]: (n["pos_x"], n["pos_y"]) for n in original["nodes"]}
    drawn = next(e for e in copy["edges"] if e["from_node"] == "source"
                 and e["to_node"] == "transcribe")
    assert drawn["waypoints"] == [{"x": 10.0, "y": 20.0}]
    conn.close()


def test_an_export_of_a_changed_node_reports_the_drift(db):
    """The check that makes an import safe to run: if the sending and the
    receiving side disagree about a step, the fingerprint says so instead of
    the difference surfacing as unexplained pending work."""
    from tools import export_pipeline

    nodes, edges = _graph()
    conn = db.connect()
    original = pipelines.create(conn, "Export", nodes, edges)
    doc = export_pipeline.parse_markdown(export_pipeline.to_markdown(original))
    # Someone edited the document: a different model for one step.
    for n in doc["nodes"]:
        if n["node_id"] == "meta":
            n["params"]["model"] = "qwen3:8b"

    _, drifted = export_pipeline.import_document(conn, doc, name="Import")

    assert [d[0] for d in drifted] == ["meta"]
    conn.close()
