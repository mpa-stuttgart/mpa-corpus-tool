"""What is wrong with a step is said on the step.

Two gaps, both of which left a broken card looking exactly like a sound one:

  * `validate` answered in sentences for the whole graph, and the editor put
    them in one banner over forty cards — naming a node id and leaving the
    reader to find it. `graph.problem_nodes` puts each on its node.
  * nothing at all checked that a model a step names has an engine behind it.
    A step left on its kind's default model (a name from before the shared
    vLLM services) or mapped to a service the orchestrator does not run showed
    nothing until its items failed. `models.model_warnings` says so, red,
    without refusing the graph — the orchestrator's state is this minute's.
"""
from __future__ import annotations

from backend.api.routes import models as models_route
from mpa_corpus import graph as pipelines


_SERVICES = {"qwen38-chat-server": {"name": "qwen38-chat-server", "ready": 1},
             "ollama": {"name": "ollama", "ready": 0}}


def _extract(model: str | None) -> list[dict]:
    params = {} if model is None else {"model": model}
    return [{"node_id": "meta", "kind": "llm.extract", "params": params}]


def test_a_model_on_a_service_of_the_orchestrator_is_fine(monkeypatch):
    monkeypatch.setattr(models_route, "OPENAI_COMPAT_MODELS",
                        {"qwen3.8-27b-int4": "qwen38-chat-server"})
    assert models_route.model_warnings(_extract("qwen3.8-27b-int4"),
                                       services=_SERVICES) == []


def test_a_mapping_to_a_service_the_orchestrator_lacks_is_an_error(monkeypatch):
    monkeypatch.setattr(models_route, "OPENAI_COMPAT_MODELS",
                        {"qwen3.8-27b-fp8": "rag-deep"})
    got = models_route.model_warnings(_extract("qwen3.8-27b-fp8"),
                                      services=_SERVICES)
    assert got == [{"node_id": "meta", "code": "model_unregistered",
                    "severity": "error",
                    "detail": {"model": "qwen3.8-27b-fp8", "slug": "rag-deep"}}]


def test_a_default_model_nothing_serves_is_an_error(monkeypatch):
    """The case that hid: no `model` parameter, so the kind's default — which
    no vLLM service is mapped to."""
    monkeypatch.setattr(models_route, "OPENAI_COMPAT_MODELS", {})
    monkeypatch.setattr(models_route, "_models_cache",
                        {"updated_at": 0.0, "models": []})
    got = models_route.model_warnings(_extract(None), services=_SERVICES)
    assert [(w["node_id"], w["code"], w["severity"]) for w in got] \
        == [("meta", "model_unserved", "error")]


def test_a_model_the_ollama_store_holds_is_not_held_against_it(monkeypatch):
    monkeypatch.setattr(models_route, "OPENAI_COMPAT_MODELS", {})
    monkeypatch.setattr(models_route, "_models_cache",
                        {"updated_at": 1.0, "models": [{"name": "qwen3:8b"}]})
    assert models_route.model_warnings(_extract("qwen3:8b"),
                                       services=_SERVICES) == []


def test_an_unreachable_orchestrator_says_nothing(monkeypatch):
    monkeypatch.setattr(models_route, "_services_now", lambda: None)
    assert models_route.model_warnings(_extract("nirgends:1b")) == []


def test_each_problem_lands_on_its_node():
    nodes = [{"node_id": "meta", "kind": "llm.extract", "params": {}},
             {"node_id": "meta_2", "kind": "llm.extract", "params": {}}]
    problems = ["meta_2: unknown parameter 'x'",
                "meta.model: below 1",
                "meta -> meta_2: mpa/file cannot feed mpa/page",
                "cycle through meta"]
    got = pipelines.problem_nodes(problems, nodes)
    assert got == [
        {"node_id": "meta_2", "message": problems[0]},
        {"node_id": "meta", "message": problems[1]},
        {"node_id": "meta", "message": problems[2]},
        {"node_id": "meta_2", "message": problems[2]},
        {"node_id": None, "message": problems[3]},
    ]
