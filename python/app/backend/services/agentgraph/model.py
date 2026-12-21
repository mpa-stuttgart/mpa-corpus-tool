"""Local chat-model factory — ChatOllama (native /api/chat) or ChatOpenAI.

Ollama models: langchain-ollama's ChatOllama talks the NATIVE Ollama API and
honours num_ctx, so the hard-won tuning of backend.services.llm
(num_ctx=16384, keep_alive=30m, native think) carries over unchanged.
Ollama's OWN OpenAI layer — which ignores num_ctx and inflates the runner —
is still never used. Models from MPA_OPENAI_COMPAT_MODELS are a different
case: dedicated single-model services (the shared vLLM services) where
num_ctx is fixed server-side — those run over ChatOpenAI against the
orchestrator proxy.

Cold start: ChatOllama has no equivalent of llm._post_json_geduldig's patient
wake/retry. We bridge it by pre-waking the scale-to-zero service (reusing
llm.wake_service / llm.model_cold) and giving the client a generous timeout. A
hard orchestrator refusal (no VRAM) surfaces as a RuntimeError, same as the
classic engine.
"""
from __future__ import annotations

import dataclasses
import functools
from typing import Any

from mpa_corpus import sampling as sampler

from backend.services.agentgraph.config import (AGENT_MODEL, OLLAMA_BASE,
                                                 OLLAMA_KEEP_ALIVE, OLLAMA_NUM_CTX)
from backend.services.llm import KALTSTART_BUDGET_S, model_cold, wake_service


def _reasoning_of(message: Any) -> str:
    """The reasoning field of an OpenAI-compat message or delta, whichever
    name the engine used: `reasoning_content` (vLLM up to 0.10, DeepSeek) or
    `reasoning` (vLLM 0.11+). Empty when the engine sent none."""
    if not isinstance(message, dict):
        return ""
    for key in ("reasoning_content", "reasoning"):
        text = message.get(key)
        if text:
            return str(text)
    return ""


@functools.lru_cache(maxsize=1)
def compat_chat_class():
    """ChatOpenAI that keeps a provider's reasoning chain (2026-09-26).

    `langchain_openai` targets the official OpenAI schema only and drops any
    field it does not know — its own docstring says so: `reasoning_content`
    and `reasoning` are "not extracted or preserved". On the vLLM route that
    was the whole chain of thought of every round, gone between the wire and
    `graph._reasoning`: the browser saw "Recherchiert …" for the twenty
    seconds a round reasoned, and nothing of what it reasoned. The subclass
    copies the field into `additional_kwargs["reasoning_content"]`, the key
    ChatOllama uses, so the graph reads both routes the same way — streamed
    (every delta, and the accumulated chunk concatenates them) and blocking.

    Built on first use and not at import: the base install imports this
    module's neighbours without the langchain packages."""
    from langchain_core.messages import AIMessage, AIMessageChunk
    from langchain_openai import ChatOpenAI

    class ReasoningChatOpenAI(ChatOpenAI):
        def _convert_chunk_to_generation_chunk(self, chunk, default_chunk_class,
                                               base_generation_info):
            generation = super()._convert_chunk_to_generation_chunk(
                chunk, default_chunk_class, base_generation_info)
            if generation is None or not isinstance(generation.message,
                                                    AIMessageChunk):
                return generation
            choices = (chunk.get("choices")
                       or chunk.get("chunk", {}).get("choices") or [])
            if choices:
                text = _reasoning_of(choices[0].get("delta"))
                if text:
                    generation.message.additional_kwargs["reasoning_content"] = text
            return generation

        def _create_chat_result(self, response, generation_info=None):
            result = super()._create_chat_result(response, generation_info)
            dump = getattr(response, "model_dump", None)
            raw = response if isinstance(response, dict) else (
                dump() if callable(dump) else {})
            for generation, choice in zip(result.generations,
                                          raw.get("choices") or []):
                text = _reasoning_of((choice or {}).get("message"))
                if text and isinstance(generation.message, AIMessage):
                    generation.message.additional_kwargs["reasoning_content"] = text
            return result

    return ReasoningChatOpenAI


