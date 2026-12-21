"""An edge says whether it brings the items or names the reading.

A step is handed two different things and the graph has to say which is
which. WHAT it works on — the items, and so their type, their producer and
their generation — and WHICH WORDS it reads about them. Both used to be
derived from the same set of inbound edges, told apart by what the node at the
far end happened to be: a producer meant items, a text writer meant a
candidate reading, and a node that was both meant whichever rule was asked
first. Nothing in the drawing said it, so the answer moved when somebody
rewired a branch for an unrelated reason — and the symptom is a step with an
empty backlog, which looks like a step that is done.

Named in-ports say it instead (`nodes.P_IN`, `nodes.P_TEXT`, `nodes.P_ITEMS`).
The projection had them first and needs only one of them: a reading names the
item it is a reading of, so what to publish and which words to publish for it
are one answer. Every other kind that reads a reading it did not write now
carries `text` beside its subject port — a metadata step reads the words of a
report's pages, a describe step reads the page a figure was cut from, and both
of those lines used to be drawn exactly like the one that delivers the items.

This is the file that holds those walks. Everything else about a graph is
unchanged: the precedence inside the text port is still breadth-first
distance, and one node still works on one type.
"""
from __future__ import annotations

from mpa_corpus import content, graph as pipelines, nodes as node_types
from mpa_corpus import testing, work


def _n(node_id: str, kind: str, params=None) -> dict:
    return {"node_id": node_id, "kind": kind, "params": params or {},
            "pos_x": 0, "pos_y": 0, "label": None, "step_key": node_id}


def _e(a: str, b: str, port: str = "out", into: str = "in") -> dict:
    return {"from_node": a, "from_port": port, "to_node": b, "to_port": into}


def _branch() -> dict:
    """Divider -> reader -> projection. One edge into the projection, and it
    carries a reading."""
    testing.enable_pdf_plugin()
    nodes = [_n("source", "source.documents"), _n("divide", "pdf:extract"),
             _n("read", "pdf:transcribe", {"model": "m"}),
             _n("project", "store.item")]
    edges = [_e("source", "divide"), _e("divide", "read"),
             _e("read", "project", into=node_types.P_TEXT)]
    return {"nodes": nodes, "edges": edges}


def _figures() -> dict:
    """The shape the ports were needed for: a step working on the crops of a
    page while reading the page's own words."""
    testing.enable_pdf_plugin()
    nodes = [_n("source", "source.documents"), _n("divide", "pdf:extract"),
             _n("read", "pdf:transcribe", {"model": "m"}),
             _n("detect", "pdf:figures"),
             _n("describe", "vision.describe", {"model": "m"})]
    edges = [_e("source", "divide"), _e("divide", "read"),
             _e("divide", "detect"), _e("detect", "describe"),
             _e("read", "describe", into=node_types.P_TEXT)]
    return {"nodes": nodes, "edges": edges}


# --- the two walks ------------------------------------------------------------

def test_a_projection_takes_its_subject_from_the_reading_it_publishes():
    """One port, because a reading is a text OF an item. What used to arrive
    on a second port — the divider that made the pages — is what the reading
    is a reading of, and the walk reaches it through the reader."""
    p = _branch()
    project = p["nodes"][-1]
    assert work.item_type(p, project) == content.PAGE
    assert work.upstream_item_types(p, project) == [content.PAGE]
    # And the precedence is what arrives on `text`, nearest first: the reader,
    # then the divider it stands in front of.
    assert work.statement_steps(p, "project") == ["read", "divide"]


def test_the_subject_walk_does_not_follow_the_reading_edge():
    """The regression the ports exist for, at a step that has both. A describe
    step works on the CROPS and reads the PAGE — and asked what its items are,
    it must not answer "pages" because a page reader is wired into it. The
    facet would resolve to the wrong type, the step would claim the wrong
    backlog, and nothing anywhere would report an error."""
    p = _figures()
    describe = p["nodes"][-1]
    assert work.item_type(p, describe) == "pdf/figure"
    assert work.upstream_item_types(p, describe) == ["pdf/figure"]
    # ...while the words it reads come from the page, nearest first.
    assert work.statement_steps(p, "describe") == ["read", "divide"]


