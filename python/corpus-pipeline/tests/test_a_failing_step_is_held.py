"""What the scheduler does with a step whose slice threw.

`test_slice_guard` covers the throw itself: three failures before any success
charge the items nothing and raise, because a model that is restarting must not
mark a corpus of good items failed. That is right, and it is only half the
story — the half that assumes the condition clears.

When it does not clear, nothing charged means `max_attempts` never bites, and
nothing recorded means the step never advances. The loop caught the exception
centrally, waited POLL_ERROR and re-picked the highest-scoring candidate, which
is the step that just threw, because throwing changes no score. Measured on a
dev instance whose `vision.structure` pointed at a model the deployment does
not serve: a 404 every sixty seconds, thirteen times over in the visible log,
no step result written, the runs page showing `0 done, 105 pending` and no
reason at all — and every other pipeline waiting behind it.

So a throw is charged to the STEP, which then waits, and the wait grows — and
when the wait runs out the step comes back at the BACK of the ranking rather
than at the front, because the score is the backlog and a step that cannot do
its work has the biggest one.
"""
from __future__ import annotations

import time

import pytest

from mpa_corpus import scheduler


@pytest.fixture(autouse=True)
def _clean():
    scheduler._failing.clear()
    scheduler._set("worker", last_error=None)
    yield
    scheduler._failing.clear()
    scheduler._set("worker", last_error=None)


def _cand(run_id=1, node_id="structure", name="Advanced", pipeline_id=None):
    """A candidate as `_candidates` hands it over. The hold is keyed by RUN
    since 0059: two versions of one pipeline share their node ids and not their
    step keys, so a hold keyed by pipeline would have the older version serving
    the newer one's punishment."""
    return {"pipeline": {"id": pipeline_id or run_id, "name": name},
            "run_id": run_id,
            "node": {"node_id": node_id, "kind": "vision.structure"}}


# --- the bookkeeping ---------------------------------------------------------

def test_a_step_that_threw_is_out_of_the_running():
    cand = _cand()
    assert scheduler._held_until(1, "structure") is None

    scheduler._hold_after_failure(cand, RuntimeError("HTTP Error 404"))

    held = scheduler._held_until(1, "structure")
    assert held is not None
    assert "404" in held["error"]
    assert held["streak"] == 1


def test_the_first_wait_is_the_one_a_restarting_service_always_had():
    """A transient failure must recover exactly as promptly as before, or this
    fix would trade one bad behaviour for another: a GPU that comes back in a
    minute would be waited out for half an hour."""
    assert scheduler._backoff_for(1) == scheduler.POLL_ERROR


def test_the_wait_grows_with_the_streak_and_then_stops_growing():
    waits = [scheduler._backoff_for(n) for n in range(1, 8)]
    assert waits == sorted(waits), "a longer streak must never wait less"
    assert waits[0] == scheduler.POLL_ERROR
    assert waits[-1] == max(scheduler.STEP_BACKOFF_S)
    # Bounded: a step held for ever could not recover when an operator fixes
    # the deployment, and would need a restart to notice.
    assert waits[-1] <= 3600


def test_each_further_failure_waits_longer():
    cand = _cand()
    first = scheduler._hold_after_failure(cand, RuntimeError("boom"))
    second = scheduler._hold_after_failure(cand, RuntimeError("boom"))
    assert second > first
    assert scheduler._held_until(1, "structure")["streak"] == 2


def test_a_slice_that_got_through_clears_the_hold():
    """A service came back, or an operator corrected a model name. The next
    stumble starts from the short wait again — otherwise a step that fails one
    slice in ten drifts into the half-hour band and stays there."""
    cand = _cand()
    scheduler._hold_after_failure(cand, RuntimeError("boom"))
    scheduler._hold_after_failure(cand, RuntimeError("boom"))

    scheduler._clear_failure(cand)

    assert scheduler._held_until(1, "structure") is None
    assert scheduler._hold_after_failure(cand, RuntimeError("boom")) \
        == scheduler.POLL_ERROR


