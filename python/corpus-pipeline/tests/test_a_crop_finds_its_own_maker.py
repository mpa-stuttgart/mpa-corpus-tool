"""A step reads the items of the producer that makes ITS type.

`work.item_source_node` walks up from a node until it meets a step that
"produced a different type than it read", and hands back the first one. That
is the right definition of a producer and the wrong way to pick one, in any
graph with more than a single producer in it.

The standard graph stopped being such a graph on 2026-08-24, when the divider
moved into a plugin. From `describe_figure` there are two ways up: the short
one through `detect_figure`, which makes the crops, and the priming edge from
`project_page`, which carries grounding and no items. The second one leads
past the projection and the reader to `divide_page` — a file into pages, a
producer by every definition, and not of crops. The walk returned it.

Every step of the figure branch then restricted its scope to crops carrying
the DIVIDER's step_key (`_produced_by`), of which there are none.

Live on the first Postgres deployment (2026-08-25): a 103-page report,
`pdf:figures` done on all 103 pages with 32 crops detected and stored and
renderable through `/api/items/pdf/figure/{id}/media` — and
`describe_figure`, `project_figure` and `embed_figure` each showing a total of
zero, no pending work, no errors, and no reason. Nothing was wrong except that
the branch had asked the wrong question, and nothing about the answer said so.
"""
from __future__ import annotations

import pytest

from mpa_corpus import graph as pipelines
from mpa_corpus import content, work


def _seeded(conn) -> dict:
    pipelines.ensure_seeded(conn)
    return pipelines.graph_of(conn, pipelines.active_pipeline(conn)["id"])


def _node(graph: dict, node_id: str) -> dict:
    return next(n for n in graph["nodes"] if n["node_id"] == node_id)


@pytest.fixture()
def seed(db):
    conn = db.connect()
    graph = _seeded(conn)
    yield graph
    conn.close()


def _figure_branch(graph: dict) -> list[str]:
    """The steps whose items are the crops — by their type, not their names."""
    out = []
    for node in graph["nodes"]:
        try:
            unit = work.item_type(graph, node)
        except Exception:      # noqa: BLE001 — a node without a type is not one
            continue
        if unit != "pdf/figure" or node["node_id"] == "detect_figure":
            continue
        out.append(node["node_id"])
    return out


def test_the_seed_still_has_a_figure_branch_to_talk_about(seed):
    """Anchors the rest: if the seed stops drawing one, these tests must fail
    loudly rather than pass by testing nothing."""
    assert "detect_figure" in {n["node_id"] for n in seed["nodes"]}
    assert _figure_branch(seed), "no step downstream of the crops"


def test_a_step_over_crops_reads_the_step_that_cut_them(seed):
    detector = _node(seed, "detect_figure")["step_key"]
    for node_id in _figure_branch(seed):
        assert work.item_source_key(seed, node_id, "pdf/figure") == detector, (
            f"{node_id} would look for crops made by another step")


def test_the_divider_is_not_the_maker_of_a_crop(seed):
    """The concrete wrong answer, named: `divide_page` makes pages, and it is
    reachable from the figure branch through the priming edge."""
    divider = _node(seed, "divide_page")["step_key"]
    for node_id in _figure_branch(seed):
        assert work.item_source_key(seed, node_id, "pdf/figure") != divider


def test_a_step_over_pages_still_reads_the_divider(seed):
    """The other half: asking by type must not break the branch that always
    worked. Pages are structural anyway (`step_column` is None for a
    subdivision), which is exactly why nobody noticed the walk was loose."""
    divider = _node(seed, "divide_page")["step_key"]
    assert work.item_source_key(seed, "project_page", "mpa/page") == divider
    assert not content.storage("mpa/page").step_column


def test_a_vector_channel_names_the_maker_of_its_own_type(seed):
    """The same loose walk, in the place it stayed loose until 2026-08-28.

    A channel is (type, maker, embedding step) and `_load_matrix` filters the
    items by the maker, so a channel naming the divider is a matrix of nothing:
    the dense arm for pictures silent, and every crop's vector without a
    neighbour, on a corpus with the crops sitting right there."""
    detector = _node(seed, "detect_figure")["step_key"]
    divider = _node(seed, "divide_page")["step_key"]
    channels = {c["item_type"]: c for c in pipelines.vector_channels(seed)}

    assert channels["pdf/figure"]["source_step"] == detector
    assert channels["pdf/figure"]["source_step"] != divider
    # And the branch that always worked, unmoved: a subdivision is shared by
    # every graph that wants it, so its maker IS the divider.
    assert channels["mpa/page"]["source_step"] == divider


def test_without_the_type_the_answer_is_still_the_nearest_producer(seed):
    """`item_source_node` is also asked "what did the maker above you make"
    — by `graph.vector_channels` for a step whose own type is `mpa/file`. That
    caller must not be answered with a filter on the type it is trying to
    find out."""
    src = work.item_source_node(seed, "describe_figure")
    assert src is not None
