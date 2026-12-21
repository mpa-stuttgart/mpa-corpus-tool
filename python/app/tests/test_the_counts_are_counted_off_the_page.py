"""The counts a page shows are counted in one thread and served from memory.

A card's done/total is a COUNT over the corpus, and on a full one a graph of
dozens of nodes was seconds of counting per request — the editor, its stream,
the runs page every five seconds and the run somebody clicked, each its own
pass. `backend.data.counts` takes the counting off the request: a page gets the
last count there is, waits a moment for one it has never seen, and otherwise
draws the card without its number until the next poll.

The other tests count inline (conftest `_counts_inline`); these switch the
thread back on and hand it a connection whose statements they can time.
"""
from __future__ import annotations

import threading
import time

import pytest

from backend.data import counts


class _Conn:
    """A connection that answers every COUNT with the current `value`."""

    def __init__(self, shared):
        self.shared = shared

    def execute(self, sql, params=()):
        shared = self.shared
        with shared["lock"]:
            shared["calls"].append(sql)
        shared["gate"].wait(5)
        if shared.get("fail"):
            raise RuntimeError(shared["fail"])
        value = shared["value"]

        class _Cursor:
            def fetchone(self):
                return (value,)
        return _Cursor()

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture
def counter(monkeypatch):
    shared = {"value": 7, "calls": [], "lock": threading.Lock(),
              "gate": threading.Event()}
    shared["gate"].set()
    monkeypatch.setattr(counts, "INLINE", False)
    monkeypatch.setattr(counts, "_connect", lambda: _Conn(shared))
    counts.reset()
    yield shared
    shared["gate"].set()
    counts.reset()


def _settle():
    """Until the counter thread has nothing left to do."""
    for _ in range(200):
        with counts._cond:
            if counts._worker is None and not counts._queue:
                return
        time.sleep(0.01)
    raise AssertionError("the counter did not settle")


def test_a_count_never_seen_is_waited_for(counter):
    assert counts.count(None, "SELECT COUNT(*) FROM a", (), counts.deadline(2)) == 7


def test_a_slow_count_does_not_hold_the_page(counter):
    """Past the deadline the answer is `None` — not counted yet — and the
    count goes on; the next ask has it."""
    counter["gate"].clear()
    started = time.monotonic()
    assert counts.count(None, "SELECT COUNT(*) FROM a", (),
                        counts.deadline(0.05)) is None
    assert time.monotonic() - started < 1.0
    counter["gate"].set()
    _settle()
    assert counts.count(None, "SELECT COUNT(*) FROM a", (), counts.deadline(0)) == 7


def test_a_fresh_count_is_not_counted_again(counter):
    for _ in range(5):
        assert counts.count(None, "SELECT COUNT(*) FROM a", (),
                            counts.deadline(2)) == 7
    assert len(counter["calls"]) == 1


def test_a_stale_count_is_answered_at_once_and_counted_again(counter,
                                                             monkeypatch):
    monkeypatch.setattr(counts, "FRESH_S", 0.0)
    monkeypatch.setattr(counts, "COST_FACTOR", 0.0)
    assert counts.count(None, "SELECT COUNT(*) FROM a", (), counts.deadline(2)) == 7
    _settle()
    counter["value"] = 9
    counter["gate"].clear()
    # The old number, without waiting for the new one.
    assert counts.count(None, "SELECT COUNT(*) FROM a", (), counts.deadline(2)) == 7
    counter["gate"].set()
    _settle()
    assert counts.count(None, "SELECT COUNT(*) FROM a", (), counts.deadline(0)) == 9


def test_an_expensive_count_stays_fresh_longer(counter, monkeypatch):
    """A statement that took a while is not repeated every few seconds."""
    monkeypatch.setattr(counts, "FRESH_S", 0.0)
    counter["gate"].clear()
    threading.Timer(0.2, counter["gate"].set).start()
    counts.count(None, "SELECT COUNT(*) FROM a", (), counts.deadline(2))
    _settle()
    counts.count(None, "SELECT COUNT(*) FROM a", (), counts.deadline(0))
    assert len(counter["calls"]) == 1


def test_expire_counts_again_and_shows_the_old_number_meanwhile(counter):
    assert counts.count(None, "SELECT COUNT(*) FROM a", (), counts.deadline(2)) == 7
    counter["value"] = 3
    counts.expire()
    assert counts.count(None, "SELECT COUNT(*) FROM a", (), counts.deadline(2)) == 7
    _settle()
    assert counts.count(None, "SELECT COUNT(*) FROM a", (), counts.deadline(0)) == 3


def test_many_pages_asking_cost_one_count(counter):
    """However many requests want the same number, the database sees one
    statement — the thing a pile of open tabs did not have."""
    counter["gate"].clear()
    answers = []

    def ask():
        answers.append(counts.count(None, "SELECT COUNT(*) FROM a", (),
                                    counts.deadline(3)))

    threads = [threading.Thread(target=ask) for _ in range(8)]
    for th in threads:
        th.start()
    time.sleep(0.1)
    counter["gate"].set()
    for th in threads:
        th.join()
    assert answers == [7] * 8
    assert len(counter["calls"]) == 1


def test_the_statement_is_the_key(counter):
    counts.count(None, "SELECT COUNT(*) FROM a", (1,), counts.deadline(2))
    counts.count(None, "SELECT COUNT(*) FROM a", (2,), counts.deadline(2))
    counts.count(None, "SELECT COUNT(*) FROM a", (1,), counts.deadline(2))
    assert len(counter["calls"]) == 2


def test_a_failed_count_says_why(counter):
    counter["fail"] = "no such table: a"
    with pytest.raises(counts.CountFailed, match="no such table"):
        counts.count(None, "SELECT COUNT(*) FROM a", (), counts.deadline(2))


def test_a_run_card_not_counted_yet_says_so(db, counter):
    """The run canvas draws a card the counter has not reached with `null`
    numbers and `counting`, instead of holding the page for it."""
    from backend.api.routes import pipelines as routes
    from mpa_corpus import graph as pipelines
    from mpa_corpus import scheduler

    conn = db.connect()
    try:
        pipeline = pipelines.active_pipeline(conn)
        counter["gate"].clear()
        view = routes._draw_run(conn, pipeline, None, False, time.monotonic(),
                                scheduler.batching(), counts.deadline(0))
    finally:
        counter["gate"].set()
        conn.close()
    tracked = [n for n in view["nodes"] if n["trackable"]]
    assert tracked
    assert all(n["counting"] and n["total"] is None and n["pending"] is None
               for n in tracked)
