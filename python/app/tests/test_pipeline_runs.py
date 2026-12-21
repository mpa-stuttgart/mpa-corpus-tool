"""The run ledger: what the runs page can promise.

A run is a VERSION of a pipeline and the thing that computes (0059). It is
started deliberately, it carries the graph it was started on, and an edit to
the draft takes nothing away from it. Results stay keyed by step, so a run
NAMES its keys rather than owning copies — which is what lets two runs of one
pipeline stand side by side and what makes going back free.

The bookkeeping still has to match the pending counts: a run that closed with
work left, or one that stayed open with none, would show the page a machine
that is not the one running.
"""
from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from backend.api.routes import pipelines as pipelines_api
from mpa_corpus import content
from mpa_corpus import graph as pipelines, runs
from mpa_corpus.testing import demo_graph as _graph


def _embed_graph():
    """The shared graph with the projection's VECTOR half switched on. A
    pipeline becomes a data state only through the vectors a research
    retrieves from — without them there is nothing to point a pin at.

    It was a node of its own until the two were merged; the vector and the
    text it is a vector of are one step now, so this is a parameter."""
    nodes, edges = _graph()
    for n in nodes:
        if n["node_id"] == "project":
            n["params"] = {**n["params"], "embed": True,
                           "model": "qwen3-embedding:4b"}
    return nodes, edges


def _keys(pipeline: dict) -> dict[str, str]:
    return {n["node_id"]: n["step_key"] for n in pipeline["nodes"]}


def _seed_vectors(conn, step_key: str) -> None:
    """One page with one vector under a step — the holdings a pin points at."""
    conn.execute(
        "INSERT OR IGNORE INTO projects (id, name, primary_file_id, created_at,"
        " updated_at) VALUES (1, 'MPA_903_4711.pdf', 1,"
        " '2026-08-21T00:00:00Z', '2026-08-21T00:00:00Z')")
    conn.execute(
        "INSERT OR IGNORE INTO files (id, project_id, name, path_in_project,"
        " content_type, storage_plugin, storage_ref, filename, doc_type,"
        " parts, part_type) VALUES (1, 1, 'MPA_903_4711.pdf',"
        " 'MPA_903_4711.pdf', 'application/pdf', 'builtin',"
        " 'MPA_903_4711.pdf', 'MPA_903_4711.pdf', 'Bericht', 1,"
        " 'mpa/page')")
    conn.execute(
        "INSERT OR IGNORE INTO items (id, file_id, file_version, type, ordinal,"
        " locator, step_key, created_at) VALUES (10, 1, 1, ?, 0,"
        " '{\"page_no\": 1}', 'divider', '2026-08-21T00:00:00Z')",
        (content.PAGE,))
    conn.execute(
        "INSERT OR REPLACE INTO item_vectors (item_type, item_id, step_key,"
        " model, dim, vector, embedded_at) VALUES (?, 10, ?, ?, 2, ?, ?)",
        (content.PAGE, step_key, "qwen3-embedding:4b",
         b"\x00\x00\x00\x00\x00\x00\x00\x00", "2026-08-16T00:00:00Z"))
    conn.commit()


def test_a_saved_graph_does_not_start_itself(db):     # noqa: F811
    """The rule the whole change is about: drawing a pipeline is not running
    it. Nothing exists to schedule until somebody starts a version."""
    nodes, edges = _graph()
    conn = db.connect()
    p = pipelines.create(conn, "Entwurf", nodes, edges)

    assert runs.list_runs(conn, p["id"]) == []
    assert runs.current(conn, p["id"]) is None
    assert runs.schedulable(conn) == []

    run = runs.start(conn, p)
    assert run["status"] == "running"
    assert [r["id"] for r in runs.schedulable(conn)] == [run["id"]]
    conn.close()


def test_reconcile_closes_a_run_at_zero(db):     # noqa: F811
    nodes, edges = _graph()
    conn = db.connect()
    p = pipelines.create(conn, "Lauf", nodes, edges)
    run = runs.start(conn, p)

    runs.reconcile(conn, p, run, pending_total=7)
    assert runs.get_run(conn, run["id"])["status"] == "running"

    runs.reconcile(conn, p, run, pending_total=0)
    closed = runs.list_runs(conn, p["id"])[0]
    assert closed["status"] == "done"
    assert closed["finished_at"]
    assert {n["node_id"] for n in closed["summary"]["nodes"]} \
        >= {"transcribe", "describe", "meta"}
    conn.close()


def test_only_the_adopted_run_takes_work_that_arrives_later(db):     # noqa: F811
    """A finished run and a new file. The state somebody adopted picks it up by
    itself — that is what adopting buys. Every other finished run waits to be
    resumed, because computing on a version nobody asked for spends a GPU."""
    conn = db.connect()
    p = pipelines.create(conn, "Nachzug", *_embed_graph())
    run = runs.start(conn, p)
    assert runs.reconcile(conn, p, run, pending_total=0) == "closed"
    closed = runs.get_run(conn, run["id"])
    assert closed["status"] == "done"

    assert runs.reconcile(conn, p, closed, pending_total=4, adopted=False) is None
    assert runs.get_run(conn, run["id"])["status"] == "done"

    # Said, because the scheduler looks again at once instead of idling.
    assert runs.reconcile(conn, p, closed, pending_total=4,
                          adopted=True) == "reopened"
    reopened = runs.get_run(conn, run["id"])
    assert reopened["status"] == "running" and reopened["finished_at"] is None
    conn.close()


def test_a_run_that_computes_again_carries_no_summary_of_its_last_close(db):     # noqa: F811
    """A summary is the count AT THE END, and a run that has been reopened has
    no end. Left standing it is the one thing every reader prefers to the live
    numbers — and on a fresh instance it says zero for everything: the first
    tick finds nothing pending because nothing has been ingested yet, the run
    closes on an empty corpus, and the files arriving a minute later reopen it
    under that snapshot. The graph then shows the work and the panel beside it
    shows 0 / 0, for the rest of the run."""
    conn = db.connect()
    p = pipelines.create(conn, "Nachtrag", *_embed_graph())
    run = runs.start(conn, p)

    runs.reconcile(conn, p, run, pending_total=0)
    closed = runs.get_run(conn, run["id"])
    assert closed["summary"] is not None, "a closed run freezes its count"

    runs.reconcile(conn, p, closed, pending_total=4, adopted=True)
    reopened = runs.get_run(conn, run["id"])
    assert reopened["status"] == "running"
    assert reopened["summary"] is None

    # And the other half: resuming by hand is the same move.
    runs.reconcile(conn, p, reopened, pending_total=0)
    assert runs.get_run(conn, run["id"])["summary"] is not None
    assert runs.resume(conn, run["id"])["summary"] is None
    conn.close()


