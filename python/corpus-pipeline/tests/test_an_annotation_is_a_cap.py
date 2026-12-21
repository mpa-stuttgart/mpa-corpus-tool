"""The gate algebra: what an aspect annotation on a node keeps alive.

The two shapes this has to get right are the two the design turns on, and they
pull in opposite directions:

* annotate the ENDS and the branch above them inherits, so nobody has to name
  a step's descendants by hand;
* annotate an arm in the MIDDLE and it does NOT inherit, so a VLM transcription
  can be switched off while the `text.compose` below it keeps running.

The second is why an annotation is a cap rather than a contribution. An earlier
draft had inheritance be a plain backward union, which is monotone along the
edges — `gate(arm) ⊇ gate(compose)` — so wanting the projection wanted every
arm that fed it and no arm could ever be optional.

The tables in the docstrings of the first two tests are the ones in
the analysis-scope section of `docs/develop/pipeline-engine.md`, and this file is what makes them true.
"""
from __future__ import annotations

from mpa_corpus import aspects


def _graph(nodes, edges):
    """A graph in the shape `gates` takes it. `kind` is a real one only where a
    test is about a kind's own declaration — the algebra reads `node["aspects"]`
    and the topology, and an unknown kind resolves to no declaration."""
    return ([{"node_id": n, "kind": k, "aspects": a}
             for n, k, a in nodes],
            [{"from_node": f, "to_node": t} for f, t in edges])


# The text spine of the seeded graph, as the design draws it:
#
#   extract → router →  native_arm  → compose → publish
#                    ↘  vlm_arm    ↗
_SPINE_EDGES = [("extract", "router"), ("router", "native"),
                ("router", "vlm"), ("native", "compose"),
                ("vlm", "compose"), ("compose", "publish")]


def test_only_the_vlm_node_annotated():
    """Nothing but the VLM arm carries an annotation.

    | node       | declared   | gate         | runs          |
    |------------|------------|--------------|---------------|
    | publish    | —          | ALWAYS       | always        |
    | compose    | —          | ALWAYS       | always        |
    | native     | —          | ALWAYS       | always        |
    | vlm        | `vlm-text` | `{vlm-text}` | only if wanted|
    | router     | —          | ALWAYS       | always        |
    | extract    | —          | ALWAYS       | always        |

    This is the smallest useful configuration and the one asked for: one
    annotation, one node, everything else untouched and still running.
    """
    nodes, edges = _graph(
        [("extract", "x.extract", None), ("router", "x.router", None),
         ("native", "x.native", None), ("vlm", "x.vlm", ["vlm-text"]),
         ("compose", "text.compose", None), ("publish", "x.publish", None)],
        _SPINE_EDGES)
    gate = aspects.gates(nodes, edges)

    assert gate["vlm"] == frozenset({"vlm-text"})
    for node_id in ("extract", "router", "native", "compose", "publish"):
        assert gate[node_id] == aspects.ALWAYS, node_id


def test_annotating_the_end_is_inherited_but_the_cap_holds():
    """The same spine once the ends are annotated too.

    | node    | declared   | gate                      |
    |---------|------------|---------------------------|
    | publish | `text`     | `{text}`                  |
    | compose | —          | `{text}`                  |
    | native  | —          | `{text}`                  |
    | vlm     | `vlm-text` | `{vlm-text}` — unchanged  |
    | extract | —          | `{text, vlm-text}`        |

    Both halves in one assertion set: inheritance reaches `native` through two
    unannotated hops, and the cap keeps `vlm` out of it.
    """
    nodes, edges = _graph(
        [("extract", "x.extract", None), ("router", "x.router", None),
         ("native", "x.native", None), ("vlm", "x.vlm", ["vlm-text"]),
         ("compose", "text.compose", None), ("publish", "x.publish", ["text"])],
        _SPINE_EDGES)
    gate = aspects.gates(nodes, edges)

    assert gate["publish"] == frozenset({"text"})
    assert gate["compose"] == frozenset({"text"})
    assert gate["native"] == frozenset({"text"})
    assert gate["vlm"] == frozenset({"vlm-text"})
    # Above the fork the two arms' gates meet.
    assert gate["router"] == frozenset({"text", "vlm-text"})
    assert gate["extract"] == frozenset({"text", "vlm-text"})


