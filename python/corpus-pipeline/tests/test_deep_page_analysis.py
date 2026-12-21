"""A deep reading becomes an item beside the text (`vision.analyze`, 2026-09-28).

The rule of the house since 2026-07-22: the text layer or the OCR is the page's
text, and a vision model never overwrites it — a model that re-transcribes a
page mis-reads numbers. What a vision model CAN add is what the picture says
and the text cannot: the curves of a diagram, a table without a text layer,
the findings on a photograph. So the deep reading is an item of its own under
the page (`mpa/analysis`), published by a projection of its own type, and the
page keeps its reading.

What is checked here: the type sits below the passage level and is indexed;
the kind takes pages and makes analyses; the executor draws the page at the
resolution its file calls for, hands the model the page's composed text as
grounding, insists on the shape of the answer once, makes the item under the
page with its reading under the step's key, and never writes a reading of the
page; and the projection over the analyses publishes and embeds them.
"""
from __future__ import annotations

import pytest

from mpa_corpus import (content, graph as pipelines, plugins, runner, runtime,
                        statements, testing, visuals)
from mpa_corpus import nodes as node_types
from mpa_corpus.executors import analyze

GOOD = ("## Aufbau\nEine Tabelle (Tabelle 3) und ein Diagramm (Bild 7).\n\n"
        "## Tabellen\n| Probe | Rp0,2 in MPa |\n|---|---|\n| A1 | 355 |\n\n"
        "## Diagramme\nBild 7: Härteverlauf, HV10 über mm; 180 bis 320 HV10.\n"
        "Ablesegenauigkeit: Raster 20 HV10.\n\n"
        "## Fotos\nkeine\n\n## Bezüge\nDIN EN ISO 6507-1\n\n"
        "## Unsicher\nDie Legende von Bild 7 ist unscharf.")
SHAPELESS = "Die Seite zeigt ein Diagramm mit einem Härteverlauf."


class _Says:
    """A chat port that answers with a scripted reply per call."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def chat(self, prompt, images=None, model=None, **kw):
        self.calls.append({"prompt": prompt, "images": len(images or []),
                           "model": model})
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]

        class R:
            ok = True
            error = None
            text = reply
            duration_s = 0.1
        return R()

    def warmup(self, *a, **kw):
        return True

    def service_of(self, model):
        return None

    def loaded(self):
        return set()

    def is_cold(self, model=None):
        return False


class _Vectors:
    DIM = 8

    def embed_texts(self, texts, model, num_ctx=None, timeout=None):
        import numpy as np
        return [np.full(self.DIM, 0.1, dtype="float32") for _ in texts]

    def embed_images(self, pngs, model=None, timeout=None):
        import numpy as np
        return [np.full(self.DIM, 0.2, dtype="float32") for _ in pngs]


def _graph(conn):
    """source -> divide -> analyze -> publish, the divider's text as grounding."""
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {},
         "pos_x": 0, "pos_y": 0},
        {"node_id": "divide", "kind": "pdf:extract", "params": {},
         "pos_x": 100, "pos_y": 0},
        {"node_id": "analyze", "kind": "vision.analyze",
         "params": {"model": "deep"}, "pos_x": 200, "pos_y": 0},
        {"node_id": "publish", "kind": "store.item",
         "params": {"model": "e"}, "pos_x": 300, "pos_y": 0},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "divide",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": "analyze",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": "analyze",
         "to_port": "text"},
        {"from_node": "analyze", "from_port": "out", "to_node": "publish",
         "to_port": "text"},
    ]
    assert pipelines.validate(nodes, edges) == []
    return pipelines.create(conn, "Tief", nodes, edges)