def test_an_open_run_is_counted_now_and_not_read_back(db):     # noqa: F811
    """The reader's half of the rule. Whatever stands in the column, a run that
    has not finished is counted at this moment — so a stale row can never
    resurface, whichever way it got there."""
    from backend.api.routes.pipelines import _run_row

    conn = db.connect()
    p = pipelines.create(conn, "Jetzt", *_embed_graph())
    run = runs.start(conn, p)
    conn.execute(
        "UPDATE pipeline_runs SET summary = ? WHERE id = ?",
        (json.dumps({"captured_at": "2026-08-28T00:00:00Z",
                     "nodes": [{"node_id": "meta", "label": "meta",
                                "kind": "llm.extract", "done": 0, "total": 0}]}),
         int(run["id"])))
    conn.commit()

    row = _run_row(runs.get_run(conn, run["id"]), None, None, conn)
    assert row["summary"] is None, \
        "an open run's numbers are asked for when its row opens, not polled"
    pipelines_api.require_machine, machine = (lambda *a, **k: None,
                                              pipelines_api.require_machine)
    try:
        counted = {n["node_id"] for n in
                   pipelines_api.api_run_summary(run["id"], None)["summary"]["nodes"]}
    finally:
        pipelines_api.require_machine = machine
    assert counted != {"meta"}, "the frozen row was preferred to the live count"
    conn.close()


def test_the_poll_draws_only_the_pipeline_on_screen(db):     # noqa: F811
    """Every other pipeline of the group is a row of the picker: drawing
    each graph with its counters on every poll was paid for pictures nobody
    was looking at (2026-12-18)."""
    conn = db.connect()
    first = pipelines.create(conn, "Erste", *_embed_graph())
    second = pipelines.create(conn, "Zweite", *_embed_graph())
    payload = pipelines_api._runs_payload(conn, now=0.0, focus=second["id"])
    rows = {p["name"]: p for p in payload["pipelines"]}
    assert rows["Zweite"]["drawn"] and rows["Zweite"]["nodes"]
    assert not rows["Erste"]["drawn"] and rows["Erste"]["nodes"] == []
    assert rows["Erste"]["node_count"] == len(first["nodes"])
    conn.close()


def test_a_run_that_exists_keeps_its_numbers(db):     # noqa: F811
    """The numbers under a run row belong to the run, and a run that still
    exists still has them.

    Halting one used to lose them for good. `stop` set `finished_at` without
    writing a summary, and everything that reads a run prefers the stored
    summary the moment there IS a finish — so a stopped run answered "no step
    data recorded for this run" while its results sat untouched under its own
    step keys the whole time. Two halves: a stop freezes the count like every
    other close, and a finished row that somehow has none gets one counted and
    written back rather than left blank for ever."""
    from backend.api.routes.pipelines import _run_row

    conn = db.connect()
    p = pipelines.create(conn, "Angehalten", *_embed_graph())
    run = runs.start(conn, p)

    stopped = runs.stop(conn, run["id"])
    assert stopped["summary"] is not None, "a stop freezes the count too"
    assert {n["node_id"] for n in stopped["summary"]["nodes"]} \
        >= {"transcribe", "describe", "meta"}

    # And the repair, for every run halted before the stop wrote one.
    conn.execute("UPDATE pipeline_runs SET summary = NULL WHERE id = ?",
                 (int(run["id"]),))
    conn.commit()
    row = _run_row(runs.get_run(conn, run["id"]), None, None, conn)
    assert {n["node_id"] for n in row["summary"]["nodes"]} \
        >= {"transcribe", "describe", "meta"}
    # Counted once: it is in the column afterwards, not recomputed per poll.
    assert runs.get_run(conn, run["id"])["summary"] is not None
    conn.close()


def test_a_stop_sticks_and_a_resume_lifts_it(db):     # noqa: F811
    """Stopping is an instruction. New work must not undo it, or the button
    would be a suggestion; only a person lifts it. (The adopted run is the
    exception, and cannot be stopped at all — see below.)"""
    conn = db.connect()
    p = pipelines.create(conn, "Halt", *_embed_graph())
    run = runs.start(conn, p)

    stopped = runs.stop(conn, run["id"])
    assert stopped["status"] == "stopped" and stopped["finished_at"]
    assert runs.schedulable(conn) == []

    runs.reconcile(conn, p, stopped, pending_total=9, adopted=False)
    assert runs.get_run(conn, run["id"])["status"] == "stopped"

    assert runs.resume(conn, run["id"])["status"] == "running"
    assert [r["id"] for r in runs.schedulable(conn)] == [run["id"]]
    conn.close()


def test_an_edit_takes_nothing_away_from_a_running_version(db):     # noqa: F811
    """The reason a run carries its graph. Editing the draft used to close the
    open run as `superseded` — the work basis really was gone, because the
    graph existed only at head. The run keeps computing its own version now,
    and what changed is what the NEXT start would snapshot."""
    nodes, edges = _graph()
    conn = db.connect()
    p = pipelines.create(conn, "Edit", nodes, edges)
    run = runs.start(conn, p)
    old_meta = _keys(p)["meta"]

    for n in nodes:
        if n["node_id"] == "meta":
            n["params"]["model"] = "qwen3:8b"
    after = pipelines.save_graph(conn, p["id"], nodes, edges)

    live = runs.get_run(conn, run["id"])
    assert live["status"] == "running"
    assert {n["node_id"]: n["step_key"]
            for n in live["graph"]["nodes"]}["meta"] == old_meta
    assert _keys(after)["meta"] != old_meta
    # And the draft is no longer any run's version: there is nothing current.
    assert runs.current(conn, p["id"]) is None
    conn.close()


def test_the_current_run_is_the_one_the_draft_would_start(db):     # noqa: F811
    """Undoing an edit brings the run back as the current one — it is the same
    graph, the same keys, the same results, so there is nothing to recompute
    and nothing to start again."""
    nodes, edges = _graph()
    conn = db.connect()
    p = pipelines.create(conn, "Zurueck", nodes, edges)
    run = runs.start(conn, p)
    assert runs.current(conn, p["id"])["id"] == run["id"]

    for n in nodes:
        if n["node_id"] == "meta":
            n["params"]["model"] = "qwen3:8b"
    pipelines.save_graph(conn, p["id"], nodes, edges)
    assert runs.current(conn, p["id"]) is None

    for n in nodes:
        if n["node_id"] == "meta":
            n["params"]["model"] = "qwen3:32b"
    pipelines.save_graph(conn, p["id"], nodes, edges)
    assert runs.current(conn, p["id"])["id"] == run["id"]

    # Layout is not a version: moving a card leaves the run current.
    for n in nodes:
        n["pos_x"] += 40
    pipelines.save_graph(conn, p["id"], nodes, edges)
    assert runs.current(conn, p["id"])["id"] == run["id"]
    conn.close()


def test_run_numbers_follow_the_order(db):     # noqa: F811
    nodes, edges = _graph()
    conn = db.connect()
    p = pipelines.create(conn, "Folge", nodes, edges)
    first = runs.start(conn, p)
    runs.reconcile(conn, p, first, pending_total=0)
    for n in nodes:
        if n["node_id"] == "meta":
            n["params"]["model"] = "qwen3:8b"
    runs.start(conn, pipelines.save_graph(conn, p["id"], nodes, edges))
    listed = runs.list_runs(conn, p["id"])
    assert [(r["number"], r["status"]) for r in listed] \
        == [(2, "running"), (1, "done")]
    conn.close()


