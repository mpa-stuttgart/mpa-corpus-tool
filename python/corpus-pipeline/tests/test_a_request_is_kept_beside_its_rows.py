"""What a request computed says so — beside its rows, not in them.

A demand writes the ordinary rows under the ordinary step keys, and that stays:
a second copy beside the run's would be computed again the day the run reaches
it. Until 2026-09-28 it kept nothing else, so "the holdings with and without
what agents requested" was a comparison nobody could run. Now each request is a
row (`demands`) and each (item, step) it ran or made is marked
(`item_demands`), with whether the file's scope wanted that step anyway.

The marks follow the answer they describe: a regular run that computes the row
again takes the mark back, and an item that goes takes its marks with it.
"""
from __future__ import annotations

import pytest

from mpa_corpus import aspects, content, demand, items, plugins, retention
from mpa_corpus import graph as pipelines
from mpa_corpus import statements
from mpa_corpus.testing import seed_document

FIGURE = "pdf/figure"


@pytest.fixture
def plugin():
    """A format plugin that divides a file into pages and cuts figures out of
    them (the one `test_a_demand_is_for_one_thing.py` uses)."""
    plugins.reset()
    content.reset()
    manifest = plugins.parse({
        "id": "pdf", "contract": "1.0", "version": "2026-09-28.1",
        "name": {"de": "PDF", "en-US": "PDF"},
        "presentation": {
            "content_types": [
                {"id": "figure", "parent": content.PAGE,
                 "name": {"de": "Abbildung", "en-US": "Figure"},
                 "name_plural": {"de": "Abbildungen", "en-US": "Figures"},
                 "label": {"de": "Abbildung", "en-US": "Figure"},
                 "locator": {}, "visual": "drawn"}],
            "file_types": [
                {"content_type": "application/pdf", "extensions": [".pdf"],
                 "subdivides": content.PAGE}]},
        "analysis": {"nodes": [
            {"kind": "extract", "input_type": content.FILE,
             "output_type": content.PAGE, "group": "ingest", "text": True},
            {"kind": "figures", "input_type": content.PAGE,
             "output_type": FIGURE, "group": "detect"},
        ]},
    })
    plugins.enable(manifest)
    try:
        yield manifest
    finally:
        plugins.reset()
        content.reset()


def _graph(conn):
    """source → divide → {compose → publish (`text`), detect (`figures`)}."""
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {}},
        {"node_id": "divide", "kind": "pdf:extract", "params": {}},
        {"node_id": "compose", "kind": "text.compose", "params": {}},
        {"node_id": "publish", "kind": "store.item", "params": {"embed": False},
         "aspects": ["text"]},
        {"node_id": "detect", "kind": "pdf:figures", "params": {},
         "aspects": ["figures"]},
    ]
    edges = [
        {"from_node": "source", "from_port": "out", "to_node": "divide",
         "to_port": "in"},
        {"from_node": "divide", "from_port": "out", "to_node": "compose",
         "to_port": "text"},
        {"from_node": "compose", "from_port": "out", "to_node": "publish",
         "to_port": "text"},
        {"from_node": "divide", "from_port": "out", "to_node": "detect",
         "to_port": "in"},
    ]
    created = pipelines.create(conn, "Spine", nodes, edges)
    return pipelines.get_pipeline(conn, created["id"])


@pytest.fixture
def corpus(db, plugin):
    """One report, two pages, divided and read — and granted nothing."""
    conn = db.connect()
    pipeline = _graph(conn)
    seed_document(conn, doc_id=1, pages=2, name="A.pdf")
    conn.execute(
        "INSERT INTO step_results (step_key, target_kind, target_id, outcome,"
        " created_at) VALUES (?,?,1,'out','2026-09-28T00:00:00Z')",
        (_key(pipeline, "divide"), content.target_kind(content.FILE)))
    for page, text in ((101, "Seite eins"), (102, "Seite zwei")):
        statements.put_reading(conn, content.PAGE, page,
                               _key(pipeline, "divide"), text)
    conn.commit()
    yield conn, pipeline
    conn.close()


def _node(pipeline, node_id):
    return next(n for n in pipeline["nodes"] if n["node_id"] == node_id)


def _key(pipeline, node_id):
    return _node(pipeline, node_id)["step_key"]


def _ask(conn, pipeline, anchor):
    """A request for the text of `anchor`, served under its own row."""
    asked = demand.open_request(conn, run_id=None, what="page_texts",
                                anchor=anchor, file_id=1,
                                via=demand.VIA_AGENT, asked_by="carl",
                                thread_id="t-1")
    built = demand.plan(conn, pipeline, demand.WANT_TEXT, content.PAGE, anchor)
    demand.serve(conn, pipeline, built, demand_id=asked)
    return asked


def _marks(conn) -> set[tuple]:
    return {(r["item_type"], int(r["item_id"]), r["step_key"],
             int(r["in_scope"]))
            for r in conn.execute("SELECT * FROM item_demands")}


