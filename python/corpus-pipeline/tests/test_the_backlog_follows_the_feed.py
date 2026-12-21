"""The backlog answers what a full count answers, without counting the corpus
(2026-10-27).

The scheduler used to count every step's open work over the whole corpus on
every pass (`work.pending_count`). The backlog (`mpa_corpus.backlog`) keeps
that answer per file and asks again only about the files the change feed
(`mpa_corpus.changes`) names. Two things carry it, and both are tested here:

* the feed names the file of every row the derivation reads, written however
  it is written — the triggers, not the writers;
* after any change, swept or not, every step's backlog equals the full count.
"""
from __future__ import annotations

import copy

import pytest

from mpa_corpus import backlog, changes, content, work
from mpa_corpus.testing import (FIGURE, create_pipeline, seed_document,
                                seed_figure, seed_outcome, seed_page_text,
                                seed_statement)

RUN = 1


@pytest.fixture(autouse=True)
def _fresh_backlog():
    backlog.reset()
    yield
    backlog.reset()


def _settle(conn):
    """Drive the thread's work by hand until nothing is left to do."""
    for _ in range(200):
        if not backlog.step(conn):
            return
    raise AssertionError("the backlog never settled")


def _pending_steps(p):
    return [n for n in p["nodes"]
            if work.pending_sql(p, n) is not None and backlog.tracks(p, n)]


def _agrees(conn, p):
    for node in _pending_steps(p):
        reading = backlog.read(RUN, p, node, False)
        _settle(conn)
        reading = backlog.read(RUN, p, node, False)
        assert reading is not None and reading.complete, node["node_id"]
        assert reading.pending == work.pending_count(conn, p, node), \
            node["node_id"]


# --- the feed ---------------------------------------------------------------

def test_every_watched_write_names_its_file(db):
    conn = db.connect()
    pages = seed_document(conn, 1, pages=2)
    seed_document(conn, 2, pages=1)
    changes.take(conn)

    seed_page_text(conn, pages[0], "transcribe")      # statement + result
    assert changes.take(conn) == {1}

    seed_figure(conn, 900, pages[1], "detect")        # an item and its text
    seed_statement(conn, 900, "describe", "interpret", "Ein Bild")
    assert changes.take(conn) == {1}

    seed_outcome(conn, "meta", "document", 2, "out")  # a result on a file
    assert changes.take(conn) == {2}

    conn.execute("DELETE FROM step_results WHERE step_key = 'transcribe'")
    conn.commit()
    assert changes.take(conn) == {1}


def test_a_project_switched_off_names_every_file_in_it(db):
    conn = db.connect()
    seed_document(conn, 1, pages=1, project_id=7)
    conn.execute(
        "INSERT INTO files (id, project_id, parent_id, name, path_in_project,"
        " content_type, storage_plugin, storage_ref, filename)"
        " VALUES (2, 7, NULL, 'b.pdf', 'b.pdf', 'application/pdf', 'builtin',"
        " 'b.pdf', 'b.pdf')")
    conn.commit()
    changes.take(conn)
    conn.execute("UPDATE projects SET analysis_enabled = 0 WHERE id = 7")
    conn.commit()
    assert changes.take(conn) == {1, 2}


def test_a_check_of_the_bytes_names_nothing(db):
    """The change check stamps every file it looks at; that is nothing a
    step reads, and a feed that reported it would ask about the corpus
    every few minutes."""
    conn = db.connect()
    seed_document(conn, 1, pages=1)
    changes.take(conn)
    conn.execute("UPDATE files SET content_checked_at = 'now' WHERE id = 1")
    conn.commit()
    assert changes.take(conn) == set()
    conn.execute("UPDATE files SET content_version = 2 WHERE id = 1")
    conn.commit()
    assert changes.take(conn) == {1}


def test_which_projects_a_domain_holds_is_everything(db):
    conn = db.connect()
    p, _ = create_pipeline(conn)
    changes.take(conn)
    conn.execute("UPDATE pipelines SET domain = 5 WHERE id = ?", (p["id"],))
    conn.commit()
    assert changes.take(conn) == {changes.EVERYTHING}


# --- the backlog --------------------------------------------------------------