def test_paused_pipeline_is_counted_but_not_scheduled(db, monkeypatch):     # noqa: F811
    """The one interaction that matters: pausing keeps the run ledger honest
    (the work is still there) while the scheduler leaves the pipeline alone."""
    from mpa_corpus import scheduler as analysis_worker
    from mpa_corpus import work as work_mod

    nodes, edges = _graph()
    conn = db.connect()
    p = pipelines.create(conn, "Pausiert", nodes, edges)
    runs.start(conn, p)
    monkeypatch.setattr(work_mod, "pending_count", lambda c, pl, n, active=False, cap=None: 4)

    def pending_of(ledger):
        return sum(e["pending"] for e in ledger
                   if e["pipeline"]["id"] == p["id"])

    cands, ledger = analysis_worker._candidates(conn, set(), False)
    assert pending_of(ledger) > 0
    assert any(c["pipeline"]["id"] == p["id"] for c in cands)

    pipelines.set_paused(conn, p["id"], True)
    cands, ledger = analysis_worker._candidates(conn, set(), False)
    assert pending_of(ledger) > 0
    assert not any(c["pipeline"]["id"] == p["id"] for c in cands)

    pipelines.set_paused(conn, p["id"], False)
    cands, _ = analysis_worker._candidates(conn, set(), False)
    assert any(c["pipeline"]["id"] == p["id"] for c in cands)
    conn.close()


def test_runs_payload_ships_the_drawable_graph(db):     # noqa: F811
    """The runs page draws the editor's canvas, so the payload must carry every
    node — pass-through ones included, without them the edges dangle — with
    display-ready fields, plus the edges themselves."""
    nodes, edges = _graph()
    conn = db.connect()
    pipelines.create(conn, "Zeichnung", nodes, edges)

    payload = pipelines_api._runs_payload(conn, now=0.0)
    p = next(pl for pl in payload["pipelines"] if pl["name"] == "Zeichnung")
    by_id = {n["node_id"]: n for n in p["nodes"]}

    source = by_id["source"]
    assert source["trackable"] is False
    assert source["total"] == 0 and source["rate_per_min"] is None
    assert source["ports"] == ["out"] and source["inputs"] == []
    # By NAME, not as a boolean: the run canvas routes an edge to the port it
    # lands on, and what a port is called says what the edge on it means — a
    # projection reads a reading (2026-09-04).
    assert by_id["project"]["inputs"] == ["text"]

    for e in p["edges"]:
        assert e["from_node"] in by_id and e["to_node"] in by_id
        assert e["waypoints"] == []

    # Display-ready fields: the page has no access to the admin node-types
    # route, so model, content type and ports must arrive resolved.
    assert by_id["transcribe"]["model"] == "qwen3.6:35b-a3b"
    assert by_id["project"]["model"] is None
    assert by_id["gate"]["ports"] == ["has_graphics", "text_only", "error"]
    assert by_id["transcribe"]["input_type"] == "mpa/page"
    assert by_id["transcribe"]["inputs"] == ["in"]
    assert all(n["label"] is None for n in p["nodes"])
    assert (by_id["meta"]["pos_x"], by_id["meta"]["pos_y"]) == (300, 0)

    order = [n["node_id"] for n in p["nodes"]]
    assert order.index("source") < order.index("transcribe")
    assert p["slices"] == []
    assert p["edge_counts"] == {}
    conn.close()


def test_runs_payload_resolves_dynamic_ports_and_default_models(db):     # noqa: F811
    """User-declared classifier outcomes become ports, and a model left at its
    registry default still arrives as the concrete name it runs with."""
    nodes = [
        {"node_id": "source", "kind": "source.documents", "params": {},
         "pos_x": 0, "pos_y": 0},
        {"node_id": "classify", "kind": "llm.classify",
         "params": {"outcomes": [{"id": "schwierig"}]},
         "pos_x": 100, "pos_y": 0},
        {"node_id": "structure", "kind": "vision.structure", "params": {},
         "pos_x": 200, "pos_y": 0},
    ]
    conn = db.connect()
    pipelines.create(conn, "Dynamisch", nodes, [])

    payload = pipelines_api._runs_payload(conn, now=0.0)
    p = next(pl for pl in payload["pipelines"] if pl["name"] == "Dynamisch")
    by_id = {n["node_id"]: n for n in p["nodes"]}

    assert by_id["classify"]["ports"] == ["schwierig", "other", "error"]
    assert by_id["classify"]["model"] == "qwen3.6:35b-a3b"
    assert by_id["structure"]["model"] == "paddleocr-vl"
    conn.close()


def test_schedule_snapshot_names_a_reason_for_every_step(db, monkeypatch):     # noqa: F811
    """The runs page has to answer "why is nothing happening at that step".
    So the scheduler publishes its whole ranking: a rank for what it would run
    next, a machine-readable reason for everything it passed over."""
    from mpa_corpus import scheduler as analysis_worker
    from mpa_corpus import work as work_mod

    nodes, edges = _graph()
    conn = db.connect()
    p = pipelines.create(conn, "Reihung", nodes, edges)
    run = runs.start(conn, p)
    monkeypatch.setattr(work_mod, "pending_count", lambda c, pl, n, active=False, cap=None: 4)

    analysis_worker._candidates(conn, set(), False)
    # The ranking is keyed by RUN since 0059: two versions of one pipeline
    # share their node ids, so a key made of the pipeline id would have them
    # overwriting each other.
    by_node = {k.split(":", 1)[1]: v
               for k, v in analysis_worker.batching()["schedule"]["nodes"].items()
               if k.startswith(f"{run['id']}:")}

    # Runnable steps are ranked, densely, best first.
    ranked = sorted((e for e in by_node.values() if e["reason"] is None),
                    key=lambda e: e["rank"])
    assert [e["rank"] for e in ranked] == list(range(1, len(ranked) + 1))
    assert ranked[0]["score"] >= ranked[-1]["score"]
    assert all(e["pending"] == 4 for e in ranked)
    # The operating parameters travel with it — that IS the batching.
    assert all(e["batch"] >= 1 and e["max_attempts"] >= 1 for e in ranked)

    # A cold model below its minimum batch is the classic "nothing happens
    # although there is work" — and it must say so instead of staying silent.
    for n in nodes:
        if n["node_id"] == "describe":
            n["params"]["min_batch"] = 99
    edited = pipelines.save_graph(conn, p["id"], nodes, edges)
    run2 = runs.start(conn, edited)
    analysis_worker._candidates(conn, set(), False)
    snapshot = analysis_worker.batching()["schedule"]["nodes"]
    assert snapshot[f"{run2['id']}:describe"]["reason"] == "cold_below_min_batch"

    # A warm model has no cold start to protect, so the minimum does not apply.
    analysis_worker._candidates(conn, {"qwen3.6:35b-a3b"}, False)
    warm = analysis_worker.batching()["schedule"]["nodes"][f"{run2['id']}:describe"]
    assert warm["reason"] is None and warm["warm"] is True
    conn.close()


def test_schedule_snapshot_reports_the_pauses(db, monkeypatch):     # noqa: F811
    """Paused is a reason like any other: the step keeps its pending count and
    says why it is out of the running."""
    from mpa_corpus import scheduler as analysis_worker
    from mpa_corpus import work as work_mod

    nodes, edges = _graph()
    conn = db.connect()
    p = pipelines.create(conn, "Bremse", nodes, edges)
    run = runs.start(conn, p)
    monkeypatch.setattr(work_mod, "pending_count", lambda c, pl, n, active=False, cap=None: 4)

    pipelines.set_paused(conn, p["id"], True)
    analysis_worker._candidates(conn, set(), False)
    paused = analysis_worker.batching()["schedule"]["nodes"]
    assert paused[f"{run['id']}:describe"]["reason"] == "paused"
    assert paused[f"{run['id']}:describe"]["pending"] == 4

    pipelines.set_paused(conn, p["id"], False)
    analysis_worker._candidates(conn, set(), True)
    braked = analysis_worker.batching()["schedule"]["nodes"]
    assert braked[f"{run['id']}:describe"]["reason"] == "models_paused"
    conn.close()


