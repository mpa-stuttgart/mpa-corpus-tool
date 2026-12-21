"""The human-review queue: derived, decidable, reversible.

A `human.review` node is the one step the worker never runs. Its open work is
derived exactly like everyone else's — arrived through an edge, no result row
yet — and waits for a person. The two endpoints under test here are that
person's surface: what is queued (with every stored statement about the
figure), and the decision that routes the item out of the step.

The promises:

  * only items that actually arrived (crosscheck said WIDERSPRUCH) are queued,
  * a decision is an ordinary step result — the accepted/corrected item reaches
    the steps wired to those ports by the same derivation as everywhere else,
  * the endorsed text is stored as the step's own statement (role `human`),
  * reopening deletes the rows and the item is pending again.
"""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.api.routes import pipelines as pipelines_api
from mpa_corpus import graph as pipelines, runs, testing
from mpa_corpus import content
from mpa_corpus import nodes as node_types
from mpa_corpus import work
from tests.test_pipeline_errors import _corpus, _unguarded
from mpa_corpus.testing import demo_graph as _graph


def _review(pipeline_id: int, node_id: str) -> dict:
    return _unguarded(pipelines_api.api_step_review, pipeline_id, node_id)


def _decide(pipeline_id: int, node_id: str, **kw) -> dict:
    body = pipelines_api.ReviewDecisionRequest(**kw)
    return _unguarded(pipelines_api.api_step_decide, pipeline_id, node_id, body)


def _review_graph(conn):
    """The advanced tail on the shared graph: describe -> crosscheck, conflict
    -> human, and an embedding hanging off the human's accepting ports — the
    proof that a decision routes the item ON, not just out."""
    nodes, edges = _graph()
    nodes += [
        {"node_id": "cross", "kind": "llm.crosscheck",
         "params": {"model": "phi4-reasoning-vision"}, "pos_x": 400, "pos_y": 100},
        {"node_id": "human", "kind": "human.review", "params": {},
         "pos_x": 500, "pos_y": 100},
        {"node_id": "embed", "kind": "store.item",
         "params": {"model": "qwen3-embedding:4b"}, "pos_x": 600, "pos_y": 100},
    ]
    edges += [
        {"from_node": "describe", "from_port": "out", "to_node": "cross",
         "to_port": "in"},
        {"from_node": "cross", "from_port": "conflict", "to_node": "human",
         "to_port": "in"},
        {"from_node": "human", "from_port": "accepted", "to_node": "embed",
         "to_port": "in"},
        {"from_node": "human", "from_port": "corrected", "to_node": "embed",
         "to_port": "in"},
    ]
    p = pipelines.create(conn, "Prüfung", nodes, edges)
    # And started: a queue belongs to the VERSION that filled it, so the census
    # reads the runs and a draft nobody started holds nothing.
    runs.start(conn, p)
    by_id = {n["node_id"]: n for n in p["nodes"]}
    return p, by_id


def _statement(conn, step_key: str, figure_id: int, role: str, text: str,
               verdict: str | None = None, detail: dict | None = None) -> None:
    table, id_col = content.derived(testing.FIGURE).statements
    conn.execute(
        f"INSERT INTO {table} (item_type, {id_col}, step_key, role, text,"
        " verdict, detail, created_at) VALUES (?,?,?,?,?,?,?,"
        " '2026-08-15T06:00:00')",
        (testing.FIGURE, figure_id, step_key, role, text, verdict,
         json.dumps(detail, ensure_ascii=False) if detail else None))
    conn.commit()


def _routed(conn, step_key: str, figure_id: int, outcome: str,
            auto: bool = False) -> None:
    """One step result for one figure. `auto` marks it the way the review step
    marks an item it decided BY ITSELF — which is what the queue is made of."""
    detail = (json.dumps({node_types.AUTO_DECISION: True}, sort_keys=True)
              if auto else None)
    conn.execute(
        "INSERT INTO step_results (step_key, target_kind, target_id, outcome,"
        " detail, created_at) VALUES (?, ?, ?, ?, ?, '2026-08-15T06:00:00')",
        (step_key, testing.FIGURE, figure_id, outcome, detail))
    conn.commit()