def test_a_branch_inherits_from_its_end_alone():
    """The crop branch: annotate the publish, the whole branch follows.

    This is the case that makes "annotate the ends" worth having — nobody has
    to name `figures` on the gate, the cutter and the describer.
    """
    nodes, edges = _graph(
        [("extract", "x.extract", None), ("gate", "x.gate", None),
         ("figures", "x.figures", None), ("describe", "x.describe", None),
         ("publish_fig", "store.item", ["figures"])],
        [("extract", "gate"), ("gate", "figures"),
         ("figures", "describe"), ("describe", "publish_fig")])
    g = aspects.gates(nodes, edges)

    for node_id in ("gate", "figures", "describe", "publish_fig"):
        assert g[node_id] == frozenset({"figures"}), node_id


def test_a_step_feeding_two_branches_inherits_both():
    """`extract` feeds text and crops, so it runs when the file wants either."""
    nodes, edges = _graph(
        [("extract", "x.extract", None),
         ("pub_text", "store.item", ["text"]),
         ("pub_fig", "store.item", ["figures"])],
        [("extract", "pub_text"), ("extract", "pub_fig")])
    g = aspects.gates(nodes, edges)
    assert g["extract"] == frozenset({"text", "figures"})


def test_always_absorbs_in_the_union():
    """A node feeding an always-running consumer runs always — even when a
    SECOND consumer of it is gated.

    Not tidiness: treating ALWAYS as the empty set here would let `extract` be
    gated on `figures` while `compose`, which always runs, starved for want of
    its input.
    """
    nodes, edges = _graph(
        [("extract", "x.extract", None), ("compose", "text.compose", None),
         ("pub_fig", "store.item", ["figures"])],
        [("extract", "compose"), ("extract", "pub_fig")])
    g = aspects.gates(nodes, edges)

    assert g["compose"] == aspects.ALWAYS
    assert g["extract"] == aspects.ALWAYS


def test_a_graph_with_no_annotation_is_always_everywhere():
    """The migration: today's corpus is tomorrow's special case."""
    nodes, edges = _graph(
        [("a", "x.a", None), ("b", "x.b", None), ("c", "x.c", None)],
        [("a", "b"), ("b", "c")])
    g = aspects.gates(nodes, edges)
    assert set(g.values()) == {aspects.ALWAYS}


def test_an_empty_declaration_is_not_no_aspects():
    """`[]` and `{}` mean "nobody said", which reads as ALWAYS — the opposite
    of "runs for nothing". A node that ran for nothing would be a step the
    canvas draws and the scheduler never picks, with nothing saying why."""
    for empty in (None, [], {}, ""):
        nodes, edges = _graph([("a", "x.a", empty)], [])
        assert aspects.gates(nodes, edges)["a"] == aspects.ALWAYS, repr(empty)


def test_a_cycle_does_not_raise():
    """`gates` runs inside the scheduler's tick. One unpublishable draft must
    not stop the loop that would have scheduled every other pipeline, so a
    cycle falls back to ALWAYS — computing too much, never too little.
    `graph.topo_order` is the strict reading and belongs in validation."""
    nodes, edges = _graph(
        [("a", "x.a", None), ("b", "x.b", ["z"])],
        [("a", "b"), ("b", "a")])
    g = aspects.gates(nodes, edges)
    assert set(g) == {"a", "b"}
    assert g["a"] in (aspects.ALWAYS, frozenset({"z"}))


def test_wants_is_an_or_and_always_is_open():
    """The intersection is a union question: any one granted aspect opens the
    gate. Conjunction is deliberately not offered — it would break the
    monotonicity that lets a finished run reopen."""
    assert aspects.wants(aspects.ALWAYS, [])
    assert aspects.wants(frozenset({"a", "b"}), ["b"])
    assert aspects.wants(frozenset({"a", "b"}), ["b", "z"])
    assert not aspects.wants(frozenset({"a", "b"}), ["z"])
    # An empty gate is not ALWAYS: nothing grants it, so nothing opens it.
    assert not aspects.wants(frozenset(), ["a"])


