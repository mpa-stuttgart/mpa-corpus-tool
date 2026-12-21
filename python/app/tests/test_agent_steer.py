"""Saying something INTO a running research (2026-08-12).

The round caps stopped being research budgets and became runaway guards, which
only works if the person watching can do more than stop the run. Steering is
that: the stream is aborted to deliver the text, and the SAME turn resumes with
it as an interjection.

Two things would break silently, and both are invisible from the outside:

  * the round count. A steer that resets it hands a turn which has already run
    fifteen rounds a fresh twenty — exactly the runaway the cap is there for.
  * the transcript. The abort can land between an agent round and its tools
    node, leaving an assistant tool call nobody answered. Appending a user
    message after that produces a transcript the model cannot be called with.

No LLM: the graph stream is stubbed, so what is checked is the input the resume
builds.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402

from backend.services.agentgraph import engine as E  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402


@pytest.fixture
def sent(monkeypatch) -> list[dict]:
    """Catch the graph input a resume would run, instead of running it."""
    seen: list[dict] = []

    def _fake_stream(config, graph_input, lang, tid, model):
        seen.append(graph_input)
        return iter(())

    monkeypatch.setattr(E, "_stream", _fake_stream)
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    return seen


def _values(messages: list, round_no: int = 7) -> dict:
    return {"messages": messages, "round": round_no, "lang": "de",
            "model": "qwen3:32b", "think": True, "filters": None,
            "config_id": None, "user": {"id": "u1", "name": "pruefer"},
            "sources": sources.new(), "memory": ["Notiz"], "pending": None}


def _resume(v: dict, text: str, sent: list[dict]) -> dict:
    list(E._resume_stream({}, "t1", v, text, None, steer=True))
    assert sent, "the resume never reached the graph"
    return sent[-1]


def test_the_interjection_reaches_the_turn_as_a_correction(sent):
    graph_input = _resume(_values([AIMessage(content="Zwischenstand")]),
                          "Lass die 90er-Berichte weg", sent)
    msgs = graph_input["messages"]
    assert len(msgs) == 1
    assert isinstance(msgs[0], HumanMessage)
    # Framed as an interjection, not as a new question — otherwise the agent
    # starts over on it and throws away what it has already established.
    assert "Lass die 90er-Berichte weg" in msgs[0].content
    assert graph_input["finalize"] is False
    # With the id it is held under until the thread shows it (a continuation
    # aborted before that hands it to the next one).
    [steer] = graph_input["trace"]
    assert (steer["kind"], steer["text"]) == ("steer", "Lass die 90er-Berichte weg")
    assert steer["id"]


def test_the_round_count_is_kept(sent):
    graph_input = _resume(_values([AIMessage(content="…")], round_no=15),
                          "anders herum", sent)
    # The same piece of research, redirected — not a fresh allowance.
    assert graph_input["round"] == 15


def test_what_the_turn_gathered_travels_along(sent):
    v = _values([AIMessage(content="…")])
    graph_input = _resume(v, "anders herum", sent)
    # Sources, memory and the person come from the checkpoint: a correction
    # must not cost the turn its evidence, nor the turn its person.
    assert graph_input["sources"] is v["sources"]
    assert graph_input["memory"] == ["Notiz"]
    assert graph_input["user"] == {"id": "u1", "name": "pruefer"}
    assert graph_input["pending"] is None


def test_a_tool_call_the_abort_interrupted_is_closed_first(sent):
    interrupted = AIMessage(content="", tool_calls=[
        {"name": "search", "args": {"query": "Schweißnaht"}, "id": "c1"},
        {"name": "search", "args": {"query": "Bewertungsgruppe"}, "id": "c2"}])
    graph_input = _resume(_values([interrupted]), "such lieber nach Rissen", sent)
    msgs = graph_input["messages"]
    # One stub per open call, then the interjection — in that order, or the
    # transcript is invalid the moment the model is called with it.
    assert [type(m) for m in msgs] == [ToolMessage, ToolMessage, HumanMessage]
    assert [m.tool_call_id for m in msgs[:2]] == ["c1", "c2"]


def test_an_empty_interjection_is_not_one(sent):
    # Falls through to the ordinary resume path (a follow-up), which is what an
    # empty steer would have to mean — and it must not silently do nothing.
    list(E._resume_stream({}, "t1", _values([AIMessage(content="…")]), "   ",
                          None, steer=True))
    assert sent and sent[-1]["round"] == 0
