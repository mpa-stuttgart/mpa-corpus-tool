"""An empty agent round must not end the turn with a blank answer (2026-08-17).

Both local models occasionally end a round with NEITHER content NOR a tool
call — qwen3.8 after a long think (reasoning present, content empty), nemotron3
right after tool results (nothing at all). The router reads "no tool calls" as
"the model answered", so such a round used to end the turn with an EMPTY answer:
the user saw a blank bubble and had to ask "what did you find?", and an eval
item died with "no final answer (status done)".

The recovery mirrors the broken-tool-call salvage that already exists: ONE
forced round without tools and without reasoning, nudged by the finalize
instruction to answer from the evidence gathered so far — said out loud in the
thought, never retried more than once.

No LLM and no network: make_llm is stubbed with a scripted sequence of rounds.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import AIMessageChunk  # noqa: E402

from backend.services.agentgraph import engine as E  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph.config import S  # noqa: E402


def _reasoning_only() -> list[AIMessageChunk]:
    """A round as the failing models produce it: some thinking, no content, no
    tool call."""
    return [AIMessageChunk(content="",
                           additional_kwargs={"reasoning_content": "hmm …"})]


def _answer(text: str) -> list[AIMessageChunk]:
    return [AIMessageChunk(content=text)]


def _tool_call(name: str, args: str) -> list[AIMessageChunk]:
    return [AIMessageChunk(content="", tool_call_chunks=[
        {"name": name, "args": args, "id": "c1", "index": 0}])]


def _install(monkeypatch, tmp_path, rounds: list[list[AIMessageChunk]]):
    """Stub make_llm with a scripted sequence; record what each call was given.
    Returns the record: one {"think", "tools", "messages"} dict per LLM call."""
    calls: list[dict] = []

    class _Stub:
        def __init__(self, think, tools):
            self.think, self.tools = think, tools

        def stream(self, messages):
            calls.append({"think": self.think,
                          "tools": (None if self.tools is None else
                                    [t["function"]["name"] for t in self.tools]),
                          "messages": list(messages)})
            yield from rounds[min(len(calls) - 1, len(rounds) - 1)]

    monkeypatch.setattr(G, "make_llm",
                        lambda model=None, *, think=False, tools=None, **kw:
                        _Stub(think, tools))
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(G, "CHECKPOINT_SQLITE", str(tmp_path / "checkpoints.db"))
    monkeypatch.setattr(G, "_GRAPH", None)
    monkeypatch.setattr(G, "_SAVER", None)
    return calls


def test_an_empty_round_is_finished_without_tools(tmp_path, monkeypatch):
    calls = _install(monkeypatch, tmp_path,
                     [_reasoning_only(), _answer("Antwort aus den Belegen.")])
    result = E.run_turn("Welche Berichte gibt es zu 1.4301?",
                        thread_id="t-empty", lang="de")
    assert result["status"] == "done"
    assert result["answer"] == "Antwort aus den Belegen."
    # Exactly one retry: without tools, without reasoning, nudged to answer.
    assert len(calls) == 2
    assert calls[0]["tools"] and calls[1]["tools"] is None
    assert calls[1]["think"] is False
    assert calls[1]["messages"][-1].content == S("finalize.instruction", "de")
    # The recovery is said out loud, not hidden: the note lands in the thought.
    trace = result["derivation"]["trace"]
    thoughts = [e["text"] for e in trace if e.get("kind") == "thought"]
    assert any(S("round.empty", "de") in t for t in thoughts)


def test_a_round_with_no_chunks_at_all_is_recovered_too(tmp_path, monkeypatch):
    """The stream can end without a single chunk (acc stays None) — same hole,
    same recovery."""
    calls = _install(monkeypatch, tmp_path, [[], _answer("Doch eine Antwort.")])
    result = E.run_turn("Frage", thread_id="t-nochunk", lang="de")
    assert result["status"] == "done"
    assert result["answer"] == "Doch eine Antwort."
    assert len(calls) == 2 and calls[1]["tools"] is None


def test_a_normal_answer_round_is_not_retried(tmp_path, monkeypatch):
    calls = _install(monkeypatch, tmp_path, [_answer("Direkte Antwort.")])
    result = E.run_turn("Frage", thread_id="t-normal", lang="de")
    assert result["answer"] == "Direkte Antwort."
    assert len(calls) == 1


def test_a_tool_call_round_is_not_treated_as_empty(tmp_path, monkeypatch):
    """Empty CONTENT beside a tool call is the normal shape of a research round —
    it must loop into the tools node, not into the forced answer. memory_write
    needs no index, so the round runs against the real tools node."""
    calls = _install(monkeypatch, tmp_path,
                     [_tool_call("memory_write", '{"note": "Merker"}'),
                      _answer("Antwort nach dem Werkzeug.")])
    result = E.run_turn("Frage", thread_id="t-tool", lang="de")
    assert result["answer"] == "Antwort nach dem Werkzeug."
    # Both agent rounds ran WITH tools — the salvage never fired.
    assert len(calls) == 2
    assert calls[0]["tools"] and calls[1]["tools"]


def test_a_retry_that_stays_empty_ends_the_turn(tmp_path, monkeypatch):
    """When even the forced round says nothing, the turn ends (empty answer,
    detectable by the eval worker) instead of looping."""
    calls = _install(monkeypatch, tmp_path, [_reasoning_only(), []])
    result = E.run_turn("Frage", thread_id="t-still-empty", lang="de")
    assert result["status"] == "done"
    assert result["answer"] == ""
    assert len(calls) == 2