def test_a_step_waits_for_what_its_kind_needs_installed(db, monkeypatch):  # noqa: F811
    """A kind that names a capability the machine has not got is held back, and
    the ranking says which name it was.

    This used to be one kind spelled out in the scheduler — `ocr.tesseract`,
    with a probe of its own in the main loop and a reason called `ocr_missing`.
    Nothing here knows what a capability is for."""
    from mpa_corpus import capabilities
    from mpa_corpus import nodes as node_types
    from mpa_corpus import scheduler as analysis_worker
    from mpa_corpus import work as work_mod

    nodes, edges = _graph()
    conn = db.connect()
    p = pipelines.create(conn, "Fehlt", nodes, edges)
    run = runs.start(conn, p)
    monkeypatch.setattr(work_mod, "pending_count", lambda c, pl, n, active=False, cap=None: 3)

    import dataclasses
    describe = node_types.get("vision.describe")
    monkeypatch.setitem(node_types.NODE_TYPES, "vision.describe",
                        dataclasses.replace(describe, requires="imaginary-binary"))
    capabilities.register("imaginary-binary", lambda: False)
    capabilities.forget()
    try:
        analysis_worker._candidates(conn, set(), False)
        held = analysis_worker.batching()["schedule"]["nodes"][f"{run['id']}:describe"]
        assert held["reason"] == "not_ready"
        assert held["requires"] == "imaginary-binary"
        # Held, not hidden: the work is still counted, so the run does not
        # close and nobody reads it as finished.
        assert held["pending"] == 3

        capabilities.register("imaginary-binary", lambda: True)
        capabilities.forget()
        analysis_worker._candidates(conn, set(), False)
        freed = analysis_worker.batching()["schedule"]["nodes"][f"{run['id']}:describe"]
        assert freed["reason"] is None
    finally:
        capabilities.forget()
    conn.close()


def _slice_in_flight_and_slot_run(analysis_worker, p, run):
    # A slice in flight on `describe`, with its 32 items.
    analysis_worker._set_slice({
        "seq": 1, "pipeline_id": p["id"], "run_id": run["id"],
        "node_id": "describe",
        "label": "describe", "kind": "vision.describe", "model": "m",
        "warm": True, "size": 32, "batch": 32,
        "item_ids": list(range(1, 33)),
        "max_attempts": 3, "started_at": time.time() - 12})
    analysis_worker._record_slot({
        "pipeline_id": p["id"], "run_id": run["id"],
        "node_id": "transcribe", "label": "transcribe",
        "kind": "pdf:transcribe", "model": "m", "warm": True,
        "items": 32, "done": 32, "error": False,
        "started_at": time.time() - 300,
        "finished_at": time.time() - 240, "dur_s": 60.0})


def test_runs_payload_carries_the_batching(db, monkeypatch):     # noqa: F811
    """What the page draws under the graph: the slot ranking per node, the
    slice in flight (progress counted against the reading it started from) and
    the slots that have run."""
    from mpa_corpus import scheduler as analysis_worker
    from mpa_corpus import work as work_mod

    nodes, edges = _graph()
    conn = db.connect()
    p = pipelines.create(conn, "Scheiben", nodes, edges)
    run = runs.start(conn, p)
    monkeypatch.setattr(work_mod, "pending_count", lambda c, pl, n, active=False, cap=None: 6)
    analysis_worker._candidates(conn, set(), False)
    analysis_worker.forget_slots()      # module state: start from a clean strip

    _slice_in_flight_and_slot_run(analysis_worker, p, run)
    # The cards read their numbers off the counter (`backend.data.counts`).
    from backend.data import counts
    monkeypatch.setattr(
        counts, "progress",
        lambda c, pl, n, active, until: {"total": 500, "done": 117,
                                         "pending": 6})

    # Fifteen of its own items are still owed.
    asked = []
    monkeypatch.setattr(
        work_mod, "open_among",
        lambda c, pl, n, ids, active=False: asked.append(list(ids)) or 15)

    payload = pipelines_api._runs_payload(conn, now=0.0)
    pl = next(x for x in payload["pipelines"] if x["name"] == "Scheiben")
    by_id = {n["node_id"]: n for n in pl["nodes"]}

    assert by_id["describe"]["sched"]["reason"] is None
    assert by_id["describe"]["sched"]["rank"] >= 1
    assert by_id["describe"]["sched"]["batch"] >= 1
    # Fifteen of the 32 still owed: seventeen are through. Asked of the
    # slice's own items, which stay on the server.
    [in_flight] = pl["slices"]
    assert in_flight["node_id"] == "describe"
    assert in_flight["done"] == 17
    assert asked == [list(range(1, 33))]
    assert "item_ids" not in in_flight
    assert in_flight["size"] == 32
    assert in_flight["started_ago_s"] >= 10
    monkeypatch.setattr(pipelines_api, "require_machine", lambda *a, **k: None)
    strip = pipelines_api.api_run_slots(pl["run_id"], None)
    assert [s["node_id"] for s in strip["slots"]] == ["transcribe"]
    assert strip["slots"][0]["dur_s"] == 60.0

    analysis_worker._set_slice(None)
    after = pipelines_api._runs_payload(conn, now=0.0)
    assert next(x for x in after["pipelines"]
                if x["name"] == "Scheiben")["slices"] == []
    conn.close()


def test_every_slice_in_flight_is_served(db, monkeypatch):     # noqa: F811
    """With more than one planner slot, more than one slice is in flight. The
    payload carries all of them: serving only the first left every long model
    slice off the strip and off the canvas until it finished, and what was
    drawn instead were the cheap steps squeezing in beside it. And a step may
    have several (`MPA_SCHEDULER_STEP_SLICES`): keyed by node they collapsed
    into one, and the payload said one slice per step whatever ran."""
    import threading

    from backend.data import counts
    from mpa_corpus import scheduler as analysis_worker

    nodes, edges = _graph()
    conn = db.connect()
    p = pipelines.create(conn, "Breit", nodes, edges)
    run = runs.start(conn, p)
    monkeypatch.setattr(
        counts, "progress",
        lambda c, pl, n, active, until: {"total": 50, "done": 10, "pending": 40})

    release = threading.Event()
    registered = threading.Barrier(4)

    def in_flight(seq, node_id):
        analysis_worker._set_slice({
            "seq": seq, "pipeline_id": p["id"], "run_id": run["id"],
            "node_id": node_id, "label": node_id, "kind": "k", "model": None,
            "warm": True, "size": 8, "batch": 8, "item_ids": [],
            "max_attempts": 3, "started_at": time.time() - seq, "item": None})
        registered.wait()
        release.wait()
        analysis_worker._set_slice(None)

    threads = [threading.Thread(target=in_flight, args=(seq, node_id))
               for seq, node_id in ((1, "describe"), (2, "transcribe"),
                                    (3, "describe"))]
    for th in threads:
        th.start()
    try:
        registered.wait()
        payload = pipelines_api._runs_payload(conn, now=0.0)
        pl = next(x for x in payload["pipelines"] if x["name"] == "Breit")
        assert [s["node_id"] for s in pl["slices"]] == ["describe", "transcribe",
                                                       "describe"]
        assert all("started_at" not in s and s["started_ago_s"] >= 0
                   for s in pl["slices"])
    finally:
        release.set()
        for th in threads:
            th.join()
    conn.close()


