"""The "Tiefes multimodales RAG" pipeline validates, starts and is a data state.

The seed (`tools/seed_deep_multimodal_pipeline.py`) draws the deep method
against the plugins a deployment has. What has to hold: the graph validates
against the REAL manifests of the PDF and the image plugin (a stand-in that
lacks a kind would pass a graph the deployment refuses), it warns about
nothing that would make a step strand, a run of it resolves as a data state
with every channel the method rests on, both rerankers ride on the pipeline
row, and the document the seed writes carries a graph block that reads back.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, plugins, runs
from mpa_corpus import graph as pipelines
from backend.data import configs
from tools import export_pipeline
from tools import seed_deep_multimodal_pipeline as seed


@pytest.fixture()
def real_plugins():
    """The first-party manifests from their source packages, in place of the
    suite's stand-in — the seed names steps the stand-in does not declare."""
    from mpa_image_plugin import plugin as image_plugin
    from mpa_pdf_plugin import plugin as pdf_plugin

    plugins.reset()
    content.reset()
    plugins.enable(plugins.parse(pdf_plugin.manifest()))
    plugins.enable(plugins.parse(image_plugin.manifest()))
    yield
    plugins.reset()
    content.reset()


def _by_id(nodes):
    return {n["node_id"]: n for n in nodes}


def test_the_graph_validates_against_the_real_catalogue(real_plugins):
    nodes, edges = seed.build()
    assert pipelines.validate(nodes, edges) == []
    by_id = _by_id(nodes)
    # Both kinds of file the deployment divides have a branch, behind the
    # router that keeps a page step away from a photograph.
    assert by_id["kind"]["kind"] == "route.file"
    assert {"divide_page", "divide_picture"} <= set(by_id)
    assert by_id["divide_page"]["kind"] == "pdf:extract"
    assert by_id["divide_picture"]["kind"] == "image:extract"
    # The deep steps carry the deep model and the cap that keeps them off a
    # report nobody ordered the reading for.
    for node_id in ("analyze_page", "describe_figure", "link_page",
                    "describe_picture"):
        assert by_id[node_id]["params"]["model"] == seed.DEEP_MODEL
        assert by_id[node_id]["aspects"] == ["full"]
    assert by_id["analyze_page"]["kind"] == "vision.analyze"
    assert by_id["project_analysis"]["aspects"] == {"text": ["full"],
                                                    "vector": ["full"]}
    # The figure branch follows its reading: a projection at `standard` over
    # a reading that runs at `full` would publish nothing.
    assert by_id["project_figure"]["aspects"] == {"text": ["full"],
                                                  "vector": ["full"]}
    # Text and Tesseract at every level; PaddleOCR-VL, a vision model, only
    # from standard up, for what Tesseract read weakly (2026-11-03).
    assert by_id["ocr_pdf"]["aspects"] == ["minimal", "standard", "full"]
    assert by_id["blocks_ocr"]["aspects"] == ["minimal", "standard", "full"]
    assert by_id["blocks_vlm"]["aspects"] == ["standard", "full"]
    assert pipelines.vision_at(nodes, edges) == []


def test_the_graph_warns_about_nothing_that_strands_a_step(real_plugins):
    nodes, edges = seed.build()
    found = {(w["node_id"], w["code"]) for w in pipelines.warnings(nodes, edges)}
    stranding = {c for c in found if c[1] in (
        "aspect_uncovered", "unread_vectors", "never_projected",
        "port_unwired", "items_unused")}
    assert stranding == set()


