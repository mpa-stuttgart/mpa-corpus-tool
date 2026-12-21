"""A step's row says what its item cost in CPU (`step_results.cpu_ms`).

The per-group usage view attributes compute item → file → project → group,
and a container's metrics cannot: one process computes for every group. So
the measurement is where the work is — the core's own steps on the clock of
the slice's thread (`mpa_corpus.cpu`), a plugin's as it reports them on its
result line, plus what the core spent applying it. Nothing hashed reads it.
"""
from __future__ import annotations

import dataclasses
import time

from mpa_corpus import cpu, graph as pipelines, parallel, runner, usage
from mpa_corpus.testing import seed_document

from test_remote_executor import _run, wired  # noqa: F401  (fixture)


def _busy(seconds: float) -> None:
    until = time.thread_time() + seconds
    while time.thread_time() < until:
        pass


def _row(conn, target_id: int) -> dict:
    return dict(conn.execute(
        "SELECT outcome, ms, cpu_ms FROM step_results WHERE target_id = ?",
        (target_id,)).fetchone())


# --- the core's own steps -------------------------------------------------------

def test_a_core_step_charges_each_row_with_its_cpu(db):
    conn = db.connect()
    for doc_id, name in ((1, "a.pdf"), (2, "b.pdf")):
        seed_document(conn, doc_id=doc_id, name=name, pages=0)
    conn.commit()
    nodes = [{"node_id": "source", "kind": "source.documents", "params": {}},
             {"node_id": "route", "kind": "route.file",
              "params": {"rules": []}}]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "route", "to_port": "in"}]
    p = pipelines.create(conn, "Weiche", nodes, edges)
    route = next(n for n in p["nodes"] if n["node_id"] == "route")

    runner.run(conn, p, route, [1, 2])

    for doc_id in (1, 2):
        assert _row(conn, doc_id)["cpu_ms"] is not None
    conn.close()


def test_a_row_carries_the_cpu_spent_since_the_previous_one():
    meter = cpu.Meter()
    _busy(0.03)
    first = meter.take()
    second = meter.take()
    assert first >= 25
    assert second < first


def test_waiting_is_not_cpu():
    meter = cpu.Meter()
    time.sleep(0.05)
    assert meter.take() < 20


def test_a_pool_call_is_charged_to_the_row_of_its_result():
    """The model call of a step runs on a pool thread with a clock of its
    own; what it spent arrives with its result, at the caller."""
    meter = cpu.Meter()
    meter.take()

    def ask(source):
        _busy(0.03)
        return source

    with cpu.metering(meter):
        results = list(parallel.compute(iter([1, 2]), ask, 2))
    assert all(r.cpu_s >= 0.025 for r in results)
    assert meter.take() >= 50


def test_a_row_on_another_thread_is_not_measured():
    import threading
    meter, seen = cpu.Meter(), []
    worker = threading.Thread(target=lambda: seen.append(meter.take()))
    worker.start()
    worker.join()
    assert seen == [None]


# --- what no row takes ------------------------------------------------------------

def _route_pipeline(conn):
    for doc_id, name in ((1, "a.pdf"), (2, "b.pdf")):
        seed_document(conn, doc_id=doc_id, name=name, pages=0)
    conn.commit()
    nodes = [{"node_id": "source", "kind": "source.documents", "params": {}},
             {"node_id": "route", "kind": "route.file",
              "params": {"rules": []}}]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "route", "to_port": "in"}]
    p = pipelines.create(conn, "Weiche", nodes, edges)
    return p, next(n for n in p["nodes"] if n["node_id"] == "route")


def test_rows_and_the_remainder_add_up_to_what_the_meter_measured(
        db, monkeypatch):
    """On a clock the test turns: 70 ms before the first row, 20 before the
    second, 400 after the last. The rows take 70 and 20, the slice the 400,
    and nothing is counted twice."""
    conn = db.connect()
    p, route = _route_pipeline(conn)
    clock = [100.0]
    monkeypatch.setattr(cpu.time, "thread_time", lambda: clock[0])

    def step(ctx, ids):
        for spent, item in ((0.07, ids[0]), (0.02, ids[1])):
            clock[0] += spent
            ctx.record(ctx.target_kind, item, "out")
        clock[0] += 0.4
        return {i: "out" for i in ids}

    monkeypatch.setitem(runner._EXECUTORS, "route.file", step)
    with usage.slice_of(p, route) as spent:
        runner.run(conn, p, route, [1, 2])
    rows = [_row(conn, i)["cpu_ms"] for i in (1, 2)]
    assert rows == [70, 20]
    assert spent.cpu_rest_ms == 400 and spent.metered
    assert sum(rows) + spent.cpu_rest_ms == 490
    conn.close()


