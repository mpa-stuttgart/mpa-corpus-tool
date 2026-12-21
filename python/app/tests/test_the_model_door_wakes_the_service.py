"""The model door wakes a sleeping service (2026-08-25) — inventory item 22.

`step.chat` is the only way a plugin may spend a model, and that is right. What
was missing behind it is a line the built-in path had: on a deployment whose
GPU services scale to zero, something has to WAKE the service before the first
call of a slice.

Two paths, and only one of them was ever covered:

  * The OpenAI-compat route retries the orchestrator's 502/503 and waits
    (`_post_json_geduldig`). A plugin on a vLLM vision service was fine.
  * The native Ollama route — which is what a default vision model takes —
    posts ONCE through the plain helper. A plugin on it got a bare failure.
  * And a step whose work reaches a model INDIRECTLY has nothing to be patient
    with at all: `pdf:blocks_vlm` in its `full` engine posts a page to the
    paddle parser, a CPU detector, and the parser calls the recogniser itself.
    The built-in step that did this work woke the service once per slice, and
    that call left with the step when the layout family moved into the plugin.

A plugin cannot replace it: which services exist, which one serves a model
name and how one is started is the deployment's knowledge, and a plugin that
held it would be a plugin with a second address — the thing the door exists to
prevent.
"""
from __future__ import annotations

import pytest

from backend.services import llm


@pytest.fixture(autouse=True)
def _forget():
    llm.forget_awake()
    yield
    llm.forget_awake()


# --- the idempotence that makes it affordable ---------------------------------

def test_a_service_is_woken_once_per_slice_not_once_per_item(monkeypatch):
    """The door is called once per ITEM. A wake is an HTTP round trip plus a
    readiness poll, so paying it forty times for one slice of pages is the
    difference between a fix and a new problem."""
    woken = []
    monkeypatch.setattr(llm, "wait_service_ready",
                        lambda service, **kw: woken.append(service))

    for _ in range(40):
        llm.ensure_awake("qwen3.6:35b-a3b")
    assert woken == ["ollama"]


def test_two_models_on_two_services_are_woken_separately(monkeypatch):
    woken = []
    monkeypatch.setattr(llm, "wait_service_ready",
                        lambda service, **kw: woken.append(service))
    monkeypatch.setitem(llm.OPENAI_COMPAT_MODELS, "paddleocr-vl", "paddle-vl")

    llm.ensure_awake("paddleocr-vl")
    llm.ensure_awake("qwen3.6:35b-a3b")
    llm.ensure_awake("paddleocr-vl")
    assert woken == ["paddle-vl", "ollama"]


def test_a_service_that_went_back_to_sleep_is_woken_again(monkeypatch):
    """The memory is a TTL and not a latch. A service scaled back down between
    two slices has to be woken again, or the second slice fails exactly the way
    the first one used to."""
    woken = []
    monkeypatch.setattr(llm, "wait_service_ready",
                        lambda service, **kw: woken.append(service))
    monkeypatch.setattr(llm, "AWAKE_TTL_S", 0.0)

    llm.ensure_awake("qwen3.6:35b-a3b")
    llm.ensure_awake("qwen3.6:35b-a3b")
    assert woken == ["ollama", "ollama"]


def test_a_refusal_is_not_remembered_as_awake(monkeypatch):
    """A service that refused to start has not started. Remembering the
    attempt would make the next forty items skip the wake and fail one by
    one — the very shape this is here to stop."""
    calls = []

    def _refuse(service, **kw):
        calls.append(service)
        raise RuntimeError("no VRAM")

    monkeypatch.setattr(llm, "wait_service_ready", _refuse)
    for _ in range(3):
        with pytest.raises(RuntimeError):
            llm.ensure_awake("qwen3.6:35b-a3b")
    assert calls == ["ollama"] * 3


# --- the door -------------------------------------------------------------------

def _plugin_with_a_model_step():
    from mpa_plugin_sdk import Plugin, Result

    plugin = Plugin(id="waker", version="1")
    plugin.content_type("thing", parent="mpa/file")

    @plugin.node(kind="look", input_type="mpa/file", group="model",
                 model_param="model",
                 params={"model": {"type": "vision_model", "default": "vlm-x"}})
    def look(step, item):
        return Result(outcome="out")

    # A step that declared no model — the one the door has to refuse.
    @plugin.node(kind="peek", input_type="mpa/file", group="detect")
    def peek(step, item):
        return Result(outcome="out")

    return plugin