def test_runs_status_is_the_rail_bits(db, monkeypatch):     # noqa: F811
    """The rail's poll: `open` while any run is, `computing` only while the
    machine is actually moving work (slice in flight or runnable candidate),
    `held` while everything open is braked. An open run whose steps merely
    wait keeps the button without the pulse."""
    from mpa_corpus import scheduler as analysis_worker
    from mpa_corpus import work as work_mod

    nodes, edges = _graph()
    conn = db.connect()
    p = pipelines.create(conn, "Puls", nodes, edges)
    run = runs.start(conn, p)
    runs.stop(conn, run["id"])          # a defined start: nothing computing

    # This graph has no `human.review` step, so the review census is empty
    # throughout. Asserted along with the rest rather than projected away: a
    # queue leaking in from another pipeline would show up right here.
    quiet = {"reviews": [], "reviews_pending": 0}

    try:
        # Defined start: empty schedule, not halted, nothing in flight.
        analysis_worker._publish_schedule([])
        analysis_worker._set_slice(None)

        assert pipelines_api._runs_status(conn) \
            == {"open": False, "computing": False, "held": False, "computing_pipelines": [], **quiet}

        # Open run, but the scheduler has nothing runnable: still, not held —
        # the button shows, the dot does not pulse.
        runs.resume(conn, run["id"])
        assert pipelines_api._runs_status(conn) \
            == {"open": True, "computing": False, "held": False, "computing_pipelines": [], **quiet}

        # A runnable candidate in the schedule: the machine moves — pulse.
        monkeypatch.setattr(work_mod, "pending_count", lambda c, pl, n, active=False, cap=None: 4)
        analysis_worker._candidates(conn, set(), False)
        assert pipelines_api._runs_status(conn) \
            == {"open": True, "computing": True, "held": False, "computing_pipelines": [p["id"]], **quiet}

        # Pause keeps the run open but takes the pipeline out of `active`,
        # whatever the stale schedule still lists: held.
        pipelines.set_paused(conn, p["id"], True)
        assert pipelines_api._runs_status(conn) \
            == {"open": True, "computing": False, "held": True, "computing_pipelines": [], **quiet}
        pipelines.set_paused(conn, p["id"], False)

        # Both master brakes on: held, no pulse.
        analysis_worker._publish_schedule([], models_paused=True)
        assert pipelines_api._runs_status(conn) \
            == {"open": True, "computing": False, "held": True, "computing_pipelines": [], **quiet}
        analysis_worker._publish_schedule([])

        # A slice in flight is movement even without a fresh schedule.
        analysis_worker._set_slice({"pipeline_id": p["id"], "run_id": run["id"],
                                    "node_id": "x",
                                    "started_at": time.time()})
        assert pipelines_api._runs_status(conn)["computing"] is True
        analysis_worker._set_slice(None)

        runs.reconcile(conn, p, runs.get_run(conn, run["id"]), pending_total=0)
        assert pipelines_api._runs_status(conn) \
            == {"open": False, "computing": False, "held": False, "computing_pipelines": [], **quiet}
    finally:
        # Module state must not leak into the neighbouring tests.
        analysis_worker._publish_schedule([])
        analysis_worker._set_slice(None)
    conn.close()


@pytest.fixture()
def client(db):     # noqa: F811
    from backend.api import app
    with TestClient(app) as c:
        yield c


def test_the_runs_endpoint_is_admin_only(client):
    """Watching the machine work is admin, like steering it (the pause below)."""
    assert client.get("/api/pipelines/runs").status_code == 401


def test_the_runs_status_endpoint_is_admin_only(client):
    """The rail polls this only for an admin, and the button is an admin's."""
    assert client.get("/api/pipelines/runs/status").status_code == 401


def test_pause_endpoint_requires_admin(client):
    res = client.post("/api/admin/pipelines/1/pause", json={"paused": True})
    assert res.status_code == 401


def test_public_configs_lists_the_data_states_to_a_reader(client, db, sign_in):  # noqa: F811
    """The composer's switch reads /api/configs as any signed-in reader (since
    2026-10-14 nothing answers anonymously): the RUNS by name,
    their pipeline only as the origin badge — no params, no prompts (admin
    material). A run still going is listed as well, and selectable since 0059:
    its graph is frozen when it starts, so its keys are the same on the first
    slice as on the last."""
    conn = db.connect()
    nodes, edges = _embed_graph()
    p = pipelines.create(conn, "Stand", nodes, edges)
    first = runs.start(conn, p)
    runs.reconcile(conn, p, first, pending_total=0)      # closed, pinned
    for n in nodes:
        if n["node_id"] == "meta":
            n["params"]["model"] = "qwen3:8b"            # a second version
    runs.start(conn, pipelines.save_graph(conn, p["id"], nodes, edges))
    conn.close()

    assert client.get("/api/configs").status_code == 401
    sign_in(client, "leser", admin=False)
    res = client.get("/api/configs")
    assert res.status_code == 200
    body = res.json()
    # configs/active_id ride along for the comparison lab, which still picks its
    # arms per pipeline; the levels with their words for the comparison
    # column that reads a state at some of them.
    assert set(body) == {"runs", "used_run_id", "configs", "active_id",
                         "aspect_levels"}
    assert [lv["id"] for lv in body["aspect_levels"]] == [
        "minimal", "minimal-plus", "standard", "full"]
    assert body["aspect_levels"][0]["name_de"] == "Minimal"
    # The seeded default pipeline has a run of its own — the seeding starts it.
    body["runs"] = [r for r in body["runs"] if r["pipeline_name"] == "Stand"]
    assert len(body["runs"]) == 2
    assert set(body["runs"][0]) == {"run_id", "pipeline_id", "pipeline_name",
                                    "number", "status", "selectable",
                                    "used", "started_at", "finished_at",
                                    "embed_model", "retrieval", "aspects"}
    # Which levels a run can be read at is its own graph's to say — this one
    # names none, the seeded one all four.
    assert all(r["aspects"] == [] for r in body["runs"])
    seeded = [r for r in res.json()["runs"] if r["pipeline_name"] != "Stand"]
    assert seeded and seeded[0]["aspects"] == ["minimal", "minimal-plus", "standard", "full"]
    by_status = {r["status"]: r for r in body["runs"]}
    assert by_status["done"]["selectable"] is True
    assert by_status["done"]["pipeline_name"] == "Stand"
    assert by_status["done"]["number"] == 1
    assert by_status["running"]["selectable"] is True
    assert by_status["running"]["embed_model"] == "qwen3-embedding:4b"
    # Neither of them was adopted — finishing a run is not a decision. (What
    # IS adopted is the seeded pipeline's run, from the first boot.)
    assert body["used_run_id"] not in {r["run_id"] for r in body["runs"]}


