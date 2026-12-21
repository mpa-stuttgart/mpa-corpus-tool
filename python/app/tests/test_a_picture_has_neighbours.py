"""A picture's vector says what it is near.

The neighbours of a vector are the same step's vector set, narrowed to the
items ONE producer made: two detections in one graph are two disjoint sets of
crops, and a matrix that mixed them would offer one branch's pictures as the
other's. Which producer that is was asked without naming the type, and the
standard graph has more than one — from the figure projection the priming edge
leads past the page reader to the DIVIDER, which makes pages.

So every crop channel named a step under which no crop exists. `_load_matrix`
filters the items by it, and the result was a matrix of nothing: the dense arm
for pictures silent, and every picture in the file's division answering "no
neighbours in this set", with the crops sitting right there.

Nothing said so. The vector was found, opened and displayed; only the list
under it was empty, which reads like a corpus with one picture in it.
"""

from __future__ import annotations

import numpy as np
import pytest

from mpa_corpus import graph as pipelines
from mpa_corpus import projection, testing
from mpa_corpus.testing import seed_document as _doc
from mpa_corpus.testing import seed_figure as _figure


@pytest.fixture()
def seeded(db):
    """The SEEDED graph — the point of the test. A hand-written miniature
    would not have the priming edge that made the walk go wrong."""
    conn = db.connect()
    pipelines.ensure_seeded(conn)
    pipeline_id = pipelines.active_pipeline(conn)["id"]
    graph = pipelines.graph_of(conn, pipeline_id)
    by_id = {n["node_id"]: n for n in graph["nodes"]}
    detect_key = by_id["detect_figure"]["step_key"]
    store_key = by_id["project_figure"]["step_key"]

    page_ids = _doc(conn, doc_id=1, pages=2)
    for fig_id, page, vec in ((1, page_ids[0], [1.0, 0.0]),
                              (2, page_ids[1], [0.9, 0.1])):
        _figure(conn, fig_id, page, detect_key, caption=f"Bild {fig_id}")
        projection.put_item_text(conn, testing.FIGURE, fig_id, 1,
                                 f"Zugprobe {fig_id}", step_key=store_key)
        conn.execute(
            "INSERT INTO item_vectors (item_type, item_id, step_key, model,"
            " dim, vector, embedded_at)"
            " VALUES (?,?,?,?,2,?, '2026-08-17T00:00:00Z')",
            (testing.FIGURE, fig_id, store_key, "qwen3-embedding:4b",
             np.asarray(vec, dtype=np.float32).tobytes()))
    conn.commit()
    yield pipeline_id, graph
    conn.close()


def test_a_crops_vector_is_near_the_other_crop(seeded, monkeypatch):
    pipeline_id, graph = seeded
    import backend.api.routes.pipelines as pipelines_api

    monkeypatch.setattr(pipelines_api, "require_machine", lambda *a, **k: None)
    vec = pipelines_api.api_step_vector(pipeline_id, "project_figure", 1, None)

    assert [n["target_id"] for n in vec["neighbors"]] == [2]


def test_the_channel_of_a_crop_names_the_step_that_cut_it(seeded):
    """The same fault one layer down, where the dense search arm reads it."""
    _id, graph = seeded
    by_id = {n["node_id"]: n for n in graph["nodes"]}
    channels = {c["item_type"]: c for c in pipelines.vector_channels(graph)}

    assert channels[testing.FIGURE]["source_step"] == \
        by_id["detect_figure"]["step_key"]


def test_a_page_keeps_its_own_maker(seeded):
    """The half that always worked: a subdivision is shared by every graph
    that wants it, so its maker is the divider and no branch is involved."""
    _id, graph = seeded
    by_id = {n["node_id"]: n for n in graph["nodes"]}
    channels = {c["item_type"]: c for c in pipelines.vector_channels(graph)}

    assert channels["mpa/page"]["source_step"] == \
        by_id["divide_page"]["step_key"]
