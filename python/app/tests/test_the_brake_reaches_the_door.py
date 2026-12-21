"""The operator's brake reaches the model door (2026-08-25) — inventory item 22.

`models_paused` is the one brake that belongs to no pipeline: hold every step
that spends a model, so the GPU goes to the live chat. It was applied in one
place, and that place was the scheduler — before a step is DISPATCHED.

Two holes followed from that, and the second is the one item 22 left open.

  * A slice already in flight goes on spending. An operator pulls the brake
    because they want the GPU now; forty pages dispatched a minute earlier
    keep going, one model call per page. The chat door saw every one of those
    calls and forwarded them, under a docstring that says the brake "can only
    hold calls it can see".
  * For traffic that never reaches the model, the door is the only contact
    there is. `pdf:blocks_vlm` in its `full` engine posts a page to the paddle
    parser, a CPU detector, and the parser calls the recogniser itself. The
    host cannot refuse that call because it never sees it — but it can refuse
    the WAKE, and the wake is what that step asks for once per slice. Refusing
    it holds the step at slice granularity, which is exactly the granularity
    the built-in predecessor had: it woke once per slice, and it would not
    have woken while the brake was on.

So both doors ask the brake, and they ask it BEFORE they wake: waking is what
spending costs before it starts, and a brake that pays that cost and then
refuses has held nothing.

The refusal is a 503, the same shape as a service that will not come up — an
environment condition belonging to the STEP. A page is not unreadable because
an operator wanted the GPU back.
"""
from __future__ import annotations

import pytest

from backend.data import app_settings
from backend.services import llm


@pytest.fixture(autouse=True)
def _forget():
    llm.forget_awake()
    yield
    llm.forget_awake()


def _plugin_with_a_model_step():
    from mpa_plugin_sdk import Plugin, Result

    plugin = Plugin(id="braked", version="1")
    plugin.content_type("thing", parent="mpa/file")

    @plugin.node(kind="look", input_type="mpa/file", group="model",
                 model_param="model",
                 params={"model": {"type": "vision_model", "default": "vlm-x"}})
    def look(step, item):
        return Result(outcome="out")

    return plugin


@pytest.fixture()
def door(db, monkeypatch):
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.services.corpus import plugins as plugin_host
    from mpa_corpus import content, plugins

    plugins.enable(plugins.parse(_plugin_with_a_model_step().manifest()))
    monkeypatch.setattr(plugin_host, "plugin_for_secret",
                        lambda secret: "braked" if secret == "s3cret" else None)
    with TestClient(app) as client:
        yield client
    plugins.reset()
    content.reset()


@pytest.fixture()
def watched(monkeypatch):
    """Everything the doors could spend, and a record of what they did."""
    spent: list[str] = []
    monkeypatch.setattr(llm, "wait_service_ready",
                        lambda service, **kw: spent.append(f"wake:{service}"))

    class _Chat:
        def chat(self, *a, **kw):
            spent.append("chat")
            return type("R", (), {"ok": True, "text": "hi", "error": None,
                                  "duration_s": 0.1})()

    from backend.services.corpus import runtime as corpus_runtime
    monkeypatch.setattr(corpus_runtime, "chat", lambda: _Chat())
    return spent


def _pause():
    app_settings.set_setting("models_paused", "1")


# --- the door that spends ------------------------------------------------------

def test_the_chat_door_refuses_while_the_brake_is_on(door, watched):
    _pause()
    res = door.post("/api/plugins/model/chat",
                    json={"kind": "braked:look", "prompt": "hi",
                          "model": "qwen3.6:35b-a3b"},
                    headers={"X-Plugin-Secret": "s3cret"})
    assert res.status_code == 503, res.text
    assert watched == []


def test_the_brake_refuses_before_it_wakes(door, watched):
    """Not "wake it, then refuse to use it". Waking a scale-to-zero service is
    what spending costs before it starts, so a brake applied after the wake has
    paid the GPU time it exists to save."""
    _pause()
    door.post("/api/plugins/model/chat",
              json={"kind": "braked:look", "prompt": "hi"},
              headers={"X-Plugin-Secret": "s3cret"})
    assert not any(s.startswith("wake:") for s in watched)


def test_an_unbraked_door_still_forwards(door, watched):
    """The control: the refusal is the brake's doing and not the door's."""
    res = door.post("/api/plugins/model/chat",
                    json={"kind": "braked:look", "prompt": "hi",
                          "model": "qwen3.6:35b-a3b"},
                    headers={"X-Plugin-Secret": "s3cret"})
    assert res.status_code == 200, res.text
    assert watched == ["wake:ollama", "chat"]


# --- the door for traffic the host never sees ----------------------------------

def test_the_wake_door_refuses_while_the_brake_is_on(door, watched):
    """The hole item 22 left open. Nothing this step sends reaches the model,
    so the host cannot refuse the CALL — the wake is its one point of contact,
    and refusing it holds the step for as long as the brake is on."""
    _pause()
    res = door.post("/api/plugins/model/wake",
                    json={"kind": "braked:look", "model": "qwen3.6:35b-a3b"},
                    headers={"X-Plugin-Secret": "s3cret"})
    assert res.status_code == 503, res.text
    assert watched == []


def test_the_wake_door_still_wakes_when_the_brake_is_off(door, watched):
    res = door.post("/api/plugins/model/wake",
                    json={"kind": "braked:look", "model": "qwen3.6:35b-a3b"},
                    headers={"X-Plugin-Secret": "s3cret"})
    assert res.status_code == 200 and res.json() == {"ok": True}
    assert watched == ["wake:ollama"]
