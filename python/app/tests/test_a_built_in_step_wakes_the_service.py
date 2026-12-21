"""A built-in step wakes the service too (2026-08-25) — the rest of item 22.

The model door covers a PLUGIN: `POST /api/plugins/model/chat` wakes before it
forwards, and `/api/plugins/model/wake` covers a step whose work reaches a model
indirectly. What it never covered is the engine's own steps — `vision.describe`,
`llm.review`, `llm.classify`, `llm.extract`, `docgraph.link`, `store.item` —
which go straight to `mpa_corpus.ports.Chat` and `ports.Embed`.

Those take the native Ollama route, which posts ONCE through the plain helper.
Only the OpenAI-compatible route is patient (`_post_json_geduldig` retries the
orchestrator's 502/503). So on a deployment whose GPU services scale to zero,
the first call of a slice timed out while the pod was still starting, the step
reported an error against the ITEM it happened to be holding, and the next
slice did the same thing again — a deployment that is not awake yet, reading as
a model that cannot answer.

The inventory called this "one line, `_post_json` → `_post_json_geduldig`", and
that is the worse of the two fixes: it makes EVERY call patient, so a service
that is genuinely down stalls a whole batch for the retry budget instead of
failing fast. `ensure_awake` is the same medicine the door already takes —
awake before the call rather than patient during it, once per slice, and a
refusal is not remembered.

The adapters in `services/corpus/models.py` are where it goes because they are
the one place every built-in model step passes through.
"""
from __future__ import annotations

import numpy as np
import pytest

from backend.services import llm
from backend.services.corpus import models


@pytest.fixture(autouse=True)
def _forget():
    llm.forget_awake()
    yield
    llm.forget_awake()


@pytest.fixture()
def woken(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(llm, "wait_service_ready",
                        lambda service, **kw: seen.append(service))
    return seen


def test_the_chat_port_wakes_before_it_posts(monkeypatch, woken):
    order: list[str] = []
    monkeypatch.setattr(llm, "wait_service_ready",
                        lambda service, **kw: order.append(f"wake:{service}"))
    monkeypatch.setattr(llm, "ollama_chat",
                        lambda *a, **kw: order.append("chat"))

    models.OllamaChat().chat("hallo", model="qwen3.6:35b-a3b")
    assert order == ["wake:ollama", "chat"]


def test_a_slice_pays_for_one_wake(monkeypatch, woken):
    """Forty pages are forty calls through this port. Waking once per call
    would turn the fix into a new problem — an HTTP round trip plus a readiness
    poll in front of every item."""
    monkeypatch.setattr(llm, "ollama_chat", lambda *a, **kw: None)
    for _ in range(40):
        models.OllamaChat().chat("hallo", model="qwen3.6:35b-a3b")
    assert woken == ["ollama"]


def test_the_embedding_port_wakes_too(monkeypatch, woken):
    """An embedding service is a service. A batch of texts against a sleeping
    pod failed once per batch for exactly the same reason."""
    posted: list[str] = []

    def _post(url, payload, headers, timeout=None):
        posted.append(url)
        return {"embeddings": [[0.0, 1.0]]}

    monkeypatch.setattr(llm, "_post_json", _post)
    out = models.Embedder().embed_texts(["hallo"], model="embed-x")
    assert out == [[0.0, 1.0]]
    assert woken == ["ollama"] and posted


def test_a_service_that_will_not_come_up_does_not_reach_the_model(monkeypatch):
    """The refusal belongs to the slice, and it stops the call rather than
    letting it fail on its own terms — otherwise the error the step records is
    a timeout against a page, which is the thing this is here to stop."""
    monkeypatch.setattr(llm, "wait_service_ready",
                        lambda service, **kw: (_ for _ in ()).throw(
                            RuntimeError("no VRAM")))
    called: list[int] = []
    monkeypatch.setattr(llm, "ollama_chat",
                        lambda *a, **kw: called.append(1))

    with pytest.raises(RuntimeError, match="no VRAM"):
        models.OllamaChat().chat("hallo", model="qwen3.6:35b-a3b")
    assert called == []


def test_the_image_arm_was_already_patient(monkeypatch):
    """Not every route needed this. `embed_images` goes to the
    OpenAI-compatible service through the patient helper, which retries the
    orchestrator's cold start on its own — the arm that was fine all along, and
    the reason the native one looked fine too."""
    from backend.services import visual_embed

    monkeypatch.setattr(visual_embed, "embed_images",
                        lambda pngs, model=None, timeout=None:
                        np.zeros((len(pngs), 2), dtype=np.float32))
    out = models.Embedder().embed_images([b"x"], model="siglip")
    assert out.shape == (1, 2)
