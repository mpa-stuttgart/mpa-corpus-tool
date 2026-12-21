"""The Standard pipeline is rebuilt in place into three real levels.

2026-10-13: no second pipeline and no second run beside "Standard" —
the Standard graph itself is rewired, and the next run of the SAME pipeline
carries passages, PaddleOCR blocks, a reranker and, at `full`, the deep page
reading. `tools/rebuild_standard_pipeline.py` does that against the graph an
instance has; this guard runs it against the seeded default (which is what
8040's "Standard" was drawn from) with the real plugin manifests.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, plugins, runs
from mpa_corpus import graph as pipelines
from backend.data import configs
from tools import rebuild_standard_pipeline as rebuild

VLM, META, EMBED = "qwen3.6:35b-a3b", "qwen3.8-unsloth:27b-q8_0", "qwen3-embedding:4b"


@pytest.fixture()
def real_plugins():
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


def _standard():
    nodes, edges = pipelines._seed_graph(VLM, META, EMBED)
    assert pipelines.validate(nodes, edges) == []
    return nodes, edges


def test_the_seeded_standard_is_the_shape_the_rebuild_expects(real_plugins):
    nodes, _ = _standard()
    kinds = {n["kind"] for n in nodes}
    assert {"pdf:extract", "pdf:layout_route", "pdf:transcribe", "text.compose",
            "store.item", "pdf:searchable", "llm.extract", "vision.describe"} <= kinds
    assert "text.chunk" not in kinds and "vision.analyze" not in kinds


def _assert_scans_go_through_tesseract_then_the_vlm(new_nodes, new_edges, by_id):
    # Scans: Tesseract at every level, PaddleOCR-VL for what it read weakly or
    # not at all at standard and full, the VLM transcription gone (2026-11-03).
    assert "pdf:transcribe" not in {n["kind"] for n in new_nodes}
    assert by_id["ocr_text"]["kind"] == "pdf:blocks_ocr"
    assert by_id["ocr_text"]["aspects"] == ["minimal", "minimal-plus", "standard", "full"]
    assert by_id["ocr_page"]["kind"] == "pdf:blocks_vlm"
    assert by_id["ocr_page"]["params"]["model"] == rebuild.OCR_MODEL
    assert by_id["ocr_page"]["aspects"] == ["standard", "full"]
    switch = next(n for n in new_nodes if n["kind"] == "pdf:layout_route")
    wires = {(e["from_node"], e.get("from_port") or "out", e["to_node"],
              e.get("to_port") or "in", e.get("precedence", 0)) for e in new_edges}
    assert (switch["node_id"], "vlm", "ocr_text", "in", 0) in wires
    assert {("ocr_text", "weak", "ocr_page", "in", 0),
            ("ocr_text", "empty", "ocr_page", "in", 0)} <= wires
    assert not any(w[0] == switch["node_id"] and w[2] == "ocr_page" for w in wires)
    compose = next(n for n in new_nodes if n["kind"] == "text.compose")
    # Every arm arrives at the composition as a reading — one on `in` and one
    # on `text` left every digital page waiting for an OCR result it never
    # gets. A weak page keeps Tesseract's words where the model does not run,
    # and the model's edge ranks first where it does.
    arms = {w for w in wires if w[2] == compose["node_id"]}
    assert arms == {(switch["node_id"], "native", compose["node_id"], "text", 0),
                    ("ocr_text", "out", compose["node_id"], "text", 0),
                    ("ocr_text", "weak", compose["node_id"], "text", 0),
                    ("ocr_page", "out", compose["node_id"], "text", 1)}
    return compose


def _assert_passages_and_the_deep_reading(new_nodes, new_edges, by_id, compose):
    # Passages carry vectors of their own at standard and full; the page is
    # embedded from minimal-plus up, by its aspect and not by a parameter.
    assert by_id["chunk_page"]["kind"] == "text.chunk"
    assert by_id["chunk_page"]["aspects"] == ["standard", "full"]
    assert by_id["project_passage"]["params"] == {"embed": True, "model": rebuild.EMBED_MODEL}
    assert by_id["project_passage"]["aspects"] == {"text": ["standard", "full"], "vector": ["standard", "full"]}
    page_proj = next(n for n in new_nodes if n["kind"] == "store.item"
                     and any(e["from_node"] == compose["node_id"] and e["to_node"] == n["node_id"] for e in new_edges))
    assert "embed" not in page_proj["params"]
    assert page_proj["aspects"] == {"text": ["minimal", "minimal-plus", "standard", "full"],
                                    "vector": ["minimal-plus", "standard", "full"]}
    # The reader's searchable copy of a scan, which Tesseract's page reading
    # is taken from, at every level with it.
    ocr_pdf = next(n for n in new_nodes if n["kind"] == "pdf:searchable")
    assert ocr_pdf["aspects"] == ["minimal", "minimal-plus", "standard", "full"]
    # full: the deep reading, an item beside the text, embedded.
    assert by_id["analyze_page"]["kind"] == "vision.analyze"
    assert by_id["analyze_page"]["params"] == {"model": rebuild.DEEP_MODEL, "max_tokens": 1500}
    assert by_id["analyze_page"]["aspects"] == ["full"]
    assert by_id["project_analysis"]["aspects"] == {"text": ["full"], "vector": ["full"]}
    divider = next(n for n in new_nodes if n["kind"] == "pdf:extract")
    assert any(e["from_node"] == divider["node_id"] and e["to_node"] == "analyze_page" for e in new_edges)
    assert any(e["from_node"] == compose["node_id"] and e["to_node"] == "analyze_page" and e["to_port"] == "text"
               for e in new_edges)
    return page_proj, ocr_pdf


def _assert_one_vllm_model_each(nodes, new_nodes):
    # One model each, all vLLM (2026-10-13): every projection embeds with the
    # shared 8B embedder, every describer is the deep 27B, the metadata model
    # is the chat's INT4 — and nothing but the model moved on those nodes.
    old = _by_id(nodes)
    switched = {"store.item": rebuild.EMBED_MODEL, "vision.describe": rebuild.DESCRIBE_MODEL,
                "llm.extract": rebuild.META_MODEL}
    moved = set()
    for n in new_nodes:
        if n["kind"] in switched and n["node_id"] in old:
            assert n["params"]["model"] == switched[n["kind"]], n["node_id"]
            without = {k: v for k, v in n["params"].items() if k not in ("model", "embed")}
            assert without == {k: v for k, v in old[n["node_id"]]["params"].items()
                               if k not in ("model", "embed")}, n["node_id"]
            moved.add(n["node_id"])
    return old, moved


def test_the_rebuilt_graph_validates_and_says_what_it_changed(real_plugins):
    nodes, edges = _standard()
    before = {n["node_id"] for n in nodes}
    new_nodes, new_edges, report = rebuild.rebuild(nodes, edges)
    assert pipelines.validate(new_nodes, new_edges) == []
    by_id = _by_id(new_nodes)
    compose = _assert_scans_go_through_tesseract_then_the_vlm(new_nodes, new_edges, by_id)
    page_proj, ocr_pdf = _assert_passages_and_the_deep_reading(new_nodes, new_edges, by_id, compose)
    old, moved = _assert_one_vllm_model_each(nodes, new_nodes)
    assert {VLM, META, EMBED}.isdisjoint(n["params"].get("model") for n in new_nodes)
    assert any("computed again" in line for line in report)
    # Everything else stands as it was: same ids, same params, same keys.
    untouched = before - {"transcribe_page"} - {page_proj["node_id"], ocr_pdf["node_id"]} - moved
    for node_id in untouched:
        assert by_id[node_id]["params"] == old[node_id]["params"], node_id
        assert by_id[node_id]["aspects"] == old[node_id]["aspects"], node_id
    for node_id in moved - {page_proj["node_id"]}:      # the page projection's levels DO move
        assert by_id[node_id]["aspects"] == old[node_id]["aspects"], node_id
    assert len(report) >= 6
    # And nothing strands: every new step is covered and read.
    stranding = {(w["node_id"], w["code"]) for w in pipelines.warnings(new_nodes, new_edges)
                 if w["code"] in ("aspect_uncovered", "unread_vectors", "never_projected",
                                  "port_unwired", "items_unused")}
    assert stranding == set()


def test_a_rebuild_may_keep_its_models(real_plugins):
    """`keep` leaves every model where the graph has it — the passages then
    embed with the page projection's model, and no item is computed again
    for a model's sake."""
    nodes, edges = _standard()
    new_nodes, _, report = rebuild.rebuild(nodes, edges, embed_model=rebuild.KEEP,
                                           describe_model=rebuild.KEEP, meta_model=rebuild.KEEP)
    by_id, old = _by_id(new_nodes), _by_id(nodes)
    assert by_id["project_passage"]["params"] == {"embed": True, "model": EMBED}
    assert by_id["project_analysis"]["params"] == {"model": EMBED}
    for n in new_nodes:
        if n["node_id"] in old and n["kind"] in ("vision.describe", "llm.extract"):
            assert n["params"] == old[n["node_id"]]["params"], n["node_id"]
    assert not any("computed again" in line for line in report)


