"""What is known ABOUT a report, confirmed or corrected by a person.

`human.review` reviews a picture's description. This is the same step over a
file — a different subject, a different statement, and everything in between
shared: the provisional answer, the `auto` marker that IS the queue, the
recomputation of whatever hung off the old decision.

It is what makes an attribute's three parts separable in practice. The value
can now be extracted several ways and corrected a third, all under one
declaration, and each of them competes by the only rule there is: the topology.

The promises:

  * the step settles every report by itself and states NOTHING, so the machine's
    answer stands until somebody looks,
  * the census finds the queue by `NodeType.revisable` and not by a name,
  * a correction is stated under this step's key and wins by being nearest,
  * accepting states nothing — pinning a copy would outvote the next extraction
    with a snapshot of the one before it,
  * a value the declaration cannot hold is refused rather than stored,
  * reopening takes the correction back with the decision.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend.api.routes import pipelines as pipelines_api
from mpa_corpus import attributes, graph as pipelines, runner, runs, work
from tests.test_pipeline_errors import _unguarded

DECLARED = [{"id": "customer", "type": "string", "name_de": "Kunde",
             "name_en": "Customer", "facet": "yes"},
            {"id": "test_date", "type": "date", "name_de": "Prüfdatum"}]


def _review(pipeline_id: int, node_id: str) -> dict:
    return _unguarded(pipelines_api.api_step_review, pipeline_id, node_id)


def _decide(pipeline_id: int, node_id: str, **kw) -> dict:
    body = pipelines_api.ReviewDecisionRequest(**kw)
    return _unguarded(pipelines_api.api_step_decide, pipeline_id, node_id, body)


def _graph(conn, name="Faktenpruefung"):
    """source -> attr.regex -> human.attributes -> store.attributes."""
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {},
         "pos_x": 0, "pos_y": 0},
        {"node_id": "name", "kind": "attr.regex",
         "params": {"patterns": [{"pattern": r"^(?P<customer>[A-Za-z]+)_",
                                  "field": ""}]},
         "pos_x": 100, "pos_y": 0},
        {"node_id": "human", "kind": "human.attributes", "params": {},
         "pos_x": 200, "pos_y": 0},
        {"node_id": "store", "kind": "store.attributes",
         "params": {"fields": DECLARED}, "pos_x": 300, "pos_y": 0},
    ]
    edges = [("source", "name"), ("name", "human"), ("human", "store")]
    p = pipelines.create(conn, name, nodes,
                         [{"from_node": a, "from_port": "out", "to_node": b,
                           "to_port": "in"} for a, b in edges])
    # Started, because a queue belongs to the VERSION that filled it.
    runs.start(conn, p)
    return p, {n["node_id"]: n for n in p["nodes"]}


def _report(conn, doc_id=1, name="Acme_881234.pdf"):
    from mpa_corpus import testing
    testing.seed_document(conn, doc_id=doc_id, name=name, pages=1)


# --- the machine half ---------------------------------------------------------

def test_it_settles_every_report_and_states_nothing(db):     # noqa: F811
    conn = db.connect()
    _report(conn)
    p, by_id = _graph(conn)
    runner.run(conn, p, by_id["name"], [1])

    assert runner.run(conn, p, by_id["human"], [1]) == {1: "accepted"}
    assert attributes.read(conn, 1, [by_id["human"]["step_key"]]) == {}
    # So the projection chooses exactly as it would without this step.
    runner.run(conn, p, by_id["store"], [1])
    assert attributes.projected(conn, 1)["customer"] == ["Acme"]
    conn.close()


def test_the_census_finds_it_without_knowing_its_name(db):     # noqa: F811
    """It was `node["kind"] != "human.review"`, so a second review kind filled
    a queue nothing counted and a plugin's would never have been counted."""
    conn = db.connect()
    _report(conn)
    p, by_id = _graph(conn)
    runner.run(conn, p, by_id["name"], [1])
    runner.run(conn, p, by_id["human"], [1])

    backlog = pipelines_api._open_reviews(conn)
    assert [(r["node_id"], r["pending"]) for r in backlog] == [("human", 1)]
    conn.close()


# --- the person's half --------------------------------------------------------

def test_the_queue_shows_the_facts_and_who_says_them(db):     # noqa: F811
    conn = db.connect()
    _report(conn)
    p, by_id = _graph(conn)
    runner.run(conn, p, by_id["name"], [1])
    runner.run(conn, p, by_id["human"], [1])

    queue = _review(p["id"], "human")
    assert queue["subject"] == "mpa/file"
    [report] = queue["open"]
    assert report["filename"] == "Acme_881234.pdf"
    facts = {f["field"]: f for f in report["facts"]}
    # Every DECLARED fact, not only the stated ones — a correction may fill one
    # nothing has said yet, which is exactly the case a person is there for.
    assert {"customer", "test_date"} <= set(facts)
    assert facts["customer"]["live"] == ["Acme"]
    assert [(s["node_id"], s["values"]) for s in facts["customer"]["said"]] \
        == [("name", ["Acme"])]
    assert facts["test_date"]["live"] == []
    conn.close()


