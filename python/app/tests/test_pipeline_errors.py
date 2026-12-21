"""Failed items: readable, locatable, and reversible.

An item that spends its attempt budget carries a final `error` row and
work.pending_sql stops offering it — right, because a poison item must not be
retried forever, and a dead end, because the usual cause is a model that was
down for ten minutes. These two endpoints are the way out: see what failed and
where it lives in the corpus, then put it back into the queue.
"""
from __future__ import annotations

import json
import time

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.api.routes import pipelines as pipelines_api
from mpa_corpus import graph as pipelines
from mpa_corpus import testing
from mpa_corpus import work
from mpa_corpus.testing import demo_graph as _graph


class _Req:
    """Stand-in request — the guards are stubbed out around the calls below and
    tested through the app at the end of this file."""
    headers: dict = {}
    cookies: dict = {}


def _unguarded(fn, *args):
    """Call an endpoint with whatever guard it still has neutralised.

    Which is `require_machine`: reading what a run did and changing it are both
    admin. The signature is still asked, for the few routes that take no
    request."""
    import inspect

    import backend.api.routes.pipelines as mod
    admin = mod.require_machine
    mod.require_machine = lambda *a, **k: None
    try:
        if "request" in inspect.signature(fn).parameters:
            return fn(*args, _Req())
        return fn(*args)
    finally:
        mod.require_machine = admin


def _errors(pipeline_id: int, node_id: str) -> dict:
    return _unguarded(pipelines_api.api_step_errors, pipeline_id, node_id)


def _problems(pipeline_id: int) -> dict:
    return _unguarded(pipelines_api.api_problem_documents, pipeline_id)


def _retry(pipeline_id: int, node_id: str, **kw) -> dict:
    body = pipelines_api.StepRetryRequest(**kw)
    return _unguarded(pipelines_api.api_step_retry, pipeline_id, node_id, body)


def _corpus(conn, detect_key: str) -> list[int]:
    """One report, one page, two figures — enough for the handles the error list
    has to resolve. The crops carry the DETECTION step's key, or the figure
    step would not see them at all (figures are themselves step-keyed)."""
    conn.execute(
        "INSERT INTO projects (id, name, primary_file_id, created_at,"
        " updated_at) VALUES (1, 'MPA_903_4711.pdf', 1,"
        " '2026-08-21T00:00:00Z', '2026-08-21T00:00:00Z')")
    conn.execute(
        "INSERT INTO files (id, project_id, name, path_in_project,"
        " content_type, storage_plugin, storage_ref, filename, mpa_no,"
        " doc_type, parts, part_type) VALUES (1, 1,"
        " 'MPA_903_4711.pdf',"
        " 'MPA_903_4711.pdf', 'application/pdf', 'builtin',"
        " 'MPA_903_4711.pdf', 'MPA_903_4711.pdf', '903 4711', 'Bericht',"
        " 12, 'mpa/page')")
    testing.seed_part(conn, 10, 1, ordinal=6, locator={"page_no": 7},
                      text="Seite sieben")
    ids = []
    for fig_id, index in ((100, 0), (101, 1)):
        testing.seed_figure(conn, fig_id, 10, detect_key, index=index)
        ids.append(fig_id)
    conn.commit()
    return ids


def _fail(conn, step_key: str, target_id: int, message: str,
          attempts: int = 3, outcome: str = "error") -> None:
    conn.execute(
        "INSERT INTO step_results (step_key, target_kind, target_id, outcome,"
        " detail, created_at) VALUES (?, ?, ?, ?, ?,"
        " '2026-08-15T04:00:00')",
        (step_key, testing.FIGURE, target_id, outcome,
         json.dumps({"attempts": attempts, "error": message})))
    conn.commit()


def _describe(conn, name: str = "Fehler"):
    """The pipeline plus its description step and the key its crops carry."""
    nodes, edges = _graph()
    p = pipelines.create(conn, name, nodes, edges)
    by_id = {n["node_id"]: n for n in p["nodes"]}
    return p, by_id["describe"], by_id["detect"]["step_key"]


def test_group_key_collapses_the_numbers_in_a_message():
    """Sixty identical outages must read as one finding, not as sixty — and the
    item id inside the message must not split them."""
    assert (pipelines_api._error_group("HTTP 500 bei Abbildung 4711")
            == pipelines_api._error_group("HTTP 500 bei Abbildung 4712"))
    assert (pipelines_api._error_group("leere Antwort")
            != pipelines_api._error_group("HTTP 500"))


