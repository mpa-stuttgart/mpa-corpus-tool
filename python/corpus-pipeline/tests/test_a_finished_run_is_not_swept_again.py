"""A finished run's steps are restored after a restart, not swept (2026-12-18).

The planner reads the adopted run whatever its status, so that a file arriving
after it finished reopens it (`runs.reconcile`). On the house installation the
finished run's 42 steps were half of every recount after a restart, the two
slowest statements of the pass among them, and seven rollouts a day paid it
seven times — to learn that nothing was open.

What carries it instead (`mpa_corpus.backlog`):

* a mark per step of a finished run that is complete with nothing open
  (`backlog_clean`: the digest of its statement and when its sweep ended),
  restored at a restart instead of a sweep;
* a feed that forgets a change only once it was applied (`changes.ack`), with
  the marks rewritten before every acknowledgement, so a step that gained
  work, was dropped or changed its statement has lost its mark first;
* a feed that takes nothing before the planner's first pass registered its
  steps.

The invariant the sweep was there for is the test that matters: a file that
arrives for a finished run is still noticed, across a restart too.
"""
from __future__ import annotations

import copy

import pytest

from mpa_corpus import backlog, changes, runtime
from mpa_corpus.config import EngineConfig
from mpa_corpus.testing import create_pipeline, seed_document, seed_page_text

RUN = 3


@pytest.fixture(autouse=True)
def _fresh_backlog():
    backlog.reset()
    yield
    backlog.stop()
    backlog.reset()


def _settle(conn):
    for _ in range(200):
        if not backlog.step(conn):
            return
    raise AssertionError("the backlog never settled")


def _marks(conn) -> set[tuple[int, str]]:
    return {(int(r[0]), r[1]) for r in
            conn.execute("SELECT run_id, node_id FROM backlog_clean")}


def _read_through(conn):
    """A finished step read, all files read by it: nothing open."""
    p, by_id = create_pipeline(conn)
    node = by_id["transcribe"]
    for page in seed_document(conn, 1, pages=2):
        seed_page_text(conn, page, node["step_key"])
    return p, node


def _swept_clean(conn, p, node, active=False):
    """The process before the restart: swept to nothing, and marked."""
    assert backlog.read(RUN, p, node, active, finished=True) is None
    _settle(conn)
    assert backlog.read(RUN, p, node, active, finished=True) \
        == backlog.Reading(0, True)
    assert _marks(conn) == {(RUN, node["node_id"])}


def _restart():
    backlog.reset()


def _entry(node):
    return backlog._entries[(RUN, node["node_id"])]


def test_a_restart_restores_a_finished_step_without_a_sweep(db):
    conn = db.connect()
    p, node = _read_through(conn)
    _swept_clean(conn, p, node)
    _restart()

    assert backlog.read(RUN, p, node, False, finished=True) is None
    _settle(conn)
    assert backlog.read(RUN, p, node, False, finished=True) \
        == backlog.Reading(0, True)
    assert _entry(node).chunks == 0
    assert backlog.status()["restored"] == 1
    assert _marks(conn) == {(RUN, node["node_id"])}


def test_a_file_arriving_after_the_restart_reaches_it(db):
    conn = db.connect()
    p, node = _read_through(conn)
    _swept_clean(conn, p, node)
    _restart()
    backlog.read(RUN, p, node, False, finished=True)
    _settle(conn)

    seed_document(conn, 2, pages=1)
    _settle(conn)
    assert backlog.read(RUN, p, node, False, finished=True).pending == 1
    assert _marks(conn) == set()


def test_a_change_seen_but_not_applied_is_handed_to_the_next_process(db):
    """The process looked at the feed and died before it applied what it saw:
    the change is still there for the next one."""
    conn = db.connect()
    p, node = _read_through(conn)
    _swept_clean(conn, p, node)
    seed_document(conn, 2, pages=1)
    ids, files = changes.look(conn)
    assert 2 in files
    _restart()

    backlog.read(RUN, p, node, False, finished=True)
    _settle(conn)
    assert backlog.read(RUN, p, node, False, finished=True).pending == 1


def test_a_change_applied_before_the_restart_took_the_mark_with_it(db):
    """Applied and acknowledged, and the process died before the run was
    reopened: the mark went before the acknowledgement, so the next process
    sweeps and finds the work."""
    conn = db.connect()
    p, node = _read_through(conn)
    _swept_clean(conn, p, node)
    seed_document(conn, 2, pages=1)
    backlog._absorb(conn)
    assert _marks(conn) == set()
    assert changes.look(conn)[0] == []
    _restart()

    backlog.read(RUN, p, node, False, finished=True)
    _settle(conn)
    assert _entry(node).chunks > 0
    assert backlog.read(RUN, p, node, False, finished=True).pending == 1