def test_a_step_that_writes_no_row_charges_its_slice(db, monkeypatch):
    """`text.chunk` makes passages and writes no `step_results` row: what it
    spent goes to the slice as a whole, and the host is handed it."""
    from mpa_corpus import runtime
    from mpa_corpus.executors import chunk as chunking

    from test_text_rag_passages_are_items import _corpus, _pipeline

    conn = db.connect()
    p, nodes = _pipeline(conn)
    pages = _corpus(conn, nodes)
    runner.run(conn, p, nodes["compose"], pages)
    real = chunking.chunk_text

    def slow(*args, **kwargs):
        _busy(0.02)
        return real(*args, **kwargs)

    monkeypatch.setattr(chunking, "chunk_text", slow)
    handed: list[dict] = []
    port = type("Port", (), {"slice_done": lambda self, r: handed.append(r)})
    monkeypatch.setattr(runtime, "_runtime",
                        dataclasses.replace(runtime.current(), usage=port()))
    with usage.slice_of(p, nodes["chunk"]) as spent:
        assert runner.run(conn, p, nodes["chunk"], pages)
    usage.report(conn, spent, pages, "mpa/page")
    assert conn.execute("SELECT COUNT(*) FROM step_results WHERE step_key = ?",
                        (nodes["chunk"]["step_key"],)).fetchone()[0] == 0
    assert handed[0]["cpu_rest_ms"] >= 35 and handed[0]["metered"]
    assert sum(f["cpu_ms"] for f in handed[0]["files"]) == 0
    conn.close()


def test_outside_a_slice_the_remainder_goes_nowhere(db):
    conn = db.connect()
    p, route = _route_pipeline(conn)
    assert usage.current() is None
    runner.run(conn, p, route, [1, 2])
    conn.close()


# --- a plugin's steps -------------------------------------------------------------

def test_a_plugin_reports_its_cpu_and_the_core_adds_its_own(wired):  # noqa: F811
    conn, transport, file_id = wired
    transport.response = {"results": [{
        "item_id": file_id, "outcome": "out", "text": "x",
        "cpu_ms": 1234, "ms": 2000}]}
    _run(conn, "sheets:properties", [file_id])
    row = _row(conn, file_id)
    assert row["ms"] == 2000
    assert row["cpu_ms"] >= 1234


def test_a_plugin_that_reports_nothing_leaves_the_cpu_unknown(
        wired, monkeypatch):  # noqa: F811
    conn, transport, file_id = wired
    transport.response = {"results": [{"item_id": file_id, "outcome": "out"}]}
    clock = [0.0]

    def ticking() -> float:      # every reading of the clock costs 5 ms
        clock[0] += 0.005
        return clock[0]

    monkeypatch.setattr(cpu.time, "thread_time", ticking)
    found = usage.Slice(pipeline_id=1, run_id=None, node_id="n",
                        kind="sheets:properties", step_key="k")
    with usage.attached(found):
        _run(conn, "sheets:properties", [file_id])
    row = _row(conn, file_id)
    assert row["cpu_ms"] is None and row["ms"] is None
    # The core's own part is not lost, and it does not make the plugin's
    # items measured: only the rows know the plugin's part.
    assert found.cpu_rest_ms > 0 and not found.metered


def test_a_measurement_that_is_no_number_is_no_measurement(wired):  # noqa: F811
    conn, transport, file_id = wired
    transport.response = {"results": [{
        "item_id": file_id, "outcome": "out", "cpu_ms": "lots", "ms": -4}]}
    assert _run(conn, "sheets:properties", [file_id]) == {file_id: "out"}
    row = _row(conn, file_id)
    assert row["cpu_ms"] is None and row["ms"] is None