def test_error_list_groups_and_locates_every_item(db):     # noqa: F811
    """A failed item the user cannot find in a report is a number, not a
    finding: file, page and the figure's own id travel with it."""
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)
    _fail(conn, node["step_key"], figs[0], "HTTP 500 bei Abbildung 100")
    _fail(conn, node["step_key"], figs[1], "HTTP 500 bei Abbildung 101")
    conn.close()

    out = _errors(p["id"], "describe")
    assert out["total"] == 2
    assert out["sampled"] is False
    assert [g["count"] for g in out["groups"]] == [2]      # one outage
    item = next(i for i in out["items"] if i["target_id"] == figs[0])
    assert item["filename"] == "MPA_903_4711.pdf"
    assert item["place"] == "S. 7"
    assert item["figure_id"] == figs[0]
    assert item["attempts"] == 3
    assert item["error"].startswith("HTTP 500")


def test_error_list_refuses_an_unknown_step(db):     # noqa: F811
    conn = db.connect()
    p, _, _ = _describe(conn)
    conn.close()
    with pytest.raises(HTTPException) as exc:
        _errors(p["id"], "gibtsnicht")
    assert exc.value.status_code == 404


def test_retry_makes_the_item_pending_again(db):     # noqa: F811
    """The whole point: deleting the error row IS the retry — the item is open
    again by the same derivation the scheduler uses, and the attempt budget
    starts over with the row that counted it."""
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)
    _fail(conn, node["step_key"], figs[0], "HTTP 500")
    _fail(conn, node["step_key"], figs[1], "HTTP 500")
    before = work.pending_count(conn, p, node)
    conn.close()

    assert _retry(p["id"], "describe", target_ids=[figs[0]])["retried"] == 1

    conn = db.connect()
    assert work.pending_count(conn, p, node) == before + 1
    left = conn.execute(
        "SELECT target_id FROM step_results WHERE step_key = ?"
        " AND outcome = 'error'", (node["step_key"],)).fetchall()
    assert [r["target_id"] for r in left] == [figs[1]]
    conn.close()


def test_retry_everything_clears_the_step(db):     # noqa: F811
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)
    for fig in figs:
        _fail(conn, node["step_key"], fig, "HTTP 500")
    conn.close()

    assert _retry(p["id"], "describe", everything=True)["retried"] == 2

    conn = db.connect()
    assert conn.execute(
        "SELECT COUNT(*) FROM step_results WHERE step_key = ? AND outcome ="
        " 'error'", (node["step_key"],)).fetchone()[0] == 0
    conn.close()


def test_retry_by_group_takes_the_whole_outage(db):     # noqa: F811
    """One press for "the model was down", without listing sixty ids — and the
    item that failed for its own reason stays failed."""
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)
    _fail(conn, node["step_key"], figs[0], "HTTP 500 bei Abbildung 100")
    _fail(conn, node["step_key"], figs[1], "Bild nicht lesbar")
    conn.close()

    group = pipelines_api._error_group("HTTP 500 bei Abbildung 100")
    assert _retry(p["id"], "describe", group=group)["retried"] == 1

    conn = db.connect()
    left = conn.execute(
        "SELECT target_id FROM step_results WHERE step_key = ? AND outcome ="
        " 'error'", (node["step_key"],)).fetchall()
    assert [r["target_id"] for r in left] == [figs[1]]
    conn.close()


def test_retry_needs_something_to_retry(db):     # noqa: F811
    conn = db.connect()
    p, _, _ = _describe(conn)
    conn.close()
    with pytest.raises(HTTPException) as exc:
        _retry(p["id"], "describe", target_ids=[])
    assert exc.value.status_code == 400


def test_retry_refuses_an_unknown_pipeline_instead_of_hitting_the_primary(db):     # noqa: F811
    """get_pipeline answers an unknown id with the PRIMARY pipeline — fine for a
    stale editor session, unacceptable for a delete."""
    with pytest.raises(HTTPException) as exc:
        _retry(9999, "describe", everything=True)
    assert exc.value.status_code == 404


@pytest.fixture()
def client(db):     # noqa: F811
    from backend.api import app
    with TestClient(app) as c:
        yield c


def test_the_error_list_is_admin_only(client):
    """What a step gave up on is the machine, not the corpus — refused before
    the route looks for the pipeline at all."""
    assert client.get("/api/pipelines/1/steps/describe/errors").status_code == 401


def test_retry_requires_admin(client):
    res = client.post("/api/admin/pipelines/1/steps/describe/retry",
                      json={"everything": True})
    assert res.status_code == 401


def test_items_still_in_their_budget_are_shown_but_not_final(db):     # noqa: F811
    """An `attempt` row is the same trouble one stage earlier: the item stumbled
    and is STILL pending. It is the only warning there is before the budget runs
    out, so it shows — in its own list, not among the final failures."""
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)
    _fail(conn, node["step_key"], figs[0], "HTTP 500", attempts=1,
          outcome="attempt")
    _fail(conn, node["step_key"], figs[1], "HTTP 500")
    pending_before = work.pending_count(conn, p, node)
    conn.close()

    out = _errors(p["id"], "describe")
    assert out["total"] == 1 and out["retrying_total"] == 1
    assert [i["target_id"] for i in out["items"]] == [figs[1]]
    assert [i["target_id"] for i in out["retrying"]] == [figs[0]]
    assert out["retrying"][0]["attempts"] == 1
    assert out["retrying"][0]["filename"] == "MPA_903_4711.pdf"
    # The one in retry is pending; the final one is not.
    assert pending_before == 1