# --- The data state a run leaves behind ---------------------------------------

def test_starting_a_run_pins_the_state_it_will_compute(db):     # noqa: F811
    """What makes a run choosable: it records which steps its results are keyed
    by. Written when the run STARTS, because its graph is frozen then — it used
    to be written at close, which is why a running run could not be chosen and
    why the pin had to be taken from a head that had since moved."""
    conn = db.connect()
    p = pipelines.create(conn, "Pin", *_embed_graph())
    runs.start(conn, p)

    pin = runs.list_runs(conn, p["id"])[0]["config"]
    keys = _keys(p)
    assert pin["page_vector_step"] == keys["project"]
    assert pin["meta_step"] == keys["meta"]
    # The MAKERS as a list, not a `figure_step` that could only name one.
    assert [s["source_step"] for s in pin["picture_sources"]] \
        == [keys["detect"]]
    assert pin["embed_model"] == "qwen3-embedding:4b"
    assert pin["retrieval"] == "hybrid"
    assert runs.is_selectable(runs.list_runs(conn, p["id"])[0])
    conn.close()


def test_an_edited_draft_leaves_the_old_pin_where_it_was(db):     # noqa: F811
    """The run keeps pointing at the keys it computes. That is the whole reason
    a data state survives an edit — and since the run carries its graph, it
    keeps computing them too instead of being closed as superseded."""
    nodes, edges = _embed_graph()
    conn = db.connect()
    p = pipelines.create(conn, "Alt", nodes, edges)
    old_meta = _keys(p)["meta"]
    run = runs.start(conn, p)

    for n in nodes:
        if n["node_id"] == "meta":
            n["params"]["model"] = "qwen3:8b"
    after = pipelines.save_graph(conn, p["id"], nodes, edges)

    latest = runs.list_runs(conn, p["id"])[0]
    assert latest["id"] == run["id"] and latest["status"] == "running"
    assert latest["config"]["meta_step"] == old_meta
    assert _keys(after)["meta"] != old_meta
    assert runs.is_selectable(latest)
    conn.close()


def test_a_finished_run_never_adopts_itself(db):     # noqa: F811
    """The decision the whole feature exists for: which state is the better one
    is read off a comparison, so finishing one changes nothing about what a
    research retrieves."""
    conn = db.connect()
    nodes, edges = _embed_graph()
    p = pipelines.create(conn, "Wahl", nodes, edges)
    first = runs.start(conn, p)
    runs.activate(conn, first["id"])
    adopted = runs.used(conn)
    assert adopted is not None and adopted["id"] == first["id"]

    for n in nodes:
        if n["node_id"] == "meta":
            n["params"]["model"] = "qwen3:8b"
    second = runs.start(conn, pipelines.save_graph(conn, p["id"], nodes, edges))
    runs.reconcile(conn, p, second, pending_total=0)
    assert runs.used(conn)["id"] == adopted["id"]
    conn.close()


def test_adopting_a_state_takes_the_primary_pipeline_along(db):     # noqa: F811
    """The metadata views resolve the primary pipeline inside SQL, so the
    adopted state and the primary pipeline cannot name different pipelines —
    the research would filter by one state's metadata and retrieve the other's
    pages."""
    conn = db.connect()
    a = pipelines.create(conn, "A", *_embed_graph())
    nodes_b, edges_b = _embed_graph()
    for n in nodes_b:
        if n["node_id"] == "meta":
            n["params"]["model"] = "qwen3:8b"      # its own fingerprints
    b = pipelines.create(conn, "B", nodes_b, edges_b)
    pipelines.set_active(conn, a["id"])

    run_b = runs.start(conn, b)

    runs.activate(conn, run_b["id"])
    assert runs.used(conn)["id"] == run_b["id"]
    assert pipelines.active_pipeline(conn)["id"] == b["id"]

    # Moving the primary pipeline releases the adopted state instead of leaving
    # the two describing different pipelines.
    pipelines.set_active(conn, a["id"])
    assert runs.used(conn) is None
    conn.close()


def test_a_run_without_a_pin_cannot_be_adopted(db):     # noqa: F811
    """Being pinned is the whole test now. A run whose pin failed points at no
    step keys at all, so adopting it would answer every research out of
    nothing."""
    conn = db.connect()
    p = pipelines.create(conn, "Offen", *_embed_graph())
    run = runs.start(conn, p)
    conn.execute("UPDATE pipeline_runs SET config = NULL WHERE id = ?",
                 (run["id"],))
    conn.commit()
    with pytest.raises(ValueError):
        runs.activate(conn, run["id"])
    with pytest.raises(KeyError):
        runs.activate(conn, 9999)
    conn.close()


def test_the_adopted_state_cannot_be_deleted(db):     # noqa: F811
    """Deleting what the tool retrieves against would answer every research out
    of a fallback nobody chose. Adopt another one first — that is one click and
    it says what happened."""
    conn = db.connect()
    nodes, edges = _embed_graph()
    p = pipelines.create(conn, "Loeschen", nodes, edges)
    first = runs.start(conn, p)
    runs.activate(conn, first["id"])

    with pytest.raises(ValueError):
        runs.delete(conn, first["id"])

    for n in nodes:
        if n["node_id"] == "meta":
            n["params"]["model"] = "qwen3:8b"
    second = runs.start(conn, pipelines.save_graph(conn, p["id"], nodes, edges))
    runs.delete(conn, second["id"])
    assert [r["id"] for r in runs.list_runs(conn, p["id"])] == [first["id"]]
    conn.close()


def test_a_named_run_outranks_the_adopted_state(db):     # noqa: F811
    """The resolution a research runs through: the run it names wins, and it
    keeps pointing at its own rows after the pipeline head has moved on."""
    from backend.data import configs

    conn = db.connect()
    p = pipelines.create(conn, "Stand", *_embed_graph())
    old_embed = _keys(p)["project"]
    _seed_vectors(conn, old_embed)
    runs.activate(conn, runs.start(conn, p)["id"])
    base = runs.used(conn)

    nodes, edges = _embed_graph()
    for n in nodes:
        if n["node_id"] == "project":
            n["params"]["model"] = "bge-m3"
    after = pipelines.save_graph(conn, p["id"], nodes, edges)
    assert _keys(after)["project"] != old_embed

    named = configs.resolve_data_state(conn, run_id=base["id"])
    assert named["page_vector_step"] == old_embed
    assert named["run_id"] == base["id"]
    # Nothing named -> the adopted state, still its own keys.
    assert configs.resolve_data_state(conn)["page_vector_step"] == old_embed
    # A stale id falls through rather than failing.
    assert configs.resolve_data_state(conn, run_id=9999)["page_vector_step"] \
        == old_embed
    conn.close()


def test_the_cleanup_keeps_what_a_selectable_state_points_at(db):     # noqa: F811
    """gc() deletes what no pipeline references any more — but a pinned run
    holds its rows just as a pipeline does. Without this, editing the graph and
    cleaning up would quietly empty a state that is still offered."""
    conn = db.connect()
    p = pipelines.create(conn, "Halten", *_embed_graph())
    old_embed = _keys(p)["project"]
    _seed_vectors(conn, old_embed)
    runs.start(conn, p)

    nodes, edges = _embed_graph()
    for n in nodes:
        if n["node_id"] == "project":
            n["params"]["model"] = "bge-m3"
    pipelines.save_graph(conn, p["id"], nodes, edges)
    pipelines.gc(conn)

    assert conn.execute("SELECT COUNT(*) FROM item_vectors WHERE step_key = ?",
                        (old_embed,)).fetchone()[0] == 1
    conn.close()