def test_the_hold_runs_out(monkeypatch):
    """Bounded, so an operator who fixes the deployment does not have to
    restart the host for the scheduler to notice."""
    cand = _cand()
    scheduler._hold_after_failure(cand, RuntimeError("boom"))
    assert scheduler._held_until(1, "structure") is not None

    later = time.time() + max(scheduler.STEP_BACKOFF_S) + 1
    monkeypatch.setattr(scheduler.time, "time", lambda: later)
    assert scheduler._held_until(1, "structure") is None


def test_holds_are_per_step_not_per_run_and_not_global():
    """One broken step is one broken step. Held globally, a missing vision
    model would stop an OCR step that has nothing to do with it; held per run,
    it would stop the rest of its own graph."""
    scheduler._hold_after_failure(_cand(1, "structure"), RuntimeError("boom"))

    assert scheduler._held_until(1, "structure") is not None
    assert scheduler._held_until(1, "describe") is None
    assert scheduler._held_until(2, "structure") is None


# --- the loop ----------------------------------------------------------------

class _Loop:
    """One pass of `_pipeline_loop` per candidate list, with everything the
    loop talks to stubbed out and nothing that sleeps."""

    #: Passes before the loop is told to stop. The loop does NOT sleep after a
    #: slice that produced something, so the stop has to be counted where every
    #: pass goes through — the candidate scan.
    PASSES = 4

    def __init__(self, monkeypatch, cands, outcomes):
        self.tried: list[str] = []
        self.waits: list[float] = []
        #: Slices and sleeps in the order they happened — `tried` and `waits`
        #: on their own cannot say whether the worker slept BETWEEN two slices,
        #: which is the whole question for a step that delivers nothing.
        self.events: list[tuple] = []
        self.passes = 0
        self.outcomes = outcomes
        self._cands = cands
        # The loop imports these inside itself, so they are patched on the
        # modules it imports them FROM.
        from mpa_corpus import capabilities, plugins, runs, runtime, settings
        monkeypatch.setattr(runtime, "connect", lambda: _Conn())
        monkeypatch.setattr(plugins, "refresh_readiness", lambda *a, **k: None)
        monkeypatch.setattr(capabilities, "snapshot", lambda: {})
        monkeypatch.setattr(settings, "get_settings", lambda *a, **k: {})
        monkeypatch.setattr(runs, "reconcile", lambda *a, **k: None)
        monkeypatch.setattr(scheduler, "_loaded_models", lambda: set())
        monkeypatch.setattr(scheduler, "_candidates", self._candidates)
        monkeypatch.setattr(scheduler, "_run_slice", self._run)
        monkeypatch.setattr(scheduler._stop, "wait", self._wait)

    def _candidates(self, conn, loaded, models_paused):
        """Stands in for the real scan, and publishes like it: the ranking is
        written by `_candidates` on every tick, which is what the loop must not
        then overwrite."""
        self.passes += 1
        if self.passes > self.PASSES:
            scheduler._stop.set()
            return [], []
        live, seen = [], []
        for c in self._cands:
            held = scheduler._held_until(c["run_id"], c["node"]["node_id"])
            entry = {"pipeline_id": c["pipeline"]["id"],
                     "run_id": c["run_id"],
                     "node_id": c["node"]["node_id"],
                     "reason": "step_failing" if held else None,
                     "score": None if held else 1.0}
            if held:
                entry["error"] = held["error"]
            else:
                live.append(c)
            seen.append(entry)
        scheduler._publish_schedule(seen, models_paused)
        return live, {}

    def _run(self, conn, cand):
        node = cand["node"]["node_id"]
        self.tried.append(node)
        self.events.append(("slice", node))
        outcome = self.outcomes.get(node)
        if isinstance(outcome, Exception):
            raise outcome
        # `is None` and not `or`: 0 is an outcome this file tests — a slice
        # that claimed work and delivered none.
        return 1 if outcome is None else outcome

    def _wait(self, seconds):
        self.waits.append(seconds)     # recorded, never slept
        self.events.append(("wait", seconds))
        return False


