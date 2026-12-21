"""A request says who is waiting for it (2026-09-25).

Every local caller writes into the same warm vLLM engine. What keeps a person
in front of a research from queueing behind a night of page transcriptions is
the priority of each REQUEST: interactive 0, swarm 1, eval 5, batch 10. It
travels as `X-Vllm-Priority`, which vLLM 0.28 reads before the body field and
parses with `int()` — a value that does not parse is dropped without a word
and the body's 0 applies (`GenerateBaseServing._get_priority`). So the header
is a plain decimal integer, and it goes only to the OpenAI-compat services:
Ollama has no priority to read.

The class is a context variable. The doors that know it say it once: the
pipeline's model port and the plugin model door are batch, the eval worker is
eval. What does NOT carry it is a pool thread, and that is pinned here too,
together with the two ways across: `copy_context().run` and an explicit
`request_class=`.

The stream paths are driven against a loopback stand-in for the engine, so the
header is read where vLLM would read it: on the wire.
"""
from __future__ import annotations

import contextvars
import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.services import llm

MODEL = "qwen3.8-27b-int4"
SERVICE = "qwen38-chat-server"


@pytest.fixture(autouse=True)
def _compat(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {MODEL: SERVICE})
    monkeypatch.setattr(llm, "BATCH_LANES", {})
    llm.reset_lanes()
    yield
    llm.reset_lanes()


