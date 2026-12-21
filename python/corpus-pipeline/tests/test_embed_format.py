"""Model-specific embedding input formatting — the funnel every vector passes.

Nemotron 3 Embed is trained with "query: "/"passage: " prefixes on both sides,
Qwen3-Embedding with an English instruction on the query side only, bge-m3
takes raw text. Wrong or missing prefixes degrade retrieval silently, so these
tests pin the exact strings that reach the embedding port for each family and
both roles.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from mpa_corpus import embed, runtime


def test_nemotron_prefixes_both_sides():
    out = embed.format_for_model(["Zugversuch S355"],
                                 "nemotron-3-embed:8b", "passage")
    assert out == ["passage: Zugversuch S355"]
    out = embed.format_for_model(["Zugversuch S355"],
                                 "nemotron-3-embed:8b", "query")
    assert out == ["query: Zugversuch S355"]


def test_qwen_instructs_queries_and_leaves_documents_raw():
    raw = embed.format_for_model(["Bericht Seite 1"],
                                 "qwen3-embedding:4b", "passage")
    assert raw == ["Bericht Seite 1"]
    q = embed.format_for_model(["Wie groß ist die Bruchdehnung?"],
                               "qwen3-embedding:4b", "query")
    assert q == [embed._QUERY_INSTRUCT + "Wie groß ist die Bruchdehnung?"]


def test_other_models_stay_raw_on_both_sides():
    for role in ("passage", "query"):
        assert embed.format_for_model(["Schweißnaht"], "bge-m3",
                                      role) == ["Schweißnaht"]


class _Capture:
    """An `Embed` port that records what it was asked to embed."""

    def __init__(self) -> None:
        self.seen: dict = {}

    def embed_texts(self, texts, model, num_ctx=None, timeout=None):
        self.seen = {"input": texts, "model": model, "num_ctx": num_ctx}
        return [[3.0, 4.0]] * len(texts)

    def embed_images(self, pngs, model=None, timeout=None):
        raise AssertionError("not the text path")


def test_embed_texts_defaults_to_the_passage_side(db):
    port = _Capture()
    with runtime.using(replace(runtime.current(), embed=port)):
        vecs = embed.embed_texts(["Seite eins", "Seite zwei"],
                                 model="nemotron-3-embed:8b")
    assert port.seen["input"] == ["passage: Seite eins", "passage: Seite zwei"]
    assert port.seen["model"] == "nemotron-3-embed:8b"
    # L2 normalization is part of the funnel's contract.
    assert all(np.isclose(float(np.linalg.norm(v)), 1.0) for v in vecs)


def test_the_nodes_context_window_travels_with_the_batch(db):
    """`num_ctx` is a fingerprint parameter of the embedding node — dropping it
    on the way to the model would make the fingerprint lie."""
    port = _Capture()
    with runtime.using(replace(runtime.current(), embed=port)):
        embed.embed_texts(["Seite"], model="qwen3-embedding:4b", num_ctx=4096)
    assert port.seen["num_ctx"] == 4096