@pytest.fixture()
def corpus(db, monkeypatch):
    """One report with two pages, a model that answers, and a page that can
    be drawn without a plugin: `visuals.png` is stood in for, and what it was
    asked for (the dpi) is kept."""
    conn = db.connect()
    says = _Says([GOOD])
    runtime.configure(runtime.Runtime(
        store=runtime.current().store, blobs=runtime.current().blobs,
        chat=says, embed=_Vectors(), settings=runtime.current().settings))
    drawn: list[dict] = []

    def png(visual, params=None):
        drawn.append({"id": visual.id, "type": visual.type,
                      "params": dict(params or {})})
        return b"\x89PNG\r\n\x1a\n" + b"\x00" * 16

    monkeypatch.setattr(visuals, "png", png)
    testing.seed_document(conn, doc_id=1, pages=2)
    # A report with letters of its own: two pages, well above the scan
    # threshold on average.
    conn.execute("UPDATE files SET native_chars = 4000, parts = 2 WHERE id = 1")
    p = _graph(conn)
    by_id = {n["node_id"]: n for n in p["nodes"]}
    # The divider's reading of page 1 — what the analysis is grounded in.
    testing.seed_page_text(conn, 101, by_id["divide"]["step_key"],
                           text="Zugversuch Probe A1, Rp0,2 = 355 MPa.")
    conn.commit()
    yield conn, p, by_id, says, drawn
    conn.close()


# --- the type -----------------------------------------------------------------

def test_an_analysis_sits_below_the_passage_and_is_indexed():
    """Under a part and never a hit of its own — the walk up to the page is
    what cites it — but INDEXED, because what it says is what the picture
    says, not a slice of a text the page already publishes."""
    declared = content.get(content.ANALYSIS)
    assert declared.parent == content.UNDER_PART
    assert declared.indexable and not declared.citable
    assert not content.is_passage(content.ANALYSIS)
    assert content.is_indexed_item(content.ANALYSIS)
    assert not content.is_described(content.ANALYSIS)
    assert content.ANALYSIS not in content.passage_types()
    # The page stays what it was.
    assert content.is_passage(content.PAGE)


def test_the_kind_takes_a_part_and_makes_analyses():
    nt = node_types.get("vision.analyze")
    assert nt.input_type == node_types.ANY_PART
    assert nt.output_type == content.ANALYSIS
    assert node_types.writes_text(nt)
    assert nt.model_param == "model"
    assert "context" in nt.params["prompt"].placeholders
    assert "{context}" in node_types.resolve_default(nt.params["prompt"])


def test_the_graph_resolves_pages_in_and_analyses_out(corpus):
    conn, p, by_id, _, _ = corpus
    from mpa_corpus import work
    assert work.item_type(p, by_id["analyze"]) == content.PAGE
    assert work.item_type(p, by_id["publish"]) == content.ANALYSIS
    channels = pipelines.vector_channels(p)
    assert {"item_type": content.ANALYSIS,
            "source_step": by_id["analyze"]["step_key"],
            "vector_step": by_id["publish"]["step_key"],
            "visual_step": ""} in channels
    codes = {w["code"] for w in pipelines.warnings(p["nodes"], p["edges"])}
    assert "unread_vectors" not in codes and "never_projected" not in codes


# --- the executor -------------------------------------------------------------

def test_the_reading_becomes_an_item_under_the_page_and_the_page_keeps_its_text(corpus):
    conn, p, by_id, says, drawn = corpus
    out = runner.run(conn, p, by_id["analyze"], [101])
    assert out == {101: "out"}

    row = conn.execute(
        "SELECT id, parent_id, step_key FROM items WHERE type = ?",
        (content.ANALYSIS,)).fetchone()
    assert row is not None and row["parent_id"] == 101
    assert row["step_key"] == by_id["analyze"]["step_key"]
    # Its reading, under the step that made it — where the projection looks.
    assert statements.text_of(conn, content.ANALYSIS, row["id"],
                              by_id["analyze"]["step_key"]) == GOOD
    # Projected at once, on behalf of the branch's publisher, and indexed.
    published = conn.execute(
        "SELECT text, step_key, indexed FROM item_text WHERE item_type = ?"
        " AND item_id = ?", (content.ANALYSIS, row["id"])).fetchone()
    assert published["text"] == GOOD
    assert published["step_key"] == by_id["publish"]["step_key"]
    assert published["indexed"] == 1
    # The PAGE has no reading under the analyze step: the deep reading is
    # beside the text, never a candidate for it.
    assert statements.text_of(conn, content.PAGE, 101,
                              by_id["analyze"]["step_key"]) == ""
    assert conn.execute(
        "SELECT outcome FROM step_results WHERE step_key = ? AND target_id = 101",
        (by_id["analyze"]["step_key"],)).fetchone()["outcome"] == "out"