def _usage_of(response) -> tuple[int | None, int | None]:
    """Token counts of a finished LangChain call: the message's
    `usage_metadata` (both routes fill it — ChatOllama from Ollama's counts,
    ChatOpenAI from `usage`, streamed with `stream_usage`), else the
    provider's `token_usage`."""
    for generations in getattr(response, "generations", None) or ():
        for generation in generations:
            usage = getattr(getattr(generation, "message", None),
                            "usage_metadata", None)
            if usage:
                return usage.get("input_tokens"), usage.get("output_tokens")
    usage = (getattr(response, "llm_output", None) or {}).get("token_usage") or {}
    return usage.get("prompt_tokens"), usage.get("completion_tokens")


def usage_callback(name: str):
    """A callback that counts every call of a research model for whoever the
    turn is (`backend.data.usage.record`): the lead agent's node and a
    worker set the purpose and group around their calls, and a sync
    LangChain call reports its end on the caller's thread."""
    from langchain_core.callbacks import BaseCallbackHandler

    from backend.data.usage import record

    class _Usage(BaseCallbackHandler):
        def on_llm_end(self, response, **kwargs) -> None:
            prompt, completion = _usage_of(response)
            record.spent(name, prompt, completion)

    return _Usage()


def make_llm(model: str | None = None, *, think: bool = False,
             tools: list | None = None, num_predict: int = 3000,
             temperature: float | None = None,
             request_class: str | None = None,
             cache_salt: str | None = None):
    """A chat model bound to the report tools. Ollama models run over
    ChatOllama (`think` maps to the native reasoning flag, qwen3); models from
    MPA_OPENAI_COMPAT_MODELS (e.g. qwen3.8-27b-int4 on qwen38-chat-server)
    run over ChatOpenAI against the orchestrator proxy — `think`
    travels as the chat template's `enable_thinking` switch (vLLM passes
    `chat_template_kwargs` through; a template without the switch ignores it),
    so the finalize round of a turn answers without a reasoning chain on a
    vLLM service too. The chain a vLLM service streams (`reasoning_content`
    or `reasoning`, by version) reaches graph._reasoning only through
    `compat_chat_class()` — plain ChatOpenAI drops it. Kept out of
    the module top level so the base install can import
    backend.services.agentgraph.config without pulling langchain packages.

    `request_class` is what every request of the returned model is sent as
    (`llm.REQUEST_PRIORITY`); unset, it is the class current where the model
    is BUILT — a LangGraph node inherits the class of the thread that runs the
    graph, a pool thread does not and has to name it. On the ChatOpenAI route
    it becomes the `X-Vllm-Priority` header, and a class that has to wait for
    a batch lane gets a client whose every request holds a place in it. The
    ChatOllama route has no priority and ignores the class.

    `cache_salt` keeps every request of the returned model off the engine's
    cached prefixes (vLLM's per-request `cache_salt`) — for the one retry
    after a degenerate answer (vllm#55766, `llm.looks_degenerate`). Ollama
    has no prefix cache that could hand back NaN and ignores it."""
    from backend.services.llm import compat_service

    name = model or AGENT_MODEL
    # The same sampler the rest of the house decodes with, and for the same
    # reason: a bare temperature of 0.2 with everything else left to whatever
    # the model's own Modelfile happens to ship is how a turn ends up emitting
    # `". "` four hundred times. LangChain is the only route out of this
    # module, so the values are handed over as its keyword arguments rather
    # than as an `options` block.
    draw = sampler.PROSE if temperature is None else dataclasses.replace(
        sampler.PROSE, temperature=float(temperature))
    if compat_service(name):
        return _compat_llm(name, think=think, tools=tools,
                           num_predict=num_predict, draw=draw,
                           request_class=request_class, cache_salt=cache_salt)
    return _ollama_llm(model, think=think, tools=tools,
                       num_predict=num_predict, draw=draw)