def _queued_corpus(db):     # noqa: F811
    """Two figures through the crosscheck: one conflict (queued), one
    consistent (not queued). The conflict carries the full statement trail."""
    conn = db.connect()
    p, by_id = _review_graph(conn)
    figs = _corpus(conn, by_id["detect"]["step_key"])
    describe_key = by_id["describe"]["step_key"]
    cross_key = by_id["cross"]["step_key"]
    _statement(conn, describe_key, figs[0], "interpret",
               "Diagramm der Zugfestigkeit über der Temperatur.")
    _statement(conn, cross_key, figs[0], "crosscheck",
               "Tabelle der Kerbschlagarbeit.", verdict="conflict",
               detail={"comparison": "WIDERSPRUCH: Diagramm vs. Tabelle."})
    _routed(conn, cross_key, figs[0], "conflict")
    _statement(conn, cross_key, figs[1], "crosscheck", "Gefügebild.",
               verdict="consistent")
    _routed(conn, cross_key, figs[1], "consistent")
    conn.close()
    return p, by_id, figs


def test_the_queue_lists_only_conflicts_with_their_statements(db):     # noqa: F811
    p, by_id, figs = _queued_corpus(db)

    out = _review(p["id"], "human")
    assert out["pending_total"] == 1
    assert out["decided_total"] == 0
    assert [i["figure_id"] for i in out["open"]] == [figs[0]]
    item = out["open"][0]
    assert item["filename"] == "MPA_903_4711.pdf" and item["place"] == "S. 7"
    assert item["decision"] is None
    # The statements arrive in the pipeline's narrative order, and the
    # comparison sentence that put the item here travels along.
    assert [s["role"] for s in item["statements"]] == ["interpret", "crosscheck"]
    cross = item["statements"][1]
    assert cross["verdict"] == "conflict"
    assert "WIDERSPRUCH" in cross["comparison"]


def test_accepting_a_statement_routes_the_item_on(db):     # noqa: F811
    p, by_id, figs = _queued_corpus(db)
    conn = db.connect()
    embed = by_id["embed"]
    assert work.pending_count(conn, p, embed) == 0     # nothing has arrived yet
    conn.close()

    out = _decide(p["id"], "human", figure_id=figs[0], decision="accepted",
                  text="Diagramm der Zugfestigkeit über der Temperatur.")
    assert out["outcome"] == "accepted" and out["pending"] == 0

    conn = db.connect()
    row = conn.execute(
        "SELECT outcome FROM step_results WHERE step_key = ? AND target_id = ?",
        (by_id["human"]["step_key"], figs[0])).fetchone()
    assert row["outcome"] == "accepted"
    human = conn.execute(
        "SELECT role, text, verdict FROM item_statements WHERE"
        " step_key = ? AND item_id = ?",
        (by_id["human"]["step_key"], figs[0])).fetchone()
    assert (human["role"], human["verdict"]) == ("human", "accepted")
    assert human["text"].startswith("Diagramm")
    # The decision IS the arrival: the embedding hanging off `accepted` now has
    # exactly this one item pending.
    assert work.pending_count(conn, p, embed) == 1
    conn.close()

    listed = _review(p["id"], "human")
    assert listed["pending_total"] == 0
    assert listed["counts"]["accepted"] == 1
    assert [i["figure_id"] for i in listed["decided"]] == [figs[0]]
    assert listed["decided"][0]["decision"]["outcome"] == "accepted"


def test_a_correction_requires_text(db):     # noqa: F811
    p, _, figs = _queued_corpus(db)
    with pytest.raises(HTTPException) as exc:
        _decide(p["id"], "human", figure_id=figs[0], decision="corrected")
    assert exc.value.status_code == 400


