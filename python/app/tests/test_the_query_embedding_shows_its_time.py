"""The query embedding shows its time (2026-09-25).

Since the query is embedded beside the keyword arm (`embeddings.prefetch_query`)
no vector arm's `ms` contains the embedding any more: the arm finds the vector
ready. The duration was measured (`embed_ms` on the item channels) and then
dropped where the retrieval record is built for the page — a step of the
retrieval without a time, against "every step with its counts and timings".
It now travels once on the record, next to the embedding model.
"""
from __future__ import annotations

from backend.data import embeddings
from backend.services.agentgraph import tools as TL


def test_the_query_embedding_travels_with_the_retrieval_record(monkeypatch):
    monkeypatch.setattr(TL.search_shared, "with_state",
                        lambda conn, filters, state: filters)
    monkeypatch.setattr(TL.configs, "search_state", lambda config: None)
    channels = [{"id": "bm25", "count": 30, "ms": 180},
                {"id": "items:mpa/page", "count": 30, "ms": 12, "embed_ms": 90},
                {"id": "items:mpa/evidence", "count": 8, "ms": 9, "embed_ms": 90}]
    monkeypatch.setattr(embeddings, "search_hybrid",
                        lambda *a, **kw: ([], [], channels))
    TL.take_retrieval_meta()
    TL._retrieve_pages(None, "Riss", None, "de",
                       {"embed_model": "bge-m3", "retrieval": "hybrid"}, None)
    meta = TL.take_retrieval_meta()
    assert meta["embed_ms"] == 90 and meta["embed_model"] == "bge-m3"
    # The arms keep their own times, which no longer hold the embedding.
    assert [(c["id"], c["ms"]) for c in meta["channels"]] == [
        ("bm25", 180), ("items:mpa/page", 12), ("items:mpa/evidence", 9)]


def test_a_retrieval_without_an_embedding_says_nothing_about_one(monkeypatch):
    monkeypatch.setattr(TL.search_shared, "with_state",
                        lambda conn, filters, state: filters)
    monkeypatch.setattr(TL.configs, "search_state", lambda config: None)
    monkeypatch.setattr(embeddings, "search_hybrid",
                        lambda *a, **kw: ([], [], [{"id": "bm25", "count": 3,
                                                    "ms": 5}]))
    TL.take_retrieval_meta()
    TL._retrieve_pages(None, "Riss", None, "de",
                       {"embed_model": "bge-m3", "retrieval": "hybrid"}, None)
    assert "embed_ms" not in TL.take_retrieval_meta()