def test_the_plan_names_the_road_of_every_model(real_plugins, monkeypatch):
    """The dry run says, per model, whether THIS installation sends it to a
    vLLM service of the orchestrator or to Ollama — read from the host's
    model table, which is where the deployment declares it."""
    from backend.services import llm
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS",
                        {rebuild.EMBED_MODEL: "rag-text-embed", rebuild.DEEP_MODEL: "rag-deep"})
    nodes, edges = _standard()
    new_nodes, _, _ = rebuild.rebuild(nodes, edges)
    lines = rebuild.routes(new_nodes, extra=(rebuild.RERANKER_MODEL,))
    assert f"model {rebuild.EMBED_MODEL}: vLLM service rag-text-embed" in lines
    assert f"model {rebuild.DEEP_MODEL}: vLLM service rag-deep" in lines
    assert f"model {rebuild.RERANKER_MODEL}: Ollama (native)" in lines     # not mapped here
    assert f"model {rebuild.META_MODEL}: Ollama (native)" in lines


def test_rebuilding_twice_is_the_same_graph(real_plugins):
    nodes, edges = _standard()
    once_nodes, once_edges, _ = rebuild.rebuild(nodes, edges)
    twice_nodes, twice_edges, _ = rebuild.rebuild(once_nodes, once_edges)
    assert sorted(n["node_id"] for n in twice_nodes) == sorted(n["node_id"] for n in once_nodes)
    assert len(twice_edges) == len(once_edges)
    assert pipelines.validate(twice_nodes, twice_edges) == []