def _compat_llm(name: str, *, think: bool, tools: list | None,
                num_predict: int, draw, request_class: str | None,
                cache_salt: str | None):
    """`make_llm` on the ChatOpenAI route (a MPA_OPENAI_COMPAT_MODELS name)."""
    from backend.services.llm import (compat_base, lane_http_client,
                                      priority_headers)

    ChatOpenAI = compat_chat_class()

    # Resolved here and not per request: the SDK sends from whatever
    # thread LangChain happens to run it on.
    extra: dict = {}
    client = lane_http_client(name, request_class)
    if client is not None:
        extra["http_client"] = client
    body: dict = {"chat_template_kwargs": {"enable_thinking": bool(think)}}
    if cache_salt:
        body["cache_salt"] = cache_salt
    llm = ChatOpenAI(
        default_headers=priority_headers(name, request_class),
        **extra,
        model=name,
        base_url=compat_base(name),
        api_key="dummy",   # in-house service, no auth — SDK insists on one
        max_tokens=num_predict,
        timeout=KALTSTART_BUDGET_S + 120,
        max_retries=1,
        extra_body=body,
        # The counts of a streamed round arrive only when asked for; they
        # are what a group's usage is counted in (`usage_callback`).
        stream_usage=True,
        callbacks=[usage_callback(name)],
        # `as_openai` and not the native names: this branch is a strict
        # OpenAI schema, and an unknown field is a rejected request rather
        # than a slightly different decode.
        **draw.as_openai(),
    )
    return llm.bind_tools(tools) if tools else llm


def _ollama_llm(model: str | None, *, think: bool, tools: list | None,
                num_predict: int, draw):
    """`make_llm` on the ChatOllama route — refused with a sentence when
    there is no Ollama (`llm.ollama_url`), before a client without a host."""
    from langchain_ollama import ChatOllama

    from backend.services.llm import ollama_url
    ollama_url("")

    kwargs = dict(
        model=model or AGENT_MODEL,
        base_url=OLLAMA_BASE,
        num_ctx=OLLAMA_NUM_CTX,
        keep_alive=OLLAMA_KEEP_ALIVE,
        num_predict=num_predict,
        temperature=draw.temperature,
        top_p=draw.top_p,
        top_k=draw.top_k,
        repeat_penalty=draw.repeat_penalty,
        repeat_last_n=draw.repeat_last_n,
        reasoning=bool(think),
        # Generous socket timeout so a cold model load is waited out, not dropped.
        client_kwargs={"timeout": KALTSTART_BUDGET_S + 120},
        callbacks=[usage_callback(model or AGENT_MODEL)],
    )
    try:
        llm = ChatOllama(**kwargs)
    except TypeError:  # older langchain-ollama without one of the keywords
        # Dropped one at a time, most optional first, so an old client loses
        # the reasoning flag or a sampler knob rather than the whole turn.
        for optional in ("repeat_last_n", "repeat_penalty", "top_k", "top_p",
                         "reasoning"):
            kwargs.pop(optional, None)
            try:
                llm = ChatOllama(**kwargs)
                break
            except TypeError:
                continue
        else:
            raise
    return llm.bind_tools(tools) if tools else llm


def prewarm(model: str, lang: str) -> str | None:
    """Wake the scale-to-zero serving pod (Ollama or an OpenAI-compat service)
    before the first turn if it is cold. Returns None on success/awake, or the
    orchestrator's refusal reason (no VRAM) — the engine turns that into a
    speaking error instead of a silent hang.

    An Ollama pod awake is not an Ollama model resident: nothing but a
    request loads it, and `model_cold` reads residency (`/api/ps`). So a
    model Ollama serves is also LOADED, on a thread of its own, and every
    caller that waits on `model_cold` gets it from here. Until 2026-10-06
    only the plan door did: a chat turn against an awake pod whose model had
    been unloaded woke a pod that was already up, waited the whole cold-start
    budget for a model nobody asked for, and failed — where the load takes
    seconds. A compat service serves exactly one model and needs no load."""
    from backend.services.llm import compat_service, load_ollama_in_background

    if not model_cold(model):
        return None
    service = compat_service(model)
    reason = wake_service(lang, service or "ollama")
    if reason is None and not service:
        load_ollama_in_background(model)
    return reason