def test_the_backlog_is_the_full_count_as_the_corpus_moves(db):
    conn = db.connect()
    p, by_id = create_pipeline(conn, advanced=True)
    first = seed_document(conn, 1, pages=3)
    second = seed_document(conn, 2, pages=2)
    _agrees(conn, p)

    # A step reads a page: one less for it, one more downstream.
    seed_page_text(conn, first[0], by_id["transcribe"]["step_key"])
    _settle(conn)
    _agrees(conn, p)

    # Every page of a file read: the file arrives at the metadata step.
    for page in first[1:]:
        seed_page_text(conn, page, by_id["transcribe"]["step_key"])
    _settle(conn)
    _agrees(conn, p)

    # A crop and what was said about it.
    seed_outcome(conn, by_id["gate"]["step_key"], content.PAGE, second[0],
                 "has_graphics")
    seed_figure(conn, 900, second[0], by_id["detect"]["step_key"])
    seed_statement(conn, 900, by_id["describe"]["step_key"], "interpret",
                   "Ein Diagramm")
    _settle(conn)
    _agrees(conn, p)

    # A file arrives.
    seed_document(conn, 3, pages=2)
    _settle(conn)
    _agrees(conn, p)

    # A project is taken out of the runs, and put back.
    conn.execute("UPDATE projects SET analysis_enabled = 0 WHERE id = 1")
    conn.commit()
    _settle(conn)
    _agrees(conn, p)
    conn.execute("UPDATE projects SET analysis_enabled = 1 WHERE id = 1")
    conn.commit()
    _settle(conn)
    _agrees(conn, p)

    # A recompute takes a step's results away.
    conn.execute("DELETE FROM step_results WHERE step_key = ?",
                 (by_id["transcribe"]["step_key"],))
    conn.commit()
    _settle(conn)
    _agrees(conn, p)


def test_a_step_is_dispatchable_before_its_sweep_is_through(db, monkeypatch):
    """Newest files first, a chunk at a time: what owes something in the
    newest files is known after one query, and `complete` stays false until
    the oldest are asked too — zero from half a sweep must not close a run."""
    monkeypatch.setattr(backlog, "SWEEP_START", 1)
    monkeypatch.setattr(backlog, "SWEEP_TARGET_S", 0.0)    # never grows
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    for doc in (1, 2, 3):
        seed_document(conn, doc, pages=1)
    node = by_id["transcribe"]
    changes.take(conn)          # only the sweep answers here, not the feed
    assert backlog.read(RUN, p, node, False) is None
    backlog.step(conn)
    reading = backlog.read(RUN, p, node, False)
    assert reading.pending == 1 and not reading.complete
    assert backlog.files_for(RUN, node["node_id"], 8) == [3]
    _settle(conn)
    reading = backlog.read(RUN, p, node, False)
    assert reading.pending == 3 and reading.complete


def test_an_answer_never_replaces_a_later_one(db):
    """A sweep that asked before a change was taken must not overwrite what a
    delta asked after it."""
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    seed_document(conn, 1, pages=2)
    node = by_id["transcribe"]
    backlog.read(RUN, p, node, False)
    _settle(conn)
    entry = backlog._entries[(RUN, node["node_id"])]
    backlog._put(entry, {1: (1, 0, 2)}, [1], at=5)
    backlog._put(entry, {1: (9, 0, 9)}, [1], at=4)      # older: ignored
    assert entry.counts.open[1] == 1 and entry.counts.scope[1] == 2
    backlog._put(entry, {}, [1], at=6)                  # newer: settles it
    assert entry.counts.open[1] == 0 and entry.counts.open_total == 0


def test_a_slice_takes_untouched_work_first(db):
    """Newest files until their untouched items fill the batch several times
    over — a file whose open items all stumbled does not count toward it, so
    a slice never opens on a stumbler while untouched work is offered."""
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    node = by_id["transcribe"]
    seed_document(conn, 1, pages=1)
    backlog.read(RUN, p, node, False)
    _settle(conn)
    entry = backlog._entries[(RUN, node["node_id"])]
    entry.counts = backlog._Counts()
    for file_id, open_, stumbling in ((30, 4, 4), (20, 8, 0), (10, 50, 0)):
        entry.counts.put(file_id, open_, stumbling, open_, at=0)
    assert backlog.files_for(RUN, node["node_id"], 2) == [30, 20]
    assert backlog.files_for(RUN, node["node_id"], 4) == [30, 20, 10]


def test_settle_writes_down_that_offered_files_owe_nothing(db):
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    seed_document(conn, 1, pages=2)
    node = by_id["transcribe"]
    backlog.read(RUN, p, node, False)
    _settle(conn)
    assert backlog.read(RUN, p, node, False).pending == 2
    backlog.settle(RUN, node["node_id"], [1], backlog.tick())
    assert backlog.read(RUN, p, node, False).pending == 0