def test_a_graph_of_another_shape_is_refused(real_plugins):
    nodes, edges = _standard()
    nodes = [n for n in nodes if n["kind"] != "pdf:layout_route"]
    with pytest.raises(rebuild.Shape):
        rebuild.rebuild(nodes, edges)


def test_it_replaces_the_draft_and_the_next_run_is_the_new_data_state(db, real_plugins):
    conn = db.connect()
    try:
        nodes, edges = _standard()
        pipeline = pipelines.create(conn, rebuild.NAME, nodes, edges)
        first = runs.start(conn, pipeline)
        lines: list[str] = []
        saved = rebuild.apply(conn, rebuild.NAME, save=True, start=True, activate=True,
                              embed_model=rebuild.EMBED_MODEL, ocr_model=rebuild.OCR_MODEL,
                              deep_model=rebuild.DEEP_MODEL, deep_max_tokens=1500,
                              reranker=rebuild.RERANKER_MODEL,
                              rerank_candidates=rebuild.RERANK_CANDIDATES, out=lines.append)
        assert saved["id"] == pipeline["id"]          # the same pipeline, not a second
        assert len(pipelines.list_pipelines(conn)) == 1
        adopted = runs.used(conn)
        assert adopted and adopted["id"] != first["id"] and adopted["pipeline_id"] == pipeline["id"]
        state = configs.resolve_data_state(conn, run_id=adopted["id"])
        channels = {(c["item_type"], bool(c["vector_step"])) for c in state["vector_channels"]}
        assert (content.PASSAGE, True) in channels
        assert (content.ANALYSIS, True) in channels
        assert (content.PAGE, True) in channels        # embedded from minimal-plus up
        assert state["retrieval_params"] == {"reranker_model": rebuild.RERANKER_MODEL,
                                             "rerank_candidates": rebuild.RERANK_CANDIDATES}
        assert state["embed_model"] == rebuild.EMBED_MODEL
        in_use = pipelines.models_in_use(conn)
        assert in_use >= {rebuild.DEEP_MODEL, rebuild.OCR_MODEL, rebuild.RERANKER_MODEL,
                          rebuild.EMBED_MODEL, rebuild.META_MODEL}
        assert in_use.isdisjoint({VLM, META, EMBED})        # nothing on Ollama any more
        assert any("saved the draft" in line for line in lines)
        assert any(line.strip().startswith("model ") for line in lines)
        assert any("Lauf" in line for line in lines)
    finally:
        conn.close()