@pytest.fixture()
def door(db, monkeypatch):
    """The host with one plugin enabled and a secret it knows."""
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.services.corpus import plugins as plugin_host
    from mpa_corpus import content, plugins

    plugins.enable(plugins.parse(_plugin_with_a_model_step().manifest()))
    monkeypatch.setattr(plugin_host, "plugin_for_secret",
                        lambda secret: "waker" if secret == "s3cret" else None)
    with TestClient(app) as client:
        yield client
    plugins.reset()
    content.reset()


def test_the_door_wakes_before_it_forwards(door, monkeypatch):
    """The assertion that is the whole point: the service is awake BEFORE the
    prompt goes out, not patiently retried during it."""
    order = []
    monkeypatch.setattr(llm, "wait_service_ready",
                        lambda service, **kw: order.append(f"wake:{service}"))

    class _Chat:
        def chat(self, *a, **kw):
            order.append("chat")
            return type("R", (), {"ok": True, "text": "hi", "error": None,
                                  "duration_s": 0.1})()

    from backend.services.corpus import runtime as corpus_runtime
    monkeypatch.setattr(corpus_runtime, "chat", lambda: _Chat())

    res = door.post("/api/plugins/model/chat",
                    json={"kind": "waker:look", "prompt": "hi",
                          "model": "qwen3.6:35b-a3b"},
                    headers={"X-Plugin-Secret": "s3cret"})
    assert res.status_code == 200, res.text
    assert order == ["wake:ollama", "chat"]


def test_a_service_that_will_not_come_up_is_a_503_and_no_call(door, monkeypatch):
    """Not a 200 with an empty answer. A refusal is an environment problem and
    belongs to the slice; the plugin gets something it can propagate as a step
    failure instead of a page it could not read."""
    def _refuse(service, **kw):
        raise RuntimeError("no VRAM for ollama")

    monkeypatch.setattr(llm, "wait_service_ready", _refuse)

    called = []
    from backend.services.corpus import runtime as corpus_runtime
    monkeypatch.setattr(corpus_runtime, "chat",
                        lambda: called.append(1) or None)

    res = door.post("/api/plugins/model/chat",
                    json={"kind": "waker:look", "prompt": "hi"},
                    headers={"X-Plugin-Secret": "s3cret"})
    assert res.status_code == 503
    assert "VRAM" in res.text
    assert called == []


# --- the door for traffic that never reaches the model --------------------------

def test_a_plugin_may_wake_without_spending(door, monkeypatch):
    woken = []
    monkeypatch.setattr(llm, "wait_service_ready",
                        lambda service, **kw: woken.append(service))

    res = door.post("/api/plugins/model/wake",
                    json={"kind": "waker:look", "model": "qwen3.6:35b-a3b"},
                    headers={"X-Plugin-Secret": "s3cret"})
    assert res.status_code == 200 and res.json() == {"ok": True}
    assert woken == ["ollama"]


def test_waking_needs_the_same_declaration_spending_does(door, monkeypatch):
    """A step that may not spend a model may not wake one either. Waking is
    what spending costs before it starts, so an undeclared step allowed to wake
    would put GPU time outside the operator's brake by another route."""
    woken = []
    monkeypatch.setattr(llm, "wait_service_ready",
                        lambda service, **kw: woken.append(service))

    res = door.post("/api/plugins/model/wake",
                    json={"kind": "waker:peek"},
                    headers={"X-Plugin-Secret": "s3cret"})
    assert res.status_code == 400
    assert woken == []


def test_waking_somebody_elses_step_is_refused(door):
    res = door.post("/api/plugins/model/wake",
                    json={"kind": "waker:look"},
                    headers={"X-Plugin-Secret": "wrong"})
    # A secret nobody was given is no plugin, and nobody signed in: the gate
    # refuses it before the door is asked (`backend.api.gate`).
    assert res.status_code == 401
