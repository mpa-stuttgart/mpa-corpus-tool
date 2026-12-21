"""/api/models as the model catalog of the GPU orchestrator.

The pickers (composer, settings, pipeline inspector) must show what the
orchestrator actually offers: the Ollama store live through the orchestrator
proxy, plus the OpenAI-compat single-model services registered there. Load
state and size of those services come from ONE touch-free `/services` call —
not from one status request per model, and not from a hardcoded 0.
"""
from __future__ import annotations

import pytest

from backend.api.routes import models as models_route


SERVICES = {
    "ollama": {"name": "ollama", "ready": 1, "vram_mb": 52000},
    "rag-ocr": {"name": "rag-ocr", "ready": 1, "vram_mb": 5800},
    "rag-deep": {"name": "rag-deep", "ready": 0, "vram_mb": 37000},
    "rag-text-embed": {"name": "rag-text-embed", "ready": 1, "vram_mb": 17000},
    "rag-text-rerank": {"name": "rag-text-rerank", "ready": 1, "vram_mb": 17000},
    "qwen38-chat-server": {"name": "qwen38-chat-server", "ready": 1,
                           "vram_mb": 30000},
}

#: The mapping of a release (deploy/helm/mpa-corpus/values.yaml).
MAPPING = {
    "paddleocr-vl": "rag-ocr",
    "qwen3-reranker-8b": "rag-text-rerank",
    "qwen3.8-27b-int4": "qwen38-chat-server",
    "qwen3.8-27b-fp8": "rag-deep",
    "qwen3-embedding:8b-fp16": "rag-text-embed",
}


@pytest.fixture()
def compat(monkeypatch):
    monkeypatch.setattr(models_route, "OPENAI_COMPAT_MODELS", dict(MAPPING))


def test_compat_state_comes_from_the_one_services_call(compat):
    entries = {e["name"]: e for e in models_route._compat_entries("de", SERVICES)}

    ready = entries["paddleocr-vl"]
    assert ready["loaded"] is True
    assert ready["size_gb"] == 6            # 5800 MB — the orchestrator's plan
    # Where it runs is a note; a warning marker on the default model would
    # read as "something is wrong" in every composer.
    assert "rag-ocr" in ready["note"]
    assert "hint" not in ready
    assert ready["vision"] is True and ready["embedding"] is False

    asleep = entries["qwen3.8-27b-fp8"]
    assert asleep["loaded"] is False
    assert asleep["size_gb"] == 36


def test_each_service_of_the_mapping_says_what_it_can(compat):
    """Keyed on the orchestrator's slugs of today: the deep model sees and is
    offered where a vision model is picked, the embedder is an embedder and
    no chat model, the reranker talks to nobody."""
    entries = {e["name"]: e for e in models_route._compat_entries("de", SERVICES)}
    deep = entries["qwen3.8-27b-fp8"]
    assert deep["vision"] is True and "tools" in deep["capabilities"]
    embed = entries["qwen3-embedding:8b-fp16"]
    assert embed["embedding"] is True and embed["vision"] is False
    assert "completion" not in embed["capabilities"]
    assert entries["qwen3-reranker-8b"]["capabilities"] == ["rerank"]
    chat = entries["qwen3.8-27b-int4"]
    assert "completion" in chat["capabilities"] and chat["embedding"] is False
    # Every slug of the mapping is declared, none falls to the default.
    assert set(MAPPING.values()) <= set(models_route._COMPAT_CAPS)


def test_a_slug_the_orchestrator_does_not_know_is_called_out(compat, monkeypatch):
    """A mapping typo in MPA_OPENAI_COMPAT_MODELS must not masquerade as a
    sleeping pod — with a reachable orchestrator that does not list the slug, the
    entry says so."""
    monkeypatch.setattr(models_route, "OPENAI_COMPAT_MODELS",
                        {"glm-5.2": "glm52-hybrid"})
    services = {"ollama": {"name": "ollama", "ready": 1}}

    entry = models_route._compat_entries("de", services)[0]
    assert entry["loaded"] is False
    assert "nicht" in entry["hint"] and "glm52-hybrid" in entry["hint"]

    # Unreachable orchestrator is a different statement: nothing is known, so the
    # neutral service hint stays and nobody is accused of a typo.
    unreachable = models_route._compat_entries("de", None)[0]
    assert "Orchestrator" in unreachable["note"]
    assert "hint" not in unreachable
    assert unreachable["loaded"] is False and unreachable["size_gb"] == 0


def test_api_models_serves_the_orchestrator_catalog(compat, monkeypatch):
    monkeypatch.setattr(models_route, "orchestrator_services",
                        lambda: SERVICES)

    def fake_get(path):
        if path == "/api/tags":
            return {"models": [
                {"name": "qwen3:32b", "size": 20e9, "digest": "d1"},
                {"name": "qwen3-embedding:4b", "size": 4e9, "digest": "d2"},
            ]}
        if path == "/api/ps":
            return {"models": [{"name": "qwen3:32b"}]}
        raise AssertionError(path)

    monkeypatch.setattr(models_route, "_ollama_get", fake_get)
    monkeypatch.setattr(
        models_route, "model_capabilities",
        lambda name, digest="": ["embedding"] if "embedding" in name
        else ["completion"])

    out = models_route.api_models(lang="de")

    assert out["source"] == "live" and out["ollama_awake"] is True
    chat = {m["name"]: m for m in out["models"]}
    assert chat["qwen3:32b"]["loaded"] is True
    assert chat["paddleocr-vl"]["loaded"] is True      # from /services, no extra call
    assert "qwen3-embedding:8b-fp16" not in chat
    assert sorted(m["name"] for m in out["embedding_models"]) == [
        "qwen3-embedding:4b", "qwen3-embedding:8b-fp16"]


def test_a_name_both_stores_know_is_the_vllm_services(compat, monkeypatch):
    """The pipeline sends a mapped name to its vLLM service, never to Ollama,
    so a picker lists it once, as the service."""
    monkeypatch.setattr(models_route, "_in_use", lambda: set())
    ollama = [{"name": "qwen3-embedding:8b-fp16", "size_gb": 16, "loaded": False,
               "capabilities": ["embedding"], "embedding": True, "vision": False}]
    out = models_route._split(
        ollama, models_route._compat_entries("de", SERVICES))
    twins = [m for m in out["embedding_models"]
             if m["name"] == "qwen3-embedding:8b-fp16"]
    assert len(twins) == 1 and "rag-text-embed" in twins[0]["note"]


def test_api_models_without_the_orchestrator_falls_back_to_the_cache(
        compat, monkeypatch):
    monkeypatch.setattr(models_route, "orchestrator_services", lambda: None)
    monkeypatch.setitem(models_route._models_cache, "updated_at", 100.0)
    monkeypatch.setitem(models_route._models_cache, "models", [
        {"name": "qwen3:32b", "size_gb": 20, "loaded": True,
         "capabilities": ["completion"], "embedding": False, "vision": False},
    ])

    out = models_route.api_models(lang="de")

    assert out["source"] == "cache" and out["ollama_awake"] is False
    chat = {m["name"]: m for m in out["models"]}
    assert chat["qwen3:32b"]["loaded"] is False         # cache knows no warmth
    assert "paddleocr-vl" in chat                       # compat entries stay
