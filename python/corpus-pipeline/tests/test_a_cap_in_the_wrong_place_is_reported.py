"""A step that can run for an aspect its input cannot deliver.

This is the one way the cap rule can hurt you, and it hurts silently. Put
`vlm-text` on the BASELINE text arm and a file granted only `text` arrives at
`text.compose` with no arm at all — and compose does not wait, it takes the
nearest reading that has something to say. There is none, so the projection
publishes the empty string and the report is in the corpus, findable, saying
nothing. No error, no failed step, no red anything.

The check needs no new declaration because the ports already carry the answer:

* `text` is an ALTERNATIVE — several readings stand side by side and every
  reader resolves them by precedence, so ONE covering producer suffices;
* `in`/`items` is a CONJUNCTION — whoever brings the subject brings it, so
  EVERY producer must cover.

A warning rather than a problem, like the unwired port beside it: a graph is
drawn one edge at a time and has to stay saveable half-wired.
"""
from __future__ import annotations

from mpa_corpus import graph as pipelines


def _codes(nodes, edges, node_id=None):
    found = pipelines.warnings(nodes, edges)
    return sorted(w["code"] for w in found
                  if node_id is None or w["node_id"] == node_id)


def _detail(nodes, edges, node_id):
    return [w["detail"] for w in pipelines.warnings(nodes, edges)
            if w["node_id"] == node_id and w["code"] == "aspect_uncovered"]


# publish ← compose ← {native, vlm} ← router ← divide
def _spine(native_aspects=None, vlm_aspects=None, publish_aspects=None):
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "native", "kind": "text.compose", "params": {},
         "aspects": native_aspects},
        {"node_id": "vlm", "kind": "text.compose", "params": {},
         "aspects": vlm_aspects},
        {"node_id": "compose", "kind": "text.compose", "params": {}},
        {"node_id": "publish", "kind": "store.item",
         "params": {"embed": False}, "aspects": publish_aspects},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "divide",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": "native",
         "to_port": "text"},
        {"from_node": "divide", "from_port": "out", "to_node": "vlm",
         "to_port": "text"},
        {"from_node": "native", "from_port": "out", "to_node": "compose",
         "to_port": "text"},
        {"from_node": "vlm", "from_port": "out", "to_node": "compose",
         "to_port": "text"},
        {"from_node": "compose", "from_port": "out", "to_node": "publish",
         "to_port": "text"},
    ]
    return nodes, edges


def test_the_intended_shape_warns_about_nothing():
    """The configuration the design is for: the publish carries `text`, the
    expensive arm is capped `vlm-text`, and the baseline arm inherits. One
    covering producer on an alternative port is enough, so this is clean."""
    nodes, edges = _spine(vlm_aspects=["vlm-text"], publish_aspects=["text"])
    assert "aspect_uncovered" not in _codes(nodes, edges)


def test_capping_the_baseline_arm_is_reported():
    """The failure this file exists for. Both arms are now capped away from
    `text`, so a file granted `text` composes from nothing."""
    nodes, edges = _spine(native_aspects=["vlm-text"],
                          vlm_aspects=["vlm-text"],
                          publish_aspects=["text"])
    assert _detail(nodes, edges, "compose") == [
        {"port": "text", "aspects": ["text"]}]


def test_one_covering_arm_on_an_alternative_port_is_enough():
    """`text` is resolved by precedence, so the capped arm beside a covering one
    is the normal shape and must stay quiet — otherwise the warning fires on
    every graph the design recommends."""
    nodes, edges = _spine(native_aspects=["text"], vlm_aspects=["vlm-text"],
                          publish_aspects=["text"])
    assert not _detail(nodes, edges, "compose")


def test_a_conjunctive_port_needs_every_producer():
    """`in` brings the subject. A producer that cannot run for an aspect the
    consumer can leaves that consumer with no subject at all, so every one of
    them has to cover."""
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {},
         "aspects": ["figures"]},
        {"node_id": "compose", "kind": "text.compose", "params": {},
         "aspects": ["text"]},
    ]
    edges = [{"from_node": "source", "from_port": "out", "to_node": "divide",
              "to_port": "in"},
             {"from_node": "divide", "from_port": "out", "to_node": "compose",
              "to_port": "text"}]
    assert _detail(nodes, edges, "compose") == [
        {"port": "text", "aspects": ["text"]}]


def test_an_always_producer_covers_everything():
    """The absorbing union, seen from this side: an unannotated producer runs for
    every file, so it can never be the reason a consumer goes quiet."""
    nodes, edges = _spine(publish_aspects=["text"])
    assert not _detail(nodes, edges, "compose")


def test_only_the_missing_aspects_are_named():
    """A step gated for two aspects whose input covers one is half broken, and
    the message says which half — that is the whole use of it."""
    nodes, edges = _spine(native_aspects=["figures"], vlm_aspects=["figures"],
                          publish_aspects=["text", "figures"])
    detail = _detail(nodes, edges, "compose")
    assert detail == [{"port": "text", "aspects": ["text"]}]


def test_an_uncovered_aspect_never_makes_a_graph_unpublishable():
    """A warning, not a problem: half-wired graphs have to stay saveable."""
    nodes, edges = _spine(native_aspects=["vlm-text"],
                          vlm_aspects=["vlm-text"],
                          publish_aspects=["text"])
    assert pipelines.validate(nodes, edges) == []
