"""The slot strip remembers twelve hours, not five hundred slices.

It kept the last 500 finished slices. With twelve planner slots that is ten
minutes, so a strip that offered to zoom out to twelve hours showed the last
ten and an empty axis to the left of them. Held by time now: the last quarter
hour slice by slice, everything older folded into one span per run of a step.
"""
from __future__ import annotations

import time

import pytest

from mpa_corpus import scheduler


@pytest.fixture(autouse=True)
def clean_strip():
    scheduler.forget_slots()
    yield
    scheduler.forget_slots()


def _slice(node: str, start: float, dur: float, *, run: int = 1,
           error: bool = False, items: int = 8) -> None:
    scheduler._record_slot({
        "pipeline_id": 1, "run_id": run, "node_id": node, "label": node,
        "kind": "vision.describe", "model": "m", "warm": True,
        "items": items, "done": 0 if error else items, "error": error,
        "started_at": start, "finished_at": start + dur, "dur_s": dur})


def _served(window_s: float = scheduler.SLOT_HISTORY_S) -> list[dict]:
    return sorted(scheduler.batching(window_s=window_s)["slots"],
                  key=lambda s: -s["started_ago_s"])


def test_six_busy_hours_are_still_there_and_cost_one_span():
    now = time.time()
    begin = now - 6 * 3600
    t, recorded = begin, 0
    while t < now - 60:                      # ~2 000 slices, end to end
        _slice("describe", t, 10.0)
        t += 10.5
        recorded += 1
    served = _served()
    old = [s for s in served if s["slices"] > 1]
    recent = [s for s in served if s["slices"] == 1]

    assert len(old) == 1, "a step that never let go of its slot is one span"
    assert old[0]["started_ago_s"] == pytest.approx(6 * 3600, abs=5)
    # Every slice is counted once, in the span or as itself.
    assert sum(s["slices"] for s in served) == recorded
    assert sum(s["done"] for s in served) == 8 * recorded
    # The close zoom still draws each slice of the last quarter hour.
    assert all(s["started_ago_s"] <= scheduler.SLOT_DETAIL_S + 15 for s in recent)
    assert len(recent) >= scheduler.SLOT_DETAIL_S // 10.5 - 8


def test_a_gap_a_failure_and_another_step_each_end_a_span():
    now = time.time()
    t = now - 3 * 3600
    for _ in range(3):
        _slice("describe", t, 10.0)
        t += 10.5
    t += scheduler.SPAN_GAP_S * 4                   # the step lost its slot
    for _ in range(3):
        _slice("describe", t, 10.0)
        t += 10.5
    _slice("describe", t, 2.0, error=True)          # it threw
    t += 2.5
    for _ in range(3):
        _slice("describe", t, 10.0)
        _slice("embed", t, 10.0)                    # its own lane
        t += 10.5
    _slice("describe", t, 10.0, run=2)              # another run's lane

    describe = [s for s in _served() if s["node_id"] == "describe"
                and s["run_id"] == 1]
    assert [(s["slices"], s["error"]) for s in describe] == \
        [(3, False), (3, False), (1, True), (3, False)]
    [embed] = [s for s in _served() if s["node_id"] == "embed"]
    assert embed["slices"] == 3
    assert [s["slices"] for s in _served() if s["run_id"] == 2] == [1]


def test_what_is_older_than_the_history_is_gone():
    now = time.time()
    _slice("describe", now - scheduler.SLOT_HISTORY_S - 600, 10.0)
    _slice("describe", now - 3600, 10.0)
    assert [round(s["started_ago_s"] / 3600) for s in _served()] == [1]