def test_rejecting_needs_no_text_and_routes_nowhere(db):     # noqa: F811
    p, by_id, figs = _queued_corpus(db)
    out = _decide(p["id"], "human", figure_id=figs[0], decision="rejected")
    assert out["outcome"] == "rejected" and out["pending"] == 0

    conn = db.connect()
    human = conn.execute(
        "SELECT text, verdict FROM item_statements WHERE step_key = ?"
        " AND item_id = ?", (by_id["human"]["step_key"], figs[0])).fetchone()
    assert human["text"] is None and human["verdict"] == "rejected"
    # `rejected` is not wired to the embedding — nothing may arrive there.
    assert work.pending_count(conn, p, by_id["embed"]) == 0
    conn.close()


def test_reopening_puts_the_item_back(db):     # noqa: F811
    p, by_id, figs = _queued_corpus(db)
    _decide(p["id"], "human", figure_id=figs[0], decision="accepted",
            text="Passt.")
    out = _decide(p["id"], "human", figure_id=figs[0], decision="reopen")
    assert out["outcome"] is None and out["pending"] == 1

    conn = db.connect()
    key = by_id["human"]["step_key"]
    assert conn.execute("SELECT COUNT(*) FROM step_results WHERE step_key = ?",
                        (key,)).fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM item_statements WHERE step_key = ?",
        (key,)).fetchone()[0] == 0
    conn.close()
    assert [i["figure_id"] for i in _review(p["id"], "human")["open"]] == [figs[0]]


def test_an_item_that_never_arrived_cannot_be_decided(db):     # noqa: F811
    """figs[1] left the crosscheck through `consistent` — recording a decision
    for it would claim a routing that never happened."""
    p, _, figs = _queued_corpus(db)
    with pytest.raises(HTTPException) as exc:
        _decide(p["id"], "human", figure_id=figs[1], decision="accepted",
                text="x")
    assert exc.value.status_code == 404


def test_only_a_human_review_step_has_a_queue(db):     # noqa: F811
    p, _, figs = _queued_corpus(db)
    with pytest.raises(HTTPException) as exc:
        _review(p["id"], "describe")
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:
        _decide(p["id"], "describe", figure_id=figs[0], decision="accepted",
                text="x")
    assert exc.value.status_code == 400


def test_what_the_step_decided_by_itself_is_the_queue(db):     # noqa: F811
    """The queue a person works through is the items the step ANSWERED on its
    own and nobody has looked at since.

    The step used to park an item as `pending` and wait, which held up
    everything below a review — the analysis a reviewer needs in order to judge
    was the analysis that queue was blocking. It decides every item now, and
    what marks one as still unlooked-at is `auto` in the result's detail: a
    settled row, on a port, with the whole pipeline running on past it."""
    p, by_id, figs = _queued_corpus(db)
    conn = db.connect()
    _routed(conn, by_id["human"]["step_key"], figs[0], "accepted", auto=True)
    conn.close()

    out = _review(p["id"], "human")
    assert out["pending_total"] == 1
    assert [i["figure_id"] for i in out["open"]] == [figs[0]]
    # ... and a person deciding it takes it out, without moving any key.
    assert _decide(p["id"], "human", figure_id=figs[0], decision="accepted",
                   text="Passt.")["pending"] == 0


def test_bulk_adopts_a_statement_for_every_open_item(db):     # noqa: F811
    """The wholesale workflow: everything goes in first, marked `bulk`, and
    each decision stays an ordinary, individually reopenable one. An item
    without any stored statement has nothing to adopt and stays open."""
    conn = db.connect()
    p, by_id = _review_graph(conn)
    figs = _corpus(conn, by_id["detect"]["step_key"])
    cross_key = by_id["cross"]["step_key"]
    # figs[0] carries a trail; figs[1] is queued without any statement.
    _statement(conn, by_id["describe"]["step_key"], figs[0], "interpret",
               "Erstinterpretation.")
    _statement(conn, cross_key, figs[0], "crosscheck", "Zweitmeinung.",
               verdict="conflict")
    for fid in figs:
        _routed(conn, cross_key, fid, "conflict")
    conn.close()

    out = _decide(p["id"], "human", decision="accepted", all_open=True)
    assert out["decided"] == 1 and out["skipped"] == 1
    assert out["pending"] == 1          # the statement-less item stays open

    conn = db.connect()
    human = conn.execute(
        "SELECT text, verdict, detail FROM item_statements WHERE"
        " step_key = ? AND item_id = ?",
        (by_id["human"]["step_key"], figs[0])).fetchone()
    # interpret outranks crosscheck in the adoption preference.
    assert human["text"] == "Erstinterpretation."
    assert human["verdict"] == "accepted"
    assert json.loads(human["detail"])["bulk"] is True
    # The decision routes on like a considered one: the embedding sees it.
    assert work.pending_count(conn, p, by_id["embed"]) == 1
    conn.close()

    listed = _review(p["id"], "human")
    assert listed["decided"][0]["decision"]["bulk"] is True
    assert [i["figure_id"] for i in listed["open"]] == [figs[1]]
    # The rework path: a bulk decision reopens like any other.
    assert _decide(p["id"], "human", figure_id=figs[0],
                   decision="reopen")["pending"] == 2