def test_a_dry_run_saves_nothing(db, real_plugins):
    conn = db.connect()
    try:
        nodes, edges = _standard()
        pipeline = pipelines.create(conn, rebuild.NAME, nodes, edges)
        lines: list[str] = []
        result = rebuild.apply(conn, rebuild.NAME, save=False, start=False, activate=False,
                               embed_model=None, ocr_model=rebuild.OCR_MODEL,
                               deep_model=rebuild.DEEP_MODEL, deep_max_tokens=1500,
                               reranker=rebuild.RERANKER_MODEL,
                               rerank_candidates=rebuild.RERANK_CANDIDATES, out=lines.append)
        assert result is None
        again = pipelines.get_pipeline(conn, pipeline["id"])
        assert {n["node_id"] for n in again["nodes"]} == {n["node_id"] for n in nodes}
        assert any("dry run" in line for line in lines)
    finally:
        conn.close()


def _seeded_before_pictures_were_read():
    """The Standard as 8040 has it: seeded before 2026-10-14, when a picture
    file was published with the divider's empty text."""
    nodes, edges = _standard()
    nodes = [n for n in nodes if n["node_id"] != "describe_picture"]
    edges = [e for e in edges if "describe_picture" not in (e["from_node"], e["to_node"])]
    edges.append({"from_node": "divide_picture", "from_port": "out",
                  "to_node": "project_picture", "to_port": "text", "waypoints": []})
    return nodes, edges


def test_a_picture_file_is_read_by_looking_at_it(real_plugins):
    from mpa_corpus import prompts

    nodes, edges = _seeded_before_pictures_were_read()
    new_nodes, new_edges, report = rebuild.rebuild(nodes, edges)
    assert pipelines.validate(new_nodes, new_edges) == []
    look = _by_id(new_nodes)["describe_picture"]
    assert look["kind"] == "vision.describe"
    assert look["aspects"] == ["standard", "full"]
    assert _by_id(new_nodes)["project_picture"]["aspects"]["text"] == [
        "standard", "full"]
    assert look["params"]["model"] == rebuild.DESCRIBE_MODEL
    assert look["params"]["prompt"] == prompts.PICTURE_READING_PROMPT
    into = {(e["from_node"], e["to_port"]) for e in new_edges
            if e["to_node"] == "project_picture"}
    assert into == {("describe_picture", "text")}
    assert any(line.startswith("describe_picture:") for line in report)
    # Rebuilt again, it stays one reading and not two.
    again, again_edges, _ = rebuild.rebuild(new_nodes, new_edges)
    assert [n["node_id"] for n in again].count("describe_picture") == 1


def test_no_vision_model_runs_at_minimal_after_a_rebuild(real_plugins):
    """The lowest level promises no vision model (2026-11-03). A graph drawn
    before that rule — a picture file's reading at every level, as the seed
    drew it from 2026-10-14 — is capped by the rebuild, and its projection
    narrowed with it, without stranding a step."""
    nodes, edges = _standard()
    by_id = _by_id(nodes)
    by_id["describe_picture"]["aspects"] = None
    by_id["project_picture"]["aspects"] = {"text": ["minimal", "standard", "full"],
                                           "vector": ["standard", "full"]}
    assert "describe_picture" in pipelines.vision_at(nodes, edges)

    new_nodes, new_edges, report = rebuild.rebuild(nodes, edges)
    assert pipelines.vision_at(new_nodes, new_edges) == []
    after = _by_id(new_nodes)
    assert after["describe_picture"]["aspects"] == ["standard", "full"]
    assert "minimal" not in after["project_picture"]["aspects"]["text"]
    assert any("no vision model at minimal" in line for line in report)
    stranding = {(w["node_id"], w["code"]) for w in pipelines.warnings(new_nodes, new_edges)
                 if w["code"] in ("aspect_uncovered", "vision_at_lowest_level")}
    assert stranding == set()