def test_a_reading_on_the_subject_port_is_not_offered_as_one():
    """The other direction: wired to the subject port a reading is not a
    candidate, so the graph decides it rather than the distance between two
    producers that happen to sit equally far away."""
    p = _figures()
    for e in p["edges"]:
        if e["from_node"] == "read" and e["to_node"] == "describe":
            e["to_port"] = node_types.P_IN
    # Now both edges are subject edges; nothing arrives on `text`, so the
    # fallback answers with everything — see the next test for why.
    assert work.statement_steps(p, "describe") == ["read", "divide"]


def test_a_graph_with_no_port_named_falls_back_to_every_edge():
    """A graph saved before the ports existed has every edge on `in`, and a
    draft is half-wired for as long as somebody is drawing it. Answering "no
    upstream" for either question would resolve the type to the facet fallback
    and report a step with no backlog — which is the one failure this whole
    area keeps producing."""
    p = _branch()
    p["edges"] = [e for e in p["edges"] if e["to_node"] != "project"]
    p["edges"].append(_e("read", "project"))
    project = p["nodes"][-1]
    assert work.item_type(p, project) == content.PAGE
    assert work.statement_steps(p, "project") == ["read", "divide"]


# --- what the graph refuses and what it merely warns about ---------------------

def test_an_edge_onto_a_port_the_kind_does_not_have_is_refused():
    p = _branch()
    p["edges"].append(_e("read", "project", into="grounding"))
    problems = pipelines.validate(p["nodes"], p["edges"])
    assert any("grounding" in x for x in problems), problems


def test_the_default_port_name_still_lands_at_a_kind_that_renamed_it():
    """`store.item` reads `text` and every graph drawn before it said so has
    its edge on `in`. A kind with ONE port has nothing to be ambiguous about,
    so the old spelling is accepted rather than refused — a graph half drawn
    keeps it until somebody names the port."""
    p = _branch()
    for e in p["edges"]:
        e["to_port"] = "in"
    assert pipelines.validate(p["nodes"], p["edges"]) == []
    # A kind with several ports gets no such licence: there the name is the
    # whole statement.
    q = _figures()
    q["edges"].append(_e("divide", "describe", into="grounding"))
    assert pipelines.validate(q["nodes"], q["edges"])


def test_a_missing_subject_warns_and_a_missing_reading_does_not():
    """A graph is drawn one edge at a time and has to stay saveable half
    wired, so an unwired port is a warning. Only the ports a step cannot work
    without: with nothing on `text` a step reads the nearest reading upstream,
    which is what every graph drawn before the port does — warning about that
    would fire on every correct graph in existence."""
    p = _figures()
    p["edges"] = [e for e in p["edges"] if e["to_node"] != "describe"]
    p["edges"].append(_e("read", "describe", into=node_types.P_TEXT))
    codes = {(w["node_id"], w["code"], w["detail"].get("port"))
             for w in pipelines.warnings(p["nodes"], p["edges"])}
    assert ("describe", "port_unwired", node_types.P_IN) in codes

    q = _figures()
    q["edges"] = [e for e in q["edges"] if e["to_node"] != "describe"]
    q["edges"].append(_e("detect", "describe"))
    codes = {(w["node_id"], w["code"], w["detail"].get("port"))
             for w in pipelines.warnings(q["nodes"], q["edges"])}
    assert ("describe", "port_unwired", node_types.P_TEXT) not in codes


def test_a_pairing_step_needs_both_halves():
    """The one kind that says its reading port is required: pairing a text
    with a part is what it does, and half of that is nothing."""
    pair = node_types.get("read.pair")
    assert node_types.required_inputs(pair) == (node_types.P_ITEMS,
                                                node_types.P_TEXT)
