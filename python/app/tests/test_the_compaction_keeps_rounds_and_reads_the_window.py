"""The agent's compaction keeps ROUNDS and measures against the model's own
window; `think` reaches an OpenAI-compat service (2026-09-02).

Three things were wrong on the way to a faster turn, none of them in the
model:

  * COMPACT_KEEP_RECENT counted MESSAGES. A round with four searches is five
    messages (one assistant call plus four tool results), so the previous
    round was stubbed on every round — the agent had a one-round memory,
    searched the same thing again until MAX_STEPS ran out, and every stub
    rewrote the front of the prompt, which is exactly what a prefix cache is
    keyed on. Now the last COMPACT_KEEP_ROUNDS rounds stay whole.
  * The budget was MPA_OLLAMA_NUM_CTX for every model. A vLLM service with a
    64k window was compacted at 11k. `llm.context_window` reads the declared
    window of a compat model (MPA_OPENAI_COMPAT_NUM_CTX) and falls back to the
    Ollama figure for everything else.
  * `think` was dropped on the compat route. The finalize round, a chat title
    and the anonymiser all asked for no reasoning and got a full chain from a
    vLLM service anyway. It travels as chat_template_kwargs.enable_thinking now.

No LLM and no network anywhere here: compact_node is called with a transcript,
make_llm is inspected, and the compat POST is captured.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import (AIMessage, HumanMessage,  # noqa: E402
                                     ToolMessage)

from backend.services import llm  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph.config import S  # noqa: E402

BIG = "x" * 4000          # ~1000 tokens per tool result at CHARS_PER_TOKEN=4


def _transcript(rounds: int, calls_per_round: int = 4) -> list:
    """`rounds` rounds of an assistant call answered by `calls_per_round` fat
    tool results — the shape a real research turn has."""
    msgs = [HumanMessage(content="Frage", id="u0")]
    for r in range(rounds):
        ids = [f"c{r}-{k}" for k in range(calls_per_round)]
        msgs.append(AIMessage(
            content="", id=f"a{r}",
            tool_calls=[{"name": "search_document", "args": {"q": str(k)},
                         "id": cid} for k, cid in enumerate(ids)]))
        for k, cid in enumerate(ids):
            msgs.append(ToolMessage(content=BIG, tool_call_id=cid,
                                    id=f"t{r}-{k}"))
    return msgs


def _stubbed_ids(result: dict) -> set[str]:
    return {m.id for m in result.get("messages", [])}


def test_the_last_two_rounds_survive_a_compaction(monkeypatch):
    # Three rounds x four results ~ 12k tokens; a 16k window triggers at 11.2k
    # and targets 8k, which the first round's four results alone bring back.
    monkeypatch.setattr(llm, "OPENAI_COMPAT_NUM_CTX", {})
    monkeypatch.setattr(llm, "OLLAMA_NUM_CTX", 16384)
    msgs = _transcript(3)
    out = G.compact_node({"messages": msgs, "lang": "de", "round": 3})
    stubbed = _stubbed_ids(out)
    assert stubbed == {"t0-0", "t0-1", "t0-2", "t0-3"}
    # Rounds two and three — the evidence the model reasons over next — are
    # untouched, ids preserved for add_messages.
    assert not any(i.startswith(("t1-", "t2-")) for i in stubbed)
    assert all(m.content == S("compact.stub", "de") for m in out["messages"])


def test_a_transcript_that_two_rounds_cannot_hold_loses_the_older_of_them(monkeypatch):
    # Two rounds of eight fat results each: 16k tokens on a 12k window. Keeping
    # both rounds whole would leave the transcript over target, so the older
    # round goes as well — and the newest stays whole regardless.
    monkeypatch.setattr(llm, "OPENAI_COMPAT_NUM_CTX", {})
    monkeypatch.setattr(llm, "OLLAMA_NUM_CTX", 12000)
    msgs = _transcript(2, calls_per_round=8)
    out = G.compact_node({"messages": msgs, "lang": "de", "round": 2})
    stubbed = _stubbed_ids(out)
    assert stubbed and all(i.startswith("t0-") for i in stubbed)
    assert not any(i.startswith("t1-") for i in stubbed)


def test_a_compat_model_is_measured_against_its_own_window(monkeypatch):
    # The same 12k-token transcript: over the Ollama figure it compacts, over
    # the declared 64k window of the vLLM service it is nowhere near.
    monkeypatch.setattr(llm, "OLLAMA_NUM_CTX", 16384)
    monkeypatch.setattr(llm, "OPENAI_COMPAT_NUM_CTX",
                        {"qwen3.8-27b-int4": 65536})
    assert llm.context_window("qwen3.8-27b-int4") == 65536
    assert llm.context_window("qwen3.8-unsloth:27b-q8_0") == 16384
    assert llm.context_window(None) == 16384
    msgs = _transcript(3)
    assert G.compact_node({"messages": msgs, "lang": "de", "round": 3,
                           "model": "qwen3.8-27b-int4"}) == {}
    assert G.compact_node({"messages": msgs, "lang": "de", "round": 3,
                           "model": "qwen3.8-unsloth:27b-q8_0"})


def test_the_declared_windows_parse_like_the_service_map():
    assert llm._parse_compat_ctx("qwen3.8-27b-int4=65536, glm-5.2=131072") == {
        "qwen3.8-27b-int4": 65536, "glm-5.2": 131072}
    # A value that is not a number is not a window; it is left out, not raised
    # over — the map is read at import time.
    assert llm._parse_compat_ctx("a=big,b=0,c=-5,d=8192") == {"d": 8192}


def test_think_reaches_a_compat_service_as_the_template_switch(monkeypatch):
    captured: list[dict] = []

    def fake_post(url, payload, headers, **kw):
        captured.append(payload)
        return {"choices": [{"message": {"role": "assistant",
                                         "content": "Titel",
                                         "reasoning": "kurz überlegt"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2}}

    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS",
                        {"qwen3.8-27b-int4": "qwen38-chat-server"})
    monkeypatch.setattr(llm, "_post_json_geduldig", fake_post)
    res = llm.chat([{"role": "user", "content": "Titel?"}],
                   model="qwen3.8-27b-int4", think=False)
    assert res.text == "Titel"
    assert captured[-1]["chat_template_kwargs"] == {"enable_thinking": False}
    # The agent loop's raw call carries it too, and the chain vLLM 0.28 hands
    # back under `reasoning` lands where the Ollama callers expect it.
    msg = llm.chat_raw([{"role": "user", "content": "Frage"}],
                       model="qwen3.8-27b-int4", think=True)
    assert captured[-1]["chat_template_kwargs"] == {"enable_thinking": True}
    assert msg["thinking"] == "kurz überlegt"


def test_the_langchain_compat_model_carries_the_switch(monkeypatch):
    pytest.importorskip("langchain_openai")
    from backend.services.agentgraph import model as M
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS",
                        {"qwen3.8-27b-int4": "qwen38-chat-server"})
    llm_off = M.make_llm("qwen3.8-27b-int4", think=False)
    llm_on = M.make_llm("qwen3.8-27b-int4", think=True)
    assert llm_off.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}
    assert llm_on.extra_body == {"chat_template_kwargs": {"enable_thinking": True}}