def _grant(conn, *names):
    conn.execute("UPDATE files SET aspects = ? WHERE id = 1",
                 ('["' + '","'.join(names) + '"]',))
    aspects.resolve_file(conn, 1)
    conn.commit()


def test_a_request_marks_every_step_it_ran(corpus):
    conn, pipeline = corpus
    asked = _ask(conn, pipeline, demand.Anchor(content.PAGE, 101))
    compose, publish = _key(pipeline, "compose"), _key(pipeline, "publish")
    assert _marks(conn) == {(content.PAGE, 101, compose, 0),
                            (content.PAGE, 101, publish, 0)}
    row = conn.execute("SELECT * FROM demands WHERE id = ?",
                       (asked,)).fetchone()
    assert (row["what"], row["via"], row["asked_by"], row["thread_id"],
            row["anchor_type"], row["anchor_id"], row["items"]) == \
        ("page_texts", "agent", "carl", "t-1", content.PAGE, 101, 2)
    # The rows themselves are the ordinary ones: no second copy.
    assert conn.execute(
        "SELECT COUNT(*) FROM item_text WHERE item_type = ? AND item_id = 101"
        " AND step_key = ?", (content.PAGE, publish)).fetchone()[0] == 1


def test_a_request_the_scope_wanted_anyway_is_in_scope(corpus):
    """It got there before the scheduler; the run would hold the same row."""
    conn, pipeline = corpus
    _grant(conn, "text")
    _ask(conn, pipeline, demand.Anchor(content.PAGE, 101))
    assert {m[3] for m in _marks(conn)} == {1}


def test_a_step_after_one_outside_the_scope_is_outside_too(corpus):
    """The merge's own gate is open here, but the request only reached it
    through a step the file does not want — so the regular run would not have
    it either. (On the dev instance: a scan page transcribed on request for a
    `minimal` file, then merged under the merge's cheap gate.)"""
    conn, pipeline = corpus
    compose = _node(pipeline, "compose")
    compose["aspects"] = ["vlm"]            # capped: the file does not want it
    pipeline.pop("_gates", None)
    _grant(conn, "text")                    # the publisher it does
    assert demand.note(conn, pipeline, _node(pipeline, "publish"), [102],
                       demand_id=9) is False   # on its own: in scope

    _ask(conn, pipeline, demand.Anchor(content.PAGE, 101))
    assert {m for m in _marks(conn) if m[1] == 101} == {
        (content.PAGE, 101, _key(pipeline, "compose"), 0),
        (content.PAGE, 101, _key(pipeline, "publish"), 0)}


def test_what_a_step_made_on_request_is_marked_too(corpus):
    """A crop cut on request exists only because somebody asked."""
    conn, pipeline = corpus
    detect = _key(pipeline, "detect")
    [crop] = items.make(conn, file_id=1, file_version=1, type_id=FIGURE,
                        step_key=detect, parent_id=101,
                        entries=[{"locator": {"rect": [0, 0, 1, 1]}}])
    asked = demand.open_request(conn, run_id=None, what="figures",
                                anchor=demand.Anchor(content.PAGE, 101),
                                file_id=1, via=demand.VIA_BUTTON)
    demand.note(conn, pipeline, _node(pipeline, "detect"), [101], asked)
    assert _marks(conn) == {(content.PAGE, 101, detect, 0),
                            (FIGURE, crop, detect, 0)}


def test_a_regular_run_takes_the_mark_back(corpus):
    """The answer standing is the run's once the run has computed it again —
    and only for the step and the items it ran."""
    conn, pipeline = corpus
    _ask(conn, pipeline, demand.Anchor(content.FILE, 1))
    demand.release(conn, pipeline, _node(pipeline, "publish"), [101])
    compose, publish = _key(pipeline, "compose"), _key(pipeline, "publish")
    assert _marks(conn) == {(content.PAGE, 101, compose, 0),
                            (content.PAGE, 102, compose, 0),
                            (content.PAGE, 102, publish, 0)}


def test_releasing_where_nothing_was_asked_changes_nothing(corpus):
    conn, pipeline = corpus
    demand.release(conn, pipeline, _node(pipeline, "publish"), [101, 102])
    assert _marks(conn) == set()


def test_the_mark_goes_with_the_item(corpus):
    """An id comes back, and a stale mark would call the next item's regular
    answer a requested one."""
    conn, pipeline = corpus
    _ask(conn, pipeline, demand.Anchor(content.PAGE, 101))
    retention.drop_items(conn, [(content.PAGE, 101)])
    conn.commit()
    assert _marks(conn) == set()


def test_serving_without_a_request_marks_nothing(corpus):
    """`serve` alone is the old contract — the caller that asks is the one that
    opens the request."""
    conn, pipeline = corpus
    built = demand.plan(conn, pipeline, demand.WANT_TEXT, content.PAGE,
                        demand.Anchor(content.PAGE, 101))
    demand.serve(conn, pipeline, built)
    assert _marks(conn) == set()