def test_bulk_prefers_the_quality_analysis():
    statements = [
        {"role": "interpret", "text": "Erstfassung."},
        {"role": "review", "text": "Verfeinerte Fassung."},
        {"role": "crosscheck", "text": "Zweitmeinung."},
    ]
    assert (pipelines_api._best_statement_text(statements)
            == "Verfeinerte Fassung.")
    assert pipelines_api._best_statement_text(
        [{"role": "structure", "text": " "}]) is None


def test_bulk_supports_only_accepted(db):     # noqa: F811
    p, _, figs = _queued_corpus(db)
    with pytest.raises(HTTPException) as exc:
        _decide(p["id"], "human", decision="rejected", all_open=True)
    assert exc.value.status_code == 400
    # ... and a single decision still needs its figure.
    with pytest.raises(HTTPException) as exc:
        _decide(p["id"], "human", decision="accepted", text="x")
    assert exc.value.status_code == 400
    # Nothing was decided by the refused calls.
    assert _review(p["id"], "human")["pending_total"] == 1
    assert figs


@pytest.fixture()
def client(db):     # noqa: F811
    from backend.api import app
    with TestClient(app) as c:
        yield c


def test_reading_the_queue_is_admin_only(client):
    """Reading what is waiting for a person is admin, like deciding it (the
    test below)."""
    assert client.get("/api/pipelines/1/steps/human/review").status_code == 401


def test_deciding_requires_admin(client):
    res = client.post("/api/admin/pipelines/1/steps/human/review",
                      json={"figure_id": 1, "decision": "accepted", "text": "x"})
    assert res.status_code == 401


# --- The census the rail polls ------------------------------------------------
#
# The queue had a surface and no way to reach it. The runs button appears while
# a RUN is open, and a review step is the one step no run ever finishes — the
# worker never picks it up, so its backlog outlives the run that produced it.
# On an instance whose analysis has caught up, that is a queue of waiting
# figures with no affordance anywhere in the application.


def test_the_census_finds_waiting_queues_across_pipelines(db):     # noqa: F811
    p, by_id, figs = _queued_corpus(db)
    conn = db.connect()
    try:
        census = pipelines_api._open_reviews(conn)
        assert [(r["pipeline_id"], r["node_id"], r["pending"]) for r in census] \
            == [(p["id"], "human", 1)]
        assert census[0]["pipeline_name"] == "Prüfung"
    finally:
        conn.close()
    # Deciding the one queued item empties the census — the same derivation the
    # queue itself is read through, so the two can never disagree.
    _decide(p["id"], "human", figure_id=figs[0], decision="accepted",
            text="Diagramm der Zugfestigkeit.")
    conn = db.connect()
    try:
        assert pipelines_api._open_reviews(conn) == []
    finally:
        conn.close()


def test_a_waiting_queue_shows_the_button_without_an_open_run(db):     # noqa: F811
    """The bit the sidebar rail gates on. `open` stays false — the run that
    filled the queue has finished — and `reviews_pending` is what makes the
    button appear anyway."""
    p, _, _ = _queued_corpus(db)
    conn = db.connect()
    try:
        for run in runs.list_runs(conn, p["id"]):
            runs.stop(conn, run["id"])
        status = pipelines_api._runs_status(conn)
    finally:
        conn.close()
    assert status["open"] is False
    assert status["computing"] is False
    assert status["reviews_pending"] == 1
    assert status["reviews"][0]["node_id"] == "human"


