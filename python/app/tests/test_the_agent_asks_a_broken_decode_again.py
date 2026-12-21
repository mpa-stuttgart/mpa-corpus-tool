"""The agent asks a broken decode again, once, off the cache (vllm#55766).

On the GDN hybrid with prefix caching, vLLM 0.28 can hand back NaN logits
after a prefix hit; the sampler then emits token 0 — "!" in Qwen's vocabulary
— for the rest of the answer. The blocking compat route already asks once more
with a fresh `cache_salt` (llm._compat_chat). The agent's own two model paths
do the same now:

  * the lead's STREAMED round hangs up the moment a run of 64 appears, asks
    once more with a salted model, and keeps the salted answer;
  * a worker's blocking call does the same;
  * an answer that is broken twice keeps what it said before the run and the
    round carries on;
  * every hit is counted (`llm.degenerate_stats`): retried, recovered, failed.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import (AIMessage, AIMessageChunk,  # noqa: E402
                                     HumanMessage)

from backend.services import llm  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402

RUN = "!" * 80


@pytest.fixture()
def counts(monkeypatch):
    fresh = {"hits": 0, "retried": 0, "recovered": 0, "failed": 0}
    monkeypatch.setattr(llm, "_degenerate_counts", fresh)
    return fresh


def _state() -> dict:
    return {"messages": [HumanMessage(content="Frage")], "round": 0,
            "lang": "de", "model": "qwen3.8-27b-int4", "think": False,
            "sources": sources.new(), "tier": "manual"}


def _script(monkeypatch, *rounds):
    built: list[dict] = []

    class _Stub:
        def __init__(self, kw):
            self.kw = kw

        def stream(self, messages):
            chunks = rounds[min(len(built) - 1, len(rounds) - 1)]
            yield from chunks

    def make(model=None, **kw):
        built.append(kw)
        return _Stub(kw)

    monkeypatch.setattr(G, "make_llm", make)
    return built


def test_a_broken_round_is_asked_again_with_a_fresh_salt(monkeypatch, counts):
    built = _script(monkeypatch,
                    [AIMessageChunk(content="Die Antwort "),
                     AIMessageChunk(content=RUN[:40]),
                     AIMessageChunk(content=RUN[40:]),
                     AIMessageChunk(content="nie gelesen")],
                    [AIMessageChunk(content="Die saubere Antwort.")])
    out = G.agent_node(_state())
    assert out["messages"][-1].content == "Die saubere Antwort."
    assert "cache_salt" not in built[0]
    salt = built[1]["cache_salt"]
    assert isinstance(salt, str) and len(salt) == 32
    assert counts == {"hits": 1, "retried": 1, "recovered": 1, "failed": 0}


def test_a_round_broken_twice_keeps_what_came_before_the_run(monkeypatch,
                                                            counts):
    _script(monkeypatch,
            [AIMessageChunk(content="Teilantwort. "),
             AIMessageChunk(content=RUN)])
    out = G.agent_node(_state())
    assert out["messages"][-1].content == "Teilantwort."
    assert counts["failed"] == 1 and counts["recovered"] == 0


def test_a_broken_reasoning_chain_counts_too(monkeypatch, counts):
    built = _script(monkeypatch,
                    [AIMessageChunk(content="", additional_kwargs={
                        "reasoning_content": RUN})],
                    [AIMessageChunk(content="Antwort.")])
    out = G.agent_node(_state())
    assert out["messages"][-1].content == "Antwort."
    assert "cache_salt" in built[1]
    assert counts["hits"] == 1


def test_an_exclamation_is_not_a_broken_decode(monkeypatch, counts):
    built = _script(monkeypatch, [AIMessageChunk(content="Achtung!!! Riss.")])
    G.agent_node(_state())
    assert len(built) == 1 and counts["hits"] == 0


def test_a_worker_asks_again_off_the_cache(counts):
    calls: list = []

    class _Model:
        def __init__(self, salt):
            self.salt = salt

        def invoke(self, messages, config=None):
            calls.append(self.salt)
            return AIMessage(content=RUN if self.salt is None else "Befund.")

    msg = SA._invoke_guarded(lambda salt: _Model(salt), [], {}, "m")
    assert msg.content == "Befund."
    assert calls[0] is None and isinstance(calls[1], str)
    assert counts == {"hits": 1, "retried": 1, "recovered": 1, "failed": 0}


def test_a_streaming_worker_hangs_up_on_a_broken_decode(counts):
    """Asked whole, a broken decode ran to the worker's full budget (2,500
    tokens of "!", 30-60 s of engine time and a pool thread) before the
    salted retry. Read as a stream it is hung up on after the run, as the
    lead's round is."""
    pulled: list[int] = []
    closed: list[bool] = []

    class _Model:
        def __init__(self, salt):
            self.salt = salt

        def stream(self, messages, config=None):
            if self.salt is not None:
                return iter([AIMessageChunk(content="Befund "),
                             AIMessageChunk(content="[Quelle 1].")])

            def broken():
                try:
                    for i in range(2500):
                        pulled.append(i)
                        yield AIMessageChunk(content="!")
                finally:
                    closed.append(True)
            return broken()

    msg = SA._invoke_guarded(lambda salt: _Model(salt), [], {}, "m")
    assert isinstance(msg, AIMessage) and msg.content == "Befund [Quelle 1]."
    assert len(pulled) <= llm.DEGENERATE_RUN
    assert closed == [True]              # the response is let go at once
    assert counts == {"hits": 1, "retried": 1, "recovered": 1, "failed": 0}


def test_a_streamed_worker_call_keeps_its_tool_calls(counts):
    class _Model:
        def stream(self, messages, config=None):
            return iter([
                AIMessageChunk(content="", tool_call_chunks=[
                    {"name": "search", "args": '{"query": "Ri', "id": "c1",
                     "index": 0}]),
                AIMessageChunk(content="", tool_call_chunks=[
                    {"name": None, "args": 'ss"}', "id": None, "index": 0}]),
            ])

    msg = SA._invoke_guarded(lambda salt: _Model(), [], {}, "m")
    assert type(msg) is AIMessage
    assert [(c["name"], c["args"], c["id"]) for c in msg.tool_calls] == [
        ("search", {"query": "Riss"}, "c1")]
    assert counts["hits"] == 0


def test_a_worker_broken_twice_goes_on_without_the_run(counts):
    class _Model:
        def invoke(self, messages, config=None):
            return AIMessage(content="Anfang " + RUN)

    msg = SA._invoke_guarded(lambda salt: _Model(), [], {}, "m")
    assert msg.content == "Anfang "
    assert counts["failed"] == 1