def _completion(content="Antwort", **message):
    return {"choices": [{"message": {"role": "assistant", "content": content,
                                     **message}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3}}


@pytest.fixture()
def wire(monkeypatch):
    """The compat POST, recorded: (url, payload, headers) per call."""
    sent: list[dict] = []

    def fake_post(url, payload, headers, **kw):
        sent.append({"url": url, "payload": payload, "headers": dict(headers)})
        return _completion()

    monkeypatch.setattr(llm, "_post_json_geduldig", fake_post)
    return sent


# --- the classes ---------------------------------------------------------------

def test_the_classes_and_their_priorities():
    assert llm.REQUEST_PRIORITY == {"interactive": 0, "swarm": 1, "demand": 2,
                                    "eval": 5, "batch": 10}
    assert llm.current_request_class() == "interactive"
    assert [llm.request_priority(c) for c in llm.REQUEST_PRIORITY] \
        == [0, 1, 2, 5, 10]


def test_a_demand_passes_the_batch_lane():
    """Somebody waits on a demand: it does not queue behind the backlog's
    share of a service (`MPA_BATCH_LANES`)."""
    assert llm.request_priority("demand") < llm.LANE_MIN_PRIORITY


def test_a_class_nests_and_the_outer_one_comes_back():
    with llm.request_class("eval"):
        assert llm.current_request_class() == "eval"
        with llm.request_class("batch"):
            assert llm.current_request_class() == "batch"
            assert llm.request_priority() == 10
        assert llm.current_request_class() == "eval"
    assert llm.current_request_class() == "interactive"


def test_an_unknown_class_is_refused():
    with pytest.raises(ValueError, match="unknown request class"):
        with llm.request_class("urgent"):
            pass
    with pytest.raises(ValueError):
        llm.priority_headers(MODEL, "urgent")


# --- the header ----------------------------------------------------------------

def test_the_header_goes_only_to_a_compat_model():
    assert llm.priority_headers(MODEL) == {"X-Vllm-Priority": "0"}
    assert llm.priority_headers("qwen3.8-unsloth:27b-q8_0") == {}
    assert llm.priority_headers(None) == {}
    # An explicit class wins over the current one.
    with llm.request_class("batch"):
        assert llm.priority_headers(MODEL) == {"X-Vllm-Priority": "10"}
        assert llm.priority_headers(MODEL, "swarm") == {"X-Vllm-Priority": "1"}


def test_the_header_is_an_integer_vllm_can_parse():
    """vLLM does `int(header)` and falls back to the body SILENTLY on a
    ValueError — "10.0" or "batch" would be a priority that is never
    applied and never reported."""
    for klass, priority in llm.REQUEST_PRIORITY.items():
        value = llm.priority_headers(MODEL, klass)["X-Vllm-Priority"]
        assert re.fullmatch(r"-?\d+", value)
        assert int(value) == priority


def test_the_blocking_compat_paths_send_the_header(wire):
    llm.chat_raw([{"role": "user", "content": "Frage"}], model=MODEL)
    llm.chat([{"role": "user", "content": "Frage"}], model=MODEL)
    llm.ollama_chat("Lies die Seite", model=MODEL)
    assert [s["headers"] for s in wire] == [{"X-Vllm-Priority": "0"}] * 3
    assert all(s["url"].endswith(f"/proxy/{SERVICE}/v1/chat/completions")
               for s in wire)


def test_an_ollama_model_sends_no_header(monkeypatch):
    sent: list[dict] = []

    def fake_post(url, payload, headers, **kw):
        sent.append(dict(headers))
        return {"message": {"content": "Antwort"}}

    monkeypatch.setattr(llm, "_post_json_geduldig", fake_post)
    with llm.request_class("batch"):
        llm.chat_raw([{"role": "user", "content": "Frage"}],
                     model="qwen3.8-unsloth:27b-q8_0")
    assert sent == [{}]


def test_a_named_class_holds_for_the_call_only(wire):
    llm.chat_raw([{"role": "user", "content": "Frage"}], model=MODEL,
                 request_class="swarm")
    assert wire[-1]["headers"] == {"X-Vllm-Priority": "1"}
    assert llm.current_request_class() == "interactive"


# --- across threads ------------------------------------------------------------

def test_a_pool_thread_starts_without_the_class():
    """The trap the contract names: a worker thread begins in an empty
    context. (A free-threaded build that inherits contexts by default would
    carry it — that is the one case this does not hold.)"""
    inherits = bool(getattr(sys.flags, "thread_inherit_context", False))
    with llm.request_class("batch"), ThreadPoolExecutor(1) as pool:
        seen = pool.submit(llm.current_request_class).result()
    assert seen == ("batch" if inherits else "interactive")


def test_copy_context_carries_the_class_into_a_pool_thread():
    with llm.request_class("eval"), ThreadPoolExecutor(1) as pool:
        seen = pool.submit(contextvars.copy_context().run,
                           llm.current_request_class).result()
    assert seen == "eval"


def test_a_worker_fans_out_as_swarm_unless_nobody_is_waiting():
    """What a fan-out hands its pool: a live research's workers are swarm,
    an eval's stay eval — they must not overtake the person."""
    assert llm.worker_class() == "swarm"
    assert llm.worker_class("interactive") == "swarm"
    assert llm.worker_class("swarm") == "swarm"
    with llm.request_class("eval"):
        assert llm.worker_class() == "eval"
    assert llm.worker_class("batch") == "batch"


def test_an_explicit_class_reaches_the_wire_from_a_pool_thread(wire):
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: llm.chat_raw(
            [{"role": "user", "content": "Teilfrage"}], model=MODEL,
            request_class="swarm"), range(2)))
    assert [s["headers"] for s in wire] == [{"X-Vllm-Priority": "1"}] * 2


def test_langgraph_hands_the_class_to_the_nodes_it_runs():
    """Why the eval worker can set the class once around a whole turn: the
    graph runs its nodes on its own threads, but in a copy of the caller's
    context."""
    from typing import TypedDict

    from langgraph.graph import END, START, StateGraph

    class S(TypedDict):
        seen: str

    g = StateGraph(S)
    g.add_node("agent", lambda state: {"seen": llm.current_request_class()})
    g.add_edge(START, "agent")
    g.add_edge("agent", END)
    graph = g.compile()
    with llm.request_class("eval"):
        out = [ev for ev in graph.stream({"seen": ""}, stream_mode="values")]
    assert out[-1]["seen"] == "eval"


# --- the doors -----------------------------------------------------------------

