"""Being early is not being broken.

`work.pending` settles a report when every one of its parts has settled, and a
part settles at the step that divides or transcribes it. The text `llm.extract`
reads is published a step further along the branch (`store.item`). Between
those two moments the report is pending and there is nothing to read — a normal
minute in the life of a graph, and one the extraction step spelled out from the
beginning: "no text yet".

It spelled it as a `RuntimeError`. The slice guard counted three of those and
raised; the scheduler read the throw as a failing step and put it on the
failure ladder — 60s, 300s, 900s, half an hour, half an hour, half an hour.

Watched on the deployed instance on 2026-09-08: 26 of 32 `pdf:searchable`
slices had aborted on a Tesseract thread race, so 26 reports were never going
to have a text layer that morning, and `llm.extract` sat at the top of the
ladder retrying every thirty minutes for six hours. The OCR race is fixed where
it belongs (`mpa_pdf_plugin.ocr_seats`); this is the other half —
what the scheduler should have done with a step that had nothing to do yet.

Three things follow, and they are the three tests below: a wait holds briefly
and FLATLY, it blames nobody, and it says so by a name of its own so the runs
page can tell an operator to look one step upstream rather than at this one.

Beside them, the neighbouring case: a failure of the ENVIRONMENT does climb —
a condition that will not clear must not burn a slice a minute — but it stops
at five minutes instead of thirty, because what the long ladder buys is not
asking a model a question already answered wrongly ten times, and retrying an
unreachable plugin costs one refused connection. The price of the long wait is
paid after the condition clears, by everything downstream.
"""
from __future__ import annotations

import time

import pytest

from mpa_corpus import scheduler
from mpa_corpus.executors.remote import PluginUnreachable
from mpa_corpus.runner import NotReady


@pytest.fixture(autouse=True)
def _clean():
    scheduler._failing.clear()
    scheduler._set("worker", last_error=None)
    yield
    scheduler._failing.clear()
    scheduler._set("worker", last_error=None)


def _cand(run_id=1, node_id="meta", name="Standard"):
    return {"pipeline": {"id": run_id, "name": name},
            "run_id": run_id,
            "node": {"node_id": node_id, "kind": "llm.extract"}}


# --- a wait ------------------------------------------------------------------

def test_a_wait_does_not_climb_the_ladder():
    """The bug, in one assertion: six waits in a row, still one minute."""
    cand = _cand()
    waits = [scheduler._hold_after_failure(cand, NotReady("no text yet"))
             for _ in range(6)]
    assert waits == [scheduler.WAIT_HOLD_S] * 6
    assert scheduler.WAIT_HOLD_S < max(scheduler.STEP_BACKOFF_S)


def test_a_wait_blames_nobody():
    """The streak sets the WAIT and `blamed` sets the PLACE. A step waiting for
    its input has earned neither: put behind the healthy steps it would be
    behind the very steps it is waiting for."""
    cand = _cand()
    for _ in range(4):
        scheduler._hold_after_failure(cand, NotReady("no text yet"))
    assert scheduler._failure_streak(1, "meta") == 0
    assert scheduler._held_until(1, "meta")["streak"] == 0


def test_a_wait_says_it_is_waiting():
    cand = _cand()
    scheduler._hold_after_failure(cand, NotReady("no text yet"))
    held = scheduler._held_until(1, "meta")
    assert held["waiting"] is True
    # `transient` too, so nothing that already reads that flag starts showing
    # an operator an error for a step that is merely early.
    assert held["transient"] is True


def test_a_wait_is_not_the_steps_fault():
    assert scheduler._is_a_wait(NotReady("no text yet"))
    assert not scheduler._is_the_steps_fault(NotReady("no text yet"))
    assert not scheduler._is_a_wait(RuntimeError("HTTP Error 404"))
    assert scheduler._is_the_steps_fault(RuntimeError("HTTP Error 404"))


def test_a_wait_does_not_wipe_a_punishment_the_step_has_earned():
    """A step can be both: a bad prompt on the documents that DO have text, and
    early on the ones that do not. The failure it earned survives."""
    cand = _cand()
    scheduler._hold_after_failure(cand, RuntimeError("HTTP Error 404"))
    scheduler._hold_after_failure(cand, RuntimeError("HTTP Error 404"))
    blamed = scheduler._failure_streak(1, "meta")
    assert blamed == 2

    scheduler._hold_after_failure(cand, NotReady("no text yet"))
    assert scheduler._failure_streak(1, "meta") == blamed
    assert scheduler._held_until(1, "meta")["streak"] == 2


def test_a_wait_runs_out(monkeypatch):
    cand = _cand()
    scheduler._hold_after_failure(cand, NotReady("no text yet"))
    assert scheduler._held_until(1, "meta") is not None

    later = time.time() + scheduler.WAIT_HOLD_S + 1
    monkeypatch.setattr(scheduler.time, "time", lambda: later)
    assert scheduler._held_until(1, "meta") is None


# --- an environment failure ---------------------------------------------------

def test_an_unreachable_plugin_is_not_waited_out_for_half_an_hour():
    """The recovery cost, which is what the ceiling is about: the plugin came
    back and the branch behind it stayed down for the rest of the hold."""
    cand = _cand(node_id="ocr")
    waits = [scheduler._hold_after_failure(cand, PluginUnreachable("refused"))
             for _ in range(8)]
    assert waits == sorted(waits), "a longer streak must never wait less"
    assert waits[0] == scheduler.POLL_ERROR, "the first recovery is prompt"
    assert max(waits) == max(scheduler.ENV_BACKOFF_S) <= 300
    assert max(waits) < max(scheduler.STEP_BACKOFF_S)


def test_the_steps_own_ladder_is_unchanged():
    """The ceiling moved for the environment only. A step pointed at a model
    this deployment does not serve still ends up at half an hour."""
    cand = _cand(node_id="structure")
    waits = [scheduler._hold_after_failure(cand, RuntimeError("HTTP 404"))
             for _ in range(8)]
    assert max(waits) == max(scheduler.STEP_BACKOFF_S)


def test_an_environment_failure_still_costs_more_than_a_minute_each_time():
    """The reason the environment has a ladder at all rather than a flat wait:
    a condition that does not clear must not burn a slice a minute."""
    cand = _cand(node_id="ocr")
    scheduler._hold_after_failure(cand, PluginUnreachable("refused"))
    second = scheduler._hold_after_failure(cand, PluginUnreachable("refused"))
    assert second > scheduler.POLL_ERROR
