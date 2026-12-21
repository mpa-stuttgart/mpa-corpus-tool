"""The text embedder takes the vLLM route for a compat model (2026-10-13).

This tool and a second RAG service embed with ONE Qwen3-Embedding-8B behind `rag-text-embed`
(feedback: "kein Modell unnötig zweimal"). A model named in
MPA_OPENAI_COMPAT_MODELS is embedded through its service's `/v1/embeddings`;
any other name keeps the native Ollama `/api/embed`. A pipeline's batch says
`batch`, a person's question keeps the caller's class — on a shared engine
with priority scheduling that is the difference between a search that waits
behind the night's batch and one that does not. Vectors are paired by the
response's `index`, never by arrival, and a gap is refused.
"""
from __future__ import annotations

import pytest

from backend.services import llm
from backend.services.corpus import models as ports
from mpa_corpus import embed as engine_embed

MODEL = "qwen3-embedding:8b-fp16"


@pytest.fixture()
def vllm(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {MODEL: "rag-text-embed"})
    monkeypatch.setattr(llm, "OLLAMA_BASE", "http://orch:8080/proxy/ollama")
    monkeypatch.setattr(llm, "ensure_awake", lambda model, lang=llm.DEFAULT_LANG: None)

    def post(url, payload, headers, timeout=None, lang=llm.DEFAULT_LANG, service="ollama"):
        calls.append({"url": url, "payload": payload, "headers": headers, "service": service})
        n = len(payload["input"])
        # Arrival order reversed on purpose: the adapter must pair by index.
        return {"data": [{"index": i, "embedding": [float(i), 1.0]} for i in reversed(range(n))]}

    monkeypatch.setattr(llm, "_post_json_geduldig", post)
    monkeypatch.setattr(llm, "_post_json",
                        lambda *a, **k: pytest.fail("the native Ollama route was taken"))
    return calls


def test_a_compat_model_is_embedded_through_its_service(vllm):
    vecs = ports.Embedder().embed_texts(["a", "b", "c"], MODEL, num_ctx=4096)
    assert vecs == [[0.0, 1.0], [1.0, 1.0], [2.0, 1.0]]
    call = vllm[0]
    assert call["url"] == "http://orch:8080/proxy/rag-text-embed/v1/embeddings"
    assert call["service"] == "rag-text-embed"
    assert call["payload"]["model"] == MODEL
    assert call["payload"]["input"] == ["a", "b", "c"]
    assert call["payload"]["truncate_prompt_tokens"] == 4096
    # A batch of a pipeline travels as batch.
    assert call["headers"] == {llm.PRIORITY_HEADER: str(llm.REQUEST_PRIORITY["batch"])}


def test_a_question_keeps_the_callers_class(vllm):
    with llm.request_class("interactive"):
        engine_embed.embed_texts(["Welche Streckgrenze?"], model=MODEL, role="query")
    call = vllm[0]
    assert call["headers"] == {llm.PRIORITY_HEADER: str(llm.REQUEST_PRIORITY["interactive"])}
    # ... and arrives formatted the way the engine formats a question.
    assert call["payload"]["input"][0].startswith("Instruct:")
    assert call["payload"]["input"][0].endswith("Welche Streckgrenze?")


def test_a_passage_batch_is_batch_whatever_the_caller_is(vllm):
    with llm.request_class("interactive"):
        engine_embed.embed_texts(["Seite eins", "Seite zwei"], model=MODEL, role="passage")
    assert vllm[0]["headers"] == {llm.PRIORITY_HEADER: str(llm.REQUEST_PRIORITY["batch"])}


def test_a_gap_in_the_answer_is_refused(vllm, monkeypatch):
    monkeypatch.setattr(llm, "_post_json_geduldig", lambda *a, **k: {
        "data": [{"index": 0, "embedding": [1.0]}, {"index": 2, "embedding": [1.0]}]})
    with pytest.raises(ValueError, match="missing or duplicate"):
        ports.Embedder().embed_texts(["a", "b", "c"], MODEL)


def test_an_ollama_model_keeps_the_native_route(monkeypatch):
    seen: list[tuple] = []
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {})
    monkeypatch.setattr(llm, "OLLAMA_BASE", "http://orch:8080/proxy/ollama")
    monkeypatch.setattr(llm, "ensure_awake", lambda model, lang=llm.DEFAULT_LANG: None)
    monkeypatch.setattr(llm, "_post_json", lambda url, payload, headers, timeout=None: (
        seen.append((url, payload)) or {"embeddings": [[0.5, 0.5]]}))
    monkeypatch.setattr(llm, "_post_json_geduldig",
                        lambda *a, **k: pytest.fail("the vLLM route was taken"))
    vecs = ports.Embedder().embed_texts(["a"], "qwen3-embedding:4b", num_ctx=8192)
    assert vecs == [[0.5, 0.5]]
    url, payload = seen[0]
    assert url == "http://orch:8080/proxy/ollama/api/embed"
    assert payload["model"] == "qwen3-embedding:4b" and payload["options"] == {"num_ctx": 8192}


def test_the_engine_refuses_a_short_or_broken_answer(vllm, monkeypatch):
    """What `embed_texts` normalises it first checks: fewer vectors than
    texts, a NaN, or two widths in one batch are a transport failure, not a
    vector — stored, they would rank by nothing and nobody would see it."""
    monkeypatch.setattr(llm, "_post_json_geduldig", lambda *a, **k: {
        "data": [{"index": 0, "embedding": [1.0, 0.0]}, {"index": 1, "embedding": [float("nan"), 0.0]}]})
    with pytest.raises(ValueError, match="finite"):
        engine_embed.embed_texts(["a", "b"], model=MODEL)
    monkeypatch.setattr(llm, "_post_json_geduldig", lambda *a, **k: {
        "data": [{"index": 0, "embedding": [1.0, 0.0]}, {"index": 1, "embedding": [1.0, 0.0, 0.0]}]})
    with pytest.raises(ValueError, match="dimensions"):
        engine_embed.embed_texts(["a", "b"], model=MODEL)


def test_a_refusal_is_told_from_an_outage(vllm, monkeypatch):
    """A 4xx is the service refusing what it was sent — the one failure the
    engine may narrow down to a text (`embed_each`); a 5xx is the service
    being away and stays what it was."""
    import io
    import urllib.error

    from mpa_corpus.ports import EmbedRefused

    def answer(code):
        def post(*a, **k):
            raise urllib.error.HTTPError(
                "http://x", code, "Bad Request: Out of range float values are"
                " not JSON compliant: nan", {}, io.BytesIO(b""))
        return post

    monkeypatch.setattr(llm, "_post_json_geduldig", answer(400))
    with pytest.raises(EmbedRefused, match="nan"):
        ports.Embedder().embed_texts(["a"], MODEL)
    monkeypatch.setattr(llm, "_post_json_geduldig", answer(503))
    with pytest.raises(urllib.error.HTTPError) as caught:
        ports.Embedder().embed_texts(["a"], MODEL)
    assert not isinstance(caught.value, EmbedRefused)
