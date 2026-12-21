"""LLM access — local only (GDPR line, decision 2026-07-10).

All report content stays in-house: every LLM call (RAG, agent, ingest) goes to
a local model service — an OpenAI-compatible engine (vLLM), behind the GPU
orchestrator's proxy or at an address of its own, or a native Ollama. There is
no cloud path anymore — earlier Anthropic/LiteLLM routes were removed.

Why native /api/chat instead of an OpenAI-compatible endpoint: Ollama's OpenAI
layer ignores num_ctx, a model load takes the deployment default — the runner
then does not fit next to the ingest model on the GPU and the request hangs
until timeout (measured 2026-07-10). The native API enforces num_ctx per
request and supports tool calling.

Configuration via environment variables:
  MPA_OLLAMA_BASE           orchestrator proxy (default: http://localhost:8080/proxy/ollama),
                             or an Ollama of its own; empty = no Ollama at all
  MPA_GPU_ORCHESTRATOR_URL  the GPU orchestrator (default: the root of an
                             MPA_OLLAMA_BASE that runs through its /proxy/);
                             none = every model is on a direct endpoint
  MPA_OPENAI_COMPAT_ENDPOINTS  a service's own OpenAI-compatible base URL
                             ("service=http://host:port/v1", comma list) —
                             reached directly, never woken
  MPA_OLLAMA_CHAT_MODEL     Ollama model for chat()/chat_raw()
                             (default: qwen3.8-unsloth:27b-q8_0)
  MPA_OLLAMA_NUM_CTX        context window per request (default: 16384)
  MPA_OPENAI_COMPAT_MODELS  additional local models on OpenAI-compat services
                             behind the same orchestrator ("name=service-slug",
                             comma list — e.g. qwen3.8-27b-int4=qwen38-chat-server)
  MPA_BATCH_LANES           batch lanes per OpenAI-compat service
                             ("service=day|night;…", e.g.
                             qwen38-chat-server=2|2); unset = no lane
  MPA_BATCH_NIGHT_HOURS     the night window of the lanes, Europe/Berlin
                             (default: 20-6)
  MPA_GPU_CONTROL_TOKEN     the orchestrator's control token (2026-10-12):
                             since its 0.15.x the GPU orchestrator answers a bare
                             POST /services/{slug}/start with 403 "Steuerungs-
                             zugang fehlt oder ist ungueltig", and a sleeping
                             model could not be woken from here for five days.
                             Sent as `Authorization: Bearer …` on the control
                             calls only (start); unset = no header, as before.
"""
from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import functools
import json
import logging
import os
import re
import threading
import time
import socket
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

# The engine owns the decoding rules, and the host reaches the model — so the
# one definition both of them read lives in the package. "No `backend` import
# in the package" only settles the direction; these three modules are pure
# stdlib dataclasses and arithmetic, and duplicating their numbers here is
# exactly how a sampler gets tuned in one place and silently left alone in the
# other.
from mpa_corpus import prompt_fit, repetition
from mpa_corpus import sampling as sampler

from backend import tracing
from backend.i18n import DEFAULT as DEFAULT_LANG, t
from backend.services import http_detail

_log = logging.getLogger(__name__)

# Native Ollama API through the orchestrator proxy — the primary LLM route.
# In the cluster: http://gpu-orchestrator.gpu-orchestrator.svc.cluster.local:8080/proxy/ollama
OLLAMA_BASE = os.environ.get("MPA_OLLAMA_BASE",
                             "http://localhost:8080/proxy/ollama")
OLLAMA_KEEP_ALIVE = os.environ.get("MPA_OLLAMA_KEEP_ALIVE", "30m")

# The orchestrator's control token (2026-10-12). Its 0.15.x guards every
# control action — POST /services/{slug}/start among them — behind
# `Authorization: Bearer <token>` and answers a bare call with 403
# "Steuerungszugang fehlt oder ist ungueltig". Proxy traffic (chat, embed,
# tokenize, status) is not guarded and carries nothing. Unset = no header: a
# development orchestrator without the guard works as before.
GPU_CONTROL_TOKEN = os.environ.get("MPA_GPU_CONTROL_TOKEN", "").strip()


def _control_headers() -> dict[str, str]:
    """The headers of a CONTROL call to the orchestrator (start): the bearer
    token when the deployment has one, nothing otherwise."""
    return {"Authorization": f"Bearer {GPU_CONTROL_TOKEN}"} if GPU_CONTROL_TOKEN else {}
OLLAMA_CHAT_MODEL = os.environ.get("MPA_OLLAMA_CHAT_MODEL",
                                   "qwen3.8-unsloth:27b-q8_0")
OLLAMA_NUM_CTX = int(os.environ.get("MPA_OLLAMA_NUM_CTX", "16384"))