def test_the_model_sees_the_page_and_its_own_text(corpus):
    conn, p, by_id, says, drawn = corpus
    runner.run(conn, p, by_id["analyze"], [101])
    assert len(says.calls) == 1
    call = says.calls[0]
    assert call["images"] == 1 and call["model"] == "deep"
    # The composed reading is in the prompt, as the source of every number.
    assert "Rp0,2 = 355 MPa" in call["prompt"]
    assert "## Unsicher" in call["prompt"]
    # Drawn at the reading resolution of a page WITH letters of its own.
    assert drawn == [{"id": 101, "type": content.PAGE, "params": {"dpi": 150}}]


def test_parallel_analysis_keeps_database_writes_on_the_calling_thread(corpus, monkeypatch):
    from dataclasses import replace
    import threading
    from types import SimpleNamespace
    conn, p, by_id, says, drawn = corpus
    barrier = threading.Barrier(2)
    def answer(*args, **kwargs):
        barrier.wait(timeout=5)
        return SimpleNamespace(ok=True, text=GOOD, done_reason="stop", duration_s=0.1)
    monkeypatch.setattr(says, "chat", answer)
    configured = runtime.current()
    with runtime.using(replace(configured, config=replace(configured.config,
            step_parallelism=(("vision.analyze", 2),)))):
        assert runner.run(conn, p, by_id["analyze"], [101, 102]) == {101: "out", 102: "out"}
    assert conn.execute("SELECT COUNT(*) FROM items WHERE type = ?",
                        (content.ANALYSIS,)).fetchone()[0] == 2


def test_a_truncated_answer_with_all_headings_is_not_published(corpus, monkeypatch):
    from types import SimpleNamespace
    conn, p, by_id, says, drawn = corpus
    monkeypatch.setattr(says, "chat", lambda *a, **kw: SimpleNamespace(
        ok=True, text=GOOD, done_reason="length", duration_s=0.1))
    assert runner.run(conn, p, by_id["analyze"], [101]) == {}
    assert conn.execute("SELECT COUNT(*) FROM items WHERE type = ?",
                        (content.ANALYSIS,)).fetchone()[0] == 0


def test_a_scan_is_drawn_at_the_higher_resolution(corpus):
    conn, p, by_id, says, drawn = corpus
    conn.execute("UPDATE files SET native_chars = 0 WHERE id = 1")
    conn.commit()
    runner.run(conn, p, by_id["analyze"], [102])
    assert drawn[-1]["params"] == {"dpi": 200}
    # No text of its own: the model is told so rather than shown a blank.
    assert analyze.NO_TEXT_NOTE in says.calls[-1]["prompt"]


def test_an_answer_without_its_sections_is_asked_for_once_more(corpus):
    conn, p, by_id, says, drawn = corpus
    says.replies = [SHAPELESS, GOOD]
    assert runner.run(conn, p, by_id["analyze"], [101]) == {101: "out"}
    assert len(says.calls) == 2
    assert analyze.RETRY_NOTE.strip() in says.calls[1]["prompt"]
    assert conn.execute("SELECT COUNT(*) FROM items WHERE type = ?",
                        (content.ANALYSIS,)).fetchone()[0] == 1


def test_two_shapeless_answers_leave_the_page_unanalysed_and_say_so(corpus):
    """Charged like a link answer with no readable JSON: nothing is made, the
    stumble is recorded against the item, and the next slice starts elsewhere
    (`_SliceGuard`)."""
    conn, p, by_id, says, drawn = corpus
    says.replies = [SHAPELESS, SHAPELESS, SHAPELESS]
    assert runner.run(conn, p, by_id["analyze"], [101]) == {}
    assert len(says.calls) == 2
    assert conn.execute("SELECT COUNT(*) FROM items WHERE type = ?",
                        (content.ANALYSIS,)).fetchone()[0] == 0
    row = conn.execute(
        "SELECT outcome, detail FROM step_results WHERE step_key = ?"
        " AND target_id = 101", (by_id["analyze"]["step_key"],)).fetchone()
    assert row["outcome"] == "attempt"
    assert "Unsicher" in (row["detail"] or "")