class _Conn:
    def close(self):
        pass


@pytest.fixture()
def loop_stop():
    scheduler._stop.clear()
    yield
    scheduler._stop.clear()


def test_a_throwing_step_is_not_picked_again_on_the_next_pass(monkeypatch,
                                                              loop_stop):
    """The regression, in one line: the loop must not choose the step that just
    threw. It scores highest precisely because its work is all still pending."""
    broken, fine = _cand(1, "structure"), _cand(1, "embed")
    loop = _Loop(monkeypatch, [broken, fine],
                 {"structure": RuntimeError("HTTP Error 404: Not Found"),
                  "embed": 12})

    scheduler._pipeline_loop()

    assert loop.tried[0] == "structure"
    assert "structure" not in loop.tried[1:], \
        "held for its backoff, so the next pass takes the other step"
    assert "embed" in loop.tried


def test_the_rest_of_the_deployment_keeps_running(monkeypatch, loop_stop):
    """The point of holding the step rather than the worker: a second pipeline
    is not made to wait out somebody else's broken model."""
    broken = _cand(1, "structure", "Advanced")
    other = _cand(2, "describe", "Advanced 2")
    loop = _Loop(monkeypatch, [broken, other],
                 {"structure": RuntimeError("boom"), "describe": 5})

    scheduler._pipeline_loop()

    assert loop.tried.count("describe") >= 1


def test_the_reason_survives_a_tick_with_nothing_runnable(monkeypatch,
                                                          loop_stop):
    """The held step is usually the ONLY thing keeping a pipeline busy, so the
    tick right after it is held has no candidates at all — and that is exactly
    the tick whose published ranking has to say why. Republishing an empty map
    there wiped the reasons `_candidates` had just worked out, and the runs
    page showed `step_failing` flickering in and out between polls."""
    broken = _cand(1, "structure")
    loop = _Loop(monkeypatch, [broken], {"structure": RuntimeError("boom")})

    scheduler._pipeline_loop()

    published = scheduler._state["schedule"]["nodes"]
    assert published, "the last tick had no candidates and published nothing"
    assert published["1:structure"]["reason"] == "step_failing"
    assert loop.passes > 1, "needs a tick after the failure to be the check"


def test_a_step_that_throws_records_why_it_is_out(monkeypatch, loop_stop):
    """`0 done, N pending` with no reason is what made this cost an afternoon
    to find. The reason and the message ride on the published schedule."""
    broken = _cand(1, "structure")
    _Loop(monkeypatch, [broken],
          {"structure": RuntimeError("HTTP Error 404: Not Found")})

    scheduler._pipeline_loop()

    held = scheduler._held_until(1, "structure")
    assert held is not None
    assert "404" in held["error"]


def test_a_temporary_service_outage_is_not_a_public_worker_error(monkeypatch,
                                                                  loop_stop):
    from mpa_corpus.executors.remote import PluginUnreachable

    broken = _cand(1, "structure")
    _Loop(monkeypatch, [broken],
          {"structure": PluginUnreachable("connection refused")})

    scheduler._pipeline_loop()

    held = scheduler._held_until(1, "structure")
    assert held is not None and held["transient"] is True
    assert scheduler.status()["worker"]["last_error"] is None


# --- the ranking -------------------------------------------------------------
#
# The hold is only half of "cannot block the pipeline". The other half is where
# the step lands when the hold runs out — and the score says nothing about
# health: it is the backlog, so the step that has done none of its work outranks
# every step that has done most of theirs.

def test_a_failing_step_ranks_behind_a_healthy_one_with_less_to_do():
    """The regression. Before this, a permanently broken step with 13k pending
    took the slot the second its hold lapsed, burned it, and was held again —
    every half hour, for ever, ahead of everyone."""
    broken = {"failures": 2, "score": 13000.0}
    healthy = {"failures": 0, "score": 12.0}

    assert sorted([broken, healthy], key=scheduler._rank_key) == [healthy, broken]


