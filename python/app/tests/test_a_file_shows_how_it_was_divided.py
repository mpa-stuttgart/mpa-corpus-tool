"""The corpus side of the run view's question: not "what did this step
produce" but "what is there, for this report".

The projects page had a flat list of crops — one type, of one item, of one
branch. Everything a plugin contributes was invisible in it, and so was every
level except that one: the parts themselves, the layout blocks under them, the
evidence units the engine assembles. What is HERE is the hierarchy as it
stands in `items`, with the published text of each piece and the vectors that
exist over it.
"""
from __future__ import annotations

import json

import backend.api.routes.pipelines as pipelines_api
from mpa_corpus import content, projection, testing
from tests.test_pipeline_errors import _unguarded


def _corpus(db):     # noqa: F811
    conn = db.connect()
    p, by_id = testing.create_pipeline(conn, advanced=True)
    page_ids = testing.seed_document(conn, pages=2)
    detect = by_id["detect"]["step_key"]
    testing.seed_figure(conn, 1, page_ids[0], detect, caption="Bild 1")
    publisher = by_id["project"]["step_key"]
    for i, page_id in enumerate(page_ids):
        projection.put_item_text(conn, content.PAGE, page_id, 1,
                                 f"Seite {i + 1}", ordinal=i,
                                 locator={"page_no": i + 1},
                                 step_key=publisher)
    conn.execute(
        "INSERT INTO item_vectors (item_type, item_id, step_key, model, dim,"
        " vector, embedded_at) VALUES (?,?,?,'qwen3-embedding:4b',4,?,'x')",
        (content.PAGE, page_ids[0], publisher, b"\x00" * 16))
    conn.commit()
    conn.close()
    return p, by_id, page_ids


def test_the_tree_is_the_division_and_what_hangs_under_it(db):     # noqa: F811
    _p, _by_id, page_ids = _corpus(db)
    out = _unguarded(pipelines_api.api_file_hierarchy, 1)

    assert out["part_type"] == content.PAGE
    assert [i["id"] for i in out["items"]] == list(page_ids)
    # The crop hangs under the page it was cut from, not beside it: the tree is
    # `items.parent_id` and nothing else.
    page_one = out["items"][0]
    assert [c["type"] for c in page_one["children"]] == [testing.FIGURE]
    assert out["items"][1]["children"] == []


def test_a_reading_carries_the_vector_made_under_its_own_key(db):     # noqa: F811
    """One step publishes the text and embeds it, so they are one thing here.

    They were two lists side by side, and the text was scoped to the data
    state while the vectors were scoped to nothing at all — which is how a
    figure came to show one text and two vectors with nothing on the page able
    to say whose the second one was.
    """
    _corpus(db)
    out = _unguarded(pipelines_api.api_file_hierarchy, 1)
    page_one = out["items"][0]

    # In words, by the type that owns the address — the host never renders
    # somebody else's locator itself.
    assert page_one["place"] == "S. 1"
    reading, = page_one["readings"]
    assert reading["preview"] == "Seite 1"
    assert reading["indexed"] is True
    assert reading["live"] is True
    # Presence and provenance, never the numbers.
    assert reading["vector"]["model"] == "qwen3-embedding:4b"
    assert reading["vector"]["channel"] == "text"
    assert "vector" not in reading["vector"]
    # Nothing is left over: the reading took the only vector there was.
    assert page_one["vectors"] == []
    # And a piece nothing embedded says so by having none.
    assert out["items"][1]["readings"][0]["vector"] is None


