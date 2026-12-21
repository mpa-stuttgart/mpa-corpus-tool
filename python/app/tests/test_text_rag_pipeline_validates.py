"""The Text-RAG seed draws a graph this tool can run, and its passages reach
the retrieval as a channel that lands on the page.

`tools/seed_text_rag_pipeline.py` is the textbook method (2026-09-28): what is
checked here is that its graph validates against the two first-party plugins'
real manifests, that a started run pins a passage vector channel and no page
vector, that the reranker rides on the pipeline row, that the caption prompt
names only placeholders the describe step fills, that a dense hit on a passage
is reported at its page, and that the methods overview counts the passage
channel under its own name.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from mpa_corpus import content, plugins, projection, runs
from mpa_corpus import graph as pipelines
from mpa_corpus import nodes as node_types
from backend.data import configs, embeddings, methods

pytestmark = pytest.mark.usefixtures("db")


@pytest.fixture()
def real_plugins():
    """The two first-party plugins as they ship — the seed names their steps
    (`pdf:layout_route`, `pdf:blocks_vlm`, `pdf:searchable`, …), and the
    stand-in the suite runs with does not carry all of them. Reset by the
    suite's own teardown."""
    from mpa_image_plugin import plugin as image_plugin
    from mpa_pdf_plugin import plugin as pdf_plugin

    plugins.reset()
    content.reset()
    for plugin in (pdf_plugin, image_plugin):
        plugins.enable(plugins.parse(plugin.manifest()))
    yield


