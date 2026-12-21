"""An existing pipeline's file router learns the file types claimed since it
was seeded (`tools/route_claimed_file_types.py`, 2026-10-28).

The seed writes the media types it knows into the router's rules; a `.ppt`
claimed later would go to `other` in every pipeline seeded before. The tool
adds the missing types on the port that already routes their part type, and
says which steps that recomputes: the branch that gains, and what hangs off
`other`.
"""
from __future__ import annotations

import pytest

from mpa_corpus import graph as pipelines
from mpa_corpus import plugins
from tools import route_claimed_file_types as tool

PPT = "application/vnd.ms-powerpoint"
XLS = "application/vnd.ms-excel"


@pytest.fixture()
def real_plugins():
    from mpa_image_plugin import plugin as image_plugin
    from mpa_office_plugin import plugin as office_plugin
    from mpa_pdf_plugin import plugin as pdf_plugin

    plugins.reset()
    for plugin in (pdf_plugin, image_plugin, office_plugin):
        plugins.enable(plugins.parse(plugin.manifest()))
    yield
    plugins.reset()


def _seeded():
    return pipelines._seed_graph("vlm", "llm", "embed")


def _router(graph_nodes):
    return next(n for n in graph_nodes if n["kind"] == tool.ROUTER)


def _as_before(graph_nodes):
    """The seed as it was before `.ppt` and `.xls` were claimed."""
    router = _router(graph_nodes)
    router["params"]["rules"] = [r for r in router["params"]["rules"]
                                 if r["value"] not in (PPT, XLS)]
    return graph_nodes


def _port_of(router, media):
    return next(r["id"] for r in router["params"]["rules"] if r["value"] == media)


def test_a_fresh_seed_routes_every_claimed_type_already(real_plugins):
    graph_nodes, _ = _seeded()
    assert tool.extend(graph_nodes)[1] == {}


def test_an_old_router_learns_the_new_types_on_their_parts_port(real_plugins):
    graph_nodes, edges = _seeded()
    old = _as_before(graph_nodes)
    pptx_port = next(r["id"] for r in _router(old)["params"]["rules"]
                     if plugins.subdivides(r["value"]) == "office/slide")
    new, added = tool.extend(old)
    router = _router(new)
    assert sorted(m for _, m in added[router["node_id"]]) == [XLS, PPT]
    assert _port_of(router, PPT) == pptx_port
    assert plugins.subdivides(next(r["value"] for r in router["params"]["rules"]
                                   if r["id"] == _port_of(router, XLS))) == "office/sheet"
    # Nothing else moved, and the old graph is untouched.
    assert len(router["params"]["rules"]) == len(_router(old)["params"]["rules"]) + 2
    assert PPT not in {r["value"] for r in _router(old)["params"]["rules"]}
    assert pipelines.validate(new, edges) == []


def test_one_router_over_every_kind_recomputes_only_the_branches_that_gain(real_plugins):
    """The seed's single router: teaching it `.ppt` and `.xls` re-keys the
    slide and sheet branches and leaves the PDF branch alone, because a step
    is keyed by the outcome it hangs off (`file_routes.port_key`)."""
    graph_nodes, edges = _seeded()
    old = _as_before(graph_nodes)
    new, added = tool.extend(old)
    rekeyed, collateral = tool.cost(old, new, edges, added)
    kinds = {n["node_id"]: n["kind"] for n in new}
    assert any(kinds[n] == "office:slides" for n in rekeyed)
    assert any(kinds[n] == "office:sheets" for n in rekeyed)
    assert not any(kinds[n].startswith(("pdf:", "image:", "office:sections"))
                   for n in rekeyed)
    assert collateral == set()


def test_a_router_that_does_not_route_a_part_gains_nothing(real_plugins):
    router = {"node_id": "kind", "kind": tool.ROUTER, "params": {"rules": [
        {"id": "pdf", "field": "content_type", "op": "==",
         "value": "application/pdf"}]}}
    assert tool.extend([router])[1] == {}
