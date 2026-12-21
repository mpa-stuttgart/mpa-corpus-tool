"""At the lowest level no model looks at a picture (2026-11-03).

The seeded description of `minimal` says it: the text the file carries and
its metadata, "kein Sehmodell, kein Vektor". It was broken without anybody
deciding to: a step nobody capped inherits the levels of what it feeds, and
a projection that publishes at every level hands them to the vision step in
front of it. So the rule is asked of the gates the scheduler uses, of every
step that shows a model images — known by the type of its model parameter,
never by a list of kinds — and a card says so when a graph breaks it.
"""
from __future__ import annotations

from mpa_corpus import graph as pipelines


def _graph(describe_aspects=None, project_aspects=None):
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "describe", "kind": "vision.describe",
         "params": {"model": "vlm"}, "aspects": describe_aspects},
        {"node_id": "project", "kind": "store.item", "params": {},
         "aspects": project_aspects},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "describe",
         "to_port": "in"},
        {"from_node": "describe", "from_port": "out", "to_node": "project",
         "to_port": "text"},
    ]
    return nodes, edges


def test_a_vision_step_is_known_by_its_model_parameter():
    assert pipelines.shows_a_model_images("vision.describe")
    assert pipelines.shows_a_model_images("vision.analyze")
    assert not pipelines.shows_a_model_images("llm.extract")
    assert not pipelines.shows_a_model_images("store.item")
    assert not pipelines.shows_a_model_images("no.such.kind")


def test_a_vision_step_that_inherits_every_level_runs_at_the_lowest():
    """Uncapped in front of a projection that publishes at every level — the
    shape a picture file's reading had."""
    nodes, edges = _graph(project_aspects={"text": list(pipelines.TIERS)})
    assert pipelines.vision_at(nodes, edges) == ["describe"]
    found = [w for w in pipelines.warnings(nodes, edges)
             if w["code"] == "vision_at_lowest_level"]
    assert found == [{"node_id": "describe", "code": "vision_at_lowest_level",
                      "detail": {"level": pipelines.TIER_MINIMAL}}]


def test_an_unannotated_graph_runs_it_everywhere_and_says_so():
    nodes, edges = _graph()
    assert pipelines.vision_at(nodes, edges) == ["describe"]


def test_capped_above_the_lowest_level_it_does_not():
    nodes, edges = _graph(describe_aspects=[pipelines.TIER_STANDARD,
                                            pipelines.TIER_FULL])
    assert pipelines.vision_at(nodes, edges) == []
    assert not [w for w in pipelines.warnings(nodes, edges)
                if w["code"] == "vision_at_lowest_level"]


def test_the_lowest_level_is_the_installations():
    """Levels are a setting; the warning asks about whichever is cheapest."""
    nodes, edges = _graph(describe_aspects=["basis", "standard"])
    assert pipelines.vision_at(nodes, edges) == []
    assert [w["detail"] for w in pipelines.warnings(nodes, edges, "basis")
            if w["code"] == "vision_at_lowest_level"] == [{"level": "basis"}]
