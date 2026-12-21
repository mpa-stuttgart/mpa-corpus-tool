"""Annotating a node must not re-key a single stored row.

The most expensive mistake available in this design, and it is one line deep:
`graph.step_key` hashes the kind, the output-affecting params and the
predecessors. Put an aspect in there and the first person who annotates anything
re-keys the ENTIRE corpus — every reading, every vector, every extracted field
becomes work to do again, for a change that alters no output.

It is also wrong on the merits. An aspect says WHETHER a step is computed for a
file; it says nothing about what comes out when it is. Two files, one annotated
and one not, get byte-identical results from the same step.

Where it does belong is `runs.graph_key`, which is the fingerprint of what a
graph COMPUTES rather than of what one step produces — the same place the ports
sit, for the same reason. So annotating makes the draft a new version and the
runs page offers to start it, and starting it recomputes nothing, because every
step key is where it was.

`test_step_contract.py` freezes the fingerprints of every node kind and would
catch the regression across the board; this file says WHY in one place, and
covers the `graph_key` half that a frozen-constant test cannot.
"""
from __future__ import annotations

from mpa_corpus import graph as pipelines, runs as run_ledger


_NODES = [
    {"node_id": "source", "kind": "source.documents", "params": {}},
    {"node_id": "compose", "kind": "text.compose", "params": {}},
    {"node_id": "publish", "kind": "store.item", "params": {"embed": False}},
]
_EDGES = [
    {"from_node": "source", "to_node": "compose", "to_port": "text"},
    {"from_node": "compose", "to_node": "publish", "to_port": "text"},
]


def _annotated(**by_node):
    return [dict(n, aspects=by_node.get(n["node_id"])) for n in _NODES]


def test_annotating_moves_no_step_key():
    """The load-bearing assertion of the whole feature."""
    plain = pipelines.compute_keys(_NODES, _EDGES)
    annotated = pipelines.compute_keys(
        _annotated(publish=["text"], compose=["vlm-text"]), _EDGES)
    assert plain == annotated


def test_a_channel_keyed_declaration_moves_no_step_key():
    """The keyed form is the one `store.item` needs for its vector half, and it
    is the most tempting thing to route through `params` — where it WOULD move
    the key, because `embed` does."""
    plain = pipelines.compute_keys(_NODES, _EDGES)
    keyed = pipelines.compute_keys(
        _annotated(publish={"text": ["text"], "vector": ["semantic-search"]}),
        _EDGES)
    assert plain == keyed


def test_annotating_does_move_the_graph_key():
    """The other half: the draft really is a different version, so the runs page
    has something to offer. Cheap, because no step key moved."""
    plain = _NODES
    annotated = _annotated(publish=["text"])
    for nodes in (plain, annotated):
        keys = pipelines.compute_keys(nodes, _EDGES)
        for n in nodes:
            n["step_key"] = keys[n["node_id"]]
    assert (run_ledger.graph_key(plain, _EDGES)
            != run_ledger.graph_key(annotated, _EDGES))


def test_two_spellings_of_one_declaration_are_one_version():
    """A bare list and a base-channel map say the same thing. If they hashed
    differently, saving the same graph through two code paths would ask to be
    started again for nothing."""
    keys = pipelines.compute_keys(_NODES, _EDGES)
    def with_keys(nodes):
        return [dict(n, step_key=keys[n["node_id"]]) for n in nodes]
    bare = with_keys(_annotated(publish=["text"]))
    mapped = with_keys(_annotated(publish={"text": ["text"]}))
    assert (run_ledger.graph_key(bare, _EDGES)
            == run_ledger.graph_key(mapped, _EDGES))


def test_reordering_a_declaration_is_not_a_new_version():
    """Sets, not lists. An editor that writes the chips back in click order
    must not make the draft look changed."""
    keys = pipelines.compute_keys(_NODES, _EDGES)
    def with_keys(nodes):
        return [dict(n, step_key=keys[n["node_id"]]) for n in nodes]
    one = with_keys(_annotated(publish=["text", "figures"]))
    other = with_keys(_annotated(publish=["figures", "text"]))
    assert (run_ledger.graph_key(one, _EDGES)
            == run_ledger.graph_key(other, _EDGES))


def test_an_annotation_survives_a_save(db):
    """Stored and read back in the shape the gate algebra wants, with NULL kept
    distinct from the empty list — "the kind decides" against "nothing"."""
    conn = db.connect()
    created = pipelines.create(
        conn, "Test", _annotated(publish=["text"], compose=[]), _EDGES)
    loaded = pipelines.get_pipeline(conn, created["id"])
    by_id = {n["node_id"]: n for n in loaded["nodes"]}
    assert by_id["publish"]["aspects"] == ["text"]
    assert by_id["compose"]["aspects"] is None
    assert by_id["source"]["aspects"] is None
    conn.close()


def test_a_channel_map_survives_a_save(db):
    conn = db.connect()
    created = pipelines.create(
        conn, "Test",
        _annotated(publish={"text": ["text"], "vector": ["semantic-search"]}),
        _EDGES)
    loaded = pipelines.get_pipeline(conn, created["id"])
    by_id = {n["node_id"]: n for n in loaded["nodes"]}
    assert by_id["publish"]["aspects"] == {"text": ["text"],
                                          "vector": ["semantic-search"]}
    conn.close()
