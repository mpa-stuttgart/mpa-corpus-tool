"""A reopened chat continues on a fresh thread, rebuilt from its transcript.

The stored chat (or a stored comparison column) holds the answer transcript,
not the graph state, so `resume_chat_id` rebuilds a thread from it: the turns
as Human/AI messages, the citation registry restored under its original
numbers (so the old [n] markers keep pointing).

No LLM and no network: the graph stream is stubbed; what is checked is the
input the rebuild produces.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage  # noqa: E402

from backend.services.agentgraph import engine as E  # noqa: E402


@pytest.fixture
def sent(monkeypatch) -> list[dict]:
    """Catch the graph input a rebuild would run, instead of running it."""
    seen: list[dict] = []
    monkeypatch.setattr(E, "_stream",
                        lambda config, gi, lang, tid, model: seen.append(gi) or iter(()))
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    return seen


def _stored_chat() -> dict:
    """A stored chat as the history hands it to the rebuild."""
    return {"meta": {"lang": "de", "model": None, "run_id": None},
            "messages": [
                {"role": "user", "content": "Welche Berichte gibt es zu 1.4301?",
                 "sources": []},
                {"role": "agent",
                 "content": "Zwei Berichte nennen den Werkstoff [1].",
                 "sources": [{"no": 1, "file": "B1.pdf", "place": "S. 3"}]},
            ]}


# --- The engine: the rebuilt thread carries the conversation -----------------

def test_the_rebuilt_thread_carries_the_conversation(sent):
    list(E._resume_from_chat_events(_stored_chat(), "Und die Härtewerte dazu?"))
    gi = sent[-1]
    msgs = gi["messages"]
    assert isinstance(msgs[0], SystemMessage)
    assert isinstance(msgs[1], HumanMessage)
    assert msgs[1].content == "Welche Berichte gibt es zu 1.4301?"
    assert isinstance(msgs[2], AIMessage)
    assert msgs[2].content == "Zwei Berichte nennen den Werkstoff [1]."
    # The first question of the new thread is the answer it is continued with.
    assert isinstance(msgs[-1], HumanMessage)
    assert "Und die Härtewerte dazu?" in msgs[-1].content


def test_the_citations_keep_their_numbers(sent):
    """A stored chat carries each answer's citations so the rebuilt registry keeps
    the numbering the old [n] markers point into — without it, the next answer
    would cite [1] over a different report than the transcript above it."""
    list(E._resume_from_chat_events(_stored_chat(), "Weiter"))
    reg = sent[-1]["sources"]
    assert reg["info"]["1"]["file"] == "B1.pdf"
