"""A follow-up is a new turn for what a turn counts (2026-10-15).

Seen live on the shared vLLM services: the first answer of a thread spent
its one repair (`verify_repairs`), and the follow-up — a swarm, with three
claims its pages did not carry — was checked and left as it was, because
the counter came along in the thread's checkpoint. The same holds for the
ledger's dry rounds and the rounds of nothing but repeats:
each is "this turn", so a new turn starts them again. Answering the
agent's own question continues the SAME turn and keeps them.

No model and no network: the stream is captured, not run.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import engine as E  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402

PER_TURN = {"verify_repairs": 0, "dry_rounds": 0, "stalled": 0}


@pytest.fixture()
def captured(monkeypatch):
    seen: list[dict] = []
    monkeypatch.setattr(E, "_stream", lambda config, gi, lang, tid, model:
                        seen.append(gi) or iter(()))
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(E, "_prewarm_state", lambda run_id, config_id: None)
    monkeypatch.setattr(E, "_prewarm_worker", lambda worker, lead: None)
    SC.reset()
    return seen


def _spent_thread(pending: dict | None = None) -> dict:
    """A thread whose last turn spent its repair, ran dry twice and
    repeated itself."""
    return {"messages": [HumanMessage(content="Was zeigt 752329?"),
                         AIMessage(content="Antwort")], "round": 7,
            "lang": "de", "model": "m", "think": True, "filters": None,
            "config_id": None, "sources": sources.new(),
            "memory": [], "pending": pending, "tier": C.TIER_MANUAL,
            "worker_model": None,
            "verify_repairs": 1, "dry_rounds": 2, "stalled": 1}


def test_a_follow_up_starts_its_own_checks(captured):
    list(E._resume_stream({}, "t1", _spent_thread(), "Und 2019?", None))
    gi = captured[-1]
    assert {k: gi.get(k) for k in PER_TURN} == PER_TURN


def test_a_follow_up_with_subagents_starts_its_own_checks(captured):
    list(E._resume_stream({}, "t1", _spent_thread(), "Warum?", None,
                          subagents=True))
    gi = captured[-1]
    assert gi["tier"] == C.TIER_SWARM
    assert {k: gi.get(k) for k in PER_TURN} == PER_TURN


def test_an_answer_to_the_agents_question_keeps_the_turns_count(captured):
    pending = {"kind": "ask_user", "tool_call_id": "c1"}
    thread = _spent_thread(pending)
    thread["messages"].append(AIMessage(content="", tool_calls=[
        {"name": "ask_user", "args": {"question": "Welcher?"}, "id": "c1"}]))
    list(E._resume_stream({}, "t1", thread, "Der erste", None))
    gi = captured[-1]
    assert gi["round"] == 7
    assert not any(k in gi for k in PER_TURN)
