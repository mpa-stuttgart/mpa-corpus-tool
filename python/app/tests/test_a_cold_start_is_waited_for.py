"""A cold model service is waited for, not declared unstartable.

The orchestrator's start endpoint blocks while a start is in progress, so a
wake issued during a cold start times out although the pod is coming up. That
timeout used to be returned as the orchestrator's refusal, and the chat opened
with "der Sprachmodell-Dienst kann gerade nicht starten" at the one moment the
service was starting (2026-09-02, the vLLM chat server: four minutes from zero).

Three claims: a transport failure of the wake is not a reason; the prewarm
phase stays open until the service reports ready and sends keepalives while it
waits; and an exhausted budget is a spoken timeout, not a refusal.

And a fourth, from 2026-10-06: an Ollama pod awake is not a model loaded. The
wake loads a model Ollama serves, or a turn against an awake pod whose model
was unloaded waits its whole budget for a load nobody asked for.
"""
from __future__ import annotations

import socket
import urllib.error

import pytest

from backend.services import llm
from backend.services.agentgraph import engine as E
from backend.services.agentgraph import model as M


def test_a_wake_that_times_out_is_not_a_refusal(monkeypatch):
    def timed_out(*args, **kwargs):
        raise socket.timeout("timed out")

    monkeypatch.setattr(llm.urllib.request, "urlopen", timed_out)
    assert llm.wake_service("de", "qwen38-chat-server") is None


def test_a_wrapped_timeout_is_not_a_refusal_either(monkeypatch):
    def timed_out(*args, **kwargs):
        raise urllib.error.URLError(socket.timeout("timed out"))

    monkeypatch.setattr(llm.urllib.request, "urlopen", timed_out)
    assert llm.wake_service("de", "qwen38-chat-server") is None


def test_an_orchestrator_that_is_gone_is_reported_at_once(monkeypatch):
    """Refused or unresolvable is the orchestrator itself being down, and
    waiting will not bring it back — every caller's budget is minutes."""
    def refused(*args, **kwargs):
        raise urllib.error.URLError("Connection refused")

    monkeypatch.setattr(llm.urllib.request, "urlopen", refused)
    reason = llm.wake_service("de", "ollama")
    assert reason and "nicht erreichbar" in reason


def _quick(monkeypatch):
    """No real sleeping, no real clock: every poll is a tick."""
    clock = {"now": 1000.0}
    monkeypatch.setattr(E.time, "time", lambda: clock["now"])
    monkeypatch.setattr(E.time, "sleep", lambda s: clock.__setitem__("now", clock["now"] + s))
    return clock


def test_the_phase_stays_open_until_the_service_is_ready(monkeypatch):
    _quick(monkeypatch)
    cold = iter([True, True, True, False])          # ready on the fourth look
    monkeypatch.setattr(E, "model_cold", lambda model: next(cold))
    wakes: list[str] = []
    monkeypatch.setattr("backend.services.agentgraph.model.prewarm",
                        lambda model, lang: wakes.append(model) or None)

    events = list(E._prewarm("qwen3.8-27b-int4", "de"))

    assert events[0] == {"type": "phase", "node": "model", "status": "active",
                         "model": "lokal/qwen3.8-27b-int4"}
    assert events[-1] == {"type": "phase", "node": "model", "status": "done"}
    keepalives = [e for e in events if e["type"] == "keepalive"]
    assert len(keepalives) == 2, "one keepalive per poll that found it still cold"
    assert all(e["node"] == "model" for e in keepalives)
    assert wakes == ["qwen3.8-27b-int4"], "woken once within the first half minute"


def test_a_refusal_stops_the_wait_at_once(monkeypatch):
    _quick(monkeypatch)
    monkeypatch.setattr(E, "model_cold", lambda model: True)
    monkeypatch.setattr("backend.services.agentgraph.model.prewarm",
                        lambda model, lang: "no VRAM for qwen38-chat-server")

    with pytest.raises(RuntimeError) as err:
        list(E._prewarm("qwen3.8-27b-int4", "de"))
    assert "no VRAM" in str(err.value)
    assert "kann gerade nicht starten" in str(err.value)


def test_an_exhausted_budget_is_a_timeout_not_a_refusal(monkeypatch):
    _quick(monkeypatch)
    monkeypatch.setattr(llm, "KALTSTART_BUDGET_S", 12)
    monkeypatch.setattr(E, "model_cold", lambda model: True)
    monkeypatch.setattr("backend.services.agentgraph.model.prewarm",
                        lambda model, lang: None)
    monkeypatch.setattr(llm, "compat_service", lambda model: "qwen38-chat-server")

    with pytest.raises(RuntimeError) as err:
        list(E._prewarm("qwen3.8-27b-int4", "de"))
    assert "qwen38-chat-server" in str(err.value)
    assert "nicht rechtzeitig" in str(err.value)
    assert "kann gerade nicht starten" not in str(err.value)


def test_a_warm_model_yields_nothing(monkeypatch):
    monkeypatch.setattr(E, "model_cold", lambda model: False)
    assert list(E._prewarm("qwen3:8b", "de")) == []


def test_a_wake_also_loads_a_model_ollama_serves(monkeypatch):
    """A compat service serves exactly one model and needs no load; a refused
    wake loads nothing; a warm model is neither woken nor loaded."""
    loads: list[str] = []
    monkeypatch.setattr(llm, "load_ollama_in_background", loads.append)
    monkeypatch.setattr(M, "model_cold", lambda model: True)
    monkeypatch.setattr(M, "wake_service", lambda lang, service: None)
    monkeypatch.setattr(llm, "compat_service", lambda model: None)
    assert M.prewarm("qwen3:8b", "de") is None
    assert loads == ["qwen3:8b"]

    monkeypatch.setattr(llm, "compat_service", lambda model: "qwen38-chat-server")
    assert M.prewarm("qwen3.8-27b-int4", "de") is None
    assert loads == ["qwen3:8b"]

    monkeypatch.setattr(llm, "compat_service", lambda model: None)
    monkeypatch.setattr(M, "wake_service", lambda lang, service: "no VRAM")
    assert M.prewarm("qwen3:8b", "de") == "no VRAM"
    assert loads == ["qwen3:8b"]

    monkeypatch.setattr(M, "model_cold", lambda model: False)
    monkeypatch.setattr(M, "wake_service", lambda lang, service: (_ for _ in ()).throw(
        AssertionError("a warm model is not woken")))
    assert M.prewarm("qwen3:8b", "de") is None
    assert loads == ["qwen3:8b"]


def test_one_load_per_model_at_a_time(monkeypatch):
    """The engine wakes every half minute while it waits; a load slower than
    that must not have a second one stacked behind it."""
    import threading

    release = threading.Event()
    started: list[str] = []

    def slow_load(model):
        started.append(model)
        release.wait(5)

    monkeypatch.setattr(llm, "load_ollama_model", slow_load)
    assert llm.load_ollama_in_background("qwen3:8b") is True
    assert llm.load_ollama_in_background("qwen3:8b") is False
    assert llm.load_ollama_in_background("qwen3.6:35b-a3b") is True
    release.set()
    for _ in range(100):
        with llm._loading_guard:
            if not llm._loading:
                break
        threading.Event().wait(0.01)
    assert sorted(started) == ["qwen3.6:35b-a3b", "qwen3:8b"]
    assert llm.load_ollama_in_background("qwen3:8b") is True, "free again once done"
    release.set()