def test_one_machine_rebuilds_onto_one_chat_model_without_an_ocr_model(real_plugins):
    """A single machine (docs/develop/deployment.md, "Docker Compose") serves
    one chat model, one embedder and perhaps no PaddleOCR-VL: every model of
    the rebuilt graph is one of the two, and the scans are Tesseract's."""
    nodes, edges = _standard()
    new_nodes, new_edges, report = rebuild.rebuild(
        nodes, edges, embed_model="embedder", ocr_model="",
        deep_model="chat", describe_model="chat", meta_model="chat")
    assert pipelines.validate(new_nodes, new_edges) == []
    assert "ocr_page" not in _by_id(new_nodes)
    assert not any(n["kind"] == "pdf:blocks_vlm" for n in new_nodes)
    models = {n["params"].get("model") for n in new_nodes} - {None}
    assert models <= {"chat", "embedder"}
    assert any("Tesseract reads every scan" in line for line in report)
    again, again_edges, _ = rebuild.rebuild(
        new_nodes, new_edges, embed_model="embedder", ocr_model="",
        deep_model="chat", describe_model="chat", meta_model="chat")
    assert sorted(_by_id(again)) == sorted(_by_id(new_nodes))
    assert len(again_edges) == len(new_edges)
    assert pipelines.validate(again, again_edges) == []


def test_without_a_parser_the_vlm_reads_tesseract_regions(real_plugins):
    nodes, edges = _standard()
    new_nodes, _, _ = rebuild.rebuild(nodes, edges, ocr_engine="tesseract_regions")
    assert _by_id(new_nodes)["ocr_page"]["params"]["engine"] == "tesseract_regions"


# --- minimal-plus (2026-12-19) ----------------------------------------------

LOW, PLUS = pipelines.TIER_MINIMAL, pipelines.TIER_MINIMAL_PLUS


def _enable(*names):
    import importlib
    for name in names:
        module = importlib.import_module(f"mpa_{name}_plugin")
        plugins.enable(plugins.parse(module.plugin.manifest()))


def _every_projection(nodes, edges):
    from mpa_corpus import aspects
    for n in nodes:
        if n["kind"] == "store.item":
            yield (n, aspects.channel_gate(n, "text"),
                   aspects.channel_gate(n, "vector"))


def test_minimal_embeds_nothing_and_minimal_plus_every_text(real_plugins):
    """Every text minimal publishes, minimal-plus embeds, pages included; and
    nothing besides the vectors opens between the two."""
    from mpa_corpus import aspects
    _enable("office", "plaintext")
    nodes, edges, _ = rebuild.rebuild(*_standard())
    embedded = set()
    for n, text, vector in _every_projection(nodes, edges):
        assert LOW not in vector, n["node_id"]
        assert n["params"].get("embed", True) is not False, n["node_id"]
        if LOW in text:
            assert PLUS in vector, n["node_id"]
            embedded.add(n["node_id"])
    assert {"project_page", "project_office_section", "project_sheet",
            "project_slide", "project_drawing",
            "project_plaintext_section"} <= embedded
    gates = aspects.gates(nodes, edges)
    differ = {i for i, g in gates.items()
              if aspects.wants(g, {LOW}) != aspects.wants(g, {PLUS})}
    assert differ == set(), "minimal-plus runs a step minimal does not"
    assert pipelines.vision_at(nodes, edges, PLUS) == []


def _without_plus(own):
    if isinstance(own, dict):
        return {k: [t for t in v if t != PLUS] for k, v in own.items()}
    return [t for t in own if t != PLUS] if isinstance(own, list) else own