def test_among_the_failing_the_fewest_failures_go_first():
    """A step on its first stumble is likelier to be a service that blinked
    than one on its fourth."""
    once = {"failures": 1, "score": 1.0}
    often = {"failures": 4, "score": 9000.0}

    assert sorted([often, once], key=scheduler._rank_key) == [once, often]


def test_the_score_still_decides_between_healthy_steps():
    """Demotion is for the failing ones only — nothing else about the ranking
    moves, or a fix for a livelock would have quietly become a scheduler
    rewrite."""
    big = {"failures": 0, "score": 900.0}
    small = {"failures": 0, "score": 3.0}

    assert sorted([small, big], key=scheduler._rank_key) == [big, small]


def test_a_failing_step_is_last_but_it_is_in_the_list():
    """Back, not out. An operator who corrects a model name must not have to
    restart the process for the step to be picked up: it is offered again as
    soon as nothing healthy is waiting, which is when a wasted slice costs
    nobody anything."""
    broken = {"failures": 3, "score": 5.0}

    assert sorted([broken], key=scheduler._rank_key) == [broken]


def test_the_streak_outlives_the_hold():
    """What the ranking reads. `_held_until` goes quiet when the wait is over —
    that is it saying "try again", not "try again FIRST"."""
    cand = _cand()
    scheduler._hold_after_failure(cand, RuntimeError("boom"))
    scheduler._hold_after_failure(cand, RuntimeError("boom"))
    assert scheduler._failure_streak(1, "structure") == 2

    scheduler._clear_failure(cand)
    assert scheduler._failure_streak(1, "structure") == 0


def test_a_step_nobody_has_charged_ranks_as_healthy():
    assert scheduler._failure_streak(1, "never-ran") == 0


# --- the slice that delivered nothing -----------------------------------------
#
# The third way to stall, and the quietest: a step whose items all fail
# UNCHARGED (the guard's arm below the three in a row that raise) returns an
# empty batch without throwing. Nothing is recorded, so nothing changes, so the
# same candidate wins the next scan — and the loop used to sleep POLL_IDLE over
# it, which spent fifteen seconds of the WHOLE worker on one degenerate step.

def test_a_slice_that_produced_nothing_holds_its_step(monkeypatch, loop_stop):
    empty = _cand(1, "structure")
    _Loop(monkeypatch, [empty], {"structure": 0})

    scheduler._pipeline_loop()

    held = scheduler._held_until(1, "structure")
    assert held is not None, "a step that delivers nothing must not keep the slot"


def test_the_rest_of_the_graph_is_not_made_to_wait_for_it(monkeypatch,
                                                          loop_stop):
    """The point of holding the step instead of sleeping the worker: the next
    candidate is tried at once, not after POLL_IDLE."""
    empty, fine = _cand(1, "structure"), _cand(1, "embed")
    loop = _Loop(monkeypatch, [empty, fine], {"structure": 0, "embed": 7})

    scheduler._pipeline_loop()

    assert loop.tried[0] == "structure"
    # Between the empty slice and the next one the worker must not have slept:
    # it re-ranks, finds the held step out of the running, and takes the other.
    between = loop.events[loop.events.index(("slice", "structure")) + 1:]
    assert between[0] == ("slice", "embed"), \
        f"the worker slept off one step's empty slice: {between[:2]}"


def test_a_step_that_delivers_again_is_forgiven(monkeypatch, loop_stop):
    """An item that was gone by the time the step looked is a real and boring
    cause of an empty slice. It must not push the step towards the half-hour
    band it shares with a broken model."""
    cand = _cand(1, "structure")
    scheduler._hold_after_failure(cand, RuntimeError("slice produced nothing"))
    scheduler._clear_failure(cand)

    assert scheduler._failure_streak(1, "structure") == 0