# Second local model source (2026-07-30): OpenAI-compatible services behind the
# SAME orchestrator — the shared vLLM services of the orchestrator (rag-deep,
# qwen38-chat-server, rag-text-embed, …; first one was a llama.cpp server for
# GLM 5.2). Entries are
# "name=service-slug"; base URL derives as {orchestrator}/proxy/{slug}/v1,
# wake and status use the slug. Same GDPR line as Ollama — these models run
# in-house on the cluster GPUs, nothing leaves the house.
#   MPA_OPENAI_COMPAT_MODELS=qwen3.8-27b-int4=qwen38-chat-server
def _parse_compat(raw: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for pair in raw.split(","):
        name, _, slug = pair.partition("=")
        if name.strip() and slug.strip():
            out[name.strip()] = slug.strip()
    return out


OPENAI_COMPAT_MODELS: dict[str, str] = _parse_compat(
    os.environ.get("MPA_OPENAI_COMPAT_MODELS", ""))


# The window of an OpenAI-compat service is fixed at deploy time
# (--max-model-len) and no request can change it — but the agent's compaction
# still has to know it, because it trims a transcript against the window it
# is about to be sent to. Undeclared, a compat model was measured against
# MPA_OLLAMA_NUM_CTX: a service with a 64k window was compacted at 11k, which
# threw away evidence four rounds before the model would have run out of room
# (2026-09-02). Entries are "name=tokens"; a model without an entry keeps the
# Ollama figure, which is the conservative answer.
#   MPA_OPENAI_COMPAT_NUM_CTX=qwen3.8-27b-int4=65536
def _parse_compat_ctx(raw: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for name, value in _parse_compat(raw).items():
        try:
            tokens = int(value)
        except ValueError:
            continue
        if tokens > 0:
            out[name] = tokens
    return out


OPENAI_COMPAT_NUM_CTX: dict[str, int] = _parse_compat_ctx(
    os.environ.get("MPA_OPENAI_COMPAT_NUM_CTX", ""))


def context_window(model: str | None) -> int:
    """The context window a request to `model` will be measured against: the
    window the engine itself reported on a tokenize call (`count_tokens`),
    else the declared window of an OpenAI-compat service, else the num_ctx
    every Ollama request carries."""
    said = _ENGINE_WINDOWS.get(model or "")
    if said:
        return said
    return OPENAI_COMPAT_NUM_CTX.get(model or "", OLLAMA_NUM_CTX)


# The orchestrator is optional (2026-12-03). A service it does not run is
# reached at its own address: `MPA_OPENAI_COMPAT_ENDPOINTS` maps a service
# name to the base URL of its OpenAI-compatible API ("name=url", comma list,
# the URL ending in /v1), e.g. on a single machine with a vLLM process per
# model. Such a service is never woken — nothing here can start it — and it is
# ready when its `GET /models` answers. The model names still map to service
# names (`MPA_OPENAI_COMPAT_MODELS`), so lanes, capabilities and warnings keep
# one key per engine whichever way it is reached.
#   MPA_OPENAI_COMPAT_ENDPOINTS=chat=http://vllm-chat:8000/v1,embed=http://vllm-embed:8001/v1
OPENAI_COMPAT_ENDPOINTS: dict[str, str] = {
    name: url.rstrip("/") for name, url in _parse_compat(
        os.environ.get("MPA_OPENAI_COMPAT_ENDPOINTS", "")).items()}

# Where the orchestrator is: `MPA_GPU_ORCHESTRATOR_URL`, else the root of an
# Ollama base that runs through its proxy (".../proxy/ollama"), else nowhere.
# Without one, every model has to be on a service with an endpoint of its own.
ORCHESTRATOR_URL = os.environ.get("MPA_GPU_ORCHESTRATOR_URL", "").strip().rstrip("/")


def _orch_root() -> str:
    if ORCHESTRATOR_URL:
        return ORCHESTRATOR_URL
    return OLLAMA_BASE.split("/proxy/")[0] if "/proxy/" in OLLAMA_BASE else ""


def has_orchestrator() -> bool:
    """Whether a GPU orchestrator is configured at all."""
    return bool(_orch_root())


def ollama_enabled() -> bool:
    """Whether an Ollama is configured: an empty `MPA_OLLAMA_BASE` says there
    is none, and a model mapped to no service is then served by nothing."""
    return bool(OLLAMA_BASE)


def ollama_url(path: str) -> str:
    """The address of an Ollama API path — refused with a sentence when there
    is no Ollama, rather than a request to a URL without a host."""
    if not ollama_enabled():
        raise RuntimeError(t("llm.no_ollama", DEFAULT_LANG))
    return f"{OLLAMA_BASE}{path}"


def compat_service(model: str | None) -> str | None:
    """Service name when `model` is an OpenAI-compat local model, else None —
    the switch every caller branches on."""
    return OPENAI_COMPAT_MODELS.get(model or "")


def is_direct(service: str | None) -> bool:
    """A service reached at its own address, not through the orchestrator."""
    return bool(service) and service in OPENAI_COMPAT_ENDPOINTS


def service_base(service: str) -> str:
    """The base URL (…/v1) of a compat service: its own endpoint, else the
    orchestrator's proxy. Refused when neither is configured."""
    if service in OPENAI_COMPAT_ENDPOINTS:
        return OPENAI_COMPAT_ENDPOINTS[service]
    root = _orch_root()
    if not root:
        raise RuntimeError(t("llm.no_endpoint", DEFAULT_LANG, service=service))
    return f"{root}/proxy/{service}/v1"


def compat_base(model: str) -> str:
    return service_base(OPENAI_COMPAT_MODELS[model])


def _strip_v1(base: str) -> str:
    return base[:-3] if base.endswith("/v1") else base


def probe_direct(service: str, timeout: float = 4) -> dict | None:
    """Ask a direct service which models it serves (`GET /models`): `{"name",
    "ready": 1, "served": [ids]}`, or None when it does not answer. Starts
    nothing; a vLLM still loading its weights does not answer yet."""
    try:
        with urllib.request.urlopen(f"{OPENAI_COMPAT_ENDPOINTS[service]}/models",
                                    timeout=timeout) as r:
            data = json.loads(r.read().decode() or "{}")
    except Exception:   # noqa: BLE001 -- not answering is not ready
        return None
    served = [str(m.get("id")) for m in (data.get("data") or [])
              if isinstance(m, dict) and m.get("id")]
    return {"name": service, "ready": 1, "served": served, "direct": True}


def services_now(timeout: float = 5) -> dict[str, dict] | None:
    """Every model service with its live state, keyed by name: the
    orchestrator's `GET /services` where there is one, and a probe of each
    direct service. None when the orchestrator does not answer — then nothing
    can be said about its services this minute. Wakes nothing."""
    out: dict[str, dict] = {}
    if has_orchestrator():
        try:
            with urllib.request.urlopen(f"{_orch_root()}/services",
                                        timeout=timeout) as r:
                data = json.loads(r.read().decode())
        except Exception:   # noqa: BLE001
            return None
        out.update({s["name"]: s for s in data.get("services", [])
                    if isinstance(s, dict) and s.get("name")})
    for service in OPENAI_COMPAT_ENDPOINTS:
        out[service] = (probe_direct(service, timeout)
                        or {"name": service, "ready": 0, "direct": True})
    return out


def is_external(model: str | None) -> bool:
    """A model name that would leave the house: Ollama's cloud models
    ("gpt-oss:120b-cloud", "kimi-k2:1t-cloud") are served by ollama.com
    through the very same local API. Never a model the backend picks by
    itself — not the fallback of a turn, not the worker of a wave (DSGVO
    decision 2026-07-10): the chain is local or nothing."""
    name = (model or "").strip().lower()
    return name.endswith("-cloud") or name.endswith(":cloud") or ":cloud" in name


# --- Counting tokens on the engine (2026-09-26) -------------------------------
# The compaction, the fit of a round and the page's context ring all read a
# GUESS of the transcript's size: characters over four, an English figure that
# runs a third short on German report text, anchored on the runner's last
# count where there was one. A vLLM engine can be asked instead. Its own door
# `POST {orchestrator}/proxy/{slug}/tokenize` — the engine's, not under /v1,
# where /tokenize is a 404 (verified live 2026-09-26) — takes the chat
# request's messages and answers `{"count", "max_model_len", "tokens"}`. Only
# a compat service has that door; an Ollama model keeps the guess, and so does
# any failure. The figure is a measurement where one can be had and never a
# reason for a round to wait: the call has TOKENIZE_TIMEOUT_S, and the count
# of a transcript is cached, so the compaction before a round and the fit of
# the round ask the engine once for the same messages.
#
# Whether the door takes the round's `tools` is not known in advance (vLLM's
# TokenizeChatRequest may): the first request with tools finds out, per
# service, and a 4xx is remembered — from then on the count is of the
# messages alone and the caller adds what it learned the schemas cost
# (`graph`, `ctx_calib.tools_overhead`).

TOKENIZE_TIMEOUT_S = float(os.environ.get("MPA_TOKENIZE_TIMEOUT_S", "2"))
#: Counts kept by the hash of (model, messages, tools) — a fit and the
#: compaction before it ask for the same transcript.
TOKENIZE_CACHE_SIZE = 64
_tokenize_cache: dict[str, int] = {}
_tokenize_lock = threading.Lock()
#: Per service slug: whether the tokenize door takes `tools`. Absent until the
#: first request with tools said so.
_TOKENIZE_TOOLS: dict[str, bool] = {}
#: The window an engine reported (`max_model_len`), where it differs from the
#: declared one — the engine's figure wins, said once in the log.
_ENGINE_WINDOWS: dict[str, int] = {}
_engine_window_said: set[str] = set()


def tokenize_url(model: str) -> str:
    """The engine's own tokenize door, beside its /v1 (not under it)."""
    return f"{_strip_v1(compat_base(model))}/tokenize"


def tokenize_takes_tools(model: str | None) -> bool | None:
    """Whether the engine of `model` counted `tools` when asked: True, False,
    or None while no request with tools has been made yet (or the model has
    no tokenize door at all)."""
    slug = compat_service(model)
    return _TOKENIZE_TOOLS.get(slug) if slug else None


def forget_tokenize() -> None:
    """Drop the cache and what was learned about the doors (tests)."""
    with _tokenize_lock:
        _tokenize_cache.clear()
    _TOKENIZE_TOOLS.clear()
    _ENGINE_WINDOWS.clear()
    _engine_window_said.clear()


def _wire_tool_call(tc: dict) -> dict:
    """One tool call as langchain-openai puts it on the wire: the arguments
    as a JSON string, with json.dumps' own defaults (escaped umlauts and
    all) — the tokenizer has to see the bytes the request will carry."""
    return {"type": "function", "id": tc.get("id"),
            "function": {"name": tc.get("name"),
                         "arguments": json.dumps(tc.get("args") or {})}}


def wire_messages(messages) -> list[dict]:
    """The OpenAI wire shape of a transcript, as `ChatOpenAI` sends it
    (langchain_openai `_convert_message_to_dict`): role and content, an
    assistant's tool calls with `content: null` beside them, a tool result
    with its `tool_call_id`, a `name` where a message carries one. A plain
    dict is taken as already on the wire. Reasoning never goes back to the
    engine and is not counted either — as on the request itself."""
    out: list[dict] = []
    for m in messages:
        if isinstance(m, dict):
            out.append(m)
            continue
        kind = str(getattr(m, "type", "") or "")
        content = getattr(m, "content", "")
        name = getattr(m, "name", None)
        if kind == "system":
            d: dict = {"role": "system", "content": content}
        elif kind == "human":
            d = {"role": "user", "content": content}
        elif kind in ("ai", "AIMessageChunk"):
            d = {"role": "assistant", "content": content}
            calls = [_wire_tool_call(tc)
                     for tc in (getattr(m, "tool_calls", None) or [])]
            if calls:
                d["tool_calls"] = calls
                if d["content"] == "":
                    d["content"] = None
        elif kind == "tool":
            out.append({"role": "tool", "content": content,
                        "tool_call_id": getattr(m, "tool_call_id", None)})
            continue
        else:
            d = {"role": "user", "content": content}
        if name:
            d["name"] = name
        out.append(d)
    return out


def _tokenize_key(model: str, wire: list[dict], tools: list[dict] | None) -> str:
    import hashlib
    raw = json.dumps({"model": model, "messages": wire, "tools": tools},
                     sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _note_engine_window(model: str, said) -> None:
    """The engine's own window, where it differs from the declared one."""
    try:
        window = int(said or 0)
    except (TypeError, ValueError):
        return
    if window <= 0:
        return
    declared = OPENAI_COMPAT_NUM_CTX.get(model, OLLAMA_NUM_CTX)
    if window != declared and model not in _engine_window_said:
        _engine_window_said.add(model)
        _log.warning("the engine of %s reports a window of %d tokens, the"
                     " configuration says %d — the engine's figure is used",
                     model, window, declared)
    _ENGINE_WINDOWS[model] = window


def count_tokens(model: str | None, messages,
                 tools: list[dict] | None = None) -> int | None:
    """The prompt's token count as the engine of `model` counts it, or None:
    for an Ollama model (no such door), for any failure or silence past
    TOKENIZE_TIMEOUT_S — then the caller keeps its estimate.

    `tools` are the round's OpenAI tool schemas. Counted when the door takes
    them; when it refuses them once (4xx), the count is of the messages
    alone, from then on for that service (`tokenize_takes_tools` says
    which), and the caller adds the overhead it learned. Cached by the hash
    of what was sent."""
    slug = compat_service(model)
    if not slug or not model:
        return None
    try:
        wire = wire_messages(messages)
    except Exception:   # noqa: BLE001 -- a count is never worth a round
        _log.debug("count_tokens: the transcript could not be put on the"
                   " wire", exc_info=True)
        return None
    with_tools = bool(tools) and _TOKENIZE_TOOLS.get(slug) is not False
    sent_tools = list(tools) if with_tools else None
    key = _tokenize_key(model, wire, sent_tools)
    with _tokenize_lock:
        hit = _tokenize_cache.get(key)
    if hit is not None:
        return hit
    payload: dict = {"model": model, "messages": wire,
                     "add_generation_prompt": True}
    if sent_tools:
        payload["tools"] = sent_tools
    try:
        data = _post_json(tokenize_url(model), payload, {},
                          timeout=TOKENIZE_TIMEOUT_S)
    except urllib.error.HTTPError as exc:
        if with_tools and exc.code in (400, 422):
            # The door does not take tools: remembered, asked again without.
            _TOKENIZE_TOOLS[slug] = False
            _log.warning("the tokenize door of %s takes no tools (%s) — the"
                         " counts leave the schemas out from here on", slug,
                         exc)
            return count_tokens(model, messages, None)
        _log.debug("count_tokens: %s refused (%s)", slug, exc)
        return None
    except Exception:   # noqa: BLE001 -- a count is never worth a round
        _log.debug("count_tokens: %s did not answer", slug, exc_info=True)
        return None
    try:
        count = int(data.get("count"))
    except (AttributeError, TypeError, ValueError):
        return None
    if with_tools:
        _TOKENIZE_TOOLS[slug] = True
    _note_engine_window(model, data.get("max_model_len"))
    with _tokenize_lock:
        _tokenize_cache[key] = count
        while len(_tokenize_cache) > TOKENIZE_CACHE_SIZE:
            _tokenize_cache.pop(next(iter(_tokenize_cache)))
    return count


# --- Request classes --------------------------------------------------------
# Every local caller writes into the same warm vLLM engine, and what keeps a
# person in front of a research from queueing behind a night of batch is the
# priority of each REQUEST, not a second engine (recommendation of 2026-09-24,
# section 4.8). The class travels as a context variable, so the doors that
# know it — the pipeline and plugin model doors, the eval worker — say so once
# instead of threading an argument through every helper between them and the
# socket.
#
# vLLM 0.28 reads `X-Vllm-Priority` BEFORE the body field and parses it with
# `int()` (entrypoints/generate/base/serving.py, `_get_priority`); a value that
# does not parse is dropped without an error and the body's 0 applies. So the
# header is always a plain decimal integer. Lower is served earlier. Under the
# engine's default `fcfs` policy the value is carried and ignored — nothing is
# rejected, the deploy has to run `--scheduling-policy priority` for it to
# take effect, and sending it before then changes nothing.
#
# A context variable does not cross into a thread on its own: a pool thread
# starts in an empty context and reads "interactive". A caller that fans out
# either passes `request_class=` explicitly or runs the work through
# `contextvars.copy_context().run` (LangGraph does the latter for its nodes).

#: Lower is served earlier. The gaps are deliberate: a class added later fits
#: between two existing ones without renumbering the others. "demand" is a
#: pipeline step computed because somebody asked for one thing
#: (`mpa_corpus.demand`): a person is waiting on it, so it goes ahead of every
#: batch and past the batch lanes, behind the research it was asked from.
REQUEST_PRIORITY: dict[str, int] = {
    "interactive": 0, "swarm": 1, "demand": 2, "eval": 5, "batch": 10}
DEFAULT_REQUEST_CLASS = "interactive"
PRIORITY_HEADER = "X-Vllm-Priority"
#: From this priority on a request waits for a batch lane (`MPA_BATCH_LANES`).
LANE_MIN_PRIORITY = 5

_request_class: contextvars.ContextVar[str] = contextvars.ContextVar(
    "mpa_request_class", default=DEFAULT_REQUEST_CLASS)


def _known_class(name: str) -> str:
    if name not in REQUEST_PRIORITY:
        raise ValueError(f"unknown request class {name!r} — one of "
                         f"{', '.join(REQUEST_PRIORITY)}")
    return name


@contextlib.contextmanager
def request_class(name: str) -> Iterator[str]:
    """Run the block as requests of class `name`. Nests; the outer class is
    back when the block ends. Not for a generator that yields inside the
    block — a generator resumed from another thread resets the variable in a
    context that never set it; resolve the class once and pass it instead."""
    token = _request_class.set(_known_class(name))
    try:
        yield name
    finally:
        _request_class.reset(token)


def current_request_class() -> str:
    """The class the calls of this context are made as ("interactive" unless
    a door said otherwise)."""
    return _request_class.get()


def _resolve_class(name: str | None) -> str:
    return _known_class(name) if name else current_request_class()


def request_priority(request_class: str | None = None) -> int:
    """The vLLM priority of a class — the named one, else the current one."""
    return REQUEST_PRIORITY[_resolve_class(request_class)]


def worker_class(parent: str | None = None) -> str:
    """The class a fanned-out worker of a request is sent as — resolved in
    the thread that fans out, then handed to the pool explicitly. A person's
    research fans out as "swarm"; work nobody waits for (eval, batch) keeps
    its own class, so an eval's workers do not overtake a live research."""
    parent = _resolve_class(parent)
    swarm = REQUEST_PRIORITY["swarm"]
    return "swarm" if REQUEST_PRIORITY[parent] < swarm else parent


def priority_headers(model: str | None,
                     request_class: str | None = None) -> dict[str, str]:
    """The header that carries the class to an OpenAI-compat service, `{}` for
    every other model. Ollama has no notion of a priority, and a header it
    does not read is only noise on the proxy's access log."""
    if not compat_service(model):
        return {}
    return {PRIORITY_HEADER: str(request_priority(request_class))}


def _in_class(name: str | None):
    """The class scope for a call that named one, else nothing."""
    return request_class(name) if name else contextlib.nullcontext()


def _with_request_class(fn):
    """Give a blocking call a `request_class=` keyword: the named class holds
    for the call, and without one the call is made as the current class. For
    a caller on a pool thread, which does not see the class of the thread that
    started it."""
    @functools.wraps(fn)
    def call(*args, request_class: str | None = None, **kwargs):
        with _in_class(request_class):
            return fn(*args, **kwargs)
    return call


# --- Batch lanes ------------------------------------------------------------
# A lane bounds how many requests of priority >= LANE_MIN_PRIORITY one process
# has in flight against one OpenAI-compat service. It BLOCKS rather than
# answering 429: the pipeline's failure streak would read a refusal as a
# failing step, and a wait is what a batch can afford. Day and night differ,
# because the sequence slots a batch may take are the ones the interactive
# traffic does not need (`--max-num-seqs`, section 3.2 of the recommendation).
# The bound is re-read at every acquire and the waiters re-check it every
# LANE_RECHECK_S, so the night opens the lane without a release. The lanes are
# per process: two deployments against the same engine each have their own.

#: How often a waiting request re-reads the bound without being woken by a
#: release — the night window opening is not an event anybody signals.
LANE_RECHECK_S = 30.0


def _parse_lanes(raw: str) -> dict[str, tuple[int, int]]:
    """`service=day|night;service=n` -> {service: (day, night)}. A single
    number is both. A bound under 1 is raised to 1 — a lane that admits
    nothing would hold a slice until the plugin's own timeout turned the wait
    into an item error — and an entry that does not parse is left out with a
    warning, because the map is read at import time."""
    out: dict[str, tuple[int, int]] = {}
    for entry in re.split(r"[;,]", raw or ""):
        name, _, spec = entry.partition("=")
        name, spec = name.strip(), spec.strip()
        if not name or not spec:
            continue
        day, sep, night = spec.partition("|")
        try:
            day_n = int(day)
            night_n = int(night) if sep else day_n
        except ValueError:
            _log.warning("MPA_BATCH_LANES: %r is not 'service=day|night' — "
                         "left out", entry.strip())
            continue
        if day_n < 1 or night_n < 1:
            _log.warning("MPA_BATCH_LANES: %r admits nothing at some hour — "
                         "raised to 1", entry.strip())
        out[name] = (max(1, day_n), max(1, night_n))
    return out


def _parse_night(raw: str) -> tuple[int, int] | None:
    """`20-6` or `20:30-6:00` -> (start, end) in minutes after midnight; None
    when there is no window (empty, unreadable, or start == end)."""
    match = re.fullmatch(r"\s*(\d{1,2})(?::(\d{2}))?\s*-\s*(\d{1,2})(?::(\d{2}))?\s*",
                         raw or "")
    if not match:
        if (raw or "").strip():
            _log.warning("MPA_BATCH_NIGHT_HOURS: %r is not 'HH-HH' — the "
                         "lanes keep their day bound", raw)
        return None
    sh, sm, eh, em = (int(g or 0) for g in match.groups())
    start, end = (sh % 24) * 60 + sm, (eh % 24) * 60 + em
    return None if start == end else (start, end)


BATCH_LANES: dict[str, tuple[int, int]] = _parse_lanes(
    os.environ.get("MPA_BATCH_LANES", ""))
BATCH_NIGHT: tuple[int, int] | None = _parse_night(
    os.environ.get("MPA_BATCH_NIGHT_HOURS", "20-6"))


def _berlin_zone():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Europe/Berlin")
    except Exception:   # noqa: BLE001 -- an image without a tz database
        return None


_BERLIN = _berlin_zone()


def _last_sunday(year: int, month: int) -> datetime:
    """01:00 UTC on the last Sunday of March or October — when the EU clocks
    change."""
    last = datetime(year, month, 31, 1, tzinfo=timezone.utc)
    return last - timedelta(days=(last.weekday() + 1) % 7)


def to_berlin(when: datetime) -> datetime:
    """`when` on the Berlin wall clock. Without a tz database (a slim image
    may ship none) the EU rule is applied by hand: summer time from the last
    Sunday of March to the last Sunday of October, 01:00 UTC both."""
    utc = when.astimezone(timezone.utc)
    if _BERLIN is not None:
        return utc.astimezone(_BERLIN)
    summer = _last_sunday(utc.year, 3) <= utc < _last_sunday(utc.year, 10)
    return utc.astimezone(timezone(timedelta(hours=2 if summer else 1)))


def _berlin_now() -> datetime:
    return to_berlin(datetime.now(timezone.utc))


def is_night(when: datetime | None = None,
             window: tuple[int, int] | None = None) -> bool:
    """Whether `when` (default: now) falls into the lanes' night window on the
    Berlin clock. The window may wrap midnight — `20-6` is the usual case."""
    window = BATCH_NIGHT if window is None else window
    if window is None:
        return False
    local = to_berlin(when) if when is not None else _berlin_now()
    minute = local.hour * 60 + local.minute
    start, end = window
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end


class BatchLane:
    """A bounded semaphore whose bound depends on the hour.

    `threading.BoundedSemaphore` has one fixed size, and this one changes at
    the edges of the night window, so it is a condition over a counter. It
    keeps the semaphore's two promises: `acquire` blocks while the lane is
    full, and releasing more often than acquired is an error rather than a
    silently widened lane.
    """

    def __init__(self, service: str, day: int, night: int):
        self.service, self.day, self.night = service, day, night
        self._cond = threading.Condition()
        self.inflight = 0
        self.waiting = 0
        #: Requests that had to wait, and how long they waited together.
        self.waits = 0
        self.waited_s = 0.0
        self.served = 0

    def capacity(self) -> int:
        return self.night if is_night() else self.day

    def acquire(self, timeout: float | None = None) -> float:
        """Take a place, blocking while there is none. Returns the seconds
        waited (0.0 when a place was free). With `timeout`, gives up after
        that many seconds without a place (`LaneTimeout`)."""
        t0 = time.monotonic()
        end = None if timeout is None else t0 + max(0.0, timeout)
        with self._cond:
            blocked = self.inflight >= self.capacity()
            if blocked:
                self.waiting += 1
                try:
                    while self.inflight >= self.capacity():
                        wait = LANE_RECHECK_S
                        if end is not None:
                            left = end - time.monotonic()
                            if left <= 0:
                                raise LaneTimeout(
                                    f"batch lane {self.service}: no place"
                                    f" within {timeout:.1f} s")
                            wait = min(wait, left)
                        self._cond.wait(timeout=wait)
                finally:
                    self.waiting -= 1
            self.inflight += 1
            self.served += 1
            waited = time.monotonic() - t0 if blocked else 0.0
            if blocked:
                self.waits += 1
                self.waited_s += waited
                inflight, capacity = self.inflight, self.capacity()
        if blocked:
            _log.info("batch lane %s: waited %.2f s for a place (%d/%d in "
                      "flight)", self.service, waited, inflight, capacity)
        return waited

    def release(self) -> None:
        with self._cond:
            if self.inflight <= 0:
                raise ValueError(f"batch lane {self.service} released more "
                                 "often than acquired")
            self.inflight -= 1
            self._cond.notify()

    def status(self) -> dict:
        with self._cond:
            return {"day": self.day, "night": self.night,
                    "night_now": is_night(), "capacity": self.capacity(),
                    "inflight": self.inflight, "waiting": self.waiting,
                    "served": self.served, "waits": self.waits,
                    "waited_s": round(self.waited_s, 3)}


_lanes: dict[str, BatchLane] = {}
#: service -> (the lane its client was built for, the httpx client)
_lane_clients: dict[str, tuple[BatchLane, object]] = {}
_lanes_guard = threading.Lock()


def _lane_for(service: str | None) -> BatchLane | None:
    spec = BATCH_LANES.get(service or "")
    if spec is None:
        return None
    with _lanes_guard:
        lane = _lanes.get(service)
        if lane is None or (lane.day, lane.night) != spec:
            lane = _lanes[service] = BatchLane(service, *spec)
        return lane


def lane_needed(service: str | None,
                request_class: str | None = None) -> BatchLane | None:
    """The lane a request of this class to this service has to pass, or None
    — for a class below LANE_MIN_PRIORITY and for a service without a lane."""
    if not service or request_priority(request_class) < LANE_MIN_PRIORITY:
        return None
    return _lane_for(service)


class LaneTimeout(TimeoutError):
    """No place in a batch lane before the caller's deadline."""


@contextlib.contextmanager
def batch_lane(service: str | None,
               request_class: str | None = None) -> Iterator[float]:
    """Hold a place in the service's batch lane for the block, when the class
    needs one. Yields the seconds spent waiting for it."""
    lane = lane_needed(service, request_class)
    if lane is None:
        yield 0.0
        return
    waited = lane.acquire(None)
    try:
        yield waited
    finally:
        lane.release()


def lane_status() -> dict[str, dict]:
    """Every configured lane with its bound, occupancy and waiting totals —
    for a status view; configured lanes nobody used yet are listed too."""
    return {service: lane.status()
            for service in BATCH_LANES
            if (lane := _lane_for(service)) is not None}


def reset_lanes() -> None:
    """Forget the lanes and their HTTP clients — for tests, after
    `BATCH_LANES` was changed."""
    with _lanes_guard:
        _lanes.clear()
        clients = [client for _lane, client in _lane_clients.values()]
        _lane_clients.clear()
    for client in clients:
        with contextlib.suppress(Exception):
            client.close()


def lane_http_client(model: str | None, request_class: str | None = None):
    """An httpx client whose every request holds a place in the model's batch
    lane until its response is closed — for the LangChain route
    (`agentgraph.model.make_llm`), which sends through the OpenAI SDK and not
    through the helpers of this module. None when no lane applies, so the
    caller keeps the SDK's own client and the route stays exactly what it was.
    One client per service, shared by every model object built for it."""
    service = compat_service(model)
    lane = lane_needed(service, request_class)
    if lane is None:
        return None
    with _lanes_guard:
        held = _lane_clients.get(service)
        if held is not None and held[0] is lane:
            return held[1]
        client = _lane_client(lane)
        _lane_clients[service] = (lane, client)
        return client


def _lane_client(lane: BatchLane):
    import httpx

    class _Releasing(httpx.SyncByteStream):
        """The response body, and the lane place freed when it is closed.
        The SDK closes every response (a blocking one after reading it, a
        streamed one when LangChain leaves its `with`); a response nobody
        closed frees its place when it is collected."""

        def __init__(self, inner, free: Callable[[], None]):
            self._inner, self._free = inner, free
            self._done = False
            self._lock = threading.Lock()

        def __iter__(self):
            yield from self._inner

        def _free_once(self) -> None:
            with self._lock:
                if self._done:
                    return
                self._done = True
            self._free()

        def close(self) -> None:
            try:
                close = getattr(self._inner, "close", None)
                if close is not None:
                    close()
            finally:
                self._free_once()

        def __del__(self):
            with contextlib.suppress(Exception):
                self._free_once()

    class _LaneTransport(httpx.BaseTransport):
        def __init__(self, lane: BatchLane, inner: httpx.BaseTransport):
            self.lane, self.inner = lane, inner

        def handle_request(self, request):
            self.lane.acquire()
            try:
                response = self.inner.handle_request(request)
            except BaseException:
                self.lane.release()
                raise
            response.stream = _Releasing(response.stream, self.lane.release)
            return response

        def close(self) -> None:
            self.inner.close()

    # The connection limits the OpenAI SDK gives its own client; the timeout
    # comes with every request from the SDK and is not the client's.
    return httpx.Client(
        transport=_LaneTransport(lane, httpx.HTTPTransport(
            limits=httpx.Limits(max_connections=1000,
                                max_keepalive_connections=100))),
        follow_redirects=True)


# --- Degenerate output (vllm#55766) -----------------------------------------
# On the GDN hybrid (Qwen3.8) with prefix caching, vLLM 0.28 can hand back NaN
# logits after a prefix hit; the sampler then emits token 0 over and over,
# which Qwen's tokenizer decodes as "!". The answer is a wall of exclamation
# marks, and asking again the same way lands on the same cached prefix. What
# helps is a request the cache cannot match: vLLM salts the prefix cache per
# request with `cache_salt`, so the one retry carries a fresh salt. Every hit
# is logged and counted, so the rate is visible before and after an upgrade.

#: Characters in a row that are not an answer any more. Sixty-four "!" is far
#: past emphasis and well before a token budget is spent.
DEGENERATE_RUN = 64
#: Token 0 of the Qwen vocabulary ("!"), and what a broken decode yields
#: elsewhere (NUL, the replacement character).
DEGENERATE_CHARS = "!\x00�"
_DEGENERATE_RE = re.compile(
    "([" + re.escape(DEGENERATE_CHARS) + "])\\1{" + str(DEGENERATE_RUN - 1) + ",}")

_degenerate_counts = {"hits": 0, "retried": 0, "recovered": 0, "failed": 0}
_degenerate_guard = threading.Lock()


def looks_degenerate(text: str | None) -> bool:
    """True when `text` holds a run of DEGENERATE_RUN or more of the same
    degenerate character — the shape of the NaN failure, not of any answer."""
    return bool(text) and _DEGENERATE_RE.search(text) is not None


def strip_degenerate(text: str) -> str:
    """`text` without its degenerate runs."""
    return _DEGENERATE_RE.sub("", text or "")


def _degenerate_loop(*texts: str | None) -> repetition.Loop:
    """The longest degenerate run as a `Loop`, so every caller treats it as
    what it handles already: a batch step fails (`RepeatedAnswer`), a live
    turn keeps its text without the run."""
    runs = [m.group(0) for text in texts if text
            for m in _DEGENERATE_RE.finditer(text)]
    run = max(runs, key=len) if runs else "!" * DEGENERATE_RUN
    return repetition.Loop(run[0], len(run))


def note_degenerate(model: str | None, where: str, *,
                    outcome: str | None = None) -> int:
    """Count one degenerate answer and log it; returns the running count.
    `outcome` is "retried", "recovered" or "failed" when the caller knows
    what came of it. Exported for the agent's streaming paths, which detect
    the run themselves."""
    with _degenerate_guard:
        _degenerate_counts["hits"] += 1
        if outcome in _degenerate_counts:
            _degenerate_counts[outcome] += 1
        hits = _degenerate_counts["hits"]
    _log.warning("degenerate output from %s at %s (vllm#55766, %d so far)%s",
                 model, where, hits, f" — {outcome}" if outcome else "")
    return hits


def note_degenerate_outcome(outcome: str) -> None:
    """Record what came of an earlier hit without counting a new one."""
    with _degenerate_guard:
        if outcome in _degenerate_counts and outcome != "hits":
            _degenerate_counts[outcome] += 1


def degenerate_stats() -> dict[str, int]:
    with _degenerate_guard:
        return dict(_degenerate_counts)


def cache_salt() -> dict[str, str]:
    """The body field that keeps a request off every cached prefix — for the
    one retry after a degenerate answer (`extra_body=` on the LangChain
    route)."""
    return {"cache_salt": uuid.uuid4().hex}


class DegenerateWatch:
    """Fed the deltas of a streamed answer; says when a degenerate run is
    there. Keeps only the tail a run can straddle."""

    def __init__(self):
        self._tail = ""
        self.found = False

    def feed(self, delta: str | None) -> bool:
        if self.found or not delta:
            return self.found
        text = self._tail + delta
        self.found = looks_degenerate(text)
        self._tail = text[-(DEGENERATE_RUN - 1):]
        return self.found

# Cold-start reality: the orchestrator first spins up the Ollama pod and Ollama
# then loads the model (70B class ~50 GB) into GPU memory — the first call after
# idle can take minutes.
TIMEOUT_S = int(os.environ.get("MPA_LLM_TIMEOUT", "300"))
# While the pod is starting, the orchestrator proxy answers with 502/503 — that
# is NOT an error but "in a moment". We wait and retry that long before the
# error reaches the caller (feedback 2026-07-14: the UI showed bare 503s instead
# of waiting out the cold start).
# Eight minutes, not five: the vLLM chat server (Qwen3.8-27B INT4 with an MTP
# drafter) measured 3 min 51 s from pod start to ready on 2026-09-02, with a
# warm torch.compile cache — a cold cache is longer, and a budget that ends a
# minute before the pod is ready reports a working deploy as broken.
KALTSTART_BUDGET_S = int(os.environ.get("MPA_LLM_KALTSTART_BUDGET", "480"))


def _tool_names(tools: list[dict] | None) -> list[str]:
    """Tool names of a request — the definitions themselves are static and would
    dominate the span inputs."""
    return [(spec or {}).get("function", {}).get("name")
            for spec in (tools or [])]


def _called_tools(message: dict) -> list[str]:
    return [(tc or {}).get("function", {}).get("name")
            for tc in (message.get("tool_calls") or [])]


@dataclass
class LLMResult:
    """What one call produced, and how it ended.

    `done_reason` and `attempts` are here so that "the answer stops mid-word"
    and "the answer took three goes to come out unrepeated" are readable facts
    rather than something a caller has to infer from the text. They are the
    cheap half of noticing a model that is struggling; the expensive half
    (raising) only happens where a bad answer would otherwise be stored.
    """

    text: str
    provider: str
    model: str
    duration_s: float
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    #: Ollama's word for why generation stopped — "stop" is a finished answer,
    #: "length" is one that ran into `num_predict`.
    done_reason: str | None = None
    #: 1 unless a detected repetition loop was retried with another seed.
    attempts: int = 1


class LocalCallCancelled(Exception):
    """The caller no longer needs a running local generation."""


def _post_json(url: str, payload: dict, headers: dict,
               timeout: int | None = None) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout or TIMEOUT_S) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        # This is the one door every built-in model step passes, and what came
        # out of it was "HTTP Error 500: Internal Server Error" — a status line
        # about a body that says which model is missing or what the runner
        # refused. `spoken` re-raises the SAME error with that sentence in
        # it, so the cold-start patience that wraps this call — which tells a
        # 503 from a 500 by `exc.code` — is untouched.
        raise http_detail.spoken(exc) from None


def _open_post(url: str, payload: dict, headers: dict,
               timeout: int | None = None):
    """Open a streaming POST and return the raw response object (NDJSON lines).
    The caller iterates it line by line — used for Ollama stream:true."""
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        return urllib.request.urlopen(req, timeout=timeout or TIMEOUT_S)
    except urllib.error.HTTPError as exc:
        raise http_detail.spoken(exc) from None


def _is_timeout(exc: BaseException) -> bool:
    """A socket/URL timeout, however urllib wrapped it — the shape a blocked
    start endpoint produces. Anything else (refused, unresolvable) is not."""
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return True
    reason = getattr(exc, "reason", None)
    return isinstance(reason, (socket.timeout, TimeoutError))


def wake_service(lang: str = DEFAULT_LANG,
                 service: str = "ollama") -> str | None:
    """Start a scale-to-zero pod via the orchestrator (POST
    /services/{service}/start). Proxy traffic alone does NOT wake a service
    scaled to zero (measured 2026-07-14 — GET /api/tags ran against 503 for
    minutes). Returns None on success/already started, otherwise the
    orchestrator's reason (e.g. "no VRAM for ollama: need 52000MB on gpu-1").

    A TIMEOUT of the wake is not a reason. The start endpoint blocks while a
    start is in progress (measured 2026-08-18, and again 2026-09-02 on the
    vLLM chat server: a 27B cold start takes four minutes, and every wake
    issued meanwhile times out at 10 s although the orchestrator is healthy
    and the pod is coming up). Returned as a reason, that timeout became
    "der Sprachmodell-Dienst kann gerade nicht starten" in the chat — at the
    one moment the service was starting. So it is logged and swallowed, and
    the caller keeps waiting. A connection refused or a name that does not
    resolve is a different thing — the orchestrator itself is gone — and is
    still reported at once, because waiting will not bring it back and every
    caller's budget is minutes long.

    Without an orchestrator there is nothing to wake: a direct service is up
    or not (the callers keep waiting for it), and so is an Ollama of its own.
    A service that has neither an endpoint nor an orchestrator is refused."""
    unwakeable = _without_orchestrator(service, lang)
    if unwakeable is not False:
        return unwakeable
    base = _orch_root()
    try:
        req = urllib.request.Request(f"{base}/services/{service}/start",
                                     method="POST", headers=_control_headers())
        with urllib.request.urlopen(req, timeout=10) as r:
            answer = json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        try:
            answer = json.loads(exc.read().decode() or "{}")
        except Exception:
            return t("llm.wake.start_failed", lang, code=exc.code)
    except Exception as exc:
        if _is_timeout(exc):
            _log.warning("wake of %s timed out — the start endpoint blocks"
                         " while a start is in progress; treated as 'still"
                         " starting', not as a refusal", service)
            return None
        return t("llm.wake.unreachable", lang, error=exc)
    detail = answer.get("detail") if isinstance(answer, dict) else None
    return str(detail) if detail else None


def _without_orchestrator(service: str, lang: str = DEFAULT_LANG):
    """What a wake of `service` comes to when the orchestrator has no part in
    it: None (nothing to start — wait for it), a refusal sentence (nothing can
    serve it), or False when the orchestrator is to be asked."""
    if is_direct(service):
        return None
    if service == "ollama":
        if not ollama_enabled():
            return t("llm.no_ollama", lang)
        return False if has_orchestrator() else None
    if not has_orchestrator():
        return t("llm.no_endpoint", lang, service=service)
    return False


def _service_ready(service: str) -> bool:
    """Whether `service` answers now, without starting anything: a direct one
    by its `/models`, an Ollama without orchestrator by `/api/version`, every
    other one by the orchestrator's `GET /services`."""
    if is_direct(service):
        return probe_direct(service) is not None
    if service == "ollama" and ollama_enabled() and not has_orchestrator():
        try:
            with urllib.request.urlopen(ollama_url("/api/version"), timeout=4):
                return True
        except Exception:   # noqa: BLE001
            return False
    try:
        with urllib.request.urlopen(f"{_orch_root()}/services", timeout=10) as r:
            data = json.loads(r.read().decode() or "{}")
        for entry in data.get("services") or []:
            if entry.get("name") == service:
                return int(entry.get("ready") or 0) >= 1
    except Exception:   # noqa: BLE001 -- transient orchestrator hiccup
        pass
    return False


def load_ollama_model(model: str) -> None:
    """Make `model` resident in Ollama without generating: an empty prompt
    with the house keep-alive is Ollama's own way to load a model (the call
    returns once it is loaded). A pod awake is not a model loaded, and
    `model_cold` reads residency — so whoever wakes Ollama for a model and
    then waits on `model_cold` has to load it too (the plan door,
    2026-09-26). Errors are logged and swallowed: a pod still starting fails
    this quietly, and the next wake tries again."""
    body = json.dumps({"model": model, "prompt": "",
                       "keep_alive": OLLAMA_KEEP_ALIVE}).encode()
    try:
        req = urllib.request.Request(ollama_url("/api/generate"), data=body,
                                     headers={"Content-Type": "application/json"},
                                     method="POST")
        with urllib.request.urlopen(req, timeout=KALTSTART_BUDGET_S) as r:
            r.read()
    except Exception as exc:   # noqa: BLE001 -- found by the next model_cold
        _log.warning("loading %s into Ollama failed: %s", model, exc)


#: Models an Ollama load is running for right now (`load_ollama_in_background`).
_loading: set[str] = set()
_loading_guard = threading.Lock()


def load_ollama_in_background(model: str) -> bool:
    """`load_ollama_model` on a thread of its own, at most one per model.

    A caller waiting for a cold model wakes every half minute, and a load
    takes as long as the weights take to read — without the guard a slow
    load would have a second and a third stacked behind it. True when this
    call started one."""
    with _loading_guard:
        if model in _loading:
            return False
        _loading.add(model)

    def load() -> None:
        try:
            load_ollama_model(model)
        finally:
            with _loading_guard:
                _loading.discard(model)

    threading.Thread(target=load, name=f"ollama-load:{model}",
                     daemon=True).start()
    return True


#: How long a service counts as known-awake after the orchestrator reported it
#: ready. The wake is idempotent but not free — an HTTP round trip plus a
#: readiness poll — and a step spending a model goes through the door once per
#: ITEM. Short enough that a service scaled back down between two slices is
#: woken again, long enough that a slice of forty pages pays for it once.
AWAKE_TTL_S = float(os.environ.get("MPA_LLM_AWAKE_TTL", "60"))

#: service slug -> monotonic clock when it last reported ready.
_awake: dict[str, float] = {}
#: One lock per service, so waiting for a sleeping vision service does not hold
#: up a request for a different one. The guard protects only the dict of locks.
_awake_locks: dict[str, threading.Lock] = {}
_awake_guard = threading.Lock()


def _awake_lock(service: str) -> threading.Lock:
    with _awake_guard:
        return _awake_locks.setdefault(service, threading.Lock())


def _known_awake(service: str) -> bool:
    return (time.monotonic() - _awake.get(service, 0.0)) < AWAKE_TTL_S


def ensure_awake(model: str | None, lang: str = DEFAULT_LANG) -> None:
    """Wake whichever service serves `model` and wait until it is ready.

    Idempotent within `AWAKE_TTL_S`, so the second call of a slice costs
    nothing and the fortieth costs nothing either.

    **Why a caller cannot just send the request and be patient.** For the
    OpenAI-compat route it could: `_post_json_geduldig` wakes on the
    orchestrator's 502/503 and retries. Two callers cannot. The native Ollama
    route posts through the plain helper, so a batch model call against a
    sleeping pod fails outright rather than waiting. And a caller whose traffic
    does not reach the model at all — a plugin that posts to a CPU detector
    which then calls the recogniser itself — has no request to be patient with:
    the failure it relays is the recogniser's, one item at a time, and it looks
    exactly like a model that cannot read the page.

    That last one is why this is the HOST's job and cannot be delegated. Which
    services exist, which one serves a given model name and how one is woken is
    the deployment's knowledge; a plugin able to do it would be a plugin
    holding a second address, which is the thing the model door exists to
    prevent.

    Raises what `wait_service_ready` raises: a definite refusal (no VRAM) or an
    exhausted budget. Both are environment problems and belong to the caller's
    slice, never to an item.
    """
    service = compat_service(model) or "ollama"
    if _known_awake(service):
        return
    with _awake_lock(service):
        # Re-checked inside the lock: while this request waited, the one that
        # held it did the waking.
        if _known_awake(service):
            return
        wait_service_ready(service, lang=lang)
        _awake[service] = time.monotonic()


def forget_awake() -> None:
    """Drop what is known about sleeping services — for tests, and for a host
    that has just been told the orchestrator restarted."""
    with _awake_guard:
        _awake.clear()


def wait_service_ready(service: str, timeout_s: float | None = None,
                       lang: str = DEFAULT_LANG) -> None:
    """Wake a scale-to-zero service AND wait until it reports ready. For
    callers whose traffic does not go through our patient POST helper (the
    paddle parser calls the recognizer itself and only relays the failure):
    the wake must have happened BEFORE their first request.

    The start endpoint BLOCKS while another start is in progress (measured
    2026-08-18: back-to-back wakes time out at 10 s although the orchestrator
    is healthy). A transport failure of the wake call is therefore NOT fatal —
    the polling below keeps re-issuing it. Fatal is only a definite refusal
    (the orchestrator answered and said no: no VRAM; or nothing is configured
    that could serve the service) or the exhausted budget. A service without
    an orchestrator is only waited for: it is up or coming up on its own."""
    deadline = time.time() + (timeout_s or KALTSTART_BUDGET_S)
    last_wake = 0.0
    while True:
        # Asked BEFORE any wake: a service that is up needs no start, and a
        # start is a control action (`_control_headers`) — sent to a running
        # service by a host without the orchestrator's token, it was refused with
        # 403 and failed a step whose model was there all along.
        if _service_ready(service):
            return
        if time.time() - last_wake >= 30:
            last_wake = time.time()
            reason = _try_wake(service, lang)
            if reason:
                # A refusal (no VRAM, nothing configured) — waiting will not
                # fix that.
                raise RuntimeError(t("llm.cold_cant_start", lang,
                                     reason=reason))
            if _service_ready(service):
                return
        if time.time() >= deadline:
            raise RuntimeError(t("llm.cold_timeout", lang, service=service))
        time.sleep(5)


def _try_wake(service: str, lang: str = DEFAULT_LANG) -> str | None:
    """The refusal reason when a wake is explicitly declined; None on success
    AND on transport problems — those keep polling."""
    unwakeable = _without_orchestrator(service, lang)
    if unwakeable is not False:
        return unwakeable
    try:
        req = urllib.request.Request(
            f"{_orch_root()}/services/{service}/start", method="POST",
            headers=_control_headers())
        with urllib.request.urlopen(req, timeout=10) as r:
            answer = json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        try:
            answer = json.loads(exc.read().decode() or "{}")
        except Exception:   # noqa: BLE001
            return None
    except Exception:   # noqa: BLE001 -- timeout, busy start handler, …
        return None
    detail = answer.get("detail") if isinstance(answer, dict) else None
    return str(detail) if detail else None


def _post_json_geduldig(url: str, payload: dict, headers: dict,
                        timeout: int | None = None,
                        lang: str = DEFAULT_LANG,
                        service: str = "ollama") -> dict:
    """POST with cold-start patience for the interactive paths (chat/chat_raw):
    502/503/504 and connection errors from the orchestrator proxy usually mean
    "pod/model is spinning up" — actively wake the service, then wait up to
    KALTSTART_BUDGET_S and retry instead of passing the error to the UI. If the
    orchestrator refuses the start (no VRAM), a speaking error comes back
    IMMEDIATELY instead of minutes of waiting. Socket timeouts of a running
    request are NOT retried (the request is then truly stuck)."""
    deadline = time.time() + KALTSTART_BUDGET_S
    woken = False
    while True:
        try:
            return _post_json(url, payload, headers, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code not in (502, 503, 504) or time.time() > deadline:
                raise
        except urllib.error.URLError:
            if time.time() > deadline:
                raise
        if not woken:
            woken = True
            reason = wake_service(lang, service)
            if reason:
                raise RuntimeError(t("llm.cold_cant_start", lang, reason=reason))
        time.sleep(5)


def _open_post_geduldig(url: str, payload: dict, headers: dict,
                        timeout: int | None = None,
                        lang: str = DEFAULT_LANG,
                        service: str = "ollama"):
    """Like _post_json_geduldig, but for the streaming path: cold-start patience
    applies only to OPENING the connection (502/503/504 or a connection error
    before the first byte = pod/model spinning up → wake + retry). Once the
    response is open and lines are flowing, there is no retry — a mid-stream drop
    surfaces to the caller."""
    deadline = time.time() + KALTSTART_BUDGET_S
    woken = False
    while True:
        try:
            return _open_post(url, payload, headers, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code not in (502, 503, 504) or time.time() > deadline:
                raise
        except urllib.error.URLError:
            if time.time() > deadline:
                raise
        if not woken:
            woken = True
            reason = wake_service(lang, service)
            if reason:
                raise RuntimeError(t("llm.cold_cant_start", lang, reason=reason))
        time.sleep(5)


def model_cold(model: str | None = None) -> bool:
    """True if the next chat call will be a cold start: the serving service
    is not up (touch-free — wakes nothing) or the model is not in GPU memory.
    Any error while checking -> False, the display should not warn anyone
    without cause."""
    model = model or OLLAMA_CHAT_MODEL
    slug = compat_service(model)
    if slug and is_direct(slug):
        # A direct service serves its model once it answers at all.
        return probe_direct(slug) is None
    base = _orch_root()
    if slug:
        if not base:
            return False
        # OpenAI-compat services serve exactly one model — pod ready = warm.
        try:
            with urllib.request.urlopen(f"{base}/services/{slug}/status",
                                        timeout=4) as r:
                return (json.loads(r.read().decode()).get("ready") or 0) < 1
        except Exception:
            return False
    if not ollama_enabled():
        return False
    try:
        if base:
            with urllib.request.urlopen(f"{base}/services/ollama/status",
                                        timeout=4) as r:
                if (json.loads(r.read().decode()).get("ready") or 0) < 1:
                    return True
        # Pod is awake — /api/ps then does not count as wake traffic
        return _tagged(model) not in _ollama_resident()
    except Exception:
        return False


def _ollama_resident() -> set[str]:
    """The tags Ollama holds in memory now (`/api/ps`)."""
    with urllib.request.urlopen(ollama_url("/api/ps"), timeout=6) as r:
        return {_tagged(m.get("name"))
                for m in json.loads(r.read().decode()).get("models", [])}


def _tagged(name: str | None) -> str:
    """An Ollama model name with its tag: Ollama lists `qwen3` as
    `qwen3:latest`, and compared bare, a loaded model counted as cold for
    ever."""
    name = str(name or "")
    return name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"


def loaded_models() -> set[str]:
    """Model tags currently resident in GPU memory, for the analysis scheduler's
    model affinity (services/analysis_worker.py). Touch-free: the pod
    status is asked first, and /api/ps only reached when the pod is already
    awake, so this never counts as wake traffic and never starts anything.

    An empty set on any error is the right answer here — the scheduler then
    scores every step as cold, which costs a worse ordering, never a wrong one.

    A model on an OpenAI-compat service (`OPENAI_COMPAT_MODELS`) is resident
    when its service is ready: a vLLM engine holds the one model it serves.
    This asked Ollama alone, so once the pipeline ran on the shared vLLM
    services (2026-10-13) every model read as cold — and every request for an
    analysis asked the person to wait five minutes for a model that was up.
    """
    return _compat_loaded() | _ollama_loaded()


def _compat_loaded() -> set[str]:
    if not OPENAI_COMPAT_MODELS:
        return set()
    services = services_now(timeout=4) or {}
    ready = {name for name, e in services.items()
             if int(e.get("ready") or 0) >= 1}
    return {model for model, service in OPENAI_COMPAT_MODELS.items()
            if service in ready}


def _ollama_loaded() -> set[str]:
    if not ollama_enabled():
        return set()
    base = _orch_root()
    try:
        if base:
            with urllib.request.urlopen(f"{base}/services/ollama/status",
                                        timeout=4) as r:
                if (json.loads(r.read().decode()).get("ready") or 0) < 1:
                    return set()
        with urllib.request.urlopen(ollama_url("/api/ps"), timeout=6) as r:
            return {m.get("name") for m
                    in json.loads(r.read().decode()).get("models", [])
                    if m.get("name")}
    except Exception:   # noqa: BLE001
        return set()


_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.S)


def spent(model: str | None, prompt_tokens, completion_tokens) -> None:
    """Count one answered call for whoever it was made for
    (`backend.data.usage.record`): every place in this module that reads a
    model's token counts says so here, beside the trace. Never raises."""
    from backend.data.usage import record
    record.spent(model, prompt_tokens, completion_tokens)


def _strip_think(text: str) -> str:
    """Drop inline reasoning blocks. The vLLM reasoning models (phi4) emit
    their chain as <think>… inside content; storing it would pollute the figure
    statements, and the crosscheck verdict regex must not match words inside
    the chain."""
    return _THINK_RE.sub("", text)


def _compat_vision_messages(prompt: str, images: list[str] | None) -> list[dict]:
    """Ollama-style prompt + base64 PNGs -> one OpenAI user message. Images
    ride as data: URLs in content parts — the shape vLLM expects; a plain
    string suffices when there is no image."""
    if not images:
        return [{"role": "user", "content": prompt}]
    parts: list[dict] = [
        {"type": "image_url",
         "image_url": {"url": f"data:image/png;base64,{b64}"}}
        for b64 in images]
    parts.append({"type": "text", "text": prompt})
    return [{"role": "user", "content": parts}]


#: How often a detected loop is retried with a different seed before the call is
#: given up on. Two is deliberate: the first retry is the one that nearly always
#: works — a different trajectory through the same distribution — the second
#: covers the unlucky draw, and a third would mostly be spending a model on a
#: prompt or an input that is broken.
LOOP_RETRIES = int(os.environ.get("MPA_LLM_LOOP_RETRIES", "2"))


class RepeatedAnswer(RuntimeError):
    """The model could only produce a repetition loop, retries included.

    Raised rather than returned, and that is the whole of it: a looping answer
    stored as the reading of a page is worse than no reading at all. It is
    published, indexed, retrievable and citable, and nothing about the row says
    it is junk. A FAILED item says so — it sits in the run's error list under
    the step that produced it, where somebody can look at it.
    """

    def __init__(self, loop: repetition.Loop, attempts: int):
        self.loop, self.attempts = loop, attempts
        super().__init__(f"the model repeated itself ({loop}) on "
                         f"{attempts} attempt(s)")


class TruncatedAnswer(RuntimeError):
    """The answer ran into `num_predict` where a COMPLETE one was required.

    Only raised for a structured call. A description cut off after 600 tokens
    is a short description and still worth having; half a JSON object is not
    half an extraction, it is nothing, and the caller that parses it would
    report "no readable JSON" — which reads as a model that cannot follow a
    schema and is a token budget that was too small.
    """

    def __init__(self, num_predict: int):
        self.num_predict = num_predict
        super().__init__(f"the answer hit its token budget ({num_predict}) "
                         f"before it was complete — raise max_tokens")


def _sampling_of(sampling: sampler.Sampling | None,
                 temperature: float | None,
                 structured: bool) -> sampler.Sampling:
    """The sampler for a call that may only have named a `temperature`.

    Every door into this module used to take a bare temperature defaulting to
    **0.0** — greedy decoding, which is what the model family running here
    documents as the way to get endless repetitions, and which no retry can
    escape because `argmax` of an unchanged input is unchanged. The default is
    a preset now. An explicit temperature still wins, so a caller that means
    0.0 (a test pinning an answer) gets it.
    """
    base = sampling or (sampler.STRUCTURED if structured else sampler.PROSE)
    if temperature is not None:
        base = dataclasses.replace(base, temperature=float(temperature))
    return base


@dataclass
class _Once:
    """What one native /api/chat attempt produced."""

    text: str
    prompt_tokens: int | None
    completion_tokens: int | None
    done_reason: str | None
    loop: repetition.Loop | None


def _ollama_once(url: str, payload: dict, timeout: int | None,
                 cancelled: Callable[[], bool] | None = None,
                 patient: bool = False,
                 lang: str = DEFAULT_LANG) -> _Once:
    """One native /api/chat call, STREAMED, with a hand on the plug.

    Streaming here is not about showing progress — nobody watches an ingest
    step type. It is about being able to stop. A call that has fallen into a
    repetition loop otherwise runs to its full `num_predict` producing nothing,
    once per item, and over a slice of forty pages that is forty whole token
    budgets spent on `". "` four hundred times over. Reading the stream lets
    the loop be proven after a few dozen tokens and the connection dropped
    there and then.

    The response is still assembled and returned whole, so every caller of
    `ollama_chat` sees exactly what it saw before.
    """
    parts: list[str] = []
    watch = repetition.LoopWatch()
    # Reasoning is watched separately. A model that loops inside its `think`
    # block never reaches the answer at all, so the content watch would see
    # nothing and the step would report an empty answer — a model that could
    # not read the page, which is the wrong thing to go looking for.
    think_watch = repetition.LoopWatch()
    prompt_tokens = completion_tokens = None
    done_reason = None
    if cancelled is not None and cancelled():
        raise LocalCallCancelled()
    stream_payload = {**payload, "stream": True}
    if patient:
        resp = _open_post_geduldig(url, stream_payload, {}, timeout=timeout,
                                   lang=lang)
    else:
        resp = _open_post(url, stream_payload, {}, timeout=timeout)
    with resp:
        for raw in resp:
            if cancelled is not None and cancelled():
                raise LocalCallCancelled()
            line = raw.strip()
            if not line:
                continue
            try:
                chunk = json.loads(line)
            except json.JSONDecodeError:
                continue
            message = chunk.get("message") or {}
            piece = message.get("content") or ""
            if piece:
                parts.append(piece)
            if chunk.get("done"):
                done_reason = chunk.get("done_reason")
                prompt_tokens = chunk.get("prompt_eval_count")
                completion_tokens = chunk.get("eval_count")
            if watch.feed(piece) or think_watch.feed(message.get("thinking") or ""):
                # Proven. Everything after this is more of the same, and the
                # server stops generating once the reader goes away.
                break
    return _Once("".join(parts).strip(), prompt_tokens, completion_tokens,
                 done_reason, watch.finish() or think_watch.finish())


@_with_request_class
def ollama_chat(prompt: str, images: list[str] | None = None,
                model: str = "qwen3.8-unsloth:27b-q8_0", num_ctx: int = 16384,
                num_predict: int = 2000, temperature: float | None = None,
                think: bool = False, timeout: int | None = None,
                base: str | None = None,
                sampling: sampler.Sampling | None = None,
                structured: bool = False) -> LLMResult:
    """Native Ollama /api/chat for the batch ingest (metadata, VLM).

    Enforces num_ctx per request — the OpenAI endpoint cannot do that, and a
    model load without num_ctx takes the deployment default (262k context, which
    inflates the runner to 92 GB). NOTE: Ollama keeps reusing an already loaded
    runner if its context is >= num_ctx — an inflated runner must be unloaded
    first (tools/ollama_ctl.py unload).

    images: list of base64-encoded PNGs (without data: prefix), VL models only.

    Models from MPA_OPENAI_COMPAT_MODELS (the vLLM vision services behind the
    same orchestrator — paddleocr-vl, phi4-reasoning-vision) take the
    OpenAI-compatible route instead, images as data: URLs. num_ctx and think do
    not apply there: vLLM's context is fixed at deploy time (--max-model-len),
    and a reasoning model emits its chain inline, which is stripped.

    **Three things happen around the call** that did not before, all of them
    about the same failure — a decoder that stops producing content and starts
    producing its own tail:

      * The prompt is measured against the window first
        (`mpa_corpus.prompt_fit`). Over it, Ollama does not fail, it TRUNCATES,
        and a chat template with a hole in it is one of the reliable ways into
        a loop. Measured again afterwards, exactly, off `prompt_eval_count`.
      * The answer is watched as it streams and the call is cut when it starts
        repeating.
      * A cut call is retried with a DIFFERENT seed (`LOOP_RETRIES`). This is
        the one thing greedy decoding made impossible: at temperature 0 the
        retry is the same arithmetic on the same input, so it loops again,
        identically, as many times as it is asked to.

    `structured=True` says the answer is a form — JSON, an id, a list of ids —
    rather than language. It picks the sampler preset that will not corrupt a
    form (see `mpa_corpus.sampling`) and makes hitting the token budget an
    error, because half an object is not a partial answer.
    """
    sampling = _sampling_of(sampling, temperature, structured)
    slug = compat_service(model)
    if slug:
        return _ollama_chat_compat(prompt, images, model, slug, num_predict,
                                   sampling, think, timeout)

    # Before spending anything: does this even fit? A prompt over the window is
    # a step misconfiguration and the only one of the three failures here that
    # is on our side of the wire.
    prompt_fit.check(prompt, images=len(images or []), num_ctx=num_ctx,
                     num_predict=num_predict)

    payload = _ollama_chat_payload(prompt, images, model, think, num_ctx,
                                   num_predict)
    t0 = time.time()
    # The image goes in as base64 — its LENGTH is the useful signal, the payload
    # itself would only bloat the trace.
    with tracing.span("llm.ollama_chat", tracing.LLM) as span:
        tracing.set_inputs(span, {
            "model": model, "prompt": prompt, "images": len(images or []),
            "num_ctx": num_ctx, "num_predict": num_predict,
            "sampling": dataclasses.asdict(sampling), "think": think,
            "base": base or OLLAMA_BASE})
        url = (f"{base}/api/chat" if base else ollama_url("/api/chat"))
        once, attempt = _ollama_until_no_loop(url, payload, prompt, model,
                                              sampling, num_ctx, num_predict,
                                              timeout)
        tracing.set_outputs(span, {"text": once.text,
                                   "attempts": attempt + 1,
                                   "loop": str(once.loop) if once.loop else None,
                                   "done_reason": once.done_reason})
        tracing.set_token_usage(span, once.prompt_tokens, once.completion_tokens)
        spent(model, once.prompt_tokens, once.completion_tokens)
    if once.loop is not None:
        raise RepeatedAnswer(once.loop, attempt + 1)
    # The exact truncation check, which the estimate above only approximates.
    # A cut prompt means the model answered a question with a hole in it.
    if prompt_fit.was_truncated(once.prompt_tokens, num_ctx):
        raise prompt_fit.PromptTooLong(once.prompt_tokens or 0,
                                       prompt_fit.budget(num_ctx, num_predict),
                                       num_ctx, num_predict)
    if structured and once.done_reason == "length":
        raise TruncatedAnswer(num_predict)
    return LLMResult(once.text, "lokal", model, time.time() - t0,
                     once.prompt_tokens, once.completion_tokens,
                     done_reason=once.done_reason, attempts=attempt + 1)


def _ollama_chat_payload(prompt: str, images: list[str] | None, model: str,
                         think: bool, num_ctx: int, num_predict: int) -> dict:
    """The native /api/chat body of an `ollama_chat` call."""
    msg: dict = {"role": "user", "content": prompt}
    if images:
        msg["images"] = images
    return {
        "model": model,
        "messages": [msg],
        # Native think flag instead of the "/no_think" suffix: Qwen3-VL ignores
        # the soft switch and otherwise burns the token budget on reasoning
        # (measured: 3461 tokens for a page with ~350 tokens of content)
        "think": think,
        "options": {"num_ctx": num_ctx, "num_predict": num_predict},
        "keep_alive": OLLAMA_KEEP_ALIVE,
    }


def _ollama_chat_compat(prompt: str, images: list[str] | None, model: str,
                        slug: str, num_predict: int,
                        sampling: sampler.Sampling, think: bool,
                        timeout: int | None) -> LLMResult:
    """`ollama_chat` for a model behind an OpenAI-compat service."""
    t0 = time.time()
    message, usage, loop, attempts = _compat_chat(
        model, slug, _compat_vision_messages(prompt, images), None,
        num_predict, sampling, timeout, DEFAULT_LANG,
        span_name="llm.ollama_chat", prompt_text=prompt, think=think)
    if loop is not None:
        raise RepeatedAnswer(loop, attempts)
    return LLMResult(_strip_think(message.get("content") or "").strip(),
                     "lokal", model, time.time() - t0,
                     usage.get("prompt_tokens"),
                     usage.get("completion_tokens"), attempts=attempts)


def _ollama_until_no_loop(url: str, payload: dict, prompt: str, model: str,
                          sampling: sampler.Sampling, num_ctx: int,
                          num_predict: int, timeout: int | None
                          ) -> tuple["_Once", int]:
    """Ask until an answer does not loop or the retries are spent:
    (last answer, retries made)."""
    attempt, once = 0, None
    while True:
        # Seeded from the PROMPT, so the same step over the same input
        # decodes the same way without anybody having to be greedy about
        # it — and so a retry can be honestly different by asking for a
        # different seed rather than hoping.
        draw = sampling.seeded(prompt)
        if attempt:
            draw = draw.escalate(attempt)
        payload["options"] = {"num_ctx": num_ctx,
                              "num_predict": num_predict,
                              **draw.as_options()}
        once = _ollama_once(url, payload, timeout)
        if once.loop is None or attempt >= LOOP_RETRIES:
            return once, attempt
        attempt += 1
        _log.warning("model %s repeated itself (%s) — retry %s/%s with a "
                     "different seed", model, once.loop, attempt,
                     LOOP_RETRIES)


def _messages_text(messages: list[dict]) -> str:
    """The text of a conversation, for seeding. Only the string parts: a vision
    message carries its image as a part list, and a seed derived from a
    megabyte of base64 costs more to compute than the call it makes
    reproducible."""
    out = []
    for m in messages:
        content = m.get("content")
        if isinstance(content, str):
            out.append(content)
        elif isinstance(content, list):
            out.extend(part.get("text", "") for part in content
                       if isinstance(part, dict) and part.get("type") == "text")
    return "\n".join(out)


def _compat_chat(model: str, slug: str, messages: list[dict],
                 tools: list[dict] | None, max_tokens: int,
                 sampling: sampler.Sampling, timeout: int | None,
                 lang: str, span_name: str = "llm.chat",
                 prompt_text: str | None = None,
                 think: bool | None = None,
                 stop: list[str] | None = None
                 ) -> tuple[dict, dict, repetition.Loop | None, int]:
    """One blocking /v1/chat/completions call against an OpenAI-compat local
    service, normalized to the message shape the Ollama callers expect:
    reasoning_content -> "thinking", tool_calls[].function.arguments as DICT.
    Returns (message, usage, loop, attempts).

    `think` travels as `chat_template_kwargs.enable_thinking` — the switch the
    Qwen chat templates read and vLLM passes through to the template. A caller
    that says nothing leaves the model to its own default. Before this the
    flag was dropped on this route, so every auxiliary call (a chat title, the
    anonymiser, the finalize round of a turn) paid a full reasoning chain on a
    vLLM service where the same call on Ollama paid none (2026-09-02). A
    template that does not know the switch ignores it.

    This route does NOT stream, so a repetition loop cannot be cut off the way
    the native one cuts it — it is found in the finished answer instead, and
    the retry is the same retry: a different seed, an escalating sampler. What
    the caller does with a loop that survived the retries differs by caller and
    is the caller's to decide, which is why it comes back rather than being
    raised over here.

    The request carries the class it is made as (`X-Vllm-Priority`), and one
    of priority >= LANE_MIN_PRIORITY waits for a place in the service's batch
    lane first. A degenerate answer (`looks_degenerate`, vllm#55766) is asked
    once more with a fresh `cache_salt`; if that one is degenerate too, it
    comes back as a loop of its run, stripped of it — a batch caller fails the
    item, a live one keeps whatever text there was.
    """
    seed_from = prompt_text if prompt_text is not None else _messages_text(messages)
    klass = current_request_class()
    headers = priority_headers(model, klass)
    attempt = 0
    calls = 0
    salt: str | None = None
    recovering = False
    while True:
        draw = sampling.seeded(seed_from)
        if attempt:
            draw = draw.escalate(attempt)
        payload = _compat_payload(model, messages, tools, max_tokens, draw,
                                  think, stop, salt)
        calls += 1
        message, usage, loop, degenerate = _compat_call(
            span_name, model, slug, messages, tools, max_tokens, draw, think,
            klass, salt, payload, headers, timeout, lang)
        if degenerate:
            if salt is None:
                note_degenerate(model, span_name, outcome="retried")
                salt, recovering = uuid.uuid4().hex, True
                continue
            note_degenerate(model, span_name, outcome="failed")
            loop = _degenerate_loop(message["content"], message.get("thinking"))
            message["content"] = strip_degenerate(message["content"])
            if message.get("thinking"):
                message["thinking"] = strip_degenerate(message["thinking"])
            return message, usage, loop, calls
        if recovering:
            # The salted retry right after the degenerate answer came back
            # clean — the one number that says the workaround works.
            note_degenerate_outcome("recovered")
            recovering = False
        if loop is None or attempt >= LOOP_RETRIES:
            return message, usage, loop, calls
        attempt += 1
        _log.warning("model %s repeated itself (%s) — retry %s/%s with a "
                     "different seed", model, loop, attempt, LOOP_RETRIES)


def _compat_payload(model: str, messages: list[dict],
                    tools: list[dict] | None, max_tokens: int,
                    draw: sampler.Sampling, think: bool | None,
                    stop: list[str] | None, salt: str | None) -> dict:
    """The /v1/chat/completions body of one blocking compat call."""
    payload: dict = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        **draw.as_openai(),
    }
    if tools:
        payload["tools"] = tools
    if think is not None:
        payload["chat_template_kwargs"] = {"enable_thinking": bool(think)}
    if stop:
        payload["stop"] = list(stop)
    if salt is not None:
        payload["cache_salt"] = salt
    return payload


def _compat_message(raw: dict) -> dict:
    """A compat answer in the Ollama message shape: the reasoning chain as
    "thinking", tool call arguments as a dict."""
    message: dict = {"role": "assistant",
                     "content": raw.get("content") or ""}
    # vLLM 0.28 hands the chain back as `reasoning`, older servers
    # as `reasoning_content`; both are the same thing to a caller.
    chain = raw.get("reasoning_content") or raw.get("reasoning")
    if chain:
        message["thinking"] = chain
    tool_calls = []
    for tc in raw.get("tool_calls") or []:
        fn = (tc or {}).get("function") or {}
        args = fn.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {}
        tool_calls.append({"function": {"name": fn.get("name"),
                                        "arguments": args or {}}})
    if tool_calls:
        message["tool_calls"] = tool_calls
    return message


def _compat_call(span_name: str, model: str, slug: str, messages: list[dict],
                 tools: list[dict] | None, max_tokens: int,
                 draw: sampler.Sampling, think: bool | None, klass: str,
                 salt: str | None, payload: dict, headers: dict,
                 timeout: int | None, lang: str
                 ) -> tuple[dict, dict, repetition.Loop | None, bool]:
    """One traced compat request in its batch lane: (message, usage, loop,
    degenerate)."""
    with tracing.span(span_name, tracing.LLM) as span:
        tracing.set_inputs(span, {
            "model": model, "service": slug, "messages": messages,
            "tools": _tool_names(tools), "num_predict": max_tokens,
            "sampling": dataclasses.asdict(draw), "think": think,
            "request_class": klass,
            "priority": REQUEST_PRIORITY[klass],
            "cache_salted": salt is not None})
        with batch_lane(slug, klass) as lane_wait_s:
            data = _post_json_geduldig(
                f"{compat_base(model)}/chat/completions", payload, headers,
                timeout=timeout, lang=lang, service=slug)
        raw = (data.get("choices") or [{}])[0].get("message") or {}
        message = _compat_message(raw)
        usage = data.get("usage") or {}
        degenerate = (looks_degenerate(message["content"])
                      or looks_degenerate(message.get("thinking")))
        loop = None if degenerate else repetition.find_loop(message["content"])
        tracing.set_outputs(span, {
            "content": message.get("content"),
            "thinking": message.get("thinking"),
            "tool_calls": _called_tools(message),
            "loop": str(loop) if loop else None,
            "degenerate": degenerate,
            "lane_wait_s": round(lane_wait_s, 3)})
        tracing.set_token_usage(span, usage.get("prompt_tokens"),
                                usage.get("completion_tokens"))
    spent(model, usage.get("prompt_tokens"), usage.get("completion_tokens"))
    return message, usage, loop, degenerate


@_with_request_class
def chat_raw(messages: list[dict], model: str | None = None,
             tools: list[dict] | None = None, max_tokens: int = 3000,
             temperature: float | None = None, think: bool = False,
             timeout: int | None = None, lang: str = DEFAULT_LANG,
             sampling: sampler.Sampling | None = None,
             stop: list[str] | None = None, streamed: bool = False) -> dict:
    """Raw chat call incl. tool calling — for the agent loop. Native Ollama
    /api/chat (or an OpenAI-compat local service, normalized to the same
    message shape), runs entirely in-house.

    Returns the model's message (content + tool_calls). Note: the native API
    delivers tool_calls[].function.arguments as a DICT (not as a JSON string
    like OpenAI-compatible endpoints) — the compat branch normalizes to that.

    A repetition loop is TRIMMED here, never raised over: a turn is worth
    minutes of research and its good half sits above the loop
    (`repetition.trim` says the rest).

    `stop` ends the answer at the first of these strings — for an aside that
    wants one line and nothing after it (a small model asked for one line
    writes on: measured 2026-09-25, qwen3:8b followed its line with a stray
    `</think>` and the line again, 60 tokens where 25 were the answer).

    `streamed` asks over the streaming door and returns the same message:
    `timeout` is then a limit on SILENCE, not on the whole answer — for an
    aside whose answer is long and whose engine may be busy (2026-10-15: the
    Stand under a swarm wrote 1500 tokens in 34-50 s, and a 60 s limit on
    the whole call threw one away just as it was nearly done).
    """
    if streamed:
        if stop:
            raise ValueError("a streamed call takes no stop strings")
        return _streamed_message(messages, model, tools, max_tokens,
                                 temperature, think, timeout, lang, sampling)
    used_model = model or OLLAMA_CHAT_MODEL
    sampling = _sampling_of(sampling, temperature, structured=False)
    slug = compat_service(used_model)
    if slug:
        message, _usage, loop, _n = _compat_chat(
            used_model, slug, messages, tools, max_tokens, sampling, timeout,
            lang, span_name="llm.chat_raw", think=think, stop=stop)
        message["content"] = repetition.trim(message.get("content") or "", loop)
        return message
    return _ollama_chat_raw(messages, model, used_model, tools, max_tokens,
                            sampling, think, timeout, lang, stop)


def _streamed_message(messages: list[dict], model: str | None,
                      tools: list[dict] | None, max_tokens: int,
                      temperature: float | None, think: bool,
                      timeout: int | None, lang: str,
                      sampling: sampler.Sampling | None) -> dict:
    """`chat_raw` over the streaming door: the message of its done event."""
    message: dict | None = None
    for event in chat_stream(messages, model=model, tools=tools,
                             max_tokens=max_tokens, temperature=temperature,
                             think=think, timeout=timeout, lang=lang,
                             sampling=sampling):
        if event.get("type") == "done":
            message = dict(event.get("message") or {})
    if message is None:
        raise RuntimeError("the stream ended without its message")
    return message


def _ollama_chat_raw(messages: list[dict], model: str | None, used_model: str,
                     tools: list[dict] | None, max_tokens: int,
                     sampling: sampler.Sampling, think: bool,
                     timeout: int | None, lang: str,
                     stop: list[str] | None) -> dict:
    """`chat_raw` on native Ollama /api/chat, a repetition loop trimmed."""
    draw = sampling.seeded(_messages_text(messages))
    payload: dict = {
        "model": model or OLLAMA_CHAT_MODEL,
        "messages": messages,
        "think": think,
        "options": {"num_ctx": OLLAMA_NUM_CTX, "num_predict": max_tokens,
                    **draw.as_options()},
        "keep_alive": OLLAMA_KEEP_ALIVE,
        "stream": False,
    }
    if tools:
        payload["tools"] = tools
    if stop:
        payload["options"]["stop"] = list(stop)
    with tracing.span("llm.chat_raw", tracing.LLM) as span:
        tracing.set_inputs(span, {
            "model": payload["model"], "messages": messages,
            "tools": _tool_names(tools), "num_ctx": OLLAMA_NUM_CTX,
            "num_predict": max_tokens,
            "sampling": dataclasses.asdict(draw), "think": think})
        data = _post_json_geduldig(ollama_url("/api/chat"), payload, {},
                                   timeout=timeout, lang=lang)
        message = data.get("message", {})
        loop = repetition.find_loop(message.get("content") or "")
        if loop is not None:
            _log.warning("agent round: model %s repeated itself (%s) — the "
                         "repeat is trimmed off the answer", used_model, loop)
            message["content"] = repetition.trim(message["content"], loop)
        tracing.set_outputs(span, {
            "content": message.get("content"),
            "thinking": message.get("thinking"),
            "tool_calls": _called_tools(message),
            "loop": str(loop) if loop else None})
        tracing.set_token_usage(span, data.get("prompt_eval_count"),
                                data.get("eval_count"))
    spent(payload["model"], data.get("prompt_eval_count"),
          data.get("eval_count"))
    return message


def _sse_events(resp) -> Iterator[dict]:
    """The JSON events of an OpenAI-style server-sent stream, until [DONE]."""
    for raw in resp:
        line = raw.strip()
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if data == b"[DONE]":
            return
        try:
            yield json.loads(data)
        except json.JSONDecodeError:
            continue


class _CompatStreamed:
    """What a compat stream has said so far: its text, its reasoning, its
    tool calls in pieces, its token counts and the watches over it."""

    def __init__(self, model: str):
        self.model = model
        self.content_parts: list[str] = []
        self.thinking_parts: list[str] = []
        self.calls: dict[int, dict] = {}
        self.prompt_tokens = self.completion_tokens = None
        self.watch, self.think_watch = (repetition.LoopWatch(),
                                        repetition.LoopWatch())
        self.degenerate, self.think_degenerate = (DegenerateWatch(),
                                                  DegenerateWatch())

    def take_usage(self, chunk: dict) -> None:
        usage = chunk.get("usage") or {}
        if usage:
            self.prompt_tokens = usage.get("prompt_tokens")
            self.completion_tokens = usage.get("completion_tokens")

    def take(self, choice: dict) -> tuple[str, str]:
        """Keep one choice's delta: (content, thinking) of it."""
        delta = choice.get("delta") or {}
        content = delta.get("content") or ""
        thinking = (delta.get("reasoning_content")
                    or delta.get("reasoning") or "")
        for tc in delta.get("tool_calls") or []:
            slot = self.calls.setdefault(int(tc.get("index") or 0),
                                         {"name": "", "args": ""})
            fn = tc.get("function") or {}
            slot["name"] = fn.get("name") or slot["name"]
            slot["args"] += fn.get("arguments") or ""
        if content:
            self.content_parts.append(content)
        if thinking:
            self.thinking_parts.append(thinking)
        return content, thinking

    def stops(self, content: str, thinking: str) -> bool:
        """Whether the stream is to be hung up on after this delta."""
        if (self.degenerate.feed(content)
                or self.think_degenerate.feed(thinking)):
            note_degenerate(self.model, "llm.chat_stream")
            return True
        if self.watch.feed(content) or self.think_watch.feed(thinking):
            _log.warning(
                "agent stream: model %s repeated itself (%s) — "
                "hanging up on the stream", self.model,
                self.watch.loop or self.think_watch.loop)
            return True
        return False

    def message(self) -> dict:
        message: dict = {
            "role": "assistant",
            "content": strip_degenerate(repetition.trim(
                "".join(self.content_parts), self.watch.finish())),
            "thinking": strip_degenerate(repetition.trim(
                "".join(self.thinking_parts), self.think_watch.finish()))}
        tool_calls = []
        for _index, slot in sorted(self.calls.items()):
            try:
                args = json.loads(slot["args"]) if slot["args"] else {}
            except json.JSONDecodeError:
                args = {}
            tool_calls.append({"function": {"name": slot["name"],
                                            "arguments": args or {}}})
        if tool_calls:
            message["tool_calls"] = tool_calls
        return message


def _compat_stream_payload(model: str, messages: list[dict],
                           tools: list[dict] | None, max_tokens: int,
                           draw: sampler.Sampling, think: bool) -> dict:
    """The /v1/chat/completions body of a streamed compat call."""
    payload: dict = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        **draw.as_openai(),
        "chat_template_kwargs": {"enable_thinking": bool(think)},
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if tools:
        payload["tools"] = tools
    return payload


def _compat_stream(model: str, slug: str, messages: list[dict],
                   tools: list[dict] | None, max_tokens: int,
                   draw: sampler.Sampling, think: bool, timeout: int | None,
                   lang: str, klass: str):
    """`chat_stream` against an OpenAI-compat service: the same events, the
    same watches, and what the blocking route carries besides — the class
    header, the batch lane (held until the stream ends) and the degenerate
    guard. A stream cannot take a degenerate answer back once its deltas are
    out, so it hangs up and strips the run instead of asking again; the
    caller that owns the turn decides whether to ask once more with
    `cache_salt()`."""
    payload = _compat_stream_payload(model, messages, tools, max_tokens, draw,
                                     think)
    t0 = time.time()
    with tracing.child("llm.chat_stream", tracing.LLM, tracing.current_span(),
                       attach=False) as span:
        tracing.set_inputs(span, {
            "model": model, "service": slug, "messages": messages,
            "tools": _tool_names(tools), "num_predict": max_tokens,
            "sampling": dataclasses.asdict(draw), "think": think,
            "request_class": klass, "priority": REQUEST_PRIORITY[klass]})
        st = _CompatStreamed(model)
        with batch_lane(slug, klass) as lane_wait_s:
            resp = _open_post_geduldig(
                f"{compat_base(model)}/chat/completions", payload,
                priority_headers(model, klass), timeout=timeout, lang=lang,
                service=slug)
            with resp:
                for chunk in _sse_events(resp):
                    st.take_usage(chunk)
                    for choice in chunk.get("choices") or []:
                        content, thinking = st.take(choice)
                        if content or thinking:
                            yield {"type": "delta", "content": content,
                                   "thinking": thinking}
                        if st.stops(content, thinking):
                            break
                    else:
                        continue
                    break
        message = st.message()
        tracing.set_outputs(span, {
            "content": message["content"], "thinking": message["thinking"],
            "tool_calls": _called_tools(message),
            "degenerate": st.degenerate.found or st.think_degenerate.found,
            "lane_wait_s": round(lane_wait_s, 3)})
        tracing.set_token_usage(span, st.prompt_tokens, st.completion_tokens)
    prompt_tokens, completion_tokens = st.prompt_tokens, st.completion_tokens
    spent(model, prompt_tokens, completion_tokens)
    yield {"type": "done", "message": message,
           "prompt_tokens": prompt_tokens,
           "completion_tokens": completion_tokens,
           "duration_s": time.time() - t0}


def chat_stream(messages: list[dict], model: str | None = None,
                tools: list[dict] | None = None, max_tokens: int = 3000,
                temperature: float | None = None, think: bool = False,
                timeout: int | None = None, lang: str = DEFAULT_LANG,
                sampling: sampler.Sampling | None = None,
                request_class: str | None = None):
    """Streaming variant of chat_raw — native Ollama /api/chat with stream:true,
    or /v1/chat/completions with stream:true for a model on an OpenAI-compat
    service (normalized to the same events).

    Yields token deltas as they arrive so the caller can push live progress to the
    UI; the final event carries the fully assembled message (content + thinking +
    tool_calls), so tool calling works exactly as with the blocking chat_raw.

    `request_class` is resolved ONCE, when the first event is asked for: a
    generator may be resumed on another thread, and the class of whichever
    thread that is would be an accident.

    Event shapes:
      {"type": "delta", "content": str, "thinking": str}   # at least one non-empty
      {"type": "done", "message": {role, content, thinking, tool_calls?},
                       "prompt_tokens": int|None, "completion_tokens": int|None,
                       "duration_s": float}

    Note: the native API delivers tool_calls[].function.arguments as a DICT (not a
    JSON string). Cold-start patience applies to opening the stream only.

    A repetition loop ENDS the stream where it is proven. This is the door where
    that is worth the most: the deltas are on their way to somebody's screen, so
    a loop here is not only a wasted token budget but a live answer visibly
    coming apart. The `done` event still arrives, carrying the trimmed message,
    so every caller downstream sees a normal — if short — turn.
    """
    sampling = _sampling_of(sampling, temperature, structured=False)
    draw = sampling.seeded(_messages_text(messages))
    klass = _resolve_class(request_class)
    used_model = model or OLLAMA_CHAT_MODEL
    slug = compat_service(used_model)
    if slug:
        yield from _compat_stream(used_model, slug, messages, tools,
                                  max_tokens, draw, think, timeout, lang,
                                  klass)
        return
    yield from _ollama_stream(used_model, messages, tools, max_tokens, draw,
                              think, timeout, lang)


def _ndjson_events(resp) -> Iterator[dict]:
    """The JSON objects of a native Ollama stream, one per line."""
    for raw in resp:
        line = raw.strip()
        if not line:
            continue
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            continue


def _ollama_stream_payload(used_model: str, messages: list[dict],
                           tools: list[dict] | None, max_tokens: int,
                           draw: sampler.Sampling, think: bool) -> dict:
    """The native /api/chat body of a streamed call."""
    payload: dict = {
        "model": used_model,
        "messages": messages,
        "think": think,
        "options": {"num_ctx": OLLAMA_NUM_CTX, "num_predict": max_tokens,
                    **draw.as_options()},
        "keep_alive": OLLAMA_KEEP_ALIVE,
        "stream": True,
    }
    if tools:
        payload["tools"] = tools
    return payload


def _streamed_ollama_message(content_parts: list[str],
                             thinking_parts: list[str], tool_calls: list[dict],
                             watch: repetition.LoopWatch,
                             think_watch: repetition.LoopWatch) -> dict:
    """The assembled message of a native stream, a loop trimmed off."""
    message: dict = {
        "role": "assistant",
        "content": repetition.trim("".join(content_parts), watch.finish()),
        "thinking": repetition.trim("".join(thinking_parts),
                                    think_watch.finish())}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return message


def _trace_native_inputs(span, model: str, messages: list[dict],
                         tools: list[dict] | None, max_tokens: int,
                         draw: sampler.Sampling, think: bool) -> None:
    tracing.set_inputs(span, {
        "model": model, "messages": messages,
        "tools": _tool_names(tools), "num_ctx": OLLAMA_NUM_CTX,
        "num_predict": max_tokens,
        "sampling": dataclasses.asdict(draw), "think": think})


def _trace_native_outputs(span, message: dict, prompt_tokens: int | None,
                          completion_tokens: int | None) -> None:
    tracing.set_outputs(span, {
        "content": message["content"], "thinking": message["thinking"],
        "tool_calls": _called_tools(message)})
    tracing.set_token_usage(span, prompt_tokens, completion_tokens)


def _ollama_stream(used_model: str, messages: list[dict],
                   tools: list[dict] | None, max_tokens: int,
                   draw: sampler.Sampling, think: bool, timeout: int | None,
                   lang: str):
    """`chat_stream` on native Ollama /api/chat with stream:true."""
    payload = _ollama_stream_payload(used_model, messages, tools, max_tokens,
                                     draw, think)
    t0 = time.time()
    # attach=False: this span brackets `yield`s, so it may well be left on a
    # different thread than it was entered on — and nothing inside it opens a
    # child span, so it need not be findable in the context.
    with tracing.child("llm.chat_stream", tracing.LLM, tracing.current_span(),
                       attach=False) as span:
        _trace_native_inputs(span, payload["model"], messages, tools,
                             max_tokens, draw, think)
        resp = _open_post_geduldig(ollama_url("/api/chat"), payload, {},
                                   timeout=timeout, lang=lang)
        content_parts: list[str] = []
        thinking_parts: list[str] = []
        tool_calls: list[dict] = []
        prompt_tokens = completion_tokens = None
        # Reasoning is watched as well as content, and separately: a model that
        # loops inside its `think` block never reaches the answer at all, and
        # that is the one failure mode where the user sees the turn moving and
        # gets nothing out of it.
        watch = repetition.LoopWatch()
        think_watch = repetition.LoopWatch()
        with resp:
            for chunk in _ndjson_events(resp):
                msg = chunk.get("message") or {}
                content = msg.get("content") or ""
                thinking = msg.get("thinking") or ""
                if msg.get("tool_calls"):
                    tool_calls.extend(msg["tool_calls"])
                if content:
                    content_parts.append(content)
                if thinking:
                    thinking_parts.append(thinking)
                if content or thinking:
                    yield {"type": "delta", "content": content,
                           "thinking": thinking}
                if chunk.get("done"):
                    prompt_tokens = chunk.get("prompt_eval_count")
                    completion_tokens = chunk.get("eval_count")
                if watch.feed(content) or think_watch.feed(thinking):
                    _log.warning(
                        "agent stream: model %s repeated itself (%s) — "
                        "hanging up on the stream",
                        payload["model"], watch.loop or think_watch.loop)
                    break
        message = _streamed_ollama_message(content_parts, thinking_parts,
                                           tool_calls, watch, think_watch)
        _trace_native_outputs(span, message, prompt_tokens, completion_tokens)
        spent(payload["model"], prompt_tokens, completion_tokens)
        yield {"type": "done", "message": message,
               "prompt_tokens": prompt_tokens,
               "completion_tokens": completion_tokens,
               "duration_s": time.time() - t0}


def ollama_warmup(model: str, num_ctx: int, retries: int = 10,
                  base: str | None = None) -> float:
    """Preload a model with a defined context (empty messages = pure load).

    The load can take minutes and the orchestrator proxy cuts long idle
    connections — hence retries: Ollama keeps loading server-side, a later
    attempt then comes through immediately."""
    url = f"{base}/api/chat" if base else ollama_url("/api/chat")
    payload = {"model": model, "messages": [],
               "options": {"num_ctx": num_ctx}, "keep_alive": OLLAMA_KEEP_ALIVE}
    t0 = time.time()
    last_exc: Exception | None = None
    for _ in range(retries):
        try:
            _post_json(url, payload, {})
            return time.time() - t0
        except Exception as exc:
            last_exc = exc
            time.sleep(20)
    raise RuntimeError(f"Warmup {model} (num_ctx={num_ctx}, "
                       f"{url}) fehlgeschlagen: {last_exc}")


@_with_request_class
def chat(messages: list[dict], max_tokens: int = 2000,
         temperature: float | None = None, think: bool = True,
         model: str | None = None, lang: str = DEFAULT_LANG,
         sampling: sampler.Sampling | None = None,
         cancelled: Callable[[], bool] | None = None) -> LLMResult:
    """messages in OpenAI format: [{"role": "user", "content": "..."}]

    Runs over native Ollama /api/chat (num_ctx enforced, see module docstring);
    think=False turns off Qwen3 reasoning via the native flag — otherwise the
    model burns the token budget on reasoning.

    model overrides the native Ollama model (default MPA_OLLAMA_CHAT_MODEL,
    qwen3.8-unsloth:27b-q8_0). Image content (part lists) only runs via
    ollama_chat."""
    t0 = time.time()
    if any(not isinstance(m["content"], str) for m in messages):
        raise ValueError("image content goes through ollama_chat, not chat()")
    used_model = model or OLLAMA_CHAT_MODEL
    sampling = _sampling_of(sampling, temperature, structured=False)
    slug = compat_service(used_model)
    if slug:
        return _chat_compat(messages, used_model, slug, max_tokens, sampling,
                            think, lang, cancelled, t0)
    draw = sampling.seeded(_messages_text(messages))
    payload = {
        "model": used_model,
        "messages": messages,
        "think": think,
        "options": {"num_ctx": OLLAMA_NUM_CTX, "num_predict": max_tokens,
                    **draw.as_options()},
        "keep_alive": OLLAMA_KEEP_ALIVE,
        "stream": False,
    }
    with tracing.span("llm.chat", tracing.LLM) as span:
        tracing.set_inputs(span, {
            "model": used_model, "messages": messages,
            "num_ctx": OLLAMA_NUM_CTX, "num_predict": max_tokens,
            "sampling": dataclasses.asdict(draw), "think": think})
        (text, loop, prompt_tokens, completion_tokens,
         done_reason) = _chat_ollama_answer(payload, cancelled, lang)
        if loop is not None:
            _log.warning("model %s repeated itself (%s) — the repeat is "
                         "trimmed off the answer", used_model, loop)
            text = repetition.trim(text, loop)
        tracing.set_outputs(span, {"text": text,
                                   "loop": str(loop) if loop else None})
        tracing.set_token_usage(span, prompt_tokens, completion_tokens)
    spent(used_model, prompt_tokens, completion_tokens)
    return LLMResult(text, "lokal", used_model, time.time() - t0,
                     prompt_tokens, completion_tokens,
                     done_reason=done_reason)


def _chat_compat(messages: list[dict], used_model: str, slug: str,
                 max_tokens: int, sampling: sampler.Sampling, think: bool,
                 lang: str, cancelled: Callable[[], bool] | None,
                 t0: float) -> LLMResult:
    """`chat` for a model behind an OpenAI-compat service."""
    if cancelled is not None and cancelled():
        raise LocalCallCancelled()
    # OpenAI-compat local service: no num_ctx/keep_alive — the window is
    # configured per deployment. `think` does travel, as a chat-template
    # switch; the chain of a model that reasons anyway arrives as
    # reasoning_content and stays out of the text.
    msg, usage, loop, attempts = _compat_chat(
        used_model, slug, messages, None, max_tokens, sampling, None, lang,
        think=think)
    if cancelled is not None and cancelled():
        raise LocalCallCancelled()
    text = repetition.trim((msg.get("content") or "").strip(), loop)
    return LLMResult(text, "lokal", used_model, time.time() - t0,
                     usage.get("prompt_tokens"),
                     usage.get("completion_tokens"), attempts=attempts)


def _chat_ollama_answer(payload: dict, cancelled: Callable[[], bool] | None,
                        lang: str) -> tuple:
    """One native `chat` call: (text, loop, prompt_tokens,
    completion_tokens, done_reason). With `cancelled`, it goes through
    `_ollama_once`, which can stop it."""
    if cancelled is None:
        data = _post_json_geduldig(ollama_url("/api/chat"), payload, {},
                                   lang=lang)
        text = (data.get("message", {}).get("content") or "").strip()
        return (text, repetition.find_loop(text),
                data.get("prompt_eval_count"), data.get("eval_count"),
                data.get("done_reason"))
    once = _ollama_once(ollama_url("/api/chat"), payload, None,
                        cancelled=cancelled, patient=True, lang=lang)
    return (once.text, once.loop, once.prompt_tokens, once.completion_tokens,
            once.done_reason)
