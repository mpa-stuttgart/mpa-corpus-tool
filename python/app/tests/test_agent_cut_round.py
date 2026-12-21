"""An answer that stops short is continued, or at least said so (2026-08-27).

During a presentation qwen3.8 "stopped talking" mid-sentence, and the chat
showed a sentence that ended nowhere with no trace of why. Two causes look the
same and need opposite reactions:

  * the OUTPUT budget (num_predict) is spent — Ollama says done_reason
    "length". The same model continues from the break, once, and the cut is
    said out loud in the thought;
  * the CONTEXT window is full — the runner's prompt + output count reaches
    num_ctx. Continuing would overflow again, so only the note is written, and
    the round hands the compaction an ANCHOR: the runner's own count for the
    transcript it saw, so the next trim is measured instead of guessed.

No LLM and no network: make_llm is stubbed with scripted rounds whose final
chunk carries the runner's record, as ChatOllama puts it into
response_metadata.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import AIMessageChunk, HumanMessage  # noqa: E402

from backend.services.agentgraph import engine as E  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph.config import OLLAMA_NUM_CTX, S  # noqa: E402
from test_agent_empty_round import _answer, _install  # noqa: E402


def _record(text: str, reason: str = "stop", prompt: int = 1200,
            output: int = 400, reasoning: str = "") -> list[AIMessageChunk]:
    """One round whose final chunk carries Ollama's record."""
    return [AIMessageChunk(
        content=text,
        additional_kwargs={"reasoning_content": reasoning} if reasoning else {},
        response_metadata={"done_reason": reason, "done": True,
                           "prompt_eval_count": prompt, "eval_count": output})]


def _thoughts(result: dict) -> list[str]:
    return [e["text"] for e in result["derivation"]["trace"]
            if e.get("kind") == "thought"]


def test_an_answer_cut_at_the_output_limit_is_continued_once(tmp_path, monkeypatch):
    calls = _install(monkeypatch, tmp_path,
                     [_record("Die Zugfestigkeit beträgt", "length", output=3000),
                      _record(" 520 MPa [Quelle 1].", "stop", output=12)])
    result = E.run_turn("Zugfestigkeit?", thread_id="t-cut", lang="de")
    assert result["status"] == "done"
    assert result["answer"] == "Die Zugfestigkeit beträgt 520 MPa [Quelle 1]."
    # The continuation: same thread of messages, the cut part as the model's
    # own words, the directive last — without tools, without reasoning.
    assert len(calls) == 2
    assert calls[1]["tools"] is None and calls[1]["think"] is False
    assert calls[1]["messages"][-2].content == "Die Zugfestigkeit beträgt"
    assert isinstance(calls[1]["messages"][-1], HumanMessage)
    assert calls[1]["messages"][-1].content == S("round.continue", "de")
    # Said out loud, with the number.
    assert any(S("round.answer_cut", "de", tokens=3000) in t
               for t in _thoughts(result))


def test_a_continuation_that_is_cut_again_is_not_continued_a_third_time(tmp_path, monkeypatch):
    calls = _install(monkeypatch, tmp_path,
                     [_record("Teil eins", "length", output=3000),
                      _record(" Teil zwei", "length", output=3000)])
    result = E.run_turn("Frage", thread_id="t-cut-twice", lang="de")
    assert result["answer"] == "Teil eins Teil zwei"
    assert len(calls) == 2
    # The record of the whole: both parts' output, and the final verdict.
    assert any(S("round.answer_cut_final", "de", tokens=6000) in t
               for t in _thoughts(result))


def test_a_full_context_window_is_said_not_continued(tmp_path, monkeypatch):
    prompt = int(OLLAMA_NUM_CTX * 0.9)
    output = OLLAMA_NUM_CTX - prompt
    calls = _install(monkeypatch, tmp_path,
                     [_record("Abgeschnitten mitten im", "length",
                              prompt=prompt, output=output)])
    result = E.run_turn("Frage", thread_id="t-ctx-full", lang="de")
    assert result["answer"] == "Abgeschnitten mitten im"
    # No continuation — it would overflow the same window again.
    assert len(calls) == 1
    thoughts = _thoughts(result)
    assert any(S("round.context_full", "de", used=prompt + output,
                 ctx=OLLAMA_NUM_CTX) in t for t in thoughts)
    assert any(S("round.answer_cut_final", "de", tokens=output) in t
               for t in thoughts)


def test_a_think_that_spends_the_budget_is_named_as_such(tmp_path, monkeypatch):
    """The empty-round salvage keeps working; when the runner says the output
    budget went into the reasoning, the note says that instead of "empty"."""
    calls = _install(monkeypatch, tmp_path,
                     [_record("", "length", output=6000, reasoning="hmm …"),
                      _answer("Antwort aus den Belegen.")])
    result = E.run_turn("Frage", thread_id="t-think-budget", lang="de")
    assert result["answer"] == "Antwort aus den Belegen."
    assert len(calls) == 2 and calls[1]["tools"] is None
    thoughts = _thoughts(result)
    assert any(S("round.think_budget", "de", tokens=6000) in t for t in thoughts)
    assert not any(S("round.empty", "de") in t for t in thoughts)


def test_a_normal_round_leaves_no_note(tmp_path, monkeypatch):
    calls = _install(monkeypatch, tmp_path, [_record("Direkte Antwort.")])
    result = E.run_turn("Frage", thread_id="t-plain", lang="de")
    assert result["answer"] == "Direkte Antwort."
    assert len(calls) == 1
    assert not _thoughts(result)


def test_the_round_anchors_the_compaction_on_the_runners_count(tmp_path, monkeypatch):
    _install(monkeypatch, tmp_path, [_record("Antwort.", prompt=5000, output=20)])
    E.run_turn("Frage", thread_id="t-anchor", lang="de")
    state = G.get_graph().get_state({"configurable": {"thread_id": "t-anchor"}})
    calib = state.values["ctx_calib"]
    assert calib["tokens"] == 5000 and calib["chars"] > 0


def test_the_anchor_only_ever_raises_the_estimate():
    msgs = [HumanMessage(content="x" * 4000)]
    assert G._est_tokens(msgs) == 1000
    # The runner counted more than the guess (schemas, dense German text):
    # the anchor wins, and growth since then is added on top.
    assert G._est_tokens(msgs, {"tokens": 3000, "chars": 4000}) == 3000
    grown = msgs + [HumanMessage(content="y" * 400)]
    assert G._est_tokens(grown, {"tokens": 3000, "chars": 4000}) == 3100
    # A runner that counted LESS (cached prefix left out) cannot talk the
    # estimate down.
    assert G._est_tokens(msgs, {"tokens": 500, "chars": 4000}) == 1000
    assert G._est_tokens(msgs, {"tokens": 0, "chars": 4000}) == 1000
    assert G._est_tokens(msgs, None) == 1000
