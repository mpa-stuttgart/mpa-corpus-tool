"""A model gateway's bracketed failure marker is not an assistant answer.

The upstream can answer HTTP 200 and still return ``[Verbindungsfehler]`` as
the complete generated text.  That marker must stay out of both the live answer
and the checkpoint.  One fresh call may recover a transient routing problem;
the second marker ends through the ordinary error channel.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import AIMessageChunk  # noqa: E402

from backend.services.agentgraph import engine as E  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from test_agent_empty_round import _answer, _install  # noqa: E402


def _marker() -> list[AIMessageChunk]:
    # Split exactly as a streamed response may arrive: the prefix filter has to
    # hold every part until it knows whether this is real prose or the marker.
    return [AIMessageChunk(content="["),
            AIMessageChunk(content="Verbindungs"),
            AIMessageChunk(content="fehler]\n")]


def test_a_gateway_marker_is_retried_once_and_never_streamed(tmp_path, monkeypatch):
    calls = _install(monkeypatch, tmp_path,
                     [_marker(), _answer("Antwort nach neuem Versuch.")])
    emitted: list[dict] = []
    monkeypatch.setattr(G, "_writer", lambda: emitted.append)

    result = E.run_turn("Frage", thread_id="t-marker-retry", lang="de")

    assert result["answer"] == "Antwort nach neuem Versuch."
    assert len(calls) == 2
    deltas = "".join(ev.get("delta", "") for ev in emitted)
    assert "Verbindungsfehler" not in deltas


def test_two_gateway_markers_take_the_error_path_and_are_not_checkpointed(
        tmp_path, monkeypatch):
    calls = _install(monkeypatch, tmp_path, [_marker(), _marker()])
    emitted: list[dict] = []
    monkeypatch.setattr(G, "_writer", lambda: emitted.append)

    with pytest.raises(RuntimeError, match="zweimal"):
        E.run_turn("Frage", thread_id="t-marker-fails", lang="de")

    assert len(calls) == 2
    assert "Verbindungsfehler" not in "".join(
        ev.get("delta", "") for ev in emitted)
    state = G.get_graph().get_state(
        {"configurable": {"thread_id": "t-marker-fails"}})
    assert all("Verbindungsfehler" not in str(getattr(msg, "content", ""))
               for msg in state.values["messages"])
