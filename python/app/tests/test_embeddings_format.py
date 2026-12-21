"""The query side of the embedding funnel.

The corpus side and its formatting rules live in the engine
(python/corpus-pipeline/tests/test_embed_format.py). What matters here is
that this tool's query path goes through the SAME funnel with the "query" role:
a question embedded like a document lands beside the corpus instead of in it,
and nothing anywhere reports it.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from mpa_corpus import runtime

from backend.data import embeddings


class _Capture:
    def __init__(self) -> None:
        self.seen: dict = {}

    def embed_texts(self, texts, model, num_ctx=None, timeout=None):
        self.seen = {"input": texts, "model": model}
        return [[3.0, 4.0]] * len(texts)

    def embed_images(self, pngs, model=None, timeout=None):
        raise AssertionError("not the text path")


def test_embed_query_routes_through_the_query_role():
    port = _Capture()
    with runtime.using(replace(runtime.current(), embed=port)):
        v = embeddings.embed_query("Rissprüfung Druckbehälter",
                                   model="nemotron-3-embed:8b")
    assert port.seen["input"] == ["query: Rissprüfung Druckbehälter"]
    assert np.isclose(float(np.linalg.norm(v)), 1.0)