def test_a_changed_statement_is_a_new_entry(db):
    """Another graph, gate or live flag is another derivation, and an answer
    to the old one is not served for it."""
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    seed_document(conn, 1, pages=1)
    node = by_id["transcribe"]
    backlog.read(RUN, p, node, False)
    _settle(conn)
    assert backlog.read(RUN, p, node, False) is not None
    gated = copy.deepcopy(p)
    gated.pop("_gates", None)
    [gated_node] = [n for n in gated["nodes"]
                    if n["node_id"] == node["node_id"]]
    gated_node["aspects"] = ["nie-gewaehlt"]
    assert backlog.read(RUN, gated, gated_node, False) is None


def test_the_figure_type_says_its_file(db):
    """Every type the derivation narrows has a file column; one without is
    counted the old way (`scheduler._candidates`)."""
    assert work.file_column(FIGURE) == "file_id"
    assert work.file_column(content.FILE) == "id"


def test_the_seeded_graph_agrees_round_after_round(db):
    """The standard graph has the shapes the demo graph lacks — the text
    router, the merge (`text.compose`, compared by `text_key`), passages, the
    publishes with both halves. Steps finish a few items each round, the way
    their executors leave them (a statement, a result); after every round
    each step's backlog is its full count."""
    from mpa_corpus import aspects as gates
    from mpa_corpus import graph as pipelines
    from mpa_corpus import statements

    conn = db.connect()
    pipelines.ensure_seeded(conn)
    p = pipelines.graph_of(conn, pipelines.active_pipeline(conn)["id"])
    for doc in (1, 2, 3):
        seed_document(conn, doc, pages=3, aspects=(gates.ALL,))
    _agrees(conn, p)

    def port_of(node, item):
        """A router leaves by a named port; alternate between them."""
        ports = sorted({e["from_port"] for e in p["edges"]
                        if e["from_node"] == node["node_id"]} - {"out"})
        return ports[item % len(ports)] if ports else "out"

    owed: set[str] = set()
    for turn in range(6):
        for node in _pending_steps(p):
            unit = work.item_type(p, node)
            for item in work.next_items(conn, p, node, 2):
                owed.add(node["kind"])
                if unit != content.FILE:
                    statements.put(conn, unit, item, node["step_key"],
                                   statements.ROLE_READ,
                                   text=f"{node['node_id']} {item} {turn}")
                seed_outcome(conn, node["step_key"],
                             content.target_kind(unit), item,
                             port_of(node, item))
        conn.commit()
        _settle(conn)
        _agrees(conn, p)
    # The shapes this test is here for were reached, not skipped.
    assert {"text.compose", "store.item", "pdf:layout_route"} <= owed, owed


# --- the scheduler on it ----------------------------------------------------

def _no_counting(*_a, **_kw):
    raise AssertionError("the planner counted the corpus")


def test_the_planner_reads_the_backlog_and_counts_nothing(db, monkeypatch):
    """With the backlog running the planning pass is memory: a step not yet
    swept waits as `counting`, its run is not complete — and a run is never
    closed on a zero nobody has finished counting."""
    from mpa_corpus import graph as pipelines
    from mpa_corpus import runs, scheduler

    conn = db.connect()
    p, by_id = create_pipeline(conn)
    pipelines.set_active(conn, p["id"])
    seed_document(conn, 1, pages=2)
    run = runs.start(conn, pipelines.get_pipeline(conn, p["id"]))
    monkeypatch.setattr(backlog, "running", lambda: True)
    monkeypatch.setattr(work, "pending_count", _no_counting)
    monkeypatch.setattr(work, "has_priority_pending", _no_counting)

    cands, ledger = scheduler._candidates(conn, set(), False)
    assert cands == []
    reasons = scheduler.batching()["schedule"]["nodes"]
    assert reasons[f"{run['id']}:transcribe"]["reason"] == "counting"
    [entry] = [e for e in ledger if int(e["run"]["id"]) == int(run["id"])]
    assert entry["complete"] is False

    _settle(conn)
    cands, ledger = scheduler._candidates(conn, set(), False)
    # Counted now — not dispatched here only because the stand-in plugin has
    # no service to reach.
    swept = scheduler.batching()["schedule"]["nodes"][f"{run['id']}:transcribe"]
    assert swept["reason"] != "counting" and swept["pending"] == 2
    [entry] = [e for e in ledger if int(e["run"]["id"]) == int(run["id"])]
    assert entry["complete"] is True and entry["pending"] > 0


