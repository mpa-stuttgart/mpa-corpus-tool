"""The wake of a sleeping service carries the orchestrator's control token.

Since its 0.15.x the GPU orchestrator guards POST /services/{slug}/start behind
`Authorization: Bearer <token>` and answers a bare call with 403
"Steuerungszugang fehlt oder ist ungueltig" (its commit of 2026-10-06). The
backend called it bare, so for five days no sleeping model could be woken from
the research tool: every dense search arm failed over to the words, the
narrator and the stand stayed silent (2026-10-12). Both wake paths — the one
behind the patient POST and the one that waits for readiness — send the token
when the deployment has one, and nothing when it has none.
"""
from __future__ import annotations

import io
import json
import urllib.error
import urllib.request

from backend.services import llm as L


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _capture(monkeypatch, answer: dict | None = None, code: int | None = None):
    seen: list[urllib.request.Request] = []

    def urlopen(req, timeout=None):
        seen.append(req)
        if code:
            raise urllib.error.HTTPError(req.full_url, code, "forbidden", {},
                                         io.BytesIO(json.dumps(answer or {}).encode()))
        return _Response(json.dumps(answer or {}).encode())

    monkeypatch.setattr(L.urllib.request, "urlopen", urlopen)
    return seen


def test_wake_service_sends_the_bearer_token_when_configured(monkeypatch):
    monkeypatch.setattr(L, "GPU_CONTROL_TOKEN", "geheim-123")
    seen = _capture(monkeypatch, {"status": "started"})
    assert L.wake_service("de", "ollama") is None
    [req] = seen
    assert req.full_url.endswith("/services/ollama/start")
    assert req.get_method() == "POST"
    assert req.get_header("Authorization") == "Bearer geheim-123"


def test_wake_service_sends_no_header_without_a_token(monkeypatch):
    monkeypatch.setattr(L, "GPU_CONTROL_TOKEN", "")
    seen = _capture(monkeypatch, {"status": "started"})
    assert L.wake_service("de", "ollama") is None
    [req] = seen
    assert req.get_header("Authorization") is None


def test_a_refused_wake_names_the_orchestrators_reason(monkeypatch):
    """What the research reads today, word for word — the guard behind this
    test is that the token is what makes the 403 go away."""
    monkeypatch.setattr(L, "GPU_CONTROL_TOKEN", "")
    _capture(monkeypatch, {"detail": "Steuerungszugang fehlt oder ist ungueltig."}, code=403)
    assert L.wake_service("de", "ollama") == "Steuerungszugang fehlt oder ist ungueltig."


def test_the_readiness_wait_wakes_with_the_token_too(monkeypatch):
    monkeypatch.setattr(L, "GPU_CONTROL_TOKEN", "geheim-123")
    seen: list[urllib.request.Request] = []

    def urlopen(req, timeout=None):
        # The wake is a Request; the readiness poll opens the services URL
        # as a plain string. Asleep until it has been woken.
        url = req.full_url if isinstance(req, urllib.request.Request) else req
        if url.endswith("/start"):
            seen.append(req)
            return _Response(b'{"status": "started"}')
        ready = 1 if seen else 0
        return _Response(json.dumps(
            {"services": [{"name": "ollama", "ready": ready}]}).encode())

    monkeypatch.setattr(L.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    L.wait_service_ready("ollama", timeout_s=5)
    assert seen and all(r.get_header("Authorization") == "Bearer geheim-123" for r in seen)


def test_a_service_that_is_up_is_not_woken(monkeypatch):
    """A start is a control action. A running service needs none, and a host
    without the token sending one anyway was refused — for a model that was
    there all along."""
    monkeypatch.setattr(L, "GPU_CONTROL_TOKEN", "")
    starts: list[str] = []

    def urlopen(req, timeout=None):
        url = req.full_url if isinstance(req, urllib.request.Request) else req
        if url.endswith("/start"):
            starts.append(url)
            raise AssertionError("a running service was sent a start")
        return _Response(json.dumps(
            {"services": [{"name": "rag-deep", "ready": 1}]}).encode())

    monkeypatch.setattr(L.urllib.request, "urlopen", urlopen)
    L.wait_service_ready("rag-deep", timeout_s=5)
    assert starts == []


def test_a_ready_vllm_service_counts_its_model_as_loaded(monkeypatch):
    """A vLLM engine holds the one model it serves. Asked of Ollama alone,
    every model of the shared services read as cold, and every request for an
    analysis asked the person to wait for a model that was up."""
    monkeypatch.setattr(L, "OPENAI_COMPAT_MODELS",
                        {"qwen3.8-27b-fp8": "rag-deep", "paddleocr-vl": "rag-ocr"})

    def urlopen(req, timeout=None):
        url = req.full_url if isinstance(req, urllib.request.Request) else req
        if url.endswith("/services"):
            return _Response(json.dumps({"services": [
                {"name": "rag-deep", "ready": 1},
                {"name": "rag-ocr", "ready": 0}]}).encode())
        raise OSError("ollama is not there")

    monkeypatch.setattr(L.urllib.request, "urlopen", urlopen)
    assert L.loaded_models() == {"qwen3.8-27b-fp8"}