@pytest.fixture()
def seed():
    path = Path(__file__).resolve().parents[3] / "tools" / "seed_text_rag_pipeline.py"
    spec = importlib.util.spec_from_file_location("seed_text_rag_pipeline", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def conn(db):
    c = db.connect()
    yield c
    c.close()


def _by_id(nodes):
    return {n["node_id"]: n for n in nodes}


def test_the_graph_validates_with_the_real_plugins(real_plugins, seed):
    nodes, edges = seed.build()
    assert pipelines.validate(nodes, edges) == []
    codes = {w["code"] for w in pipelines.warnings(nodes, edges)}
    assert "unread_vectors" not in codes
    assert "port_unwired" not in codes
    by_id = _by_id(nodes)
    # Pages published without a vector; passages and figures with one.
    assert by_id["project_page"]["params"]["embed"] is False
    assert by_id["project_passage"]["params"]["embed"] is True
    assert by_id["project_figure"]["params"]["embed"] is True
    assert by_id["chunk_page"]["kind"] == "text.chunk"
    # The scan route reads with Tesseract at every level, with PaddleOCR-VL
    # from standard up for what Tesseract read weakly, and makes the
    # searchable copy at every level (2026-11-03).
    assert by_id["ocr_text"]["kind"] == "pdf:blocks_ocr"
    assert by_id["ocr_text"]["aspects"] == ["minimal", "minimal-plus", "standard", "full"]
    assert by_id["ocr_page"]["kind"] == "pdf:blocks_vlm"
    assert by_id["ocr_page"]["params"] == {"model": "paddleocr-vl",
                                           "engine": "full"}
    assert by_id["ocr_page"]["aspects"] == ["standard", "full"]
    assert by_id["ocr_pdf"]["kind"] == "pdf:searchable"
    assert pipelines.vision_at(nodes, edges) == []
    # Every model is a CLI parameter with the researched default.
    assert by_id["project_passage"]["params"]["model"] == "qwen3-embedding:8b-fp16"
    assert by_id["caption_figure"]["params"]["model"] == "qwen3-vl:8b"
    assert by_id["meta_page"]["params"]["model"] == "qwen3.8-27b-int4"
    # The image plugin gets the same caption, and the router names both.
    assert by_id["kind"]["kind"] == "route.file"
    assert {r["id"] for r in by_id["kind"]["params"]["rules"]} == {"pdf", "image"}
    assert by_id["divide_picture"]["kind"] == "image:extract"
    assert by_id["caption_picture"]["params"]["prompt"] == seed.CAPTION_PROMPT


def test_the_caption_prompt_names_only_placeholders_the_step_fills(seed):
    spec = node_types.get("vision.describe").params["prompt"]
    assert pipelines._prompt_problems("caption", "prompt", seed.CAPTION_PROMPT,
                                      spec) == []
    assert "{context}" in seed.CAPTION_PROMPT
    assert "erfinde nichts" in seed.CAPTION_PROMPT
    assert seed.CAPTION_MAX_TOKENS == 150


def test_a_started_run_pins_a_passage_channel_and_the_reranker(real_plugins, seed, conn):
    nodes, edges = seed.build()
    p = pipelines.create(conn, seed.NAME, nodes, edges, "hybrid",
                         seed.DESCRIPTION,
                         retrieval_params=seed.retrieval_params())
    run = runs.start(conn, p)
    state = configs.resolve_data_state(conn, run_id=run["id"])
    assert state["run_id"] == run["id"]
    assert state["retrieval"] == "hybrid"
    assert state["retrieval_params"] == {"reranker_model": "qwen3-reranker-8b",
                                         "rerank_candidates": 30}
    by_type = {c["item_type"]: c for c in state["vector_channels"]}
    assert content.PASSAGE in by_type
    assert "pdf/figure" in by_type
    assert "image/picture" in by_type
    assert content.PAGE not in by_type, "pages carry no vector in this method"
    keys = _by_id(p["nodes"])
    assert by_type[content.PASSAGE]["vector_step"] == keys["project_passage"]["step_key"]
    assert by_type[content.PASSAGE]["source_step"] == keys["chunk_page"]["step_key"]
    # The query is embedded with the passages' model, not the catalogue's
    # default off the text-only page projection.
    assert state["embed_model"] == seed.EMBED_MODEL
    assert seed.RERANKER_MODEL in pipelines.models_in_use(conn)


def test_the_document_carries_the_prose_and_the_graph(real_plugins, seed, conn):
    import export_pipeline

    nodes, edges = seed.build()
    p = pipelines.create(conn, seed.NAME, nodes, edges, "hybrid",
                         seed.DESCRIPTION,
                         retrieval_params=seed.retrieval_params())
    text = seed.document(p)
    assert text.startswith("# Pipeline „Text-RAG\"")
    assert "## Das Verfahren" in text
    assert text.index("## Das Verfahren") < text.index("## Import")
    assert "Passagen tragen die Vektoren" in text
    doc = export_pipeline.parse_markdown(text)
    assert doc["name"] == seed.NAME
    assert doc["retrieval"] == "hybrid"
    assert doc["retrieval_params"]["reranker_model"] == "qwen3-reranker-8b"
    assert {n["node_id"] for n in doc["nodes"]} == {n["node_id"] for n in nodes}


def _report(conn):
    conn.execute("INSERT INTO projects (id, name, created_at, updated_at)"
                 " VALUES (1, 'P', 'x', 'x')")
    conn.execute(
        "INSERT INTO files (id, project_id, name, path_in_project, filename,"
        " content_type, storage_plugin, storage_ref, content_version)"
        " VALUES (1, 1, 'b.pdf', 'b.pdf', 'b.pdf', 'application/pdf',"
        " 'builtin', 'b.pdf', 1)")
    conn.execute(
        "INSERT INTO items (id, file_id, file_version, type, ordinal, locator)"
        " VALUES (7, 1, 1, ?, 11, '{\"page_no\": 12}')", (content.PAGE,))
    projection.put_item_text(conn, content.PAGE, 7, 1, "Ganzer Seitentext.",
                             ordinal=11, locator={"page_no": 12},
                             file_version=1)
    conn.execute(
        "INSERT INTO items (id, file_id, file_version, type, parent_id,"
        " ordinal, locator, step_key) VALUES (90, 1, 1, ?, 7, 0,"
        " '{\"index\": 1}', 'chunk')", (content.PASSAGE,))
    projection.put_item_text(conn, content.PASSAGE, 90, 1,
                             "Die Streuung blieb unter fünf Prozent.",
                             ordinal=0, locator={"index": 1}, file_version=1,
                             label="Bericht b, S. 12")
    conn.commit()


def test_a_passage_hit_is_reported_at_its_page(conn):
    _report(conn)
    at = embeddings._at_passage(
        conn, {"item_type": content.PASSAGE, "item_id": 90,
               "snippet": "Die Streuung blieb unter fünf Prozent.", "score": 0.8})
    assert (at["item_type"], at["item_id"]) == (content.PAGE, 7)
    assert at["locator"] == {"page_no": 12}
    assert at["snippet"] == "Die Streuung blieb unter fünf Prozent."
    assert at["score"] == 0.8


def test_the_passage_channel_is_an_arm_and_a_crop_still_is_not(conn, monkeypatch):
    monkeypatch.setattr(embeddings, "_load_matrix",
                        lambda *a, **k: ([1], [1], object()))
    arms = dict(embeddings._passage_arms(
        conn, "q", limit=5, filters=None, model="m",
        channels_declared=[
            {"item_type": content.PAGE, "vector_step": "v", "source_step": "s"},
            {"item_type": content.PASSAGE, "vector_step": "vp",
             "source_step": "chunk"},
            {"item_type": content.EVIDENCE, "vector_step": "ve",
             "source_step": "assemble"},
            {"item_type": "pdf/figure", "vector_step": "vf",
             "source_step": "detect"},
        ],
        visual_model=None))
    assert f"items:{content.PASSAGE}" in arms
    assert f"items:{content.EVIDENCE}" in arms
    assert f"items:{content.PAGE}" in arms
    assert "items:pdf/figure" not in arms


def test_the_methods_overview_counts_the_passage_channel(real_plugins, seed, conn):
    nodes, edges = seed.build()
    p = pipelines.create(conn, seed.NAME, nodes, edges, "hybrid",
                         seed.DESCRIPTION,
                         retrieval_params=seed.retrieval_params())
    run = runs.start(conn, p)
    methods.reset_cache()
    overview = methods.compute(conn)
    entry = next(r for r in overview["runs"] if r["run_id"] == run["id"])
    channels = {c["node_id"]: c for c in entry["channels"]}
    passage = channels["project_passage"]
    assert passage["embed"] is True
    assert passage["item_type"] == content.PASSAGE
    assert passage["unit"] == content.PASSAGE, "counted per passage, so the missing vectors are a number"
    assert passage["sources"] and passage["sources"][0]["kind"] == "text.chunk"
    assert channels["project_page"]["embed"] is False
    assert entry["retrieval"]["reranker_model"] == "qwen3-reranker-8b"
    assert entry["retrieval"]["rerank_candidates"] == 30
    # The overview's channel label comes from the registry, so the tab reads
    # "Passagen" without a catalogue key of its own (`MethodsView.typeName`).
    names = {t["id"]: t["name_plural"] for t in overview["content_types"]}
    assert names[content.PASSAGE] == {"de": "Passagen", "en-US": "passages"}