def test_a_slice_offered_finished_files_is_no_failure(db, monkeypatch):
    """The backlog was behind: the slice finds nothing in the files it was
    offered. It writes that down and the step is not held for it."""
    from mpa_corpus import graph as pipelines
    from mpa_corpus import runs, scheduler

    conn = db.connect()
    p, by_id = create_pipeline(conn)
    pipelines.set_active(conn, p["id"])
    pages = seed_document(conn, 1, pages=1)
    run = runs.start(conn, pipelines.get_pipeline(conn, p["id"]))
    monkeypatch.setattr(backlog, "running", lambda: True)
    node = by_id["transcribe"]
    backlog.read(run["id"], p, node, False)
    _settle(conn)
    assert backlog.read(run["id"], p, node, False).pending == 1

    # Done behind the backlog's back, before the feed was taken.
    seed_page_text(conn, pages[0], node["step_key"])
    cand = {"pipeline": p, "node": node, "run_id": run["id"], "batch": 4,
            "model": None, "warm": True, "max_attempts": 3, "active": False}
    assert scheduler._run_slice(conn, cand) == 0
    assert cand["_empty"] is True
    assert backlog.read(run["id"], p, node, False).pending == 0


def test_a_change_to_everything_is_not_complete_until_swept(db):
    """Which projects a domain holds changed: every entry is swept again, and
    none is complete — so no run closes — until its sweep is through."""
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    seed_document(conn, 1, pages=1)
    node = by_id["transcribe"]
    backlog.read(RUN, p, node, False)
    _settle(conn)
    assert backlog.read(RUN, p, node, False).complete
    changes.mark(conn, [changes.EVERYTHING])
    conn.commit()
    backlog._absorb(conn)
    assert not backlog.read(RUN, p, node, False).complete
    _settle(conn)
    assert backlog.read(RUN, p, node, False).complete


def test_an_entry_lives_as_long_as_the_planner_reads_it(db):
    """Dropped when the planner no longer reads it — not after a while: a
    planner whose slots are all busy reads nothing for as long as they are,
    and an entry forgotten then is a sweep from scratch."""
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    seed_document(conn, 1, pages=1)
    for node_id in ("transcribe", "gate"):
        backlog.read(RUN, p, by_id[node_id], False)
    backlog.retain([(RUN, "transcribe")])
    assert set(backlog._entries) == {(RUN, "transcribe")}


def test_the_run_page_reads_what_the_planner_keeps(db, monkeypatch):
    """`work.progress` (and the run page's counter) answer from a swept entry
    asking the same thing, and count nothing."""
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    pages = seed_document(conn, 1, pages=3)
    node = by_id["transcribe"]
    seed_page_text(conn, pages[0], node["step_key"])
    counted = work.progress(conn, p, node)
    backlog.read(RUN, p, node, False)
    _settle(conn)
    monkeypatch.setattr(work, "scope_total", _no_counting)
    monkeypatch.setattr(work, "pending_count", _no_counting)
    assert work.progress(conn, p, node) == counted == \
        {"total": 3, "done": 1, "pending": 2}


def test_a_sweep_says_where_it_stands(db):
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    seed_document(conn, 1, pages=1)
    backlog.read(RUN, p, by_id["transcribe"], False)
    assert backlog.status()["counting"] == 1
    _settle(conn)
    status = backlog.status()
    assert status["complete"] == 1 and status["counting"] == 0
    assert status["sweeping"] == []


def test_a_sweep_grows_its_chunks(db, monkeypatch):
    """A chunk doubles while it stays fast: 64 files from a first chunk of
    one take seven queries, not 64 — on 8040 fixed chunks of 500 files made
    a sweep of 168k files a day long."""
    monkeypatch.setattr(backlog, "SWEEP_START", 1)
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    for doc in range(1, 65):
        seed_document(conn, doc, pages=1)
    changes.take(conn)
    node = by_id["transcribe"]
    backlog.read(RUN, p, node, False)
    _settle(conn)
    entry = backlog._entries[(RUN, node["node_id"])]
    assert entry.complete and entry.chunks <= 7
    assert backlog.read(RUN, p, node, False).pending == 64


def test_a_slow_chunk_names_its_statement(db, monkeypatch, caplog):
    monkeypatch.setattr(backlog, "SLOW_CHUNK_S", -1.0)
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    seed_document(conn, 1, pages=1)
    backlog.read(RUN, p, by_id["transcribe"], False)
    with caplog.at_level("WARNING", logger="mpa_corpus.backlog"):
        _settle(conn)
    told = [r.getMessage() for r in caplog.records if "to EXPLAIN" in r.getMessage()]
    assert len(told) == 1 and "SELECT u.id FROM" in told[0]