def test_granting_only_adds_work():
    """Monotonicity, said as a property: a superset of granted aspects opens a
    superset of gates. This is the licence for dynamic analysis — a grant can
    never invalidate what is already computed."""
    nodes, edges = _graph(
        [("a", "x.a", ["p"]), ("b", "x.b", ["q"]), ("c", "x.c", None)],
        [("a", "c"), ("b", "c")])
    g = aspects.gates(nodes, edges)
    small, large = ["p"], ["p", "q"]
    for node_id, gate in g.items():
        if aspects.wants(gate, small):
            assert aspects.wants(gate, large), node_id


# --- The channel form, and why the vector NARROWS -----------------------------

def test_a_bare_list_is_the_base_channel():
    assert aspects.normalise(["figures"]) == {aspects.BASE: frozenset({"figures"})}


def test_the_vector_channel_narrows_rather_than_gating_on_its_own():
    """A publish declaring both channels: the node's own gate is the union, so
    upstream inherits ONE answer, and the vector channel is asked separately."""
    node = {"node_id": "pub", "kind": "store.item",
            "aspects": {"text": ["text"], "vector": ["semantic-search"]}}
    assert aspects.channel_gate(node, aspects.BASE) == frozenset({"text"})
    assert aspects.channel_gate(node, "vector") == frozenset({"semantic-search"})

    nodes, edges = _graph([("up", "x.up", None)], [])
    nodes = [{"node_id": "up", "kind": "x.up", "aspects": None}, node]
    edges = [{"from_node": "up", "to_node": "pub"}]
    g = aspects.gates(nodes, edges)
    assert g["pub"] == frozenset({"text", "semantic-search"})
    assert g["up"] == frozenset({"text", "semantic-search"})


def test_an_undeclared_vector_channel_follows_the_text():
    """Today's behaviour: a graph embeds what it publishes. Nobody has to say
    so, and a graph written before aspects existed keeps embedding."""
    node = {"node_id": "pub", "kind": "store.item", "aspects": ["text"]}
    assert aspects.channel_gate(node, "vector") == frozenset({"text"})

    plain = {"node_id": "pub", "kind": "store.item", "aspects": None}
    assert aspects.channel_gate(plain, "vector") == aspects.ALWAYS


def test_the_catalog_is_derived_from_what_the_nodes_name():
    """No table, no CRUD: an aspect exists because a node declares it."""
    nodes, _ = _graph(
        [("a", "x.a", ["text"]), ("b", "x.b", None),
         ("c", "store.item", {"text": ["text"], "vector": ["semantic-search"]})],
        [])
    assert aspects.catalog(nodes) == frozenset({"text", "semantic-search"})


# --- Kind, then instance ------------------------------------------------------

class _Kind:
    """Enough of a NodeType for `declared_of` — the real catalogue is not the
    subject here, the precedence between the two levels is."""
    def __init__(self, aspects=()):
        self.aspects = aspects


def test_the_kind_carries_the_default():
    """A plugin declares `aspects` on its kind through the manifest, and a node
    of that kind inherits it without anybody annotating the instance."""
    node = {"node_id": "t", "kind": "pdf:transcribe"}
    assert aspects.declared_of(node, _Kind(("vlm-text",))) == {
        aspects.BASE: frozenset({"vlm-text"})}


def test_the_instance_overrides_the_kind():
    """`store.item` is generic: two instances in one graph serve different
    aspects, so the node has the last word."""
    node = {"node_id": "p", "kind": "store.item", "aspects": ["figures"]}
    assert aspects.declared_of(node, _Kind(("text",))) == {
        aspects.BASE: frozenset({"figures"})}


def test_a_kind_that_says_nothing_leaves_the_node_always():
    """An empty `NodeType.aspects` is "the kind does not say" — which is every
    built-in kind today, and why no existing graph changes behaviour."""
    node = {"node_id": "n", "kind": "text.compose"}
    assert aspects.declared_of(node, _Kind(())) == {}
