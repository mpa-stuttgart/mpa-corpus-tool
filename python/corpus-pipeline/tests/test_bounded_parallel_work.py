import contextvars
import threading
from contextlib import closing

from mpa_corpus.parallel import compute, pause_with
from mpa_corpus import scheduler


def test_parallel_calls_preserve_context_and_prepare_on_the_writer_thread():
    caller = threading.get_ident()
    barrier = threading.Barrier(3)
    marker = contextvars.ContextVar("request", default="missing")
    marker.set("batch")
    prepared = []

    def sources():
        for i in range(9):
            assert threading.get_ident() == caller
            prepared.append(i)
            yield i

    def call(i):
        assert threading.get_ident() != caller
        assert marker.get() == "batch"
        barrier.wait(timeout=5)
        return i * 2

    with closing(compute(sources(), call, 3)) as results:
        rows = list(results)
    assert sorted((r.source, r.value) for r in rows) == [(i, i * 2) for i in range(9)]
    assert all(r.error is None for r in rows)
    assert prepared == list(range(9))


def test_stopping_does_not_prepare_the_remaining_corpus():
    prepared = []
    def sources():
        for i in range(10000):
            prepared.append(i)
            yield i
    with closing(compute(sources(), lambda i: i, 4)) as results:
        next(results)
    assert len(prepared) == 4


def test_one_failure_does_not_drop_other_results():
    def call(i):
        if i == 2:
            raise ValueError("bad response")
        return i
    rows = list(compute(range(8), call, 3))
    assert {r.source for r in rows if r.error is None} == {0, 1, 3, 4, 5, 6, 7}
    assert [r.source for r in rows if isinstance(r.error, ValueError)] == [2]


def test_pause_drains_admitted_calls_without_preparing_more():
    event = threading.Event()
    barrier = threading.Barrier(3)
    def call(i):
        barrier.wait(timeout=5)
        event.set()
        return i
    with pause_with(event):
        rows = list(compute(range(100), call, 3))
    assert sorted(r.value for r in rows) == [0, 1, 2]
    assert all(r.error is None for r in rows)
    assert len(list(compute(range(4), lambda i: i, 1))) == 4


def test_pause_already_set_admits_no_calls():
    event = threading.Event(); event.set()
    for workers in (1, 4):
        with pause_with(event):
            assert list(compute(range(10), lambda i: i, workers)) == []


def test_pause_blocks_a_candidate_that_was_planned_before_it():
    scheduler.set_background_paused(True)
    try:
        assert not scheduler._can_dispatch({}, [], 6)
    finally:
        scheduler.set_background_paused(False)


def test_one_worker_prefetches_without_preparing_the_whole_source():
    caller = threading.get_ident()
    prepared = []
    second_prepared = threading.Event()
    second_started = threading.Event()

    def sources():
        for i in range(10):
            assert threading.get_ident() == caller
            prepared.append(i)
            if i == 1:
                second_prepared.set()
            yield i

    def call(i):
        assert threading.get_ident() != caller
        if i == 0:
            assert second_prepared.wait(5)
        if i == 1:
            second_started.set()
        return i

    with closing(compute(sources(), call, 1, buffer=2)) as results:
        next(results)
        assert second_started.wait(5)
        assert prepared == [0, 1]


def test_dispatch_rechecks_a_failure_collected_after_planning(monkeypatch):
    monkeypatch.setattr(scheduler, "_held_until", lambda run, node: {"streak": 1})
    candidate = {"run_id": 9, "node": {"step_key": "k", "node_id": "embed"}}
    assert not scheduler._can_dispatch(candidate, [], 6)


def test_shared_steps_have_one_writer_and_different_models_can_overlap(monkeypatch):
    monkeypatch.setattr(scheduler, "_resource_of", lambda c: c.get("model") or "cpu")
    def candidate(key, model=None):
        return {"node": {"step_key": key}, "model": model}
    active = [candidate("shared", "vision"), candidate("parse")]
    assert not scheduler._can_dispatch(candidate("shared", "other"), active, 2)
    assert not scheduler._can_dispatch(candidate("other", "vision"), active, 2)
    assert scheduler._can_dispatch(candidate("embed", "embedding"), active, 2)
    assert scheduler._can_dispatch(candidate("split"), active, 2)
    assert not scheduler._can_dispatch(candidate("split"), active, 1)
