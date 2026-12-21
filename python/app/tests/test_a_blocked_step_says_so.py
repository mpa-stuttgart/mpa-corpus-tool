"""A step that is empty because something above it failed says which step.

`work._arrival_clause` is explicit that "a final `error` never routed the item
anywhere — neither is an arrival", and that is the right rule. Its consequence
on the run view is not: the steps below a failure report
`0 done, 0 pending, 0 errors`, which is character for character what a step
with genuinely nothing to do reports.

On the run this was found in, one broken step at the top of the graph left
thirteen nodes looking exactly like that — projection, embeddings, figure
descriptions and metadata extraction all dark at once — and the cause was
visible nowhere except in the log of the process. The counters cannot tell the
two apart, so the payload says which one it is.
"""
from __future__ import annotations

from backend.api.routes.pipelines import _mark_blocked_upstream


def _node(node_id, done=0, pending=0, errors=0, trackable=True):
    return {"node_id": node_id, "done": done, "pending": pending,
            "errors": errors, "trackable": trackable}


def _edge(a, b):
    return {"from_node": a, "to_node": b}


def test_the_step_below_a_failure_names_it():
    nodes = [_node("transcribe", errors=103), _node("project")]

    _mark_blocked_upstream(nodes, [_edge("transcribe", "project")])

    assert nodes[1]["blocked_by"] == "transcribe"


def test_it_reaches_through_the_steps_that_did_nothing_either():
    """The whole tail goes dark, not just the step next to the failure. Each
    one is named against the failure itself rather than against its idle
    neighbour, because the neighbour is not what a person has to fix."""
    nodes = [_node("transcribe", errors=103), _node("project"),
             _node("embed"), _node("describe")]
    edges = [_edge("transcribe", "project"), _edge("project", "embed"),
             _edge("project", "describe")]

    _mark_blocked_upstream(nodes, edges)

    assert nodes[1]["blocked_by"] == "transcribe"
    assert nodes[2]["blocked_by"] == "transcribe"
    assert nodes[3]["blocked_by"] == "transcribe"


def test_a_step_that_simply_has_nothing_to_do_is_left_alone():
    """The control, and the one that matters: most empty steps in a healthy
    graph are empty because the corpus holds nothing for them. Marking those
    would make the signal worthless."""
    nodes = [_node("divide", done=1), _node("project")]

    _mark_blocked_upstream(nodes, [_edge("divide", "project")])

    assert "blocked_by" not in nodes[1]


def test_a_step_doing_its_own_work_is_not_blocked():
    """It has items; whatever happened above it, it is not stalled."""
    nodes = [_node("transcribe", errors=50), _node("project", done=12)]

    _mark_blocked_upstream(nodes, [_edge("transcribe", "project")])

    assert "blocked_by" not in nodes[1]


def test_a_step_with_its_own_errors_is_not_blamed_on_another():
    """Its own failures are the thing to look at. Pointing upstream would send
    a person to the wrong step."""
    nodes = [_node("transcribe", errors=103), _node("project", errors=4)]

    _mark_blocked_upstream(nodes, [_edge("transcribe", "project")])

    assert "blocked_by" not in nodes[1]


def test_a_second_healthy_feeder_means_nothing_is_blocked():
    """Arrivals from several edges are OR-ed (`work._branch_filters`), so a
    step fed by a working branch as well is idle for its own reasons."""
    nodes = [_node("transcribe", errors=103), _node("divide", done=1),
             _node("project")]
    edges = [_edge("transcribe", "project"), _edge("divide", "project")]

    _mark_blocked_upstream(nodes, edges)

    assert "blocked_by" not in nodes[2]


def test_a_cycle_does_not_hang_the_walk():
    """A graph the editor would refuse is still a graph this function can be
    handed — a saved draft, a payload built for a canvas that has not been
    validated yet."""
    nodes = [_node("a"), _node("b"), _node("c", errors=1)]
    edges = [_edge("a", "b"), _edge("b", "a"), _edge("c", "a")]

    _mark_blocked_upstream(nodes, edges)

    assert nodes[0]["blocked_by"] == "c"


def test_pass_through_nodes_are_not_marked():
    """A source or a merge never pends and carries no counters — calling one
    blocked would put a red word on a step that has no work of its own."""
    nodes = [_node("fail", errors=2), _node("source", trackable=False)]

    _mark_blocked_upstream(nodes, [_edge("fail", "source")])

    assert "blocked_by" not in nodes[1]
