"""The overnight worker: full engine contract, pauses answered, budget kept.

The engine is faked here — what these tests pin down is the worker's half of
the bargain: it passes the item's model/data state/filters/thinking to the
SAME entry point the live chat uses, it stores the full result, it answers a clarifying
question once and then forces the answer, it turns a budget overrun into the live "answer now" mechanic, and a failure retries once
before it is final.
"""
from __future__ import annotations

import pytest

from backend.data import evals
from backend.i18n import t
from backend.services import agentgraph, eval_worker

QUESTIONS = [
    {"question": "Welche Berichte zum Reibschweißen von Kupfer gibt es?",
     "ground_truth": None},
    {"question": "Wie wurde die Härteprüfung dokumentiert?",
     "ground_truth": None},
]
ADMIN = {"id": "u-admin", "username": "pruefer"}


@pytest.fixture(autouse=True)
def _worker_not_stopping():
    """A TestClient shutdown in ANY earlier test file sets the worker's stop
    event (production semantics); the direct `_pass()` calls here need it
    cleared, or every consume raises _WorkerStopping — an ordering hazard,
    not a behaviour under test."""
    eval_worker._stop.clear()
    yield


def _make_run(conn, questions=QUESTIONS, judge=None, **options):
    catalog = evals.create_catalog(conn, "Katalog", "fragen.csv",
                                   questions, ADMIN)
    return evals.create_run(
        conn, catalog["id"], "Nachtlauf",
        [{"label": "qwen3:32b · Standard", "model": "qwen3:32b",
          "config_id": None, "config_name": "Standard", "think": True}],
        judge, {"lang": "de", **options}, ADMIN)


def _phases(question: str):
    yield {"type": "session", "session_id": "t"}
    yield {"type": "phase", "node": "llm", "status": "active", "round": 0}
    yield {"type": "phase", "node": "tool", "status": "active",
           "tool": "search", "args": question[:20],
           "raw_args": {"query": question[:20]}, "round": 0}
    yield {"type": "phase", "node": "tool", "status": "done", "tool": "search",
           "count": 5, "duration_s": 1.2,
           "results": [{"no": 1, "file": "9012345.pdf", "page": 3,
                        "snippet": "x" * 400}]}
    yield {"type": "phase", "node": "llm", "status": "done", "round": 0,
           "duration_s": 30.0, "count": 1}


def _result(status="done", answer="Antwort [Quelle 1]", **extra):
    return {"type": "result", "status": status, "answer": answer,
            "sources": [{"no": 1, "file": "9012345.pdf", "page": 3}],
            "thread_id": "t", **extra}


def _drain(max_passes=20):
    """Run scheduling decisions until the worker reports idle."""
    for _ in range(max_passes):
        if not eval_worker._pass():
            return


def test_worker_answers_items_through_the_live_engine_contract(
        db, monkeypatch):     # noqa: F811
    conn = db.connect()
    run = _make_run(conn)
    calls = []

    def fake_run(question, **kw):
        calls.append({"question": question, **kw})
        yield from _phases(question)
        yield _result()

    monkeypatch.setattr(agentgraph, "run_turn_events", fake_run)
    _drain()

    assert len(calls) == 2
    first = calls[0]
    assert first["model"] == "qwen3:32b"
    assert first["config_id"] is None
    assert first["think"] is True
    assert first["lang"] == "de"
    assert "user" not in first                 # reads as nobody in particular
    assert first["thread_id"].startswith(f"eval-{run['id']}-")

    done = evals.get_run(conn, run["id"])
    assert done["status"] == "done"
    assert done["items"]["done"] == 2
    item = evals.get_item(
        conn, conn.execute("SELECT id FROM eval_items LIMIT 1").fetchone()["id"])
    assert item["answer"] == "Antwort [Quelle 1]"
    import json
    steps = json.loads(item["steps"])
    assert steps[0]["tool"] == "search" and steps[0]["count"] == 5
    assert len(steps[0]["results"][0]["snippet"]) <= 240
    stats = json.loads(item["stats"])
    assert stats["rounds"] == 1
    conn.close()


def test_a_clarifying_question_gets_the_instruction_then_the_answer(
        db, monkeypatch):     # noqa: F811
    conn = db.connect()
    run = _make_run(conn, questions=QUESTIONS[:1])
    resumes = []

    def fake_run(question, **kw):
        yield from _phases(question)
        yield _result(status="followup", answer="",
                      question="Meinen Sie Kupfer oder Kupferlegierungen?")

    def fake_resume(thread_id, answer, **kw):
        resumes.append({"thread_id": thread_id, "answer": answer, **kw})
        yield _result()

    monkeypatch.setattr(agentgraph, "run_turn_events", fake_run)
    monkeypatch.setattr(agentgraph, "resume_turn_events", fake_resume)
    _drain()

    assert len(resumes) == 1
    assert resumes[0]["answer"] == t("eval.batch_no_followup", "de")
    assert evals.get_run(conn, run["id"])["items"]["done"] == 1
    conn.close()