def test_a_rerun_replaces_the_analysis_rather_than_adding_a_second(corpus):
    conn, p, by_id, says, drawn = corpus
    runner.run(conn, p, by_id["analyze"], [101])
    runner.run(conn, p, by_id["analyze"], [101])
    assert conn.execute("SELECT COUNT(*) FROM items WHERE type = ?",
                        (content.ANALYSIS,)).fetchone()[0] == 1


def test_the_projection_publishes_and_embeds_the_analysis(corpus):
    conn, p, by_id, says, drawn = corpus
    runner.run(conn, p, by_id["analyze"], [101])
    analysis_id = conn.execute("SELECT id FROM items WHERE type = ?",
                               (content.ANALYSIS,)).fetchone()["id"]
    assert runner.run(conn, p, by_id["publish"], [analysis_id]) == {analysis_id: "out"}
    key = by_id["publish"]["step_key"]
    assert conn.execute(
        "SELECT text FROM item_text WHERE item_type = ? AND item_id = ?"
        " AND step_key = ?", (content.ANALYSIS, analysis_id, key)
    ).fetchone()["text"] == GOOD
    assert conn.execute(
        "SELECT COUNT(*) FROM item_vectors WHERE item_type = ? AND item_id = ?"
        " AND step_key = ?", (content.ANALYSIS, analysis_id, key)).fetchone()[0] == 1


# --- the pure half ------------------------------------------------------------

def test_the_shape_check_reads_the_headings_and_not_their_spelling():
    assert analyze.missing_headings(GOOD) == []
    assert analyze.missing_headings(SHAPELESS) == ["## Aufbau", "## Unsicher"]
    assert analyze.missing_headings("## Aufbau der Seite\nx\n##Unsicher\ny") == []
    assert analyze.missing_headings("## Aufbau\nx") == ["## Unsicher"]
    assert analyze.headings_of(GOOD)[0] == "## Aufbau"


def test_the_prompt_carries_the_text_cut_at_a_word():
    text = "Rp0,2 = 355 MPa " * 100
    out = analyze.render_prompt(analyze.DEFAULT_ANALYZE_PROMPT, text, 100)
    assert "Rp0,2 = 355 MPa" in out and out.count("MPa") < 10
    assert "…" in out
    assert analyze.NO_TEXT_NOTE in analyze.render_prompt(
        analyze.DEFAULT_ANALYZE_PROMPT, "", 100)


def test_the_resolution_follows_the_hosts_measurement():
    assert analyze.dpi_for(4000, 2, 50, 150, 200) == 150
    assert analyze.dpi_for(0, 2, 50, 150, 200) == 200
    assert analyze.dpi_for(60, 2, 50, 150, 200) == 200     # 30 per part
    assert analyze.dpi_for(0, 0, 50, 150, 200) == 200


def test_a_fence_around_the_whole_answer_comes_off():
    assert analyze.strip_fence("```markdown\n" + GOOD + "\n```") == GOOD
    assert analyze.strip_fence(GOOD) == GOOD


def test_the_kind_is_frozen_in_the_step_contract():
    """Its prompt is fingerprint input like every other kind's; the contract
    test names it so a quiet change goes red there."""
    from pathlib import Path
    contract = (Path(__file__).parent / "test_step_contract.py").read_text(
        encoding="utf-8")
    assert '"vision.analyze"' in contract


def test_the_stand_in_plugin_does_not_own_the_type():
    """`mpa/analysis` is the engine's — a plugin cannot contribute a node that
    makes it, and the engine does not need one to."""
    assert plugins.owner_of_type(content.ANALYSIS) == ""
