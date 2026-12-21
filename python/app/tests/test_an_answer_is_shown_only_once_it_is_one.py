"""An answer is shown only once it is one (2026-11-06).

The model's words of a round streamed as the answer from their first token.
A round that then called a tool took them back (`answer`/`discard`) and put
them at the end of the folded reasoning: on the page an answer appeared,
vanished, and its text was gone from view. Now the words are held until it
is known what they are (`graph.ANSWER_CLAIM_CHARS`, or a citation): words
beside a tool call are said as an intermediate message (`said` on the
round's `thought`/`done`), and the answer streams as the answer.
"""
from __future__ import annotations

import json

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import AIMessageChunk  # noqa: E402

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import engine as E  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402

LEAD = "qwen3.8-27b-int4"
QUESTION = "Welche Bewertungsgruppe hat Bericht 752329?"


class _Lead:
    def __init__(self, rounds: list, calls: list):
        self.rounds, self.calls = rounds, calls

    def stream(self, messages):
        self.calls.append(1)
        yield from self.rounds[min(len(self.calls) - 1, len(self.rounds) - 1)]


def _words_then_search(words: str) -> list:
    """A round that writes, then calls a tool — as vLLM streams it: the
    content first, the tool call after."""
    return [*(AIMessageChunk(content=word) for word in _pieces(words)),
            AIMessageChunk(content="", tool_call_chunks=[
                {"name": "search", "args": json.dumps({"query": "Bewertungsgruppe"}),
                 "id": "c1", "index": 0}])]


def _answer(text: str) -> list:
    return [AIMessageChunk(content=piece) for piece in _pieces(text)]


def _pieces(text: str) -> list[str]:
    return [text[i:i + 7] for i in range(0, len(text), 7)]


@pytest.fixture()
def rounds(tmp_path, monkeypatch):
    script: list = []
    calls: list = []
    monkeypatch.setattr(G, "make_llm", lambda model=None, **kw: _Lead(script, calls))

    def dispatch(reg, mem, name, args, filters, lang, config_id, *a, **kw):
        n = sources.register(reg, "bericht-752329.pdf", "S. 1")
        return f"[Quelle {n}] bericht-752329.pdf S. 1: Gruppe B", 1, []

    monkeypatch.setattr(G, "dispatch_readonly", dispatch)
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(E, "_prewarm_state", lambda run_id, config_id: None)
    monkeypatch.setattr(E, "AGENT_MODEL", LEAD)
    monkeypatch.setattr(G, "CHECKPOINT_SQLITE", str(tmp_path / "checkpoints.db"))
    monkeypatch.setattr(G, "_GRAPH", None)
    monkeypatch.setattr(G, "_SAVER", None)
    # The side calls of a round have models of their own; none is scripted.
    for flag in ("LEDGER", "VERIFY"):
        if hasattr(C, flag):
            monkeypatch.setattr(C, flag, False)
    SC.reset()
    yield script
    SC.reset()


def _turn(thread: str) -> list[dict]:
    out = []
    for ev in E.run_turn_events(QUESTION, model=LEAD, lang="de", thread_id=thread):
        if isinstance(ev, dict):
            out.append(ev)
        elif isinstance(ev, str) and ev.startswith("data:"):
            payload = ev[5:].strip()
            if payload and payload != "[DONE]":
                out.append(json.loads(payload))
    return out


def _phases(events: list[dict], node: str, round_no: int) -> list[dict]:
    return [ev for ev in events
            if ev.get("type") == "phase" and ev.get("node") == node
            and ev.get("round") == round_no]


def _rounds_of(events: list[dict], node: str) -> list[int]:
    return sorted({ev["round"] for ev in events
                   if ev.get("type") == "phase" and ev.get("node") == node
                   and isinstance(ev.get("round"), int)})


def test_words_beside_a_tool_call_are_said_and_never_shown_as_the_answer(rounds):
    rounds[:] = [_words_then_search("Ich sehe mir zuerst die Berichte an."),
                 _answer("Bericht 752329 nennt die Bewertungsgruppe B [Quelle 1].")]
    events = _turn("t-said")
    first, last = _rounds_of(events, "thought")[0], max(_rounds_of(events, "answer"))
    # The comment round: no answer at all, not even one taken back.
    assert _phases(events, "answer", first) == []
    done = [ev for ev in _phases(events, "thought", first) if ev["status"] == "done"]
    assert done and done[-1]["said"] == "Ich sehe mir zuerst die Berichte an."
    assert "Berichte an" not in done[-1]["text"]
    # The answer round streams its answer.
    statuses = [ev["status"] for ev in _phases(events, "answer", last)]
    assert statuses[0] == "active" and "delta" in statuses and "discard" not in statuses
    text = "".join(ev.get("delta", "") for ev in _phases(events, "answer", last))
    assert text == "Bericht 752329 nennt die Bewertungsgruppe B [Quelle 1]."


def test_a_short_answer_without_a_tool_call_is_the_answer(rounds):
    rounds[:] = [_answer("Gruppe B.")]
    events = _turn("t-short")
    answer = [ev for ev in events if ev.get("type") == "phase" and ev.get("node") == "answer"]
    assert [ev["status"] for ev in answer][:2] == ["active", "delta"]
    assert "".join(ev.get("delta", "") for ev in answer) == "Gruppe B."
    assert all(not ev.get("said") for ev in events if ev.get("node") == "thought")


def test_words_long_enough_to_read_as_the_answer_are_taken_back_and_said(rounds):
    long_comment = ("Ich gehe die Berichte der Reihe nach durch und prüfe jeweils, "
                    "ob die Bewertungsgruppe genannt wird. ") * 4
    assert len(long_comment) > G.ANSWER_CLAIM_CHARS
    rounds[:] = [_words_then_search(long_comment), _answer("Gruppe B [Quelle 1].")]
    events = _turn("t-long")
    first = _rounds_of(events, "answer")[0]
    statuses = [ev["status"] for ev in _phases(events, "answer", first)]
    assert statuses[0] == "active" and statuses[-1] == "discard"
    done = [ev for ev in _phases(events, "thought", first) if ev["status"] == "done"]
    assert done and done[-1]["said"] == long_comment.strip()


def test_the_reasoning_settles_when_the_model_starts_writing(rounds):
    rounds[:] = [[AIMessageChunk(content="", additional_kwargs={"reasoning_content": "Erst suchen."}),
                  *_words_then_search("Ich suche.")],
                 _answer("Gruppe B [Quelle 1].")]
    events = _turn("t-settle")
    first = _rounds_of(events, "thought")[0]
    statuses = [ev["status"] for ev in _phases(events, "thought", first)]
    assert statuses[:3] == ["active", "delta", "settle"]
    assert statuses[-1] == "done"


def test_a_citation_claims_the_answer_at_once():
    assert G._reads_as_answer("Gruppe B [Quelle 1]")
    assert G._reads_as_answer("Group B [Source 2]")
    assert not G._reads_as_answer("Ich suche weiter.")
    assert G._reads_as_answer("x" * G.ANSWER_CLAIM_CHARS)