def test_a_second_pipeline_with_a_vanished_step_still_reports(db):     # noqa: F811
    """A review step whose upstream kind no longer resolves — the plugin that
    registered it is switched off — must not cost the census the queues it CAN
    read. The poll behind this runs on every page; one unreadable graph taking
    it down would hide every other pipeline's backlog with it."""
    p, by_id, figs = _queued_corpus(db)
    conn = db.connect()
    try:
        nodes, edges = _graph()
        nodes.append({"node_id": "human", "kind": "human.review", "params": {},
                      "pos_x": 500, "pos_y": 100})
        edges.append({"from_node": "describe", "from_port": "out",
                      "to_node": "human", "to_port": "in"})
        conn.execute("UPDATE pipeline_nodes SET kind = 'vendor:gone'"
                     " WHERE pipeline_id = ? AND node_id = 'describe'",
                     (pipelines.create(conn, "Verwaist", nodes, edges)["id"],))
        conn.commit()
        # Started AFTER the rename, so the run carries the vanished kind — the
        # graph a run computes is its own, not the draft's.
        other = [x for x in pipelines.list_pipelines(conn)
                 if x["name"] == "Verwaist"][0]
        runs.start(conn, other)
        census = pipelines_api._open_reviews(conn)
    finally:
        conn.close()
    assert [(r["pipeline_id"], r["node_id"], r["pending"]) for r in census
            if r["pipeline_id"] == p["id"]] == [(p["id"], "human", 1)]


def test_a_decision_recomputes_what_was_derived_from_the_old_one(db):     # noqa: F811
    """A person deciding differently is NEW DATA, and everything below the
    review read the old answer.

    Nothing re-derives by itself: the step keys did not move, so the scheduler
    sees settled work and leaves it. The decision route throws those rows away
    for that one item — the same act a recompute is, scoped to an item instead
    of to a step."""
    p, by_id, figs = _queued_corpus(db)
    conn = db.connect()
    try:
        # What the projection below the review published from the old answer.
        below = by_id["embed"]["step_key"]
        conn.execute(
            "INSERT INTO item_text (item_type, item_id, step_key, file_id,"
            " ordinal, text, char_count) VALUES (?,?,?,1,0,'alt',3)",
            (testing.FIGURE, figs[0], below))
        conn.execute(
            "INSERT INTO step_results (step_key, target_kind, target_id,"
            " outcome, created_at) VALUES (?,?,?,'out','x')",
            (below, testing.FIGURE, figs[0]))
        conn.commit()
    finally:
        conn.close()

    out = _decide(p["id"], "human", figure_id=figs[0], decision="corrected",
                  text="Doch eine Tabelle.")
    assert "embed" in out["recomputing"]

    conn = db.connect()
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM step_results WHERE step_key = ?"
            " AND target_id = ?", (below, figs[0])).fetchone()[0] == 0
        # And the item is out of the queue: it has a person's word on it.
        assert _review(p["id"], "human")["pending_total"] == 0
    finally:
        conn.close()


def test_a_review_step_is_work_the_machine_really_will_get_to(db):     # noqa: F811
    """What a graph still owes now INCLUDES the review step.

    It was left out while the step parked its items and waited: a queue only a
    person could empty was not work the machine would ever get to, so counting
    it put a resume button on every such run that reopened it, found nothing
    and closed again. The step decides by itself since 2026-08-28, so its
    backlog is ordinary work — and what it leaves behind, decided and unseen,
    is counted separately as a queue for a person (`_open_reviews`).
    """
    from mpa_corpus import nodes as node_types

    p, by_id, _figs = _queued_corpus(db)
    conn = db.connect()
    try:
        assert work.pending_count(conn, p, by_id["human"]) == 1
        counted = sum(
            work.pending_count(conn, p, n) for n in p["nodes"]
            if node_types.get(n["kind"]).completion != node_types.C_NONE)
        assert work.pending_total(conn, p) == counted
    finally:
        conn.close()