def test_a_second_clarifying_question_forces_the_final_answer(
        db, monkeypatch):     # noqa: F811
    conn = db.connect()
    run = _make_run(conn, questions=QUESTIONS[:1])
    resumes = []

    def fake_run(question, **kw):
        yield _result(status="followup", answer="", question="Rückfrage 1")

    def fake_resume(thread_id, answer, finalize=False, **kw):
        resumes.append({"answer": answer, "finalize": finalize})
        if finalize:
            yield _result(answer="Zwischenstand als Antwort")
        else:
            yield _result(status="followup", answer="", question="Rückfrage 2")

    monkeypatch.setattr(agentgraph, "run_turn_events", fake_run)
    monkeypatch.setattr(agentgraph, "resume_turn_events", fake_resume)
    _drain()

    assert [r["finalize"] for r in resumes] == [False, True]
    item_row = conn.execute("SELECT answer, stats FROM eval_items").fetchone()
    assert item_row["answer"] == "Zwischenstand als Antwort"
    assert evals.get_run(conn, run["id"])["status"] == "done"
    conn.close()


def test_a_budget_overrun_ends_like_the_answer_now_button(
        db, monkeypatch):     # noqa: F811
    conn = db.connect()
    _make_run(conn, questions=QUESTIONS[:1], item_budget_s=120)

    clock = {"now": 1000.0}
    monkeypatch.setattr(eval_worker.time, "time", lambda: clock["now"])
    finalizes = []

    def fake_run(question, **kw):
        yield from _phases(question)
        clock["now"] += 500          # past the 120s budget, no result yet
        yield {"type": "phase", "node": "llm", "status": "active", "round": 1}

    def fake_resume(thread_id, answer, finalize=False, **kw):
        finalizes.append(finalize)
        yield _result(answer="Antwort aus dem Zwischenstand")

    monkeypatch.setattr(agentgraph, "run_turn_events", fake_run)
    monkeypatch.setattr(agentgraph, "resume_turn_events", fake_resume)
    _drain()

    assert finalizes == [True]
    import json
    row = conn.execute("SELECT answer, stats FROM eval_items").fetchone()
    assert row["answer"] == "Antwort aus dem Zwischenstand"
    assert json.loads(row["stats"])["finalized"] is True
    conn.close()


def test_failures_retry_once_then_settle_as_final_error(
        db, monkeypatch):     # noqa: F811
    conn = db.connect()
    run = _make_run(conn, questions=QUESTIONS[:1])

    def fake_run(question, **kw):
        raise RuntimeError("Modell-Dienst nicht erreichbar")
        yield   # pragma: no cover

    monkeypatch.setattr(agentgraph, "run_turn_events", fake_run)
    _drain()

    done = evals.get_run(conn, run["id"])
    assert done["status"] == "done"          # the run closes over the error
    assert done["items"]["error"] == 1
    item = conn.execute("SELECT attempts, error FROM eval_items").fetchone()
    assert item["attempts"] == 2
    assert "Modell-Dienst" in item["error"]
    conn.close()


def test_the_startup_pass_releases_stale_state(db):     # noqa: F811
    conn = db.connect()
    run = _make_run(conn, questions=QUESTIONS[:1], judge="qwen3:32b")
    evals.claim_item(conn, run["id"])
    evals.set_judge_state(conn, run["id"], "running")
    conn.close()

    eval_worker._startup()

    conn = db.connect()
    fresh = evals.get_run(conn, run["id"])
    assert fresh["items"]["pending"] == 1
    assert fresh["judge_state"] == "pending"
    conn.close()


def test_the_judge_runs_after_the_items_and_stores_verdicts(
        db, monkeypatch):     # noqa: F811
    conn = db.connect()
    run = _make_run(
        conn, questions=[{"question": "Welche Berichte zu Kupfer gibt es?",
                          "ground_truth": "Bericht 9012345."}],
        judge="qwen3:32b")

    def fake_run(question, **kw):
        yield _result(answer="Es gibt den Bericht 9012345. [Quelle 1]")

    monkeypatch.setattr(agentgraph, "run_turn_events", fake_run)
    monkeypatch.setattr(
        eval_worker.eval_judge, "judge_run",
        lambda conn_, run_id, model, lang, **kw: [
            {"question_id": conn_.execute(
                "SELECT id FROM eval_questions").fetchone()["id"],
             "item_id": conn_.execute(
                "SELECT id FROM eval_items").fetchone()["id"],
             "kind": "gt", "verdict": "richtig", "score": 95.0,
             "rationale": "trifft das Soll"}])
    _drain()

    fresh = evals.get_run(conn, run["id"])
    assert fresh["status"] == "done"
    assert fresh["judge_state"] == "done"
    res = evals.results(conn, run["id"])
    assert res["configs"][0]["gt"]["richtig"] == 1
    conn.close()


def test_a_broken_judge_marks_the_state_not_the_run(
        db, monkeypatch):     # noqa: F811
    conn = db.connect()
    run = _make_run(conn, questions=QUESTIONS[:1], judge="qwen3:32b")

    def fake_run(question, **kw):
        yield _result()

    def broken_judge(conn_, run_id, model, lang, **kw):
        raise RuntimeError("judge produced no usable verdict")

    monkeypatch.setattr(agentgraph, "run_turn_events", fake_run)
    monkeypatch.setattr(eval_worker.eval_judge, "judge_run", broken_judge)
    _drain()

    fresh = evals.get_run(conn, run["id"])
    assert fresh["status"] == "done"
    assert fresh["judge_state"] == "error"
    assert "usable verdict" in fresh["judge_error"]
    conn.close()