# --- The lifecycle, through the routes -----------------------------------------

def _call(fn, *args, **kw):
    """An endpoint with its admin guard neutralised — the guards themselves are
    checked separately below."""
    import backend.api.routes.pipelines as mod
    admin = mod.require_machine
    mod.require_machine = lambda *a, **k: None
    try:
        return fn(*args, **kw)
    finally:
        mod.require_machine = admin


class _Req:
    """Enough of a Request for the guards that are patched out anyway."""
    headers: dict = {}
    cookies: dict = {}


def test_starting_refuses_a_graph_with_problems(db):     # noqa: F811
    """Validation is advisory while a graph is being drawn and stops being
    advisory the moment a GPU is about to be spent on it. Saving stays free —
    that is what makes autosaving a draft safe."""
    from fastapi import HTTPException

    conn = db.connect()
    # A vision step with nothing above it: no image source, which `validate`
    # refuses.
    nodes = [{"node_id": "describe", "kind": "vision.describe",
              "params": {"model": "m"}, "pos_x": 0, "pos_y": 0}]
    p = pipelines.create(conn, "Kaputt", nodes, [])
    conn.close()

    with pytest.raises(HTTPException) as exc:
        _call(pipelines_api.api_start_run, p["id"], _Req())
    assert exc.value.status_code == 400

    conn = db.connect()
    assert runs.list_runs(conn, p["id"]) == []
    conn.close()


def test_starting_twice_answers_with_the_run_that_is_already_going(db):  # noqa: F811
    """Two runs on one graph would share every step key, so the second could
    never differ from the first — it would be a row that says nothing."""
    conn = db.connect()
    p = pipelines.create(conn, "Doppelt", *_embed_graph())
    conn.close()

    first = _call(pipelines_api.api_start_run, p["id"], _Req())
    second = _call(pipelines_api.api_start_run, p["id"], _Req())
    assert first["run_id"] == second["run_id"]

    conn = db.connect()
    assert len(runs.list_runs(conn, p["id"])) == 1
    conn.close()


def test_the_payload_says_whether_the_draft_has_been_started(db):     # noqa: F811
    """The state that used to be invisible because saving started it."""
    nodes, edges = _embed_graph()
    conn = db.connect()
    p = pipelines.create(conn, "Entwurf", nodes, edges)

    payload = pipelines_api._runs_payload(conn, now=0.0)
    row = next(x for x in payload["pipelines"] if x["id"] == p["id"])
    assert row["current_run_id"] is None
    assert row["draft_key"] == runs.graph_key(p["nodes"], p["edges"])
    assert row["run_id"] is None            # the DRAFT is drawn
    assert row["nodes"]                     # and it is drawn, not withheld

    run = runs.start(conn, p)
    payload = pipelines_api._runs_payload(conn, now=0.0)
    row = next(x for x in payload["pipelines"] if x["id"] == p["id"])
    assert row["current_run_id"] == run["id"] and row["run_id"] == run["id"]
    assert [r["current"] for r in row["runs"]] == [True]

    for n in nodes:
        if n["node_id"] == "meta":
            n["params"]["model"] = "qwen3:8b"
    pipelines.save_graph(conn, p["id"], nodes, edges)
    payload = pipelines_api._runs_payload(conn, now=0.0)
    row = next(x for x in payload["pipelines"] if x["id"] == p["id"])
    assert row["current_run_id"] is None
    # Still drawn: what the machine is computing is the started version, and a
    # canvas with no numbers on it would be the silence this replaced.
    assert row["run_id"] == run["id"]
    conn.close()


def test_a_closed_run_says_what_resuming_it_would_find(db, monkeypatch):     # noqa: F811
    """The number the resume button hangs on.

    A finished version that owes nothing would reopen, be counted once and
    close again — a button whose whole effect is a new finish timestamp. So the
    row carries what its graph still has to compute, and the page leaves the
    button off at zero. A run that is computing is not asked: it shows the stop
    button, and counting every version on every poll is the cost this avoids.
    """
    from mpa_corpus import work as work_mod

    conn = db.connect()
    p = pipelines.create(conn, "Offen", *_embed_graph())
    run = runs.start(conn, p)

    def row_of(payload):
        pipeline = next(x for x in payload["pipelines"] if x["id"] == p["id"])
        return next(r for r in pipeline["runs"] if r["id"] == run["id"])

    # Computing: not asked at all.
    assert row_of(pipelines_api._runs_payload(conn, now=0.0))["owed"] is None

    # Closed on an empty corpus: nothing left, and the button goes.
    runs.reconcile(conn, p, run, pending_total=0)
    assert row_of(pipelines_api._runs_payload(conn, now=1.0))["owed"] == 0

    # Closed with work its version never did — that is what resume is for.
    # The row reads it off the counter (`backend.data.counts`).
    from backend.data import counts
    monkeypatch.setattr(counts, "pending",
                        lambda c, pl, n, active, until: 4)
    assert row_of(pipelines_api._runs_payload(conn, now=2.0))["owed"] > 0
    conn.close()


def test_a_step_surface_reads_the_run_it_was_opened_under(db):     # noqa: F811
    """A historic run's panel has to read THAT run's step keys. Reading the
    draft's would show the draft's numbers under the old version's name — and
    for a queue, the right label over an empty list."""
    from fastapi import HTTPException

    nodes, edges = _embed_graph()
    conn = db.connect()
    p = pipelines.create(conn, "Zwei", nodes, edges)
    old = runs.start(conn, p)
    old_meta = _keys(p)["meta"]

    for n in nodes:
        if n["node_id"] == "meta":
            n["params"]["model"] = "qwen3:8b"
    after = pipelines.save_graph(conn, p["id"], nodes, edges)

    drawn = pipelines_api._pipeline_or_404(conn, p["id"], old["id"])
    assert {n["node_id"]: n["step_key"] for n in drawn["nodes"]}["meta"] == old_meta
    assert _keys(after)["meta"] != old_meta
    # No run named: the draft, as before.
    assert _keys(pipelines_api._pipeline_or_404(conn, p["id"]))["meta"] \
        == _keys(after)["meta"]

    # A run id from a stale tab must not reach into another pipeline's graph.
    other = pipelines.create(conn, "Fremd", *_embed_graph())
    with pytest.raises(HTTPException) as exc:
        pipelines_api._pipeline_or_404(conn, other["id"], old["id"])
    assert exc.value.status_code == 404
    conn.close()


def test_the_run_view_draws_the_version_that_was_asked_for(db):     # noqa: F811
    conn = db.connect()
    p = pipelines.create(conn, "Ansicht", *_embed_graph())
    run = runs.start(conn, p)
    conn.close()

    view = _call(pipelines_api.api_run_view, run["id"], _Req())
    assert view["pipeline_id"] == p["id"] and view["run_id"] == run["id"]
    assert {n["node_id"] for n in view["nodes"]} >= {"source", "meta", "project"}
    assert view["edges"] and view["slices"] == []