def test_retry_gives_a_stumbling_item_its_budget_back(db):     # noqa: F811
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)
    _fail(conn, node["step_key"], figs[0], "HTTP 500", attempts=2,
          outcome="attempt")
    conn.close()

    assert _retry(p["id"], "describe", target_ids=[figs[0]])["retried"] == 1

    conn = db.connect()
    assert conn.execute(
        "SELECT COUNT(*) FROM step_results WHERE step_key = ?",
        (node["step_key"],)).fetchone()[0] == 0
    conn.close()


def test_retry_never_deletes_a_branch_outcome(db):     # noqa: F811
    """The safety line: a branch row is how an item legitimately LEFT the step.
    Deleting one would quietly undo a classification, not retry anything."""
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)
    _fail(conn, node["step_key"], figs[0], "", outcome="schwierig")
    _fail(conn, node["step_key"], figs[1], "HTTP 500")
    conn.close()

    assert _retry(p["id"], "describe", everything=True)["retried"] == 1

    conn = db.connect()
    left = conn.execute(
        "SELECT target_id, outcome FROM step_results WHERE step_key = ?",
        (node["step_key"],)).fetchall()
    assert [(r["target_id"], r["outcome"]) for r in left] == [(figs[0], "schwierig")]
    conn.close()


def _described(conn, step_key: str, figure_id: int) -> None:
    """The item got through: its description is stored under the step."""
    testing.seed_statement(conn, figure_id, step_key, "interpret", "fertig")


def test_a_stumble_the_item_walked_off_is_history_not_a_queue(db):     # noqa: F811
    """The live lesson: a six-minute outage of the model left twelve `attempt`
    rows behind, all twelve items were described minutes later, and the page
    reported twelve items "in Wiederholung" for the next eleven hours. An
    attempt row only counts while the item is genuinely still open."""
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)
    for fig in figs:
        _fail(conn, node["step_key"], fig, "HTTP 500", attempts=1,
              outcome="attempt")
    _described(conn, node["step_key"], figs[0])   # this one got through since
    conn.close()

    out = _errors(p["id"], "describe")
    assert out["retrying_total"] == 1
    assert [i["target_id"] for i in out["retrying"]] == [figs[1]]

    conn = db.connect()
    counts = pipelines_api._failure_counts(conn, p, node)
    assert counts == {"error": 0, "attempt": 1}
    # The row is still there — nothing was deleted behind anyone's back, it
    # simply stopped being counted as trouble.
    assert conn.execute(
        "SELECT COUNT(*) FROM step_results WHERE step_key = ? AND outcome ="
        " 'attempt'", (node["step_key"],)).fetchone()[0] == 2
    conn.close()


def test_the_worker_publishes_the_document_it_is_working_on(db):     # noqa: F811
    """Maximum transparency means naming the item, not just counting it: the
    runs page has to be able to say WHICH report page is in the model — and,
    when one item takes minutes, which one it is hanging on."""
    from mpa_corpus import scheduler as analysis_worker
    from mpa_corpus import runner

    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)

    seen = []
    ctx = runner.Ctx(conn, p, node, on_item=seen.append)
    # The place travels ALREADY RENDERED, by the type that owns the address —
    # this call used to pass the bare number 7 and every surface put the word
    # "page" in front of it.
    ctx.working_on(figs[0], "MPA_903_4711.pdf", "S. 7", doc_id=1)
    # The file id travels too: naming the report is what a person reads, and
    # opening it is what the link needs — a name is not an address in a tree.
    assert seen == [{"target_id": figs[0], "doc_id": 1,
                     "filename": "MPA_903_4711.pdf", "place": "S. 7",
                     # And the TYPE, because that is what decides where a
                     # picture of it comes from. `figure_id` names the item;
                     # it named a crop and nothing else until the pages became
                     # items and a page grew a picture of its own.
                     "item_type": testing.FIGURE, "figure_id": figs[0]}]

    # Without a listener it must stay a no-op — the dry run passes none.
    runner.Ctx(conn, p, node).working_on(figs[0], "x.pdf", 1)

    # And on the worker it lands on the slice in flight, with its own clock.
    analysis_worker._set_slice({
        "seq": 1, "pipeline_id": p["id"], "node_id": "describe",
        "label": "describe", "kind": "vision.describe", "model": "m",
        "warm": True, "size": 32, "batch": 32, "item_ids": [],
        "max_attempts": 3, "started_at": time.time() - 30, "item": None})
    analysis_worker._set_item(seen[0])
    item = analysis_worker.batching()["slice"]["item"]
    assert item["filename"] == "MPA_903_4711.pdf" and item["place"] == "S. 7"
    assert 0 <= item["since_s"] < 5
    # The legacy status fields finally carry it too.
    assert analysis_worker.status()["worker"]["doc"] == "MPA_903_4711.pdf"
    analysis_worker._set_slice(None)
    conn.close()