def test_the_threads_sweep_and_follow_the_feed(db):
    """The same, on the threads the scheduler starts: a step is swept, a
    write comes back through the feed — and a thread that died is started
    again by the next `start`."""
    import time as clock

    conn = db.connect()
    p, by_id = create_pipeline(conn)
    pages = seed_document(conn, 1, pages=2)
    node = by_id["transcribe"]

    def until(test):
        deadline = clock.monotonic() + 10
        while clock.monotonic() < deadline:
            reading = backlog.read(RUN, p, node, False)
            if reading is not None and test(reading):
                return reading
            clock.sleep(0.05)
        raise AssertionError(backlog.status())

    # The planner's first pass: the feed takes nothing before it.
    backlog.read(RUN, p, node, False)
    backlog.retain([(RUN, node["node_id"])])
    backlog.start()
    try:
        assert backlog.running() and backlog.status()["threads"] == 3
        until(lambda r: r.complete and r.pending == 2)
        seed_page_text(conn, pages[0], node["step_key"])
        until(lambda r: r.pending == 1)
        backlog._threads[0].join(0)      # nothing to join: it runs
        backlog.stop()
        assert not backlog.running()
        backlog.start()
        assert backlog.running()
    finally:
        backlog.stop()


def test_a_change_too_large_to_ask_about_is_swept_again(db, monkeypatch):
    """A recompute that drops a step's results over thousands of files is
    one take of thousands of files. Asked about file by file, for every step
    on the one feed thread, it ramped the fleet for twenty minutes
    (2026-12-18); swept again in ranges it is a pass of minutes. Until that
    pass is through nothing is complete, so no run closes on a stale zero,
    and the count is the full count when it is."""
    monkeypatch.setattr(backlog, "RESWEEP_FILES", 2)
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    first = seed_document(conn, 1, pages=1)
    second = seed_document(conn, 2, pages=1)
    node = by_id["transcribe"]
    key = node["step_key"]
    backlog.read(RUN, p, node, False)
    _settle(conn)
    seed_page_text(conn, first[0], key)
    seed_page_text(conn, second[0], key)
    _settle(conn)
    assert backlog.read(RUN, p, node, False) == backlog.Reading(0, True)

    asked = []
    real = backlog._ask
    monkeypatch.setattr(backlog, "_ask", lambda conn, entry, within: (
        asked.append(within), real(conn, entry, within))[1])
    conn.execute("DELETE FROM step_results WHERE step_key = ?", (key,))
    conn.commit()
    backlog._absorb(conn)
    assert not backlog.read(RUN, p, node, False)        # counting, no zero
    assert asked == []                                  # no delta was asked
    _settle(conn)
    assert all(w.file_range for w in asked)
    assert backlog.read(RUN, p, node, False) == backlog.Reading(
        work.pending_count(conn, p, node), True)


def test_a_pass_under_way_starts_over_after_a_large_change(db, monkeypatch):
    """A pass that began before the change may already have asked about a
    changed file; the chunk being asked is recorded, then the pass begins
    again at the newest file."""
    monkeypatch.setattr(backlog, "RESWEEP_FILES", 2)
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    seed_document(conn, 1, pages=1)
    node = by_id["transcribe"]
    backlog.read(RUN, p, node, False)
    entry = backlog._entries[(RUN, node["node_id"])]
    with backlog._lock:
        entry.sweeping, entry.below = True, 10
        backlog._sweep_again(entry)
    assert entry.restart and entry.below == 10
    assert backlog._record_chunk(entry, 5, 0.1) is False
    assert entry.below is None and entry.resweep and not entry.restart
    assert not entry.complete


def test_the_files_that_owe_are_walked_without_walking_every_id():
    """`_choose` walks the files that owe something newest first; it walked
    every file id under the lock on every offer (400,000 on the house
    installation). The block index must give exactly the plain walk."""
    import random

    counts = backlog._Counts()
    rng = random.Random(7)
    for at in range(4000):
        file_id = rng.randrange(0, 5 * backlog.BLOCK)
        open_ = rng.choice((0, 0, 1, 3))
        counts.put(file_id, open_, 0, open_, at)
    plain = [f for f in range(len(counts.open) - 1, -1, -1) if counts.open[f]]
    assert list(counts.owing_newest_first()) == plain
    assert sum(counts.owing) == len(plain)