def test_the_lifecycle_endpoints_are_admin_only(client):
    for method, path in (("post", "/api/admin/pipelines/1/run"),
                         ("post", "/api/admin/pipelines/1/save"),
                         ("post", "/api/admin/runs/1/resume"),
                         ("post", "/api/admin/runs/1/stop"),
                         ("delete", "/api/admin/runs/1")):
        assert getattr(client, method)(path).status_code == 401, path


# --- The dataset keeps itself up to date (2026-10-25) --------------------------

def test_the_dataset_cannot_be_stopped(db):     # noqa: F811
    """The adopted run is what every research reads, and it keeps itself up to
    date; a stop on it would be undone by the next file, so it is refused, and
    the brake that holds it back on purpose is the pipeline's pause."""
    conn = db.connect()
    p = pipelines.create(conn, "Datensatz", *_embed_graph())
    run = runs.start(conn, p)
    runs.activate(conn, run["id"])

    with pytest.raises(ValueError):
        runs.stop(conn, run["id"])
    assert runs.get_run(conn, run["id"])["status"] == "running"
    conn.close()


def test_a_dataset_stopped_before_it_was_adopted_catches_up(db):     # noqa: F811
    """A run stopped as some other version and adopted afterwards is the data
    state in use all the same: the scheduler looks at it and reopens it on the
    work it owes, instead of leaving the dataset behind the corpus."""
    conn = db.connect()
    p = pipelines.create(conn, "Nachholen", *_embed_graph())
    run = runs.start(conn, p)
    stopped = runs.stop(conn, run["id"])
    runs.activate(conn, run["id"])

    assert [r["id"] for r in runs.schedulable(conn)] == [run["id"]]
    assert runs.reconcile(conn, p, stopped, pending_total=3,
                          adopted=True) == "reopened"
    assert runs.get_run(conn, run["id"])["status"] == "running"
    conn.close()


# --- Saving the draft into a run (2026-10-25) ----------------------------------

def _edit_embed_model(p: dict, conn, model: str) -> dict:
    nodes, edges = _embed_graph()
    for n in nodes:
        if n["node_id"] == "project":
            n["params"]["model"] = model
    return pipelines.save_graph(conn, p["id"], nodes, edges)


def test_saving_writes_the_draft_into_the_run(db):     # noqa: F811
    """The other half of a new run. The run keeps its id and its adoption,
    takes the draft's graph and pin, and computes again; the draft is its graph
    now, so there is nothing left to save."""
    conn = db.connect()
    p = pipelines.create(conn, "Speichern", *_embed_graph())
    run = runs.start(conn, p)
    runs.reconcile(conn, p, run, pending_total=0)
    runs.activate(conn, run["id"])

    edited = _edit_embed_model(p, conn, "bge-m3")
    assert runs.current(conn, p["id"]) is None
    assert runs.save_target(conn, p["id"])["id"] == run["id"]

    revised, _removed = runs.revise(conn, run["id"], edited)

    assert revised["id"] == run["id"]
    assert revised["status"] == "running" and revised["summary"] is None
    assert revised["graph_key"] == runs.graph_key(edited["nodes"], edited["edges"])
    assert revised["config"]["page_vector_step"] == _keys(edited)["project"]
    assert runs.current(conn, p["id"])["id"] == run["id"]
    assert runs.is_adopted(conn, run["id"])
    assert len(runs.list_runs(conn, p["id"])) == 1
    conn.close()


def test_saving_drops_what_only_the_old_graph_held(db):     # noqa: F811
    """What the old graph alone computed goes at once — no day of grace, the
    save is the decision that it is not wanted. A key another run still names
    stays: `gc` never takes a live key."""
    conn = db.connect()
    p = pipelines.create(conn, "Verwerfen", *_embed_graph())
    old_embed = _keys(p)["project"]
    _seed_vectors(conn, old_embed)
    run = runs.start(conn, p)

    edited = _edit_embed_model(p, conn, "bge-m3")
    _revised, removed = runs.revise(conn, run["id"], edited)

    assert removed.get("item_vectors") == 1
    assert conn.execute("SELECT COUNT(*) FROM item_vectors WHERE step_key = ?",
                        (old_embed,)).fetchone()[0] == 0
    conn.close()


def test_saving_keeps_what_another_run_still_names(db):     # noqa: F811
    conn = db.connect()
    p = pipelines.create(conn, "Teilen", *_embed_graph())
    old_embed = _keys(p)["project"]
    _seed_vectors(conn, old_embed)
    kept = runs.start(conn, p)
    other = runs.start(conn, p)         # a second version on the same graph

    edited = _edit_embed_model(p, conn, "bge-m3")
    runs.revise(conn, other["id"], edited)

    assert conn.execute("SELECT COUNT(*) FROM item_vectors WHERE step_key = ?",
                        (old_embed,)).fetchone()[0] == 1
    assert runs.get_run(conn, kept["id"])["graph_key"] != \
        runs.get_run(conn, other["id"])["graph_key"]
    conn.close()


def test_a_save_targets_the_dataset_before_the_newest_run(db):     # noqa: F811
    conn = db.connect()
    p = pipelines.create(conn, "Ziel", *_embed_graph())
    assert runs.save_target(conn, p["id"]) is None

    first = runs.start(conn, p)
    runs.activate(conn, first["id"])
    edited = _edit_embed_model(p, conn, "bge-m3")
    runs.start(conn, edited)

    assert runs.save_target(conn, p["id"])["id"] == first["id"]
    conn.close()


def test_the_save_route_refuses_without_a_run(db):     # noqa: F811
    from fastapi import HTTPException
    conn = db.connect()
    p = pipelines.create(conn, "Leer", *_embed_graph())
    conn.close()
    with pytest.raises(HTTPException) as exc:
        _call(pipelines_api.api_save_run, p["id"], _Req())
    assert exc.value.status_code == 409


def test_the_editor_payload_says_where_a_save_goes(db):     # noqa: F811
    conn = db.connect()
    p = pipelines.create(conn, "Nutzlast", *_embed_graph())
    run = runs.start(conn, p)
    edited = _edit_embed_model(p, conn, "bge-m3")

    state = pipelines_api._draft_run(conn, edited)
    assert state["current"] is None
    assert state["target"]["id"] == run["id"]
    assert state["target"]["adopted"] is False
    conn.close()


def test_a_failed_count_is_said_and_not_drawn_as_zero(db, monkeypatch):     # noqa: F811
    """A count that failed read on 8040 exactly like one that was slow — or as
    0/0. It is sent as `counting` (the card keeps its last numbers) with the
    error beside it."""
    from backend.data import counts
    from mpa_corpus import runs

    nodes, edges = _graph()
    conn = db.connect()
    p = pipelines.create(conn, "Kaputt", nodes, edges)
    runs.start(conn, p)

    def broken(*_a, **_kw):
        raise counts.CountFailed("canceling statement due to statement timeout")

    monkeypatch.setattr(counts, "progress", broken)
    payload = pipelines_api._runs_payload(conn, now=0.0)
    pl = next(x for x in payload["pipelines"] if x["name"] == "Kaputt")
    tracked = [n for n in pl["nodes"] if n["trackable"]]
    assert tracked and all(n["counting"] for n in tracked)
    assert all("statement timeout" in n["count_error"] for n in tracked)
    conn.close()
