"""The round cap is a runaway guard, not an effort budget (2026-11-30).

The lead's MAX_STEPS was 20 and cut off research that was still moving. What
stops a turn is the model's own answer, the ledger (a forced answer after
LEDGER_FORCE_ROUNDS dry rounds), "answer now" and the user; the cap sits where
only a stuck loop reaches it, and reaching it is logged for the comparison lab.

  * a run that keeps making progress is not cut off before the guard;
  * the ledger still forces the answer after LEDGER_FORCE_ROUNDS dry rounds,
    long before the guard;
  * at the guard the round runs without tools, and the log says so.

No LLM and no network: make_llm and the ledger model are scripted.
"""
from __future__ import annotations

import logging

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import AIMessageChunk  # noqa: E402

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import engine as E  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph import ledger as L  # noqa: E402


def _answer(text: str) -> list[AIMessageChunk]:
    return [AIMessageChunk(content=text)]


def _note(i: int) -> list[AIMessageChunk]:
    """A tool round with arguments of its own, so the exact-repeat brake
    never reads it as a loop."""
    return [AIMessageChunk(content="", tool_call_chunks=[
        {"name": "memory_write", "args": f'{{"note": "Merker {i}"}}',
         "id": f"c{i}", "index": 0}])]


def _install(monkeypatch, tmp_path, rounds, ledger_lines=None):
    calls: list[dict] = []

    class _Stub:
        def __init__(self, tools):
            self.tools = tools

        def stream(self, messages):
            calls.append({"tools": self.tools is not None})
            if self.tools is None:      # a forced round can only answer
                yield from rounds[-1]
                return
            yield from rounds[min(len(calls) - 1, len(rounds) - 1)]

    monkeypatch.setattr(G, "make_llm",
                        lambda model=None, *, think=False, tools=None, **kw:
                        _Stub(tools))
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(G, "CHECKPOINT_SQLITE", str(tmp_path / "checkpoints.db"))
    monkeypatch.setattr(G, "_GRAPH", None)
    monkeypatch.setattr(G, "_SAVER", None)
    if ledger_lines is None:
        monkeypatch.setattr(L, "ledger_model", lambda: None)
    else:
        monkeypatch.setattr(G, "current_request_class", lambda: "interactive")
        monkeypatch.setattr(L, "ledger_model", lambda: "small")
        monkeypatch.setattr(L, "ask", lambda *a, **kw: L.read(ledger_lines))
    return calls


def test_the_defaults_are_guards_not_budgets():
    assert C.MAX_STEPS == 60 and C.SWARM_LIVE_MAX_STEPS == 60
    # Waves nobody watches keep their budget.
    assert C.SWARM_WORKER_MAX_STEPS == 8
    # The ledger stops a dry run long before the guard would.
    assert C.LEDGER_FORCE_ROUNDS < C.MAX_STEPS


def test_a_run_that_moves_is_not_cut_off_before_the_guard(tmp_path, monkeypatch):
    moving = 30          # more rounds than the old cap of 20
    calls = _install(monkeypatch, tmp_path,
                     [_note(i) for i in range(moving)] + [_answer("Fertig.")])
    result = E.run_turn("Frage", thread_id="t-moving", lang="de")
    assert result["status"] == "done" and result["answer"] == "Fertig."
    assert len(calls) == moving + 1
    # Every round had its tools: nothing finalized it before the model answered.
    assert all(c["tools"] for c in calls)


def test_the_ledger_still_forces_the_answer(tmp_path, monkeypatch):
    calls = _install(monkeypatch, tmp_path,
                     [_note(i) for i in range(40)] + [_answer("Fertig.")],
                     ledger_lines="BUCH: fortschritt=nein | schleife=ja")
    result = E.run_turn("Frage", thread_id="t-dry", lang="de")
    assert result["status"] == "done"
    # LEDGER_FORCE_ROUNDS tool rounds without progress, then one round
    # without tools that answers.
    assert len(calls) == C.LEDGER_FORCE_ROUNDS + 1
    assert all(c["tools"] for c in calls[:-1]) and not calls[-1]["tools"]


def test_at_the_guard_the_round_answers_and_says_so(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(G, "MAX_STEPS", 3)
    calls = _install(monkeypatch, tmp_path,
                     [_note(i) for i in range(3)] + [_answer("Aus dem, was da ist.")])
    with caplog.at_level(logging.WARNING, logger=G.__name__):
        result = E.run_turn("Frage", thread_id="t-guard", lang="de")
    assert result["answer"] == "Aus dem, was da ist."
    assert [c["tools"] for c in calls] == [True, True, True, False]
    assert any("agent guard reached" in r.getMessage() for r in caplog.records)
