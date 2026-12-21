"""The structure node speaks PaddleOCR-VL's language.

PaddleOCR-VL is a 0.9B task model trained on exactly four short task prompts;
free-form instructions made it echo the prompt or loop (measured on the live
corpus: 45% scrap). The node therefore carries one trained task prompt per crop
kind, and the Table Recognition cell markup is flattened into searchable text
before it is stored.
"""
from __future__ import annotations

import types

from mpa_corpus import nodes as node_types, testing
from mpa_corpus import runner


def test_structure_plain_flattens_cell_markup_into_pipe_rows():
    raw = ("<fcel>Werkstoff<fcel>C<fcel>Si<nl>"
           "<fcel>St 37<fcel>0,18<fcel>----<nl>"
           "<fcel>50 CrV 4<fcel>0,47<lcel><nl>")
    assert runner._structure_plain(raw) == (
        "Werkstoff | C | Si\n"
        "St 37 | 0,18 | ----\n"
        "50 CrV 4 | 0,47 |")


def test_structure_plain_leaves_plain_text_untouched():
    text = "Temperaturskala 200 bis 1000, Einheit W"
    assert runner._structure_plain(text) == text


def test_structure_defaults_are_the_trained_task_prompts():
    eff = node_types.effective_params("vision.structure", {})
    assert eff["prompt_table"] == "Table Recognition:"
    assert eff["prompt_figure"] == "OCR:"


def test_each_kind_prompt_is_its_own_fingerprint_input():
    params = {"model": "paddleocr-vl"}
    base = node_types.fingerprint_params("vision.structure", params)
    for key in ("prompt_table", "prompt_figure"):
        changed = node_types.fingerprint_params(
            "vision.structure", {**params, key: "Formula Recognition:"})
        assert changed != base


def test_run_structure_picks_the_prompt_by_crop_kind(monkeypatch):
    from mpa_corpus import llm, runtime

    from mpa_corpus import content, visuals

    rows = [visuals.Visual(type=testing.FIGURE, id=1, file_id=1, kind="table",
                           filename="MPA_903_4711.pdf", place="S. 1"),
            visuals.Visual(type=testing.FIGURE, id=2, file_id=1, kind="figure",
                           filename="MPA_903_4711.pdf", parent_id=2, parent_type=content.PAGE, place="S. 2")]
    seen_prompts: list[str] = []
    saved: dict[int, str] = {}

    monkeypatch.setattr(runtime, "get_blobs", lambda: None)
    monkeypatch.setattr(runner, "_visuals", lambda ctx, ids: rows)
    monkeypatch.setattr(runner, "_png", lambda ctx, item: b"png")
    monkeypatch.setattr(
        runner, "_save_description",
        lambda ctx, item, role, text, ms=None, **kw: saved.update(
            {item.id: text}))

    def fake_chat(prompt, images=None, model=None, num_ctx=None,
                  num_predict=None, **kw):
        seen_prompts.append(prompt)
        return types.SimpleNamespace(text="<fcel>A<fcel>B<nl>")

    monkeypatch.setattr(llm, "ollama_chat", fake_chat)

    ctx = types.SimpleNamespace(
        kind="vision.structure",
        params=node_types.effective_params(
            "vision.structure", {"model": "paddleocr-vl"}),
        # A success now also clears the item's attempt row, so the stub needs
        # the same two methods the real connection has.
        conn=types.SimpleNamespace(commit=lambda: None,
                                   execute=lambda *a, **k: None),
        # The executor announces every item it starts; without a listener the
        # real Ctx makes that a no-op, and the stub says so too.
        working_on=lambda *a, **k: None,
        # The slice guard reads the node's own item type off the context now,
        # instead of every call site spelling the word.
        target_kind="figure",
        key="k")
    out = runner._run_structure(ctx, [1, 2])

    assert seen_prompts == ["Table Recognition:", "OCR:"]
    assert saved == {1: "A | B", 2: "A | B"}
    assert out == {1: "out", 2: "out"}
