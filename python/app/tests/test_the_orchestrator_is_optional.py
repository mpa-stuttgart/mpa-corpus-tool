"""The GPU orchestrator is optional (2026-12-03).

On a single machine every model runs in an OpenAI-compatible engine of its own
(a vLLM process per model), and nothing orchestrates them. A service is then
reached at its own address (`MPA_OPENAI_COMPAT_ENDPOINTS`), is never woken, and
is ready when its `GET /models` answers; an empty `MPA_OLLAMA_BASE` means there
is no Ollama, and a model mapped to no service is refused with a sentence
instead of a request to a URL without a host. Before, every model call went
through `ensure_awake`, which asked the orchestrator's `/services` and read the
404 of a bare engine as a refusal — every step failed.
"""
from __future__ import annotations

import io
import json
import urllib.error

import pytest

from backend.api.routes import models as models_route
from backend.services import llm

BASE = "http://vllm-chat:8000/v1"


class _Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


@pytest.fixture
def direct(monkeypatch):
    """One direct service `chat` serving `qwen-chat`; no orchestrator, no
    Ollama. Returns the list of URLs asked."""
    asked: list[str] = []
    up = {"chat": True}

    def urlopen(req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        asked.append(url)
        if url == f"{BASE}/models" and up["chat"]:
            return _Answer(json.dumps(
                {"data": [{"id": "qwen-chat"}]}).encode())
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(llm, "OLLAMA_BASE", "")
    monkeypatch.setattr(llm, "ORCHESTRATOR_URL", "")
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {"qwen-chat": "chat"})
    monkeypatch.setattr(llm, "OPENAI_COMPAT_ENDPOINTS", {"chat": BASE})
    monkeypatch.setattr(models_route, "OPENAI_COMPAT_MODELS",
                        {"qwen-chat": "chat"})
    llm.forget_awake()
    yield asked, up
    llm.forget_awake()


def test_a_direct_service_is_reached_at_its_own_address(direct):
    assert not llm.has_orchestrator()
    assert llm.compat_base("qwen-chat") == BASE
    assert llm.tokenize_url("qwen-chat") == "http://vllm-chat:8000/tokenize"


def test_a_direct_service_is_waited_for_and_never_woken(direct):
    asked, _ = direct
    assert llm.wake_service("de", "chat") is None
    llm.ensure_awake("qwen-chat")
    assert asked == [f"{BASE}/models"]
    assert not any("/services" in url for url in asked)


def test_a_direct_service_that_answers_is_warm(direct):
    _, up = direct
    assert llm.loaded_models() == {"qwen-chat"}
    assert llm.model_cold("qwen-chat") is False
    up["chat"] = False
    assert llm.model_cold("qwen-chat") is True
    assert llm.loaded_models() == set()


def test_without_ollama_an_unmapped_model_is_refused_at_once(direct):
    with pytest.raises(RuntimeError, match="MPA_OLLAMA_BASE"):
        llm.ensure_awake("qwen3:8b")
    with pytest.raises(RuntimeError, match="MPA_OLLAMA_BASE"):
        llm.ollama_url("/api/chat")


def test_a_service_without_an_address_is_refused(direct, monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {"embedder": "embed"})
    with pytest.raises(RuntimeError, match="MPA_OPENAI_COMPAT_ENDPOINTS"):
        llm.compat_base("embedder")
    with pytest.raises(RuntimeError, match="MPA_OPENAI_COMPAT_ENDPOINTS"):
        llm.ensure_awake("embedder")


def test_the_services_are_the_direct_ones_with_what_they_serve(direct):
    services = llm.services_now()
    assert services == {"chat": {"name": "chat", "ready": 1,
                                 "served": ["qwen-chat"], "direct": True}}


def test_a_model_served_under_another_name_is_said_on_its_card(direct,
                                                              monkeypatch):
    monkeypatch.setattr(models_route, "OPENAI_COMPAT_MODELS",
                        {"qwen-chat": "chat", "qwen3.8-27b": "chat"})
    nodes = [{"node_id": "meta", "kind": "llm.extract",
              "params": {"model": "qwen3.8-27b"}}]
    got = models_route.model_warnings(nodes, services=llm.services_now())
    assert got == [{"node_id": "meta", "code": "model_not_served",
                    "severity": "error",
                    "detail": {"model": "qwen3.8-27b", "slug": "chat",
                               "served": "qwen-chat"}}]
    nodes[0]["params"]["model"] = "qwen-chat"
    assert models_route.model_warnings(nodes, services=llm.services_now()) == []


def test_the_catalog_without_ollama_is_the_direct_services(direct, monkeypatch):
    monkeypatch.setattr(models_route, "orchestrator_services", llm.services_now)
    monkeypatch.setattr(models_route, "_in_use", lambda: set())
    got = models_route.api_models("de")
    assert [e["name"] for e in got["models"]] == ["qwen-chat"]
    assert got["models"][0]["loaded"] is True
    assert "hint" not in got["models"][0]
