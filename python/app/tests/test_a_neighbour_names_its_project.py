"""A vector's neighbour says which PROJECT it is in.

A neighbour arrives with its score, its place, its text and the file it sits
in, and the file id is enough to open a READER on it. It is not enough to open
the file's DIVISION: that is drawn by the project page, from the tree of one
project, and a neighbour is by construction any item of the corpus — the same
step's vector set spans every file that step ever embedded.

So the answer travels with the neighbour instead of being looked up by the page
that received it.
"""

from __future__ import annotations

import numpy as np
import pytest

from mpa_corpus import graph as pipelines
from mpa_corpus import testing
from mpa_corpus.testing import seed_document as _doc
from mpa_corpus.testing import seed_figure as _figure


@pytest.fixture()
def two_projects(db):
    """Two reports in two projects, one crop each, both embedded by the same
    step — so each is the other's only neighbour."""
    from mpa_corpus import projection

    conn = db.connect()
    nodes, edges = testing.advanced_graph()
    for n in nodes:
        if n["node_id"] == "figure_store":
            n["params"] = {"model": "qwen3-embedding:4b"}
    p = pipelines.create(conn, "Test", nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}
    detect_key = by_id["detect"]["step_key"]
    store_key = by_id["figure_store"]["step_key"]

    for doc_id, fig_id, vec in ((1, 1, [1.0, 0.0]), (2, 2, [0.9, 0.1])):
        page_ids = _doc(conn, doc_id=doc_id, pages=1,
                        name=f"MPA_903_{4710 + doc_id}.pdf")
        _figure(conn, fig_id, page_ids[0], detect_key, caption=f"Bild {fig_id}")
        # Published by the branch's projection step, which is where the
        # neighbour lookup reads the file handle from.
        projection.put_item_text(conn, testing.FIGURE, fig_id, doc_id,
                                 f"Zugprobe {fig_id}", step_key=store_key)
        conn.execute(
            "INSERT INTO item_vectors (item_type, item_id, step_key, model,"
            " dim, vector, embedded_at)"
            " VALUES (?,?,?,?,2,?, '2026-08-17T00:00:00Z')",
            (testing.FIGURE, fig_id, store_key, "qwen3-embedding:4b",
             np.asarray(vec, dtype=np.float32).tobytes()))
    conn.commit()
    yield conn, p
    conn.close()


def test_a_neighbour_names_the_project_of_its_file(two_projects, monkeypatch):
    conn, p = two_projects
    import backend.api.routes.pipelines as pipelines_api

    monkeypatch.setattr(pipelines_api, "require_machine", lambda *a, **k: None)
    vec = pipelines_api.api_step_vector(p["id"], "figure_store", 1, None)

    assert [n["target_id"] for n in vec["neighbors"]] == [2]
    near = vec["neighbors"][0]
    # The file, which opens a reader — and the project, without which the page
    # that draws that file's division cannot be reached at all.
    assert near["doc_id"] == 2
    assert near["project_id"] == 2
    assert near["filename"] == "MPA_903_4712.pdf"