def test_the_same_trouble_seen_from_the_document(db):     # noqa: F811
    """Per step the question is "what is failing here"; from the corpus it is
    "which reports are giving trouble". Same rows, read the other way round —
    and the item ids come along so a whole report can go back into the queue
    without a second delete path."""
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)
    _fail(conn, node["step_key"], figs[0], "HTTP 500")
    _fail(conn, node["step_key"], figs[1], "HTTP 500", attempts=1,
          outcome="attempt")
    conn.close()

    out = _problems(p["id"])
    assert out["total"] == 1 and out["sampled"] is False
    doc = out["documents"][0]
    assert doc["filename"] == "MPA_903_4711.pdf"
    assert (doc["errors"], doc["retrying"]) == (1, 1)
    step = doc["steps"][0]
    assert step["node_id"] == "describe"
    assert sorted(step["target_ids"]) == sorted(figs)
    assert doc["last_at"]


def test_the_document_view_forgets_a_stumble_that_was_walked_off(db):     # noqa: F811
    """Same rule as everywhere else: an attempt row of a finished item is not
    trouble, and a report whose only mark is one must not be listed at all."""
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)
    _fail(conn, node["step_key"], figs[0], "HTTP 500", attempts=1,
          outcome="attempt")
    _described(conn, node["step_key"], figs[0])
    conn.close()

    assert _problems(p["id"]) == {"documents": [], "total": 0, "sampled": False,
                                  "steps": []}


def test_the_trouble_stands_beside_what_the_step_finished(db):     # noqa: F811
    """33 failures under four steps read on 8040 as "all the splitting is
    failing" — the same steps had finished twelve thousand items. Each step
    with trouble says both; each report says when it last failed."""
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)
    _fail(conn, node["step_key"], figs[0], "HTTP 500")
    _described(conn, node["step_key"], figs[1])
    conn.close()

    out = _problems(p["id"])
    [step] = out["steps"]
    assert step["node_id"] == "describe"
    assert (step["errors"], step["retrying"]) == (1, 0)
    assert step["done"] is None or step["done"] >= 1
    assert step["last_at"] == out["documents"][0]["last_at"]


def test_a_failure_of_a_version_the_file_moved_past_is_history(db):     # noqa: F811
    """The file was imported again: the item that failed belongs to the old
    version, and nobody can retry or fix it now."""
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)
    _fail(conn, node["step_key"], figs[0], "HTTP 500")
    conn.execute("UPDATE files SET content_version = 2 WHERE id = 1")
    conn.commit()
    conn.close()

    assert _problems(p["id"])["total"] == 0


def test_the_document_view_ignores_a_branch_outcome(db):     # noqa: F811
    """`schwierig` is how an item LEFT the step, not a problem with it."""
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)
    _fail(conn, node["step_key"], figs[0], "", outcome="schwierig")
    conn.close()

    assert _problems(p["id"])["total"] == 0


def test_every_failed_item_says_which_project_opens_its_file(db):     # noqa: F811
    """A row that names a file can be opened in the application, where every
    type of file has its viewer — and for that the host needs the project the
    file sits in, from the step's list and from the run's trouble alike."""
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    figs = _corpus(conn, detect_key)
    _fail(conn, node["step_key"], figs[0], "HTTP 500")
    conn.close()

    item = _errors(p["id"], "describe")["items"][0]
    assert (item["doc_id"], item["project_id"]) == (1, 1)
    doc = _problems(p["id"])["documents"][0]
    assert (doc["doc_id"], doc["project_id"]) == (1, 1)


def test_a_file_without_an_import_name_is_still_named_and_openable(db):     # noqa: F811
    """A file a plugin or an agent placed has a name in the tree and no
    `filename`. Its failed row read as an unknown item with no way to open
    it — the list hid the link wherever the name was missing."""
    conn = db.connect()
    p, node, detect_key = _describe(conn)
    _corpus(conn, detect_key)
    conn.execute("UPDATE files SET filename = NULL WHERE id = 1")
    conn.commit()
    handles = pipelines_api._handles(conn, [{"target_kind": "document",
                                             "target_id": 1}])
    conn.close()
    assert handles[("document", 1)]["filename"] == "MPA_903_4711.pdf"
    assert handles[("document", 1)]["project_id"] == 1
