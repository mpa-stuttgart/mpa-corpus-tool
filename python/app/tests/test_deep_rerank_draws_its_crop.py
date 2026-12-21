"""A drawn crop reaches the multimodal reranker with its bytes.

The figure search re-orders its fused candidates with a vision reranker when
the data state names one (`retrieval_params.vl_reranker_model`). Until
2026-09-28 the caller handed the reranker `blobs.read(hit["image_key"])`, and
`image_key` is EMPTY for a crop drawn on demand (`pdf/figure`,
`visual="drawn"`) — the first candidate raised, the warning was logged, and
the fused order was kept every single time. The picture now comes through the
type's own door (`visuals.png`), the way a vision step and the browser get it;
a candidate whose picture cannot be drawn is scored on its words rather than
taking the rerank down with it.
"""
from __future__ import annotations

import base64

import pytest

from mpa_corpus import content, testing, visuals

pytestmark = pytest.mark.usefixtures("db")

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8


def _row(figure_id: int, description: str) -> dict:
    """A picture hit as `_picture_rows` shapes it — with no blob key, which is
    what every drawn crop has."""
    return {"filename": "b.pdf", "file_id": 1, "file_version": 1,
            "figure_id": figure_id, "item_type": testing.FIGURE,
            "kind": "figure", "image_key": "", "caption": f"Bild {figure_id}",
            "ref_no": str(figure_id), "description": description,
            "place": "S. 3", "locator": {"page_no": 3, "x0": 0.0, "y0": 0.0,
                                         "x1": 10.0, "y1": 10.0},
            "x0": 0.0, "y0": 0.0, "x1": 10.0, "y1": 10.0}


@pytest.fixture()
def figure_search(db, monkeypatch):
    """The figure retrieval with its arms stood in for, a plugin that draws
    every crop as a PNG carrying its id, and a reranker whose call is kept."""
    from backend.services import rerank as rerank_service
    from backend.services.agentgraph import tools

    rows = [_row(1, "Härteverlauf quer zur Naht"),
            _row(2, "Kraft-Weg-Kurve der Zugprobe")]
    monkeypatch.setattr(tools, "_picture_arms", lambda *a, **k: [rows])

    def load_for(conn, type_id, ids):
        return [visuals.Visual(type=type_id, id=int(i), file_id=1,
                               filename="b.pdf", way=content.VISUAL_DRAWN)
                for i in ids]

    monkeypatch.setattr(visuals, "load_for", load_for)
    broken: set[int] = set()

    def drawn(visual, params=None):
        if visual.id in broken:
            raise LookupError("plugin drew nothing")
        return PNG + bytes([visual.id])

    monkeypatch.setattr(visuals, "_drawn", drawn)
    seen: dict = {}

    def api(model, query, documents, count):
        seen.update(model=model, query=query, documents=documents, count=count)
        return [0.1, 0.9]

    monkeypatch.setattr(rerank_service, "_rerank_api", api)
    conn = db.connect()
    config = {"retrieval": "hybrid", "vector_channels": [],
              "picture_sources": [], "text_steps": [], "attribute_steps": None,
              "fields": [],
              "retrieval_params": {"vl_reranker_model": "qwen3-vl-reranker-8b"}}
    yield tools, conn, config, seen, broken
    conn.close()


def _png_of(part: dict) -> bytes:
    url = part["image_url"]["url"]
    assert url.startswith("data:image/png;base64,")
    return base64.b64decode(url.split(",", 1)[1])


def test_every_drawn_crop_arrives_as_its_own_bytes(figure_search):
    tools, conn, config, seen, _ = figure_search
    hits = tools._retrieve_figures(conn, "Härte", None, config)

    assert seen["model"] == "qwen3-vl-reranker-8b" and seen["count"] == 2
    parts = seen["documents"]["content"]
    assert [p["type"] for p in parts] == ["image_url", "image_url"]
    assert _png_of(parts[0]) == PNG + b"\x01"
    assert _png_of(parts[1]) == PNG + b"\x02"
    # And the reranker's order is the order handed back.
    assert [h["figure_id"] for h in hits] == [2, 1]
    assert hits[0]["rerank_score"] == 0.9


def test_a_crop_that_cannot_be_drawn_is_scored_on_its_words(figure_search):
    tools, conn, config, seen, broken = figure_search
    broken.add(2)
    hits = tools._retrieve_figures(conn, "Härte", None, config)

    parts = seen["documents"]["content"]
    assert parts[0]["type"] == "image_url"
    assert parts[1] == {"type": "text",
                        "text": "Bild 2 Kraft-Weg-Kurve der Zugprobe"}
    # The rerank still happened: two candidates, two scores, re-ordered.
    assert [h["figure_id"] for h in hits] == [2, 1]


def test_a_reranker_that_fails_keeps_the_fused_order(figure_search, monkeypatch):
    from backend.services import rerank as rerank_service

    tools, conn, config, seen, _ = figure_search

    def down(*a, **k):
        raise RuntimeError("service unreachable")

    monkeypatch.setattr(rerank_service, "_rerank_api", down)
    hits = tools._retrieve_figures(conn, "Härte", None, config)
    assert [h["figure_id"] for h in hits] == [1, 2]