def test_a_mark_of_another_statement_is_not_trusted(db):
    conn = db.connect()
    p, node = _read_through(conn)
    _swept_clean(conn, p, node)
    _restart()

    gated = copy.deepcopy(p)
    gated.pop("_gates", None)
    [gated_node] = [n for n in gated["nodes"]
                    if n["node_id"] == node["node_id"]]
    gated_node["aspects"] = ["nie-gewaehlt"]
    backlog.read(RUN, gated, gated_node, False, finished=True)
    _settle(conn)
    assert _entry(node).chunks > 0
    assert backlog.read(RUN, gated, gated_node, False, finished=True).complete


def test_a_mark_older_than_the_audit_is_swept_again(db):
    conn = db.connect()
    p, node = _read_through(conn)
    _swept_clean(conn, p, node)
    conn.execute("UPDATE backlog_clean SET swept_at = swept_at - ?",
                 (backlog.AUDIT_S + 1,))
    conn.commit()
    _restart()

    backlog.read(RUN, p, node, False, finished=True)
    _settle(conn)
    assert _entry(node).chunks > 0


def test_a_step_the_planner_no_longer_reads_loses_its_mark(db):
    """The feed goes on without it, so its mark would miss what it forgets."""
    conn = db.connect()
    p, node = _read_through(conn)
    _swept_clean(conn, p, node)
    backlog.retain([])
    backlog.step(conn)
    assert _marks(conn) == set()


def test_a_running_run_is_swept_before_a_finished_one(db, monkeypatch):
    monkeypatch.setattr(backlog, "SWEEP_START", 1)
    monkeypatch.setattr(backlog, "SWEEP_TARGET_S", 0.0)    # never grows
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    node = by_id["transcribe"]
    for doc in (1, 2, 3):
        seed_document(conn, doc, pages=1)
    backlog.read(RUN, p, node, False, finished=True)        # no mark
    backlog.read(1, p, node, False)
    live = backlog._entries[(1, node["node_id"])]
    while not live.complete:
        backlog.step(conn)
        assert _entry(node).chunks == 0
    _settle(conn)
    assert backlog.read(RUN, p, node, False, finished=True) \
        == backlog.Reading(3, True)


def test_a_reopened_step_is_swept_for_its_scope(db):
    """Restored, what it owes is exact and its scope is not: the run page does
    not read it from there until a sweep has been through."""
    conn = db.connect()
    p, node = _read_through(conn)
    _swept_clean(conn, p, node)
    _restart()
    backlog.read(RUN, p, node, False, finished=True)
    _settle(conn)
    assert backlog.progress(p, node, False) is None

    backlog.read(RUN, p, node, False, finished=False)       # reopened
    _settle(conn)
    assert _entry(node).chunks > 0 and not _entry(node).restored
    assert backlog.progress(p, node, False) == \
        {"total": 2, "done": 2, "pending": 0}
    assert _marks(conn) == set()        # a running run carries none


def test_the_feed_waits_for_the_planners_first_pass(db):
    conn = db.connect()
    p, node = _read_through(conn)
    backlog.read(RUN, p, node, False, finished=True)
    backlog._feed_turn(conn)
    assert changes.look(conn)[0], "taken before the planner read its steps"
    backlog.retain([(RUN, node["node_id"])])
    backlog._feed_turn(conn)
    assert changes.look(conn)[0] == []


def test_the_planner_says_a_run_is_finished(db, monkeypatch):
    """The adopted run, done: its steps are read as finished."""
    from mpa_corpus import domains, runs, scheduler
    from mpa_corpus import graph as pipelines
    from mpa_corpus import settings as app_settings

    conn = db.connect()
    p, _ = create_pipeline(conn)
    pipelines.set_active(conn, p["id"])
    seed_document(conn, 1, pages=1)
    run = runs.start(conn, pipelines.get_pipeline(conn, p["id"]))
    conn.execute("UPDATE pipeline_runs SET status = ? WHERE id = ?",
                 (runs.DONE, run["id"]))
    app_settings.set_setting(domains.setting_key("active_run_id", None),
                             str(run["id"]), conn)
    conn.commit()
    monkeypatch.setattr(backlog, "running", lambda: True)

    scheduler._candidates(conn, set(), False)
    mine = [e for k, e in backlog._entries.items() if k[0] == int(run["id"])]
    assert mine and all(e.finished for e in mine)


def test_the_sweep_threads_are_a_setting(monkeypatch):
    monkeypatch.setattr(runtime, "config",
                        lambda: EngineConfig(backlog_sweep_threads=3))
    backlog.start()
    assert backlog.status()["threads"] == 4
    assert sum(t.name.startswith("backlog-sweep") for t in backlog._threads) == 3
