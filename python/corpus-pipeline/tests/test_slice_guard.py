"""The failure policy of the model loops (runner._SliceGuard).

Learned from the qwen3.6 restart livelock: one transient 500 aborted a
20-minute slice whose single commit then lost everything, and the scheduler
picked the same step again — no progress, forever. The guard makes progress
per-item durable, gives each item a bounded attempt budget, and still backs
off from a model that answers nothing at all.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import graph as pipelines, testing
from mpa_corpus import runner, work
from mpa_corpus.testing import demo_graph as _graph


def _ctx(conn, max_attempts: int = 3) -> runner.Ctx:
    node = {"node_id": "describe", "kind": "vision.describe",
            "params": {"model": "m", "max_attempts": max_attempts},
            "step_key": "sg-test-key"}
    return runner.Ctx(conn, {"nodes": [node], "edges": []}, node)


def _rows(conn, key: str = "sg-test-key"):
    return conn.execute(
        "SELECT target_id, outcome, detail FROM step_results WHERE"
        " step_key = ? ORDER BY target_id", (key,)).fetchall()


def test_failures_before_any_success_charge_nothing_and_then_raise(db):     # noqa: F811
    conn = db.connect()
    guard = runner._SliceGuard(_ctx(conn), "figure")
    guard.failed(1, RuntimeError("500"))
    guard.failed(2, RuntimeError("500"))
    # The model's fault, not the items': the ceiling is untouched, so a
    # restarting GPU cannot walk a corpus of good items to `max_attempts`.
    assert [json.loads(r["detail"])["attempts"] for r in _rows(conn)] == [0, 0]
    with pytest.raises(RuntimeError):
        guard.failed(3, RuntimeError("500"))
    conn.close()


def test_a_failure_nobody_is_charged_for_is_still_written_down(db):     # noqa: F811
    """Not charged is not unrecorded, and for a long time it was both.

    Two things went missing with the row. The MESSAGE: an item that keeps
    stumbling here said nothing about why anywhere, so the runs page had a
    count and no sentence. And its PLACE IN THE QUEUE: `work.next_items` sends
    a stumbler to the back and reads that off this row, so with no row the
    newest item stayed newest — it led every slice, failed first, was never
    charged for exactly that reason, and came back at the head next time. The
    ordering could not reach the one item it was written for."""
    conn = db.connect()
    guard = runner._SliceGuard(_ctx(conn), "figure")

    guard.failed(1, RuntimeError("HTTP 500 from the reader"))

    (row,) = _rows(conn)
    assert row["outcome"] == "attempt"       # pending, not given up on
    detail = json.loads(row["detail"])
    assert detail["attempts"] == 0           # …and not counted
    assert "HTTP 500" in detail["error"]
    conn.close()


def test_a_note_never_spends_the_budget(db):     # noqa: F811
    """The distinction the guard exists to draw, at its sharpest: an outage
    long enough to stumble over an item ten times must leave it with its whole
    attempt budget for the day the model comes back."""
    conn = db.connect()
    ctx = _ctx(conn, max_attempts=2)
    guard = runner._SliceGuard(ctx, "figure")
    for _ in range(10):
        guard.note(9, RuntimeError("connection refused"))
    assert _rows(conn)[0]["outcome"] == "attempt"

    guard.ok()                        # the model demonstrably answers again
    guard.failed(9, RuntimeError("boom"))

    (row,) = _rows(conn)
    assert row["outcome"] == "attempt"
    assert json.loads(row["detail"])["attempts"] == 1
    conn.close()


def test_an_item_the_corpus_gave_up_on_is_not_resurrected(db):     # noqa: F811
    """`Ctx.record` is an INSERT OR REPLACE, so a note over a final `error`
    would put a settled item back in the queue — quietly, and with its attempt
    count reset. It cannot happen through the scheduler (a settled item is not
    handed to the step again) and it must not happen at all."""
    conn = db.connect()
    ctx = _ctx(conn, max_attempts=1)
    guard = runner._SliceGuard(ctx, "figure")
    guard.ok()
    guard.failed(5, RuntimeError("boom"))
    assert _rows(conn)[0]["outcome"] == "error"

    runner._SliceGuard(ctx, "figure").note(5, RuntimeError("again"))

    assert _rows(conn)[0]["outcome"] == "error"
    conn.close()


def test_attempts_accumulate_and_flip_to_final_error(db):     # noqa: F811
    conn = db.connect()
    ctx = _ctx(conn, max_attempts=2)
    guard = runner._SliceGuard(ctx, "figure")
    guard.ok()                        # the model demonstrably answers

    guard.failed(7, RuntimeError("boom"))
    (row,) = _rows(conn)
    assert row["outcome"] == "attempt"
    assert json.loads(row["detail"])["attempts"] == 1

    guard.failed(7, RuntimeError("boom"))
    (row,) = _rows(conn)
    assert row["outcome"] == "error"  # budget spent — final, fires the port
    assert json.loads(row["detail"])["attempts"] == 2
    conn.close()


def test_a_success_resets_the_dead_streak(db):     # noqa: F811
    conn = db.connect()
    guard = runner._SliceGuard(_ctx(conn), "figure")
    guard.failed(1, RuntimeError("500"))
    guard.failed(2, RuntimeError("500"))
    guard.ok()
    # After an answer the same failures are item charges, not a dead model.
    guard.failed(4, RuntimeError("500"))
    charged = {r["target_id"]: json.loads(r["detail"])["attempts"]
               for r in _rows(conn)}
    assert charged == {1: 0, 2: 0, 4: 1}
    assert {r["outcome"] for r in _rows(conn)} == {"attempt"}
    conn.close()


def test_pending_excludes_final_errors_but_not_attempts(db):     # noqa: F811
    """The SQL side of the budget: a final 'error' row takes the item out of
    pending, a transient 'attempt' row leaves it in. So does an 'unseen' row,
    a picture no vision model accepts (`test_a_sliver_is_not_shown_to_a_model`)."""
    nodes, edges = _graph()
    conn = db.connect()
    p = pipelines.create(conn, "Budget", nodes, edges)
    describe = next(n for n in p["nodes"] if n["node_id"] == "describe")
    sql, params = work.pending_sql(p, describe)
    assert "f.outcome IN ('error', 'unseen')" in sql
    assert params.count(describe["step_key"]) == 2
    conn.close()


def test_describe_slice_survives_one_failing_item(db, monkeypatch):     # noqa: F811
    """One flaky item no longer kills the slice: the others are saved and
    committed, the failure is charged to the item."""

    from mpa_corpus import content, runtime, visuals
    from mpa_corpus.executors import describe as figures

    monkeypatch.setattr(runtime, "get_blobs", lambda: None)
    # filename/place as `visuals.load` reads them: the executor announces the
    # item it is working on, and a real crop always carries its document.
    rows = [visuals.Visual(type=testing.FIGURE, id=i, file_id=1,
                           filename="MPA_903_4711.pdf", kind="figure",
                           parent_id=i, parent_type=content.PAGE, place=f"S. {i}")
            for i in (1, 2, 3)]
    monkeypatch.setattr(runner, "_visuals", lambda ctx, ids: rows)
    monkeypatch.setattr(runner, "_png", lambda ctx, item: b"png")
    monkeypatch.setattr(runner, "_context_for", lambda ctx, item: "")
    saved: dict[int, str] = {}
    monkeypatch.setattr(
        runner, "_save_description",
        lambda ctx, item, role, text, ms=None, **kw: saved.update(
            {item.id: text}))

    def flaky(png, kind, model, **kw):
        if flaky.calls == 1:
            flaky.calls += 1
            raise RuntimeError("HTTP 500")
        flaky.calls += 1
        return "beschrieben"
    flaky.calls = 0
    monkeypatch.setattr(figures, "describe", flaky)

    conn = db.connect()
    out = runner._run_describe(_ctx(conn), [1, 2, 3])
    assert out == {1: "out", 3: "out"}
    assert set(saved) == {1, 3}
    (row,) = _rows(conn)
    assert row["target_id"] == 2 and row["outcome"] == "attempt"
    conn.close()


def test_a_success_clears_the_items_own_attempt_row(db):     # noqa: F811
    """The stumble counter has done its job the moment the item is through.
    Left behind it makes every later count read a finished item as trouble —
    which is exactly what happened on the live index after a short outage of
    the model."""
    conn = db.connect()
    ctx = _ctx(conn)
    guard = runner._SliceGuard(ctx, "figure")
    guard.ok()                        # the model demonstrably answers
    guard.failed(42, RuntimeError("500"))
    assert [r["outcome"] for r in _rows(conn)] == ["attempt"]

    guard.ok(42)                      # ... and this time the item got through
    assert _rows(conn) == []

    # Another item's row is none of its business.
    guard.failed(43, RuntimeError("500"))
    guard.ok(42)
    assert [r["target_id"] for r in _rows(conn)] == [43]
    conn.close()
