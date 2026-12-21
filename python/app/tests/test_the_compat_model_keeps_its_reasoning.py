"""The compat model keeps its reasoning (2026-09-26).

`langchain_openai` drops every field the official OpenAI schema does not
name — `reasoning_content`, `reasoning` — and says so in its docstring. On
the vLLM route (the chat default since 2026-09-02) that was the chain of
thought of every round, lost between the wire and `graph._reasoning`: the
browser saw "Recherchiert …" while the model reasoned, and nothing of what
it reasoned. `model.compat_chat_class()` copies the field under the key
ChatOllama uses, so both routes read alike.
"""
from __future__ import annotations

import pytest

from backend.services import llm

pytest.importorskip("langchain_openai")

from langchain_core.messages import AIMessage, AIMessageChunk  # noqa: E402

from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph import model as M  # noqa: E402
from test_a_request_carries_its_class import engine  # noqa: E402,F401

MODEL = "qwen3.8-27b-int4"
SERVICE = "qwen38-chat-server"


@pytest.fixture(autouse=True)
def _compat(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {MODEL: SERVICE})
    monkeypatch.setattr(llm, "BATCH_LANES", {})
    llm.reset_lanes()
    yield
    llm.reset_lanes()


def _chat():
    return M.compat_chat_class()(model=MODEL, api_key="dummy",
                                 base_url="http://127.0.0.1:1/v1")


def _delta(delta: dict, finish=None) -> dict:
    return {"id": "c1", "object": "chat.completion.chunk", "created": 1,
            "model": MODEL, "choices": [{"index": 0, "delta": delta,
                                         "finish_reason": finish}]}


def _stream(chat, deltas):
    out = []
    for d in deltas:
        gen = chat._convert_chunk_to_generation_chunk(_delta(d), AIMessageChunk,
                                                      None)
        if gen is not None:
            out.append(gen.message)
    return out


def test_the_compat_route_builds_the_reasoning_class():
    chat = M.make_llm(MODEL, think=True)
    assert type(chat).__name__ == "ReasoningChatOpenAI"
    assert M.compat_chat_class() is M.compat_chat_class()


@pytest.mark.parametrize("field", ["reasoning", "reasoning_content"])
def test_a_streamed_delta_keeps_its_reasoning_under_the_ollama_key(field):
    """Whichever name the engine's version uses, the graph reads one key."""
    chunks = _stream(_chat(), [{"role": "assistant", "content": ""},
                               {field: "kurz "}, {field: "überlegt"},
                               {"content": "Hallo"}, {"content": " Welt"}])
    assert [G._reasoning(c) for c in chunks] == ["", "kurz ", "überlegt", "", ""]
    assert [c.content for c in chunks] == ["", "", "", "Hallo", " Welt"]
    # The accumulated message — what the round stores and trims — carries
    # the whole chain, as it does on the ChatOllama route.
    acc = chunks[0]
    for c in chunks[1:]:
        acc = acc + c
    assert G._reasoning(acc) == "kurz überlegt"
    assert acc.content == "Hallo Welt"


def test_a_delta_without_reasoning_carries_no_key():
    chunks = _stream(_chat(), [{"role": "assistant", "content": "Nur Text"}])
    assert "reasoning_content" not in chunks[0].additional_kwargs
    assert G._reasoning(chunks[0]) == ""


def test_the_plain_openai_class_would_have_dropped_it():
    """The reason the subclass exists — pinned so an upgrade that starts
    keeping the field is noticed, and the override can go."""
    from langchain_openai import ChatOpenAI

    plain = ChatOpenAI(model=MODEL, api_key="dummy", base_url="http://127.0.0.1:1/v1")
    gen = plain._convert_chunk_to_generation_chunk(
        _delta({"reasoning": "weg"}), AIMessageChunk, None)
    assert G._reasoning(gen.message) == ""


def test_on_the_wire_the_chain_reaches_the_graph(engine):
    """Through the SDK, not a dict: the loopback engine streams `reasoning`
    deltas the way vLLM does, and every chunk the LangChain model yields
    reads back under the graph's key."""
    from langchain_core.messages import HumanMessage

    chunks = list(M.make_llm(MODEL, think=True).stream([HumanMessage("Frage")]))
    assert "".join(G._reasoning(c) for c in chunks) == "kurz überlegt"
    assert "".join(str(c.content) for c in chunks) == "Hallo Welt"
    assert engine.seen[-1]["body"]["chat_template_kwargs"] == {"enable_thinking": True}


def test_a_blocking_answer_keeps_its_reasoning_too():
    response = {"id": "c1", "object": "chat.completion", "created": 1,
                "model": MODEL,
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant",
                                         "content": "Antwort",
                                         "reasoning": "weil"}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 2}}
    result = _chat()._create_chat_result(response)
    message = result.generations[0].message
    assert isinstance(message, AIMessage)
    assert message.content == "Antwort"
    assert G._reasoning(message) == "weil"
