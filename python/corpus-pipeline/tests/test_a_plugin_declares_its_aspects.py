"""A plugin says what its step is FOR, and the host gates on the answer.

The measure every core/plugin boundary here is held to: could a third party do
this? An aspect a plugin cannot declare would mean the whole mechanism only ever
worked for steps the engine ships — and the engine ships almost none of the
expensive ones any more, since the PDF work left (2026-08-25).

Two halves, deliberately not one:

* `aspects` on `plugin.node(...)` travels in the MANIFEST, because what a step
  is for is a property of its code and moves with its version. Asked live it
  could not be answered while the plugin restarts, and a graph has to be
  fingerprintable, drawable and schedulable then (`graph._origin_of`).
* `@plugin.readiness` stays live, because it reports about an INSTALLATION.

`requires` and `aspects` are next to each other in the signature and are the two
questions this project keeps insisting are different: the machine, and the work.
"""
from __future__ import annotations

import pytest

from mpa_corpus import (aspects, content, graph as pipelines, nodes as
                        node_types, plugins, work)
from mpa_corpus.testing import seed_document


def _manifest(node_aspects, kind="transcribe"):
    """A plugin that divides reports and transcribes their pages — the two nodes
    the real one has around this question. Only the second declares aspects: the
    divider is what the cheap arm needs too, and capping it would switch off the
    baseline text along with the expensive reading."""
    entry = {"kind": kind, "name": {"de": "Transkribieren", "en-US": "Transcribe"},
             "input_type": content.PAGE, "text": True}
    if node_aspects is not None:
        entry["aspects"] = node_aspects
    divider = {"kind": "extract", "name": {"de": "Teilen", "en-US": "Divide"},
               "input_type": content.FILE, "output_type": content.PAGE,
               "text": True}
    return plugins.parse({
        "id": "pdf", "contract": "1.0", "version": "2026-09-13.1",
        "name": {"de": "PDF", "en-US": "PDF"},
        "presentation": {"file_types": [
            {"content_type": "application/pdf", "extensions": [".pdf"],
             "subdivides": content.PAGE}]},
        "analysis": {"nodes": [divider, entry]},
    })


@pytest.fixture
def plugin_with(request):
    """A plugin whose one node declares the aspects the test asks for."""
    declared = request.param
    plugins.reset()
    content.reset()
    manifest = _manifest(declared)
    plugins.enable(manifest)
    try:
        yield manifest
    finally:
        plugins.reset()
        content.reset()


@pytest.mark.parametrize("plugin_with", [["vlm-text"]], indirect=True)
def test_the_declared_aspect_is_namespaced(plugin_with):
    """`vlm-text` from the plugin becomes `pdf/vlm-text` here, so two plugins
    may both have an opinion called `figures` and neither answers for the other.
    The same rule `capability_id` applies to what a step needs installed."""
    nt = node_types.get("pdf:transcribe")
    assert nt.aspects == ("pdf/vlm-text",)


@pytest.mark.parametrize("plugin_with", [None], indirect=True)
def test_a_plugin_that_says_nothing_runs_always(plugin_with):
    """Backward compatibility for every manifest already deployed: no `aspects`
    key means the field is absent, which reads as ALWAYS and not as "never"."""
    nt = node_types.get("pdf:transcribe")
    assert nt.aspects == ()
    node = {"node_id": "t", "kind": "pdf:transcribe"}
    assert aspects.declared_of(node, nt) == {}
    assert aspects.gates([node], []) == {"t": aspects.ALWAYS}


@pytest.mark.parametrize("plugin_with", [["vlm-text"]], indirect=True)
def test_the_kind_s_declaration_gates_a_real_derivation(plugin_with, db):
    """Nobody annotated the node in the graph — the KIND carried it, and the
    scheduler's derivation is narrowed by it all the same."""
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=3, name="A.pdf")
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "t", "kind": "pdf:transcribe", "params": {}},
    ]
    edges = [{"from_node": "source", "to_node": "divide", "to_port": "in"},
             {"from_node": "divide", "to_node": "t", "to_port": "in"}]
    created = pipelines.create(conn, "Test", nodes, edges)
    pipeline = pipelines.get_pipeline(conn, created["id"])
    node = next(n for n in pipeline["nodes"] if n["node_id"] == "t")

    assert node["aspects"] is None            # nothing written on the instance
    assert work.scope_total(conn, pipeline, node) == 0

    conn.execute("UPDATE files SET aspects = ? WHERE id = 1",
                 ('["pdf/vlm-text"]',))
    aspects.resolve_file(conn, 1)
    conn.commit()
    assert work.scope_total(conn, pipeline, node) == 3
    conn.close()


@pytest.mark.parametrize("plugin_with", [["vlm-text"]], indirect=True)
def test_the_instance_overrides_the_kind(plugin_with, db):
    """A deployment may disagree with a plugin about what its step is for —
    the node wins, the way it already does for params."""
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=2, name="A.pdf")
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "t", "kind": "pdf:transcribe", "params": {},
         "aspects": ["house-text"]},
    ]
    edges = [{"from_node": "source", "to_node": "divide", "to_port": "in"},
             {"from_node": "divide", "to_node": "t", "to_port": "in"}]
    created = pipelines.create(conn, "Test", nodes, edges)
    pipeline = pipelines.get_pipeline(conn, created["id"])
    node = next(n for n in pipeline["nodes"] if n["node_id"] == "t")

    conn.execute("UPDATE files SET aspects = ? WHERE id = 1",
                 ('["pdf/vlm-text"]',))
    aspects.resolve_file(conn, 1)
    conn.commit()
    # The kind's aspect no longer opens it: the instance said something else.
    assert work.scope_total(conn, pipeline, node) == 0

    conn.execute("UPDATE files SET aspects = ? WHERE id = 1",
                 ('["house-text"]',))
    aspects.resolve_file(conn, 1)
    conn.commit()
    assert work.scope_total(conn, pipeline, node) == 2
    conn.close()


@pytest.mark.parametrize("plugin_with", [["vlm-text"]], indirect=True)
def test_the_catalog_finds_a_contributed_aspect(plugin_with):
    """The registry is derived, so a plugin's aspect appears in it without the
    core ever learning the name."""
    node = {"node_id": "t", "kind": "pdf:transcribe"}
    assert aspects.catalog([node]) == frozenset({"pdf/vlm-text"})