def test_a_correction_is_stated_here_and_wins(db):     # noqa: F811
    conn = db.connect()
    _report(conn)
    p, by_id = _graph(conn)
    runner.run(conn, p, by_id["name"], [1])
    runner.run(conn, p, by_id["human"], [1])

    out = _decide(p["id"], "human", figure_id=1, decision="corrected",
                  values={"customer": ["Acme Industrieservice GmbH"],
                          "test_date": ["2013-05-02"]})
    assert out["outcome"] == "corrected" and out["pending"] == 0

    said = attributes.read(conn, 1, [by_id["human"]["step_key"]])
    assert said["customer"] == ["Acme Industrieservice GmbH"]
    steps = work.attribute_steps(p, "store")
    assert attributes.read(conn, 1, steps)["customer"] == [
        "Acme Industrieservice GmbH"], "the nearest step wins"

    runner.run(conn, p, by_id["store"], [1])
    assert attributes.projected(conn, 1)["test_date"] == ["2013-05-02"]
    conn.close()


def test_accepting_states_nothing(db):     # noqa: F811
    """Pinning a copy of what the machine said would outvote the NEXT
    extraction with a snapshot of the one before it, for ever."""
    conn = db.connect()
    _report(conn)
    p, by_id = _graph(conn)
    runner.run(conn, p, by_id["name"], [1])
    runner.run(conn, p, by_id["human"], [1])

    _decide(p["id"], "human", figure_id=1, decision="accepted")

    assert attributes.read(conn, 1, [by_id["human"]["step_key"]]) == {}
    conn.close()


def test_a_fact_nothing_declares_is_refused(db):     # noqa: F811
    """Unlike a model's invented key, this one was typed on a form the
    declaration drew — so it arriving means the two have come apart, and
    saying so is more use than a row nobody can name."""
    conn = db.connect()
    _report(conn)
    p, by_id = _graph(conn)
    runner.run(conn, p, by_id["name"], [1])
    runner.run(conn, p, by_id["human"], [1])

    with pytest.raises(HTTPException) as raised:
        _decide(p["id"], "human", figure_id=1, decision="corrected",
                values={"revision": ["B"]})
    assert raised.value.status_code == 400
    conn.close()


def test_a_value_the_type_cannot_hold_is_refused(db):     # noqa: F811
    """A `date` that is not one is refused HERE rather than stored for the
    projection to fail to put on a number line."""
    conn = db.connect()
    _report(conn)
    p, by_id = _graph(conn)
    runner.run(conn, p, by_id["name"], [1])
    runner.run(conn, p, by_id["human"], [1])

    with pytest.raises(HTTPException) as raised:
        _decide(p["id"], "human", figure_id=1, decision="corrected",
                values={"test_date": ["neulich"]})
    assert raised.value.status_code == 400
    conn.close()


def test_reopening_takes_the_correction_back(db):     # noqa: F811
    conn = db.connect()
    _report(conn)
    p, by_id = _graph(conn)
    runner.run(conn, p, by_id["name"], [1])
    runner.run(conn, p, by_id["human"], [1])
    _decide(p["id"], "human", figure_id=1, decision="corrected",
            values={"customer": ["Acme Industrieservice GmbH"]})

    _decide(p["id"], "human", figure_id=1, decision="reopen")

    assert attributes.read(conn, 1, [by_id["human"]["step_key"]]) == {}
    steps = work.attribute_steps(p, "store")
    assert attributes.read(conn, 1, steps)["customer"] == ["Acme"]
    assert _review(p["id"], "human")["pending_total"] == 1
    conn.close()


def test_the_wholesale_pass_skips_nothing(db):     # noqa: F811
    """Its sibling skips an item with no statement to adopt. Here accepting
    means "what the pipeline says stands", which is true whether or not
    anything has been said."""
    conn = db.connect()
    _report(conn, 1, "Acme_881234.pdf")
    _report(conn, 2, "Nothing.pdf")
    p, by_id = _graph(conn)
    runner.run(conn, p, by_id["name"], [1, 2])
    runner.run(conn, p, by_id["human"], [1, 2])

    out = _decide(p["id"], "human", decision="accepted", all_open=True)

    assert (out["decided"], out["skipped"], out["pending"]) == (2, 0, 0)
    conn.close()