def test_an_older_rebuild_is_brought_onto_four_tiers(real_plugins):
    """A graph from before the tier: three-tier lists everywhere, the page
    projection text only by `embed: false`, a section projection with a flat
    list that let its vector follow its text down to minimal."""
    _enable("office")
    nodes, edges, _ = rebuild.rebuild(*_standard())
    for n in nodes:
        n["aspects"] = _without_plus(n.get("aspects"))
        if n["node_id"] == "project_page":
            n["params"] = {**n["params"], "embed": False}
            n["aspects"] = ["minimal", "standard", "full"]
        if n["node_id"] == "project_section":
            n["aspects"] = ["minimal", "standard", "full"]
    new_nodes, new_edges, report = rebuild.rebuild(nodes, edges)
    by_id = _by_id(new_nodes)
    assert "embed" not in by_id["project_page"]["params"]
    for node_id in ("project_page", "project_section"):
        assert by_id[node_id]["aspects"]["vector"] == [PLUS, "standard", "full"]
    assert by_id["attributes"]["aspects"] == list(pipelines.TIERS)
    assert any("embed: false" in line for line in report)
    # The step keys of the projections are what they were, but the page's.
    before = pipelines.compute_keys(nodes, edges)
    after = pipelines.compute_keys(new_nodes, new_edges)
    assert before["project_section"] == after["project_section"]
    assert before["project_page"] != after["project_page"]


def test_a_kind_of_file_without_a_branch_gets_the_seeds(real_plugins):
    """A Standard drawn before the plain-text plugin: the rebuild draws the
    branch the seed draws today, on a port of the file router of its own."""
    _enable("office")
    nodes, edges = _standard()
    old_keys = pipelines.compute_keys(*rebuild.rebuild(nodes, edges)[:2])
    _enable("plaintext")
    new_nodes, new_edges, report = rebuild.rebuild(nodes, edges)
    assert pipelines.validate(new_nodes, new_edges) == []
    by_id = _by_id(new_nodes)
    [divider] = [n for n in new_nodes if n["kind"] == "plaintext:sections"]
    router = next(n for n in new_nodes if n["kind"] == "route.file")
    assert {"text/plain", "text/markdown"} <= {
        r["value"] for r in router["params"]["rules"]}
    assert any(e["from_node"] == router["node_id"]
               and e["to_node"] == divider["node_id"] for e in new_edges)
    project = by_id["project_plaintext_section"]
    assert project["params"]["model"] == rebuild.EMBED_MODEL
    assert project["aspects"] == {"text": list(pipelines.TIERS),
                                  "vector": [PLUS, "standard", "full"]}
    assert by_id["meta_plaintext_section"]["params"]["model"] == rebuild.META_MODEL
    assert any(e["from_node"] == "meta_plaintext_section"
               and e["to_node"] == "derive" for e in new_edges)
    # Only the router, the branch and the derivation it feeds are keyed anew.
    new_keys = pipelines.compute_keys(new_nodes, new_edges)
    moved = {i for i in old_keys if old_keys[i] != new_keys.get(i)}
    assert moved <= {router["node_id"], "derive", "attributes"}, moved
    assert any("port 'text'" in line for line in report)
    again, _, _ = rebuild.rebuild(new_nodes, new_edges)
    assert len([n for n in again if n["kind"] == "plaintext:sections"]) == 1


def test_an_operators_levels_are_offered_the_tier(db, real_plugins):
    import json
    from mpa_corpus import aspects
    conn = db.connect()
    try:
        aspects.store_levels(conn, [{"id": "minimal", "name_de": "Leicht"},
                                    {"id": "full", "name_de": "Alles"}])
        aspects.store_levels(conn, [{"id": "full"}], domain=7)
        pipelines.create(conn, rebuild.NAME, *_standard())
        lines: list[str] = []
        rebuild.apply(conn, rebuild.NAME, save=True, start=False, activate=False,
                      embed_model=rebuild.EMBED_MODEL, ocr_model=rebuild.OCR_MODEL,
                      deep_model=rebuild.DEEP_MODEL, deep_max_tokens=1500,
                      reranker="", rerank_candidates=0, out=lines.append)
        ids = [lv["id"] for lv in aspects.configured_levels(conn, pipelines.SEED_LEVELS)]
        assert ids == ["minimal", PLUS, "full"]
        # A list without `minimal` is somebody's own scale.
        assert [lv["id"] for lv in aspects.configured_levels(
            conn, pipelines.SEED_LEVELS, 7)] == ["full"]
        assert any("minimal-plus offered" in line for line in lines)
        assert json.loads(conn.execute(
            "SELECT value FROM app_settings WHERE key = 'aspect_levels'"
        ).fetchone()[0])[1]["name_de"] == "Minimal mit Vektoren"
    finally:
        conn.close()
