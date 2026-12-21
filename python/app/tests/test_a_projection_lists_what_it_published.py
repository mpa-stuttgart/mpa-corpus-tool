"""A projection step's results are the values of record it wrote.

The run view counts a projection like every other step — 110 crops published,
103 pages — and the panel beside it answered every one of them with an empty
list. `_result_rows_sql` knew two ways to find a step's rows, a completion
table and a derived channel of the item's type, and a projection has neither:
what it writes is `item_text` for an item and `file_field_values` for a file,
which are the corpus' answers rather than one more thing said about the item.

So every `store.item` and every `store.attributes` in every graph showed
"no results" over a card counting a hundred done. What made it read as a
missing ANSWER rather than as a missing branch is that the example panel could
show one: `api_step_example` has read `item_text` all along, one function
further down the same file.
"""
from __future__ import annotations

import pytest

from backend.api.routes import pipelines as pipelines_api
from mpa_corpus import attributes, content, graph as pipelines
from mpa_corpus import projection, testing, work


class _Req:
    headers: dict = {}
    cookies: dict = {}


def _results(pipeline_id: int, node_id: str) -> dict:
    """Straight at the route, as an admin — the guard is tested through the
    app in `test_signing_in_is_only_for_your_own_rows`."""
    guard = pipelines_api.require_machine
    pipelines_api.require_machine = lambda *a, **k: None
    try:
        return pipelines_api.api_step_results(pipeline_id, node_id, _Req())
    finally:
        pipelines_api.require_machine = guard


@pytest.fixture
def published(db):
    """One report of three pages, published by the demo graph's projection."""
    conn = db.connect()
    page_ids = testing.seed_document(conn, pages=3)
    nodes, edges = testing.demo_graph()
    pipeline = pipelines.create(conn, "Standard", nodes, edges)
    by_id = {n["node_id"]: n for n in pipeline["nodes"]}
    key = by_id["project"]["step_key"]
    for ordinal, page_id in enumerate(page_ids):
        text = f"Seite {ordinal + 1}: Zugversuch an 1.4301."
        # A reading, then the publication of it — the two halves a finished
        # projection has, or `work.progress` would rightly say it still owes
        # every page.
        testing.seed_page_text(conn, page_id,
                               by_id["transcribe"]["step_key"], text)
        projection.put_item_text(conn, content.PAGE, page_id, 1, text,
                                 ordinal=ordinal,
                                 locator={"page_no": ordinal + 1},
                                 step_key=key)
    conn.commit()
    yield conn, pipeline, by_id, page_ids
    conn.close()


def test_a_published_item_is_a_result_of_the_step_that_published_it(published):
    conn, _pipeline, by_id, page_ids = published

    got = _results(1, "project")

    assert got["total"] == len(page_ids)
    assert [i["target_id"] for i in got["items"]] == sorted(page_ids,
                                                           reverse=True)
    first = got["items"][0]
    assert first["item_type"] == content.PAGE
    assert first["output"]["kind"] == "text"
    assert "Zugversuch" in first["output"]["text"]
    # The address is rendered by the type that owns it, as everywhere else.
    assert first["place"] == "S. 3"


def test_the_count_is_the_one_the_card_shows(published):
    """The defect, stated as the two numbers that disagreed: the card counted
    what the derivation counts, the panel counted rows it could not find."""
    conn, pipeline, by_id, page_ids = published

    counted = work.progress(conn, pipeline, by_id["project"])

    assert counted["done"] == len(page_ids)
    assert _results(1, "project")["total"] == counted["done"]


def test_another_graphs_projection_is_not_this_ones_result(published):
    """`item_text` holds one row per (item, STEP) since 2026-08-26, so two
    pipelines publish side by side. A results list that ignored the key would
    show the neighbouring graph's answer as this step's output."""
    conn, _pipeline, _by_id, page_ids = published
    nodes, edges = testing.demo_graph()
    for node in nodes:
        if node["node_id"] == "project":
            node["params"]["min_chars"] = 42
    other = pipelines.create(conn, "Zweite", nodes, edges)
    other_by = {n["node_id"]: n for n in other["nodes"]}
    projection.put_item_text(conn, content.PAGE, page_ids[0], 1,
                             "Die andere Lesart.", ordinal=0,
                             locator={"page_no": 1},
                             step_key=other_by["project"]["step_key"])
    conn.commit()

    assert _results(other["id"], "project")["total"] == 1
    assert _results(1, "project")["total"] == len(page_ids)


# --- the same hole, one table over --------------------------------------------

@pytest.fixture
def stated(db):
    """Two reports, their live fields settled by an attribute projection."""
    conn = db.connect()
    testing.seed_document(conn, doc_id=1, pages=1)
    testing.seed_document(conn, doc_id=2, pages=1, name="MPA_903_4712.pdf")
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {},
         "pos_x": 0, "pos_y": 0},
        {"node_id": "name", "kind": "attr.regex", "params": {},
         "pos_x": 100, "pos_y": 0},
        {"node_id": "attributes", "kind": "store.attributes", "params": {},
         "pos_x": 200, "pos_y": 0},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "name",
         "to_port": "in"},
        {"from_node": "name", "from_port": "out", "to_node": "attributes",
         "to_port": "in"},
    ]
    pipeline = pipelines.create(conn, "Nur Attribute", nodes, edges)
    key = {n["node_id"]: n for n in pipeline["nodes"]}["attributes"]["step_key"]
    attributes.project(conn, 1, {"doc_type": ["Bericht"],
                                 "process": ["Schweissen", "Loeten"]}, key)
    conn.commit()
    yield conn, pipeline
    conn.close()


def test_a_file_is_one_result_however_many_fields_it_carries(stated):
    """`file_field_values` is keyed per FIELD, so counting rows would report
    one file with three values as three results and list it three times."""
    _conn, pipeline = stated

    got = _results(pipeline["id"], "attributes")

    assert got["total"] == 1
    assert [i["target_id"] for i in got["items"]] == [1]
    assert got["items"][0]["output"] == {
        "kind": "attributes",
        "fields": [{"field": "doc_type", "values": ["Bericht"]},
                   {"field": "process", "values": ["Schweissen", "Loeten"]}]}