def test_the_pipeline_port_sends_batch(wire, monkeypatch):
    from backend.services.corpus import models

    monkeypatch.setattr(llm, "ensure_awake", lambda *a, **kw: None)
    models.OllamaChat().chat("Lies die Seite", model=MODEL)
    assert wire[-1]["headers"] == {"X-Vllm-Priority": "10"}
    assert llm.current_request_class() == "interactive"


def test_the_pipeline_port_sends_demand_while_a_demand_runs(wire, monkeypatch):
    """The same port, the same step — computed because somebody asked for
    one thing (`mpa_corpus.demand.serving`), so ahead of every batch."""
    from mpa_corpus import demand

    from backend.services.corpus import models

    monkeypatch.setattr(llm, "ensure_awake", lambda *a, **kw: None)
    token = demand._serving.set(True)
    try:
        models.OllamaChat().chat("Lies die Seite", model=MODEL)
    finally:
        demand._serving.reset(token)
    assert wire[-1]["headers"] == {"X-Vllm-Priority": "2"}


@pytest.fixture()
def plugin_door(db, monkeypatch):                               # noqa: F811
    """The plugin model door behind the real app, with a port that records
    the class it was called in."""
    from fastapi.testclient import TestClient
    from mpa_plugin_sdk import Plugin, Result

    from backend.api import app
    from backend.services.corpus import plugins as plugin_host
    from mpa_corpus import content, plugins
    from mpa_corpus import runtime as corpus_runtime

    plugin = Plugin(id="classed", version="1")
    plugin.content_type("thing", parent="mpa/file")

    @plugin.node(kind="look", input_type="mpa/file", group="model",
                 model_param="model",
                 params={"model": {"type": "vision_model", "default": "vlm-x"}})
    def look(step, item):
        return Result(outcome="out")

    plugins.enable(plugins.parse(plugin.manifest()))
    monkeypatch.setattr(plugin_host, "plugin_for_secret",
                        lambda secret: "classed" if secret == "s3cret" else None)
    monkeypatch.setattr(llm, "ensure_awake", lambda *a, **kw: None)
    seen: list[str] = []

    class _Port:
        def chat(self, *a, **kw):
            seen.append(llm.current_request_class())
            return type("R", (), {"ok": True, "text": "hi", "error": None,
                                  "duration_s": 0.1})()

    monkeypatch.setattr(corpus_runtime, "chat", lambda: _Port())
    with TestClient(app) as client:
        yield client, seen
    plugins.reset()
    content.reset()


def test_the_plugin_model_door_sends_batch(plugin_door):
    client, seen = plugin_door
    res = client.post("/api/plugins/model/chat",
                      json={"kind": "classed:look", "prompt": "hi",
                            "model": "vlm-x"},
                      headers={"X-Plugin-Secret": "s3cret"})
    assert res.status_code == 200, res.text
    assert seen == ["batch"]


def test_the_plugin_model_door_sends_demand_for_a_step_being_demanded(plugin_door):
    """A plugin's call comes back over HTTP without a context; the step it
    names is what says a demand is computing it."""
    from mpa_corpus import demand

    client, seen = plugin_door
    with demand._serving_step("sk-look"):
        res = client.post("/api/plugins/model/chat",
                          json={"kind": "classed:look", "prompt": "hi",
                                "model": "vlm-x", "step_key": "sk-look"},
                          headers={"X-Plugin-Secret": "s3cret"})
    assert res.status_code == 200, res.text
    assert seen == ["demand"]


def test_the_eval_worker_spends_as_eval(monkeypatch):
    from backend.services import eval_worker

    seen: list[str] = []
    monkeypatch.setattr(eval_worker, "_pass_as_eval",
                        lambda: seen.append(llm.current_request_class()) or False)
    assert eval_worker._pass() is False
    assert seen == ["eval"]
    assert llm.current_request_class() == "interactive"


# --- the stream paths, on the wire -----------------------------------------------

