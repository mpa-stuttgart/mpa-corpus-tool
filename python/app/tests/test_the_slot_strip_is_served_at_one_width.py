"""Both payloads that draw the slot strip serve it at the same reach.

The strip is drawn twice: the list payload draws the run a pipeline opens on,
and picking any other run asks `/api/pipelines/runs/view/{id}` for that
version's numbers. They asked the scheduler for different windows — the list
for twelve hours, the view for the default hour — so choosing a run silently
shortened the strip to a twelfth of its reach, left the axis (which still came
from the list) claiming twelve, and took the "all" button with it, because that
button only appears once a bar reaches past the hour.

Named once (`SLOT_WINDOW_S`) and asserted here, because two constants that must
agree are two constants that will not.
"""
from __future__ import annotations

import time

import pytest

from backend.api.routes import pipelines as pipelines_api
from mpa_corpus import graph as pipelines, runs
from mpa_corpus import scheduler as analysis_worker
from mpa_corpus.testing import demo_graph as _graph

#: Older than the hour the view used to answer with, well inside the reach both
#: are supposed to have.
AGE_S = 5 * 3600


@pytest.fixture
def one_old_slot(db, monkeypatch):                               # noqa: F811
    """A run with a single finished slice five hours back."""
    conn = db.connect()
    nodes, edges = _graph()
    pipeline = pipelines.create(conn, "Streifen", nodes, edges)
    run = runs.start(conn, pipeline)
    analysis_worker.forget_slots()      # module state: start from a clean strip
    now = time.time()
    analysis_worker._record_slot({
        "pipeline_id": pipeline["id"], "run_id": run["id"],
        "node_id": "describe", "label": "describe",
        "kind": "vision.describe", "model": "m", "warm": True,
        "items": 32, "done": 32, "error": False,
        "started_at": now - AGE_S,
        "finished_at": now - AGE_S + 60, "dur_s": 60.0})
    # The view route is signed-in like the list; what is under test is the
    # window it asks for, not who may ask.
    pipelines_api._run_view_cache.clear()
    try:
        yield conn, pipeline, run
    finally:
        analysis_worker.forget_slots()
        pipelines_api._run_view_cache.clear()
        conn.close()


def test_the_slot_strip_is_served_at_one_width(one_old_slot, monkeypatch):
    """Since 2026-12-18 neither payload carries the strip: it asks its own
    route, so there is one reach to get right instead of two."""
    conn, pipeline, run = one_old_slot
    # The guard is tested through the app elsewhere; the strip is the question.
    monkeypatch.setattr(pipelines_api, "require_machine", lambda *a, **k: None)

    listed = next(p for p in pipelines_api._runs_payload(
        conn, now=0.0, focus=pipeline["id"])["pipelines"] if p["name"] == "Streifen")
    view = pipelines_api.api_run_view(run["id"], None, lang="de")
    assert "slots" not in listed and "slots" not in view, \
        "the poll does not carry the history"

    strip = pipelines_api.api_run_slots(run["id"], None)
    assert [s["node_id"] for s in strip["slots"]] == ["describe"]
    assert strip["slots"][0]["started_ago_s"] == pytest.approx(AGE_S, abs=5)
    assert strip["span_s"] == pytest.approx(AGE_S, abs=5)

    hour = pipelines_api.api_run_slots(run["id"], None, window_s=3600)
    assert hour["slots"] == [], "a window shorter than the slot's age leaves it out"
    assert hour["span_s"] == pytest.approx(AGE_S, abs=5), \
        "but still says how far back there is more"


def test_a_step_gets_its_own_slices_as_they_ran(one_old_slot, monkeypatch):
    conn, pipeline, run = one_old_slot
    monkeypatch.setattr(pipelines_api, "require_machine", lambda *a, **k: None)
    own = pipelines_api.api_run_slots(run["id"], None, node="describe")
    assert [(s["node_id"], s["items"]) for s in own["slots"]] == [("describe", 32)]
    assert pipelines_api.api_run_slots(run["id"], None, node="other")["slots"] == []


def test_slots_closer_than_a_bucket_are_one_bar():
    slot = {"node_id": "a", "label": "a", "items": 10, "done": 10,
            "error": False, "slices": 1}
    slots = [{**slot, "started_ago_s": 100.0, "dur_s": 10.0},     # 100 → 90
             {**slot, "started_ago_s": 89.0, "dur_s": 9.0},       # 89 → 80, 1 s gap
             {**slot, "started_ago_s": 50.0, "dur_s": 10.0}]      # 50 → 40, 30 s gap
    bars = pipelines_api.binned_slots(slots, bucket_s=5.0)
    assert [(b["started_ago_s"], b["dur_s"], b["items"], b["slices"])
            for b in bars] == [(100.0, 20.0, 20, 2), (50.0, 10.0, 10, 1)]


def test_a_failed_slot_stays_a_bar_of_its_own_and_is_drawn_on_top():
    ok = {"node_id": "a", "label": "a", "items": 1, "done": 1, "slices": 1,
          "dur_s": 10.0}
    bars = pipelines_api.binned_slots(
        [{**ok, "error": True, "started_ago_s": 95.0},
         {**ok, "error": False, "started_ago_s": 100.0},
         {**ok, "error": False, "started_ago_s": 88.0}], bucket_s=60.0)
    assert [b["error"] for b in bars] == [False, True]
    assert bars[0]["slices"] == 2


def test_overlapping_slices_of_one_step_are_one_bar():
    slot = {"node_id": "a", "label": "a", "items": 4, "done": 4,
            "error": False, "slices": 1}
    bars = pipelines_api.binned_slots(
        [{**slot, "started_ago_s": 100.0, "dur_s": 50.0},
         {**slot, "started_ago_s": 90.0, "dur_s": 80.0}], bucket_s=0.1)
    assert [(b["started_ago_s"], b["dur_s"]) for b in bars] == [(100.0, 90.0)]


def test_the_strip_is_served_as_far_as_the_scheduler_remembers():
    """A wider window than the memory draws an axis nothing can fill; a
    narrower one throws away hours the scheduler kept."""
    assert pipelines_api.SLOT_WINDOW_S == analysis_worker.SLOT_HISTORY_S
