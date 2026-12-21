"""Copying a graph with its models swapped (`tools/clone_pipeline_models.py`).

The comparison run: the same steps over the same corpus, read by another model
and embedded by another embedder, both readable side by side. What has to hold
is that the copy changes exactly the parameters it says it changed — a swap
that misses one leaves the copy analysing with the old model under a name that
promises the new one, and nothing downstream would report it.
"""
from __future__ import annotations

from tools.clone_pipeline_models import rewrite


def _nodes():
    """A slice of the standard graph: two model steps, one of them a PLUGIN's,
    two projections and a step with no model at all."""
    return [
        {"node_id": "divide_page", "kind": "pdf:extract", "params": {}},
        {"node_id": "transcribe_page", "kind": "pdf:transcribe",
         "params": {"model": "qwen3.6:35b-a3b"}},
        {"node_id": "describe_figure", "kind": "vision.describe",
         "params": {"model": "qwen3.6:35b-a3b"}},
        {"node_id": "meta_page", "kind": "llm.extract",
         "params": {"model": "qwen3.8-unsloth:27b-q8_0"}},
        {"node_id": "project_page", "kind": "store.item",
         "params": {"model": "qwen3-embedding:4b"}},
        {"node_id": "project_figure", "kind": "store.item", "params": {}},
    ]


def test_a_value_swap_reaches_a_plugins_step_too():
    """By VALUE and not by node kind: `pdf:transcribe` is the PDF plugin's, and
    "everywhere we used 3.6" has to include it without this tool knowing the
    kind exists."""
    nodes, changes = rewrite(_nodes(),
                             {"qwen3.6:35b-a3b": "qwen3.8-unsloth:27b-q8_0"},
                             None)
    swapped = {c["node"] for c in changes if c["why"] == "swap"}
    assert swapped == {"transcribe_page", "describe_figure"}
    by_id = {n["node_id"]: n for n in nodes}
    assert by_id["transcribe_page"]["params"]["model"] == "qwen3.8-unsloth:27b-q8_0"
    assert by_id["describe_figure"]["params"]["model"] == "qwen3.8-unsloth:27b-q8_0"
    # Untouched: it was already the target model, and a step with no model has
    # nothing to say here.
    assert by_id["meta_page"]["params"]["model"] == "qwen3.8-unsloth:27b-q8_0"
    assert by_id["divide_page"]["params"] == {}


def test_the_embedder_is_set_by_slot_including_the_one_left_on_its_default():
    """A projection whose model was never written out still embeds with one.
    Skipping it would leave the copy embedding half its corpus with the old
    model — and the vectors would be in a different space than the query."""
    nodes, changes = rewrite(_nodes(), {}, "nemotron-3-embed:8b")
    embedded = {c["node"] for c in changes if c["why"] == "embed"}
    assert embedded == {"project_page", "project_figure"}
    by_id = {n["node_id"]: n for n in nodes}
    assert by_id["project_page"]["params"]["model"] == "nemotron-3-embed:8b"
    assert by_id["project_figure"]["params"]["model"] == "nemotron-3-embed:8b"
    # The default it replaced is named, so the operator sees what moved.
    was = next(c["from"] for c in changes if c["node"] == "project_figure")
    assert was == "qwen3-embedding:4b"
    # An analysis model is not an embedder — the slot decides, not the value.
    assert by_id["describe_figure"]["params"]["model"] == "qwen3.6:35b-a3b"


def test_setting_the_embedder_it_already_has_is_not_a_change():
    """Compared against the EFFECTIVE value, so a slot left on its default and
    one written out with the same name both count as unchanged. Otherwise the
    tool reports work it did not do — and the copy would be a second pipeline
    recomputing the first one's answers under new keys, at full GPU price."""
    nodes, changes = rewrite(_nodes(), {}, "qwen3-embedding:4b")
    assert changes == []
    by_id = {n["node_id"]: n for n in nodes}
    assert by_id["project_page"]["params"]["model"] == "qwen3-embedding:4b"
    # And still implicit where it was implicit: writing the default out would
    # be a diff in the graph with no difference in the fingerprint.
    assert "model" not in by_id["project_figure"]["params"]


def test_the_source_nodes_are_not_written_through():
    """The copy is a copy: the source pipeline keeps computing what it was
    started on, and an in-place edit here would move ITS draft."""
    source = _nodes()
    rewrite(source, {"qwen3.6:35b-a3b": "qwen3.8-unsloth:27b-q8_0"},
            "nemotron-3-embed:8b")
    by_id = {n["node_id"]: n for n in source}
    assert by_id["transcribe_page"]["params"]["model"] == "qwen3.6:35b-a3b"
    assert by_id["project_page"]["params"]["model"] == "qwen3-embedding:4b"


def test_an_unknown_kind_survives_the_copy():
    """A graph may name a step whose plugin is not registered in this process.
    It has no declared slots, so `--embed` passes it by — and it is copied
    through rather than dropped or raised on."""
    nodes, changes = rewrite(
        [{"node_id": "x", "kind": "vendor:whatever",
          "params": {"model": "qwen3.6:35b-a3b"}}],
        {"qwen3.6:35b-a3b": "qwen3.8-unsloth:27b-q8_0"}, "nemotron-3-embed:8b")
    assert len(nodes) == 1
    assert nodes[0]["params"]["model"] == "qwen3.8-unsloth:27b-q8_0"
    assert [c["why"] for c in changes] == ["swap"]