class _Engine(BaseHTTPRequestHandler):
    """Enough of /v1/chat/completions for the OpenAI SDK and for urllib: a
    blocking answer, or an SSE stream in pieces. Every request is recorded
    with its headers, lower-cased the way a server sees them."""

    def log_message(self, *args):   # quiet
        pass

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(size) or b"{}")
        self.server.seen.append({
            "path": self.path, "body": body,
            "headers": {k.lower(): v for k, v in self.headers.items()}})
        if not body.get("stream"):
            answer = {"id": "c1", "object": "chat.completion", "created": 1,
                      "model": body.get("model"),
                      **_completion(self.server.text),
                      }
            answer["choices"][0].update(index=0, finish_reason="stop")
            data = json.dumps(answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for delta in self.server.deltas:
            chunk = {"id": "c1", "object": "chat.completion.chunk",
                     "created": 1, "model": body.get("model"),
                     "choices": [{"index": 0, "delta": delta,
                                  "finish_reason": None}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.flush()
            gate = self.server.gate
            if gate is not None:
                gate.wait(10)
        usage = {"id": "c1", "object": "chat.completion.chunk", "created": 1,
                 "model": body.get("model"), "choices": [],
                 "usage": {"prompt_tokens": 7, "completion_tokens": 2}}
        self.wfile.write(f"data: {json.dumps(usage)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


@pytest.fixture()
def engine(monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy",
                 "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Engine)
    server.daemon_threads = True
    server.seen = []
    server.text = "Antwort"
    server.gate = None
    server.deltas = [{"role": "assistant", "content": ""},
                     {"reasoning": "kurz "}, {"reasoning": "überlegt"},
                     {"content": "Hallo"}, {"content": " Welt"}]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(llm, "OLLAMA_BASE",
                        f"http://127.0.0.1:{server.server_port}/proxy/ollama")
    yield server
    server.shutdown()
    server.server_close()


def test_the_stream_path_sends_the_header(engine):
    events = list(llm.chat_stream([{"role": "user", "content": "Frage"}],
                                  model=MODEL))
    [req] = engine.seen
    assert req["path"] == f"/proxy/{SERVICE}/v1/chat/completions"
    assert req["headers"]["x-vllm-priority"] == "0"
    assert req["body"]["stream"] is True
    done = events[-1]
    assert done["type"] == "done"
    assert done["message"]["content"] == "Hallo Welt"
    assert done["message"]["thinking"] == "kurz überlegt"
    assert done["prompt_tokens"] == 7 and done["completion_tokens"] == 2
    assert [e["content"] for e in events if e["type"] == "delta"
            and e["content"]] == ["Hallo", " Welt"]


def test_the_stream_path_resolves_the_class_once(engine):
    stream = llm.chat_stream([{"role": "user", "content": "Frage"}],
                             model=MODEL, request_class="swarm")
    with llm.request_class("batch"):
        list(stream)
    assert engine.seen[-1]["headers"]["x-vllm-priority"] == "1"


def test_the_stream_path_assembles_tool_calls(engine):
    """OpenAI streams a call in pieces — name once, arguments as fragments of
    a JSON string — and the Ollama callers expect a dict."""
    engine.deltas = [
        {"role": "assistant", "content": ""},
        {"tool_calls": [{"index": 0, "id": "t1", "type": "function",
                         "function": {"name": "search", "arguments": ""}}]},
        {"tool_calls": [{"index": 0, "function": {"arguments": '{"query": '}}]},
        {"tool_calls": [{"index": 0, "function": {"arguments": '"S355"}'}}]}]
    done = list(llm.chat_stream([{"role": "user", "content": "Frage"}],
                                model=MODEL, tools=[{"type": "function",
                                                     "function": {"name": "search"}}]))[-1]
    assert done["message"]["tool_calls"] == [
        {"function": {"name": "search", "arguments": {"query": "S355"}}}]


def test_an_ollama_stream_sends_no_header(monkeypatch):
    seen: list[dict] = []

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def __iter__(self):
            yield json.dumps({"message": {"content": "ok"}, "done": True}).encode()

    def fake_open(url, payload, headers, **kw):
        seen.append(dict(headers))
        return _Resp()

    monkeypatch.setattr(llm, "_open_post_geduldig", fake_open)
    with llm.request_class("batch"):
        list(llm.chat_stream([{"role": "user", "content": "Frage"}],
                             model="qwen3.8-unsloth:27b-q8_0"))
    assert seen == [{}]


def test_the_langchain_model_sends_the_header_when_it_streams(engine):
    pytest.importorskip("langchain_openai")
    from langchain_core.messages import HumanMessage

    from backend.services.agentgraph import model as M

    chunks = list(M.make_llm(MODEL, think=False).stream([HumanMessage("Frage")]))
    assert "".join(str(c.content) for c in chunks) == "Hallo Welt"
    assert engine.seen[-1]["headers"]["x-vllm-priority"] == "0"
    assert engine.seen[-1]["body"]["stream"] is True


def test_the_langchain_model_takes_the_class_it_is_built_in(engine):
    pytest.importorskip("langchain_openai")
    from langchain_core.messages import HumanMessage

    from backend.services.agentgraph import model as M

    with llm.request_class("eval"):
        built_in_eval = M.make_llm(MODEL)
    swarm = M.make_llm(MODEL, request_class="swarm")
    # Built in one class, invoked in another: the class it was built in holds.
    with llm.request_class("batch"):
        built_in_eval.invoke([HumanMessage("Frage")])
    swarm.invoke([HumanMessage("Teilfrage")])
    assert [s["headers"]["x-vllm-priority"] for s in engine.seen] == ["5", "1"]
    assert swarm.default_headers == {"X-Vllm-Priority": "1"}


def test_the_ollama_model_of_langchain_ignores_the_class():
    pytest.importorskip("langchain_ollama")
    from backend.services.agentgraph import model as M

    chat = M.make_llm("qwen3.8-unsloth:27b-q8_0", request_class="batch")
    assert type(chat).__name__ == "ChatOllama"


def test_the_langchain_model_holds_a_lane_place_until_its_stream_ends(
        engine, monkeypatch):
    """The lane on the LangChain route: every request of a class that needs
    a lane holds a place until its response is CLOSED — for a stream that is
    the end of the stream, not the arrival of the first byte. A second
    request waits for it and goes as soon as it is freed."""
    pytest.importorskip("langchain_openai")
    from langchain_core.messages import HumanMessage

    from backend.services.agentgraph import model as M

    monkeypatch.setattr(llm, "BATCH_LANES", {SERVICE: (1, 1)})
    llm.reset_lanes()
    engine.gate = threading.Event()
    with llm.request_class("eval"):
        first, second = M.make_llm(MODEL), M.make_llm(MODEL)
    lane = llm._lane_for(SERVICE)
    assert first.http_client is second.http_client is not None

    stream = first.stream([HumanMessage("Frage")])
    next(stream)                         # the stream is open and holds the place
    assert lane.inflight == 1
    done = threading.Event()

    def waiting_request():
        second.invoke([HumanMessage("Frage")])
        done.set()

    other = threading.Thread(target=waiting_request, daemon=True)
    other.start()
    for _ in range(200):                 # until it is queued at the lane
        if lane.waiting == 1:
            break
        threading.Event().wait(0.02)
    assert lane.waiting == 1 and not done.is_set()

    engine.gate.set()
    list(stream)                         # the stream ends, the place is freed
    assert done.wait(10)
    other.join(10)
    assert lane.inflight == 0 and lane.waits == 1
    assert [s["headers"]["x-vllm-priority"] for s in engine.seen] == ["5", "5"]


def test_without_a_lane_the_langchain_model_keeps_the_sdk_client():
    pytest.importorskip("langchain_openai")
    from backend.services.agentgraph import model as M

    with llm.request_class("batch"):
        assert M.make_llm(MODEL).http_client is None