def test_a_reading_no_data_state_reads_is_shown_and_marked(db):     # noqa: F811
    """Another graph's answer is real, addressable and read by nobody.

    It used to be dropped here — the query joined only the data state's
    publishing steps — and that made this view disagree with itself: the text
    was scoped and the vectors were not, so the second pipeline's vector stood
    on the row with its text nowhere, and no question could be asked about it.
    """
    p, by_id, page_ids = _corpus(db)
    conn = db.connect()
    projection.put_item_text(conn, content.PAGE, page_ids[1], 1,
                             "Andere Pipeline", ordinal=1,
                             locator={"page_no": 2}, step_key="fremd")
    conn.commit()
    conn.close()

    page_two = _unguarded(pipelines_api.api_file_hierarchy, 1)["items"][1]
    # The live one first, and it is the data state's.
    assert [(r["preview"], r["live"]) for r in page_two["readings"]] == [
        ("Seite 2", True), ("Andere Pipeline", False)]
    # A key no graph knows any more names no step, and says so rather than
    # pretending the label is missing.
    assert page_two["readings"][1]["step_label"] == ""
    assert page_two["readings"][1]["node_id"] is None


def test_a_vector_names_the_step_of_the_version_that_made_it(db):     # noqa: F811
    """A run carries its own graph since 0059, so a key belongs to a VERSION.

    The owners were read off `pipeline_nodes` alone, and that table is the
    draft head: a vector made by a version somebody started and has since
    edited belonged to no node this could find, so the row said "there is a
    vector here" and could say nothing else about it — no step, no pipeline, no
    way to open its neighbours. It is exactly the row a person asks about.
    """
    from mpa_corpus import runs as runs_data

    p, _by_id, page_ids = _corpus(db)
    conn = db.connect()
    started = runs_data.start(conn, p)
    # A vector of the version, under a key that is in no draft.
    key = "beeffeed00000001"
    conn.execute("UPDATE pipeline_runs SET graph = ? WHERE id = ?",
                 (json.dumps({"nodes": [{"node_id": "project", "kind":
                                         "store.item", "step_key": key,
                                         "label": "Seiten"}],
                              "edges": []}), started["id"]))
    conn.execute(
        "INSERT INTO item_vectors (item_type, item_id, step_key, model, dim,"
        " vector, embedded_at) VALUES (?,?,?,'qwen3-embedding:4b',4,?,'x')",
        (content.PAGE, page_ids[1], key, b"\x00" * 16))
    conn.commit()
    conn.close()

    page_two = _unguarded(pipelines_api.api_file_hierarchy, 1)["items"][1]
    loose, = page_two["vectors"]
    assert loose["step_label"] == "Seiten"
    assert loose["node_id"] == "project"
    assert loose["run_id"] == started["id"]


def test_a_reading_is_a_preview_and_fetched_whole(db):     # noqa: F811
    """The tree carries the first words of each reading, not the text.

    Not a display decision to undo by sending everything: a 400-page report is
    five hundred pieces and several readings apiece since 2026-08-26, so a tree
    with every text in it is the page that takes a minute to draw. The one
    somebody opens is fetched whole, by its step.
    """
    p, by_id, page_ids = _corpus(db)
    conn = db.connect()
    step = by_id["project"]["step_key"]
    long = "Zugversuch am Feinkornbaustahl. " * 100
    projection.put_item_text(conn, content.PAGE, page_ids[0], 1, long,
                             ordinal=0, locator={"page_no": 1}, step_key=step)
    conn.commit()
    conn.close()

    reading, = _unguarded(pipelines_api.api_file_hierarchy, 1)["items"][0][
        "readings"]
    assert reading["truncated"] is True
    assert len(reading["preview"]) == 400
    assert reading["chars"] == len(long)

    guard = pipelines_api.require_machine
    pipelines_api.require_machine = lambda *a, **k: None
    try:
        whole = pipelines_api.api_item_text(content.PAGE, page_ids[0], None,
                                            step_key=step)
    finally:
        pipelines_api.require_machine = guard
    assert whole["text"] == long


def test_an_unknown_file_is_a_404(db):     # noqa: F811
    import pytest
    from fastapi import HTTPException

    _corpus(db)
    with pytest.raises(HTTPException) as exc:
        _unguarded(pipelines_api.api_file_hierarchy, 9999)
    assert exc.value.status_code == 404