def test_the_deep_prompts_use_only_declared_placeholders(real_plugins):
    """A placeholder the runner does not fill kills the step on its first
    item — `validate` refuses it, and this says so for both deep prompts."""
    nodes, edges = seed.build()
    describe = _by_id(nodes)["describe_figure"]
    assert "{kind_label}" in describe["params"]["prompt"]
    assert "{context}" in describe["params"]["prompt"]
    assert "{structure}" in describe["params"]["prompt"]
    assert "kind_examples" not in describe["params"]["prompt"]
    assert pipelines._prompt_problems(
        "describe_figure", "prompt", describe["params"]["prompt"],
        pipelines.node_types.get("vision.describe").params["prompt"]) == []
    analyze = _by_id(nodes)["analyze_page"]
    assert "prompt" not in analyze["params"]     # the catalogue's default
    from mpa_corpus import prompts
    assert pipelines._prompt_problems(
        "analyze_page", "prompt", prompts.DEFAULT_ANALYZE_PROMPT,
        pipelines.node_types.get("vision.analyze").params["prompt"]) == []


def test_it_creates_starts_and_resolves_as_a_data_state(db, real_plugins):
    conn = db.connect()
    try:
        nodes, edges = seed.build()
        pipeline = seed.create_or_update(conn, seed.NAME, nodes, edges,
                                         seed.retrieval_params())
        assert pipeline["name"] == seed.NAME
        assert pipeline["retrieval"] == "hybrid"
        run = runs.start(conn, pipeline)
        assert run["pipeline_id"] == pipeline["id"]
        state = configs.resolve_data_state(conn, run_id=run["id"])
        assert state["run_id"] == run["id"]
        channels = {(c["item_type"], bool(c["vector_step"]),
                     bool(c["visual_step"])) for c in state["vector_channels"]}
        # The analysis channel, the visual channels of pages and crops, the
        # evidence channel and the page vector — the whole of what the
        # method retrieves from.
        assert (content.ANALYSIS, True, False) in channels
        assert (content.PAGE, True, True) in channels
        assert ("pdf/figure", True, True) in channels
        assert ("image/picture", True, True) in channels
        assert (content.EVIDENCE, True, False) in channels
        assert state["retrieval_params"] == {
            "reranker_model": "qwen3-reranker-8b", "rerank_candidates": 30,
            "vl_reranker_model": "qwen3-vl-reranker-8b"}
        assert state["visual_model"] == seed.VISUAL_MODEL
        assert state["embed_model"] == seed.EMBED_MODEL
        assert state["meta_model"] == seed.META_MODEL
        assert state["describe_step"]
        assert pipelines.models_in_use(conn) >= {
            seed.DEEP_MODEL, seed.META_MODEL, seed.EMBED_MODEL,
            seed.VISUAL_MODEL, seed.STRUCTURE_MODEL, seed.RERANKER_MODEL,
            seed.VL_RERANKER_MODEL}
        # Seeding again under the same name replaces the draft, never a
        # second pipeline.
        again = seed.create_or_update(conn, seed.NAME, nodes, edges,
                                      seed.retrieval_params())
        assert again["id"] == pipeline["id"]
    finally:
        conn.close()


def test_the_document_carries_a_graph_block_that_reads_back(db, real_plugins):
    conn = db.connect()
    try:
        nodes, edges = seed.build()
        pipeline = seed.create_or_update(conn, seed.NAME, nodes, edges,
                                         seed.retrieval_params())
        text = seed.document(pipelines.get_pipeline(conn, pipeline["id"]))
    finally:
        conn.close()
    assert text.startswith(f"# {seed.NAME}")
    for word in (seed.DEEP_MODEL, seed.VL_RERANKER_MODEL, "Tiefenlesung",
                 "qwen38-vision-server", "Bewusst weggelassen",
                 "## Graph (maschinenlesbar)"):
        assert word in text
    doc = export_pipeline.parse_markdown(text)
    assert doc["name"] == seed.NAME
    assert doc["retrieval_params"]["vl_reranker_model"] == seed.VL_RERANKER_MODEL
    assert {n["node_id"] for n in doc["nodes"]} == {n["node_id"] for n in nodes}
    assert len(doc["edges"]) == len(edges)
    # The precedence that makes the model's reading win over Tesseract's
    # travels with the document; without it an import publishes the other.
    ranked = [e for e in doc["edges"] if e.get("precedence")]
    assert [(e["from_node"], e["to_node"], e["precedence"]) for e in ranked] \
        == [("blocks_vlm", "compose_page", 1)]
