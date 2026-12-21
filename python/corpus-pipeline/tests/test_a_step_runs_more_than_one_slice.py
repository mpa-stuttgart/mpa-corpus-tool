"""A step may run more than one slice at a time (2026-12-17).

"One writer per fingerprint" stood in for a lease that did not exist: two
slices of one step were offered the same newest-first files and would have
selected the same items. On the house installation it left one slice per step
with free slots and idle plugin pods beside it. The backlog now leases the
files a slice takes its work from (`backlog.claim`), per fingerprint; a kind
that works item by item (`NodeType.item_wise`) may run up to
`scheduler_step_slices` slices, each on files no other holds.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from mpa_corpus import backlog, nodes, plugins, scheduler, usage
from mpa_corpus.config import EngineConfig

RUN = 1
STEP = "fp-extract"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    backlog.reset()
    scheduler._failing.clear()
    monkeypatch.setattr(backlog, "running", lambda: True)
    monkeypatch.setattr(scheduler.runtime, "config", lambda: EngineConfig())
    yield
    backlog.reset()
    scheduler._failing.clear()


def _known(node_id: str = "extract", owed=((30, 4), (20, 4), (10, 4))):
    """An entry swept to the end that owes `owed` items per file."""
    entry = backlog._Entry((RUN, node_id), {}, {"node_id": node_id}, False, ())
    entry.complete = True
    for file_id, open_ in owed:
        entry.counts.put(file_id, open_, 0, open_, at=0)
    backlog._entries[(RUN, node_id)] = entry
    return entry


# --- the lease ---------------------------------------------------------------

def test_two_claims_take_disjoint_files():
    _known()
    first = backlog.claim(RUN, "extract", STEP, batch=1)
    second = backlog.claim(RUN, "extract", STEP, batch=1)
    assert first.files == (30,) and second.files == (20,)
    assert not set(first.files) & set(second.files)
    assert backlog.leased(STEP) == 2


def test_a_released_file_is_offered_again():
    _known()
    first = backlog.claim(RUN, "extract", STEP, batch=1)
    backlog.release(first)
    assert backlog.leased(STEP) == 0
    assert backlog.claim(RUN, "extract", STEP, batch=1).files == (30,)


def test_the_lease_is_per_fingerprint_not_per_run():
    """Two runs sharing a fingerprint write the same rows."""
    _known()
    other = backlog._Entry((2, "extract"), {}, {"node_id": "extract"}, False, ())
    other.complete = True
    other.counts.put(30, 4, 0, 4, at=0)
    other.counts.put(5, 4, 0, 4, at=0)
    backlog._entries[(2, "extract")] = other
    assert backlog.claim(RUN, "extract", STEP, batch=1).files == (30,)
    assert backlog.claim(2, "extract", STEP, batch=1).files == (5,)
    # A different fingerprint is not held back by it.
    assert backlog.claim(2, "extract", "fp-other", batch=1).files == (30,)


def test_when_everything_is_held_a_claim_gets_nothing():
    _known(owed=((30, 4),))
    held = backlog.claim(RUN, "extract", STEP, batch=8)
    assert held.files == (30,)
    assert not backlog.spare(RUN, "extract", STEP)
    assert backlog.claim(RUN, "extract", STEP, batch=8) is None
    backlog.release(held)
    assert backlog.spare(RUN, "extract", STEP)


def test_a_step_the_backlog_does_not_know_is_held_whole():
    """Without counts the slice asks the corpus, and a second would be
    handed the same items: the first holds the whole step."""
    whole = backlog.claim(RUN, "unknown", STEP, batch=8)
    assert whole is not None and whole.files is None
    assert backlog.claim(RUN, "unknown", STEP, batch=8) is None
    assert not backlog.spare(RUN, "unknown", STEP)
    backlog.release(whole)
    assert backlog.claim(RUN, "unknown", STEP, batch=8).files is None


def test_a_step_with_files_held_is_not_taken_whole():
    _known()
    backlog.claim(RUN, "extract", STEP, batch=1)
    del backlog._entries[(RUN, "extract")]
    assert backlog.claim(RUN, "extract", STEP, batch=1) is None


def test_a_lease_never_released_lapses(monkeypatch):
    """A slice that never gave its files back does not strand them."""
    _known()
    clock = [1000.0]
    monkeypatch.setattr(backlog.time, "monotonic", lambda: clock[0])
    backlog.claim(RUN, "extract", STEP, batch=100)
    assert backlog.claim(RUN, "extract", STEP, batch=1) is None
    clock[0] += backlog.LEASE_S + 1
    assert backlog.claim(RUN, "extract", STEP, batch=1).files == (30,)


def test_a_late_release_does_not_free_a_newer_lease(monkeypatch):
    _known(owed=((30, 4),))
    clock = [1000.0]
    monkeypatch.setattr(backlog.time, "monotonic", lambda: clock[0])
    old = backlog.claim(RUN, "extract", STEP, batch=1)
    clock[0] += backlog.LEASE_S + 1
    new = backlog.claim(RUN, "extract", STEP, batch=1)
    assert new.files == (30,)
    backlog.release(old)
    assert backlog.leased(STEP) == 1


def test_a_slice_gives_its_files_back_when_it_throws(monkeypatch):
    from mpa_corpus import work
    _known()

    def broken(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(work, "next_items", broken)
    cand = {"pipeline": {"id": 1}, "run_id": RUN, "batch": 1,
            "node": {"node_id": "extract", "step_key": STEP, "kind": "pdf:extract"}}
    with pytest.raises(RuntimeError):
        scheduler._run_slice(None, cand)
    assert backlog.leased(STEP) == 0


def test_a_slice_gives_back_the_files_it_did_not_take(monkeypatch):
    """A slice is offered several batches' worth of files and takes one
    batch; what it did not touch goes back once its items are chosen, so
    `spare` sees that work as unheld and a further slice takes it
    (2026-12-18: 453 open items in 70 held files, every further slice
    refused)."""
    from mpa_corpus import work
    _known(owed=((30, 1), (20, 1), (10, 1)))     # all three are offered
    seen = {}

    monkeypatch.setattr(work, "next_items", lambda *a, **k: [301, 302])
    monkeypatch.setattr(work, "item_type", lambda p, n: "mpa/page")
    monkeypatch.setattr(work, "files_of", lambda conn, unit, items: {30})
    monkeypatch.setattr(scheduler, "_begin_slice", lambda *a: 0.0)
    monkeypatch.setattr(scheduler, "_record_slot", lambda *a: None)
    monkeypatch.setattr(scheduler, "_set_slice", lambda *a: None)

    def compute(conn, cand, label, items):
        seen["held"] = backlog.leased(STEP)
        seen["spare"] = backlog.spare(RUN, "extract", STEP)
        return len(items)

    monkeypatch.setattr(scheduler, "_compute_slice", compute)
    cand = {"pipeline": {"id": 1}, "run_id": RUN, "batch": 1, "model": "",
            "warm": True,
            "node": {"node_id": "extract", "step_key": STEP, "kind": "pdf:extract"}}
    conn = SimpleNamespace(commit=lambda: None)
    assert scheduler._run_slice(conn, cand) == 2
    assert seen == {"held": 1, "spare": True}
    assert backlog.leased(STEP) == 0


def test_a_crowded_slice_is_no_failure(monkeypatch):
    _known(owed=((30, 4),))
    backlog.claim(RUN, "extract", STEP, batch=8)
    cand = {"pipeline": {"id": 1}, "run_id": RUN, "batch": 8,
            "node": {"node_id": "extract", "step_key": STEP, "kind": "pdf:extract"}}
    assert scheduler._run_slice(None, cand) == 0
    assert cand["_crowded"] is True
    assert scheduler._found_nothing_owed(cand)


# --- which kinds ---------------------------------------------------------------

def test_a_contributed_kind_is_item_wise_unless_it_is_a_singleton():
    """Which built-ins are is `test_a_built_in_step_runs_more_than_one_slice`."""
    manifest = plugins.Manifest(id="demo", version="1", contract="1")
    assert plugins._node_type(manifest, {"kind": "count",
                                         "input_type": "mpa/page"}).item_wise
    assert not plugins._node_type(manifest, {"kind": "all", "singleton": True,
                                             "input_type": "mpa/page"}).item_wise


# --- dispatch ------------------------------------------------------------------

def _plugin_step(key: str, item_wise: bool = True) -> dict:
    return {"node": {"step_key": key, "kind": "pdf:" + key, "node_id": key},
            "run_id": RUN, "model": None, "item_wise": item_wise,
            "batch": 8, "pipeline": {"id": 1}}


@pytest.fixture
def plugin_resources(monkeypatch):
    monkeypatch.setattr(scheduler.runtime, "chat", lambda: SimpleNamespace(
        service_of=lambda model: model))
    monkeypatch.setattr(scheduler, "background_paused", lambda: False)
    monkeypatch.setattr(backlog, "spare", lambda *_a: True)


def test_one_writer_stays_the_default(plugin_resources):
    a = _plugin_step("a")
    assert not scheduler._can_dispatch(a, [a], cpu_slots=8)
    assert not scheduler._can_dispatch(a, [a], cpu_slots=8, step_slices=1)


def test_an_item_wise_step_may_add_slices_up_to_its_ceiling(plugin_resources):
    a = _plugin_step("a")
    assert scheduler._can_dispatch(a, [a], cpu_slots=8, step_slices=3)
    assert scheduler._can_dispatch(a, [a, a], cpu_slots=8, step_slices=3)
    assert not scheduler._can_dispatch(a, [a, a, a], cpu_slots=8, step_slices=3)
    # The resource still bounds it.
    assert not scheduler._can_dispatch(a, [a, a], cpu_slots=2, step_slices=3)


def test_the_ceiling_is_per_step_and_not_per_fingerprint(plugin_resources):
    """Two pipelines that share a node — every divider, since the rebuild
    keeps their fingerprints — are two steps with work of their own. Until
    2026-12-20 they shared one ceiling, so the run that started first took it
    and the other waited. The leases stay shared per fingerprint
    (`test_the_lease_is_per_fingerprint_not_per_run`)."""
    mine = _plugin_step("a")
    theirs = {**_plugin_step("a"), "run_id": RUN + 1}
    assert scheduler._can_dispatch(mine, [theirs, theirs], cpu_slots=8,
                                   step_slices=2)
    assert not scheduler._can_dispatch(mine, [theirs, mine], cpu_slots=8,
                                       step_slices=1)
    cfg = SimpleNamespace(scheduler_step_slices=2, scheduler_workers=99,
                          scheduler_cpu_slots=8)
    assert scheduler._why_no_more(mine, [theirs, theirs], cfg) != "ceiling"
    assert scheduler._why_no_more(mine, [mine, mine], cfg) == "ceiling"


def test_a_kind_that_is_not_item_wise_keeps_one_writer_across_runs(
        plugin_resources):
    a = _plugin_step("a", item_wise=False)
    other = {**a, "run_id": RUN + 1}
    assert not scheduler._can_dispatch(a, [other], cpu_slots=8, step_slices=4)


def test_a_kind_that_is_not_item_wise_keeps_one_writer(plugin_resources):
    a = _plugin_step("a", item_wise=False)
    assert not scheduler._can_dispatch(a, [a], cpu_slots=8, step_slices=4)


def test_no_second_slice_without_spare_work(plugin_resources, monkeypatch):
    monkeypatch.setattr(backlog, "spare", lambda *_a: False)
    a = _plugin_step("a")
    assert not scheduler._can_dispatch(a, [a], cpu_slots=8, step_slices=4)
    assert scheduler._can_dispatch(a, [], cpu_slots=8, step_slices=4)


def test_every_step_gets_its_first_slice_before_any_its_second(plugin_resources):
    class Pool:
        def __init__(self):
            self.n = 0

        def submit(self, _fn, _cand):
            self.n += 1
            return self.n

    cfg = EngineConfig(scheduler_workers=32, scheduler_cpu_slots=5,
                       scheduler_step_slices=3)
    active: dict = {}
    scheduler._dispatch_slices(Pool(), active, [_plugin_step("a"),
                                                _plugin_step("b"),
                                                _plugin_step("c", False)],
                               {}, cfg)
    order = [c["node"]["step_key"] for c in active.values()]
    assert order == ["a", "b", "c", "a", "b"]
    assert all("_admitted_at" in c for c in active.values())


def test_the_schedule_says_why_a_step_has_no_further_slice(plugin_resources,
                                                           monkeypatch):
    """Whether a step may have more slices is decided in the planner's memory:
    the schedule line says how many it has and what refused the next, with
    the lease state when the backlog said there was nothing spare."""
    monkeypatch.setattr(backlog, "spare", lambda *_a: False)
    _known("a")
    a = _plugin_step("a")
    scheduler._publish_schedule([{"run_id": RUN, "node_id": "a", "reason": None,
                                  "score": 1.0}])
    cfg = EngineConfig(scheduler_workers=32, scheduler_cpu_slots=8,
                       scheduler_step_slices=4)
    active = {1: {**a}}
    scheduler._say_why_no_more([a], active, cfg)
    line = scheduler.batching()["schedule"]["nodes"][f"{RUN}:a"]["step_slices"]
    assert line["running"] == 1 and line["ceiling"] == 4
    assert line["refused"] == "no_spare_work"
    assert line["lease"]["known"] and line["lease"]["open"] == 12
    assert line["lease"]["whole"] is False

    monkeypatch.setattr(backlog, "spare", lambda *_a: True)
    scheduler._say_why_no_more([a], {i: {**a} for i in range(4)}, cfg)
    line = scheduler.batching()["schedule"]["nodes"][f"{RUN}:a"]["step_slices"]
    assert line == {"running": 4, "ceiling": 4, "refused": "ceiling"}


def test_a_whole_lease_shows_in_the_lease_state():
    backlog.claim(RUN, "unknown", STEP, batch=8)
    state = backlog.lease_state(RUN, "unknown", STEP)
    assert state["whole"] is True and state["known"] is False


# --- failures ------------------------------------------------------------------

def test_two_slices_failing_together_are_charged_once(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(scheduler.time, "time", lambda: clock[0])
    a1 = {**_plugin_step("a"), "_admitted_at": 1000.0}
    a2 = {**_plugin_step("a"), "_admitted_at": 1000.0}
    clock[0] = 1010.0
    first = scheduler._hold_after_failure(a1, RuntimeError("HTTP 404"))
    clock[0] = 1011.0
    second = scheduler._hold_after_failure(a2, RuntimeError("HTTP 404"))
    assert scheduler._failing[(RUN, "a")]["streak"] == 1
    assert second == first - 1
    # A sibling that got through says nothing about a failure charged after
    # it began.
    scheduler._clear_failure(a2)
    assert (RUN, "a") in scheduler._failing
    later = {**_plugin_step("a"), "_admitted_at": 2000.0}
    scheduler._clear_failure(later)
    assert (RUN, "a") not in scheduler._failing


def test_a_slice_admitted_after_the_charge_climbs_the_ladder(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(scheduler.time, "time", lambda: clock[0])
    scheduler._hold_after_failure({**_plugin_step("a"), "_admitted_at": 990.0},
                                  RuntimeError("HTTP 404"))
    clock[0] = 2000.0
    scheduler._hold_after_failure({**_plugin_step("a"), "_admitted_at": 1999.0},
                                  RuntimeError("HTTP 404"))
    assert scheduler._failing[(RUN, "a")]["streak"] == 2


# --- accounting ----------------------------------------------------------------

def test_two_slices_of_one_step_keep_their_own_remainder():
    """`usage.leftover` goes to the slice of the calling thread, not to the
    other slice of the same step."""
    node = {"node_id": "a", "kind": "pdf:a", "step_key": STEP}
    found, inside = {}, threading.Barrier(2)

    def slice_(name: str, ms: int) -> None:
        with usage.slice_of({"id": 1, "run_id": RUN}, node) as mine:
            inside.wait()
            usage.leftover(ms, whole=False)
            inside.wait()
            found[name] = mine.cpu_rest_ms

    threads = [threading.Thread(target=slice_, args=("one", 7)),
               threading.Thread(target=slice_, args=("two", 11))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert found == {"one": 7, "two": 11}


def test_a_long_slice_says_where_it_stands(caplog, monkeypatch):
    """2026-12-20: forty-five slices had been open for hours, and the only way
    to tell what they waited on was `/proc` of the pod. The warning now names
    the frames the slice's thread stands in."""
    import threading
    import time as _time
    parked, leave = threading.Event(), threading.Event()

    def park_in_a_slice():
        scheduler._set_slice({"seq": 991, "node_id": "n", "label": "Teilen",
                              "started_at": _time.time() - 7200})
        parked.set()
        leave.wait(5)
        scheduler._set_slice(None)

    thread = threading.Thread(target=park_in_a_slice, daemon=True)
    thread.start()
    assert parked.wait(2)
    monkeypatch.setattr(scheduler, "_last_report", _time.time())
    with caplog.at_level("WARNING", logger=scheduler._log.name):
        scheduler._report(seen=[])
    leave.set()
    thread.join(2)
    line = next(r.getMessage() for r in caplog.records
                if "slice 991" in r.getMessage())
    assert "120 min" in line and "park_in_a_slice" in line
