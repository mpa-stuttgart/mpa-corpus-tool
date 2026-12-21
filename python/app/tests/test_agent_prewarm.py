"""A research wakes the services of its data state before it needs them
(2026-08-27).

The visual embedding and the reranker are scale-to-zero services at the
orchestrator. Cold, the first search on "Advanced 2" took 194 s; warm, 1.9 s.
The wake goes out when the turn starts, in the background, so the first tool
call finds the services up — or at least started.

The TEXT embedder joined them on 2026-09-01. It was warmed a function earlier,
in `_prewarm`, with the process default — which is right for exactly as long as
every state embeds with the same model, and wrong the moment a second state
uses another one: a slot goes to a model no arm will ask for, and the first
real search pays the cold start of the right one.
"""
from __future__ import annotations

import threading

import pytest

pytest.importorskip("langgraph")

from backend.services.agentgraph import engine as E  # noqa: E402

#: Bound at import, before the suite's fixture stubs the warm-up out.
_REAL_PREWARM_STATE = E._prewarm_state


@pytest.fixture(autouse=True)
def _real_prewarm_state(monkeypatch):
    monkeypatch.setattr(E, "_prewarm_state", _REAL_PREWARM_STATE)

_SERVICES = {"qwen3-vl-embedding-8b": "qwen3-vl-embed-server",
             "qwen3-reranker-8b": "qwen3-reranker-server"}


def _install(monkeypatch, state: dict, expected: int):
    woken: list[str] = []
    done = threading.Event()

    def fake_wake(lang="de", service="ollama"):
        woken.append(service)
        if len(woken) >= expected:
            done.set()
        return None

    monkeypatch.setattr(E, "wake_service", fake_wake)
    monkeypatch.setattr("backend.data.configs.resolve_data_state",
                        lambda **kw: state)
    monkeypatch.setattr("backend.services.llm.compat_service", _SERVICES.get)
    # The text embedder is warmed on a thread of its own too; a real one would
    # wait for a model service while it holds the wake lock, and a later test
    # that takes the lock hung behind it.
    _watch_embedder(monkeypatch)
    return woken, done


def test_the_turn_wakes_the_visual_embedding_and_the_reranker(monkeypatch):
    woken, done = _install(monkeypatch, {
        "visual_model": "qwen3-vl-embedding-8b",
        "retrieval_params": {"reranker_model": "qwen3-reranker-8b"}}, 2)
    E._prewarm_state(6, None)
    assert done.wait(3)
    assert sorted(woken) == ["qwen3-reranker-server", "qwen3-vl-embed-server"]


def test_a_state_without_such_services_wakes_nothing(monkeypatch):
    # Reranking switched off: a pipeline that names none would take the
    # house reranker (`configs.reranker_of`) and wake it.
    woken, done = _install(monkeypatch, {"embed_model": "qwen3-embedding:4b",
                                         "retrieval_params": {"reranker_model": ""}}, 1)
    _watch_embedder(monkeypatch)
    E._prewarm_state(2, None)
    assert not done.wait(0.3)
    assert woken == []


def _watch_embedder(monkeypatch):
    """Records which model the background warm-up asks for. Imported inside the
    thread, so the patch has to sit on the module the import resolves to."""
    seen: list = []
    warmed = threading.Event()

    def fake_embed_query(text, model=None, timeout=None):
        seen.append(model)
        warmed.set()
        return [0.0]

    monkeypatch.setattr("backend.data.embeddings.embed_query", fake_embed_query)
    return seen, warmed


def test_the_turn_warms_the_embedder_of_its_own_data_state(monkeypatch):
    """The one that is not a scale-to-zero service and was warmed with the
    process default anyway. A state that embedded its corpus with Nemotron is
    searched with Nemotron, so that is the model this wakes."""
    _install(monkeypatch, {"embed_model": "nemotron-3-embed:8b"}, 1)
    seen, warmed = _watch_embedder(monkeypatch)
    E._prewarm_state(7, None)
    assert warmed.wait(3)
    assert seen == ["nemotron-3-embed:8b"]


def test_a_state_that_names_no_embedder_leaves_the_default_alone(monkeypatch):
    """`None` is not a model name — it means "whatever this process defaults
    to", which is what `embed_query` already resolves. Passing an empty string
    on would key the memo and the matrix cache on nothing."""
    _install(monkeypatch, {"embed_model": ""}, 1)
    seen, warmed = _watch_embedder(monkeypatch)
    E._prewarm_state(None, None)
    assert warmed.wait(3)
    assert seen == [None]


def test_a_refusing_embedder_never_takes_the_turn_down(monkeypatch):
    _install(monkeypatch, {"embed_model": "nemotron-3-embed:8b"}, 1)
    monkeypatch.setattr("backend.data.embeddings.embed_query",
                        lambda *a, **kw: (_ for _ in ()).throw(
                            RuntimeError("model gone")))
    E._prewarm_state(7, None)     # returns quietly, the thread swallows it


def test_a_broken_state_lookup_never_blocks_the_turn(monkeypatch):
    def boom(**kw):
        raise RuntimeError("db gone")
    monkeypatch.setattr("backend.data.configs.resolve_data_state", boom)
    E._prewarm_state(6, None)     # returns quietly


def test_a_state_that_names_no_reranker_wakes_the_house_one(monkeypatch):
    from backend.data import configs

    monkeypatch.setattr(configs, "RERANKER_DEFAULT", "qwen3-reranker-8b")
    woken, done = _install(monkeypatch, {"embed_model": "qwen3-embedding:4b"}, 1)
    _watch_embedder(monkeypatch)
    E._prewarm_state(2, None)
    assert done.wait(3)
    assert woken == ["qwen3-reranker-server"]
