"""A group sees what it uses (2026-12-16).

How much a group holds, how many tokens its models read and wrote, and how
long the pipeline ran for it — counted where it happens and read from the
usage tables (`backend.data.usage`). Attribution follows ownership: a file is
its project's group's, also where the project is shared into another group;
a slice over files of two groups splits what it spent by their items; the
wall-clock time is the union of the slices, so slices beside each other count
once.

The world: groups A (carla admin, mia member) and B. Project 1 and project 3
are A's, project 3 shared into B; project 2 is B's.
"""
from __future__ import annotations

import time

import pytest

PASSWORD = "lange-passphrase"
MODEL = "qwen3.8-27b-int4"


def _seed(conn, a: int, b: int) -> None:
    from mpa_corpus import testing
    for doc, group, size in ((1, a, 1000), (2, b, 200), (3, a, 30)):
        testing.seed_document(conn, doc_id=doc, pages=2)
        conn.execute("UPDATE projects SET group_id = ? WHERE id = ?",
                     (group, doc))
        conn.execute("UPDATE files SET file_size = ? WHERE id = ?", (size, doc))
    conn.execute("INSERT INTO project_shares (project_id, group_id, role,"
                 " granted_at) VALUES (3, ?, 'read', 'x')", (b,))
    conn.commit()


@pytest.fixture()
def world(db, sign_in):
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.data import connect
    from backend.data.usage import record
    from backend.services import auth

    record.forget()
    with TestClient(app) as client:
        sign_in(client, "root", admin=True)
        people = {n: auth.create_user(n, PASSWORD)["id"]
                  for n in ("carla", "mia")}
        a = client.post("/api/groups", json={"name": "A"}).json()["id"]
        b = client.post("/api/groups", json={"name": "B"}).json()["id"]
        for who, role in (("carla", "admin"), ("mia", "member")):
            assert client.put(f"/api/groups/{a}/members/{people[who]}",
                              json={"role": role}).status_code == 200
        conn = connect()
        try:
            _seed(conn, a, b)
        finally:
            conn.close()
        yield {"client": client, "a": a, "b": b}
    record.forget()


def _as(client, name):
    client.post("/api/auth/logout")
    client.cookies.clear()
    res = client.post("/api/auth/login", json={"username": name,
                                               "password": PASSWORD})
    assert res.status_code == 200, res.text


def _kinds(snapshot: dict, group: int) -> dict:
    return snapshot["groups"].get(group, {})


def test_a_shared_project_counts_for_the_group_that_owns_it(world):
    from backend.data import connect, get_blobs
    from backend.data.usage import report, storage

    a, b = world["a"], world["b"]
    get_blobs().put("renditions/3.pdf", b"x" * 1234)
    conn = connect()
    try:
        conn.execute("INSERT INTO file_renditions (file_id, file_version, kind,"
                     " step_key, media_type, blob_ref) VALUES (3, 1,"
                     " 'searchable', 'k', 'application/pdf', 'renditions/3.pdf')")
        conn.commit()
        storage.snapshot(conn, get_blobs())
        snap = report.stored(conn)
    finally:
        conn.close()
    assert _kinds(snap, a)["originals_platform"] == {"bytes": 1030, "rows": 2}
    assert _kinds(snap, b)["originals_platform"] == {"bytes": 200, "rows": 1}
    # The rendition of the shared project's file is A's too, sized off the store.
    assert _kinds(snap, a)["renditions"] == {"bytes": 1234, "rows": 1}
    assert "renditions" not in _kinds(snap, b)
    # Derived rows follow their file: two pages of text per document.
    assert _kinds(snap, a)["item_text"]["rows"] == 4
    assert _kinds(snap, b)["item_text"]["rows"] == 2
    assert snap["groups"][storage.INSTALLATION]["blob_store"]["bytes"] == 1234


def test_tokens_are_counted_for_the_group_and_purpose_of_the_call(world,
                                                                  monkeypatch):
    from backend.data import connect
    from backend.data.usage import flush, record, report
    from backend.services import llm

    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {MODEL: "chat-server"})
    monkeypatch.setattr(llm, "OLLAMA_BASE", "http://orch:8080/proxy/ollama")
    monkeypatch.setattr(llm, "_post_json_geduldig", lambda *a, **k: {
        "choices": [{"message": {"content": "gestützt"}}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 30}})
    with record.spending(record.VERIFY, world["a"]):
        llm.chat_raw([{"role": "user", "content": "Stimmt das?"}], model=MODEL)
    with record.spending(record.STAND, world["b"]):
        llm.chat_raw([{"role": "user", "content": "Stand?"}], model=MODEL)
    flush.flush()
    conn = connect()
    try:
        now = time.time()
        mine = report.tokens(conn, now - 3600, now + 60, world["a"])
        theirs = report.tokens(conn, now - 3600, now + 60, world["b"])
    finally:
        conn.close()
    assert [(t["purpose"], t["model"], t["service"], t["prompt"],
             t["completion"], t["calls"]) for t in mine] == [
        ("verify", MODEL, "chat-server", 120, 30, 1)]
    assert [t["purpose"] for t in theirs] == ["stand"]


def test_a_slice_over_two_groups_splits_what_it_spent_by_items(world):
    from mpa_corpus import content, usage

    from backend.data import connect
    from backend.data.usage import flush, record, report

    pipeline = {"id": 7, "run_id": 3}
    node = {"node_id": "describe", "kind": "vision.describe", "step_key": "k1"}
    conn = connect()
    try:
        for target, ms, cpu in ((101, 400, 90), (102, 600, None),
                                (201, 500, 50)):
            conn.execute("INSERT INTO step_results (step_key, target_kind,"
                         " target_id, outcome, ms, cpu_ms, created_at)"
                         " VALUES ('k1', ?, ?, 'ok', ?, ?, 'x')",
                         (content.target_kind(content.PAGE), target, ms, cpu))
        conn.commit()
        with usage.slice_of(pipeline, node) as spent:
            # A model call made while the slice runs is the slice's.
            record.spent(MODEL, 300, 30)
        usage.report(conn, spent, [101, 102, 201], content.PAGE)
        flush.flush(conn)
        now = time.time()
        steps = {g: report.steps(conn, now - 3600, now + 60, g)
                 for g in (world["a"], world["b"])}
        tokens = {g: report.tokens(conn, now - 3600, now + 60, g)
                  for g in (world["a"], world["b"])}
    finally:
        conn.close()
    mine, theirs = steps[world["a"]][0], steps[world["b"]][0]
    assert (mine["kind"], mine["items"], mine["item_ms"], mine["ms_items"],
            mine["cpu_ms"], mine["cpu_items"]) == (
        "vision.describe", 2, 1000, 2, 90, 1)
    assert (theirs["items"], theirs["item_ms"], theirs["cpu_ms"]) == (1, 500, 50)
    # Two items of three are A's: two thirds of the tokens.
    assert [(t["purpose"], t["detail"], t["prompt"], t["completion"])
            for t in tokens[world["a"]]] == [
        ("pipeline", "vision.describe", 200, 20)]
    assert [(t["prompt"], t["completion"]) for t in tokens[world["b"]]] == [
        (100, 10)]


def test_slices_beside_each_other_count_once_in_real_time(world):
    from backend.data import connect
    from backend.data.usage import flush, report, slices

    t0 = time.time() - 600
    files = [{"file_id": 1, "items": 4}]
    conn = connect()
    try:
        for start, end in ((t0, t0 + 10), (t0 + 5, t0 + 20), (t0 + 100,
                                                              t0 + 101)):
            slices.account(conn, {"pipeline_id": 7, "kind": "store.item",
                                  "started": start, "finished": end,
                                  "files": files, "tokens": []})
        flush.flush(conn)
        got = report.wall_clock(conn, t0 - 60, t0 + 3600, world["a"])
        steps = report.steps(conn, t0 - 60, t0 + 3600, world["a"])
        clipped = report.wall_clock(conn, t0 + 15, t0 + 3600, world["a"])
    finally:
        conn.close()
    # 0..20 and 100..101: 21 s of real time, 26 s of slice time.
    assert got["wall_ms"] == 21000
    assert got["pipelines"][0]["wall_ms"] == 21000
    assert steps[0]["slice_ms"] == 26000 and steps[0]["slices"] == 3
    assert sum(d["wall_ms"] for d in got["days"]) == 21000
    # A period starting inside a slice counts only its part.
    assert clipped["wall_ms"] == 6000


def test_the_doors_are_the_group_managers_and_the_global_admins(world):
    client, a, b = world["client"], world["a"], world["b"]
    res = client.get("/api/admin/usage")
    assert res.status_code == 200, res.text
    body = res.json()
    assert {g["name"] for g in body["groups"]} >= {"A", "B"}
    assert body["uploads"]["id"] == 0
    assert client.get("/api/admin/usage?from=2026-12-10&to=2026-12-01"
                      ).status_code == 400
    _as(client, "carla")
    res = client.get(f"/api/groups/{a}/usage?from=2026-12-01")
    assert res.status_code == 200, res.text
    assert res.json()["period"]["from"] == "2026-12-01T00:00:00Z"
    assert set(res.json()) >= {"storage", "tokens", "pipeline"}
    # A group one is not in does not exist for one.
    assert client.get(f"/api/groups/{b}/usage").status_code == 404
    assert client.get("/api/admin/usage").status_code == 403
    _as(client, "mia")
    assert client.get(f"/api/groups/{a}/usage").status_code == 403
    assert client.post(f"/api/groups/{a}/usage/recount").status_code == 403


# --- CPU no row took ------------------------------------------------------------

def test_cpu_no_row_took_is_split_over_the_slices_groups(world, monkeypatch):
    """A core step that writes no `step_results` row (`store.item`,
    `text.chunk`, ...) is measured all the same: what its meter holds when
    it returns goes to the slice, and the slice's groups share it by items.
    Its items count as measured — the meter saw everything it spent."""
    from mpa_corpus import cpu, runner, usage
    from mpa_corpus import graph as pipelines

    from backend.data import connect
    from backend.data.usage import flush, report

    clock = [10.0]
    monkeypatch.setattr(cpu.time, "thread_time", lambda: clock[0])

    def no_rows(ctx, ids):
        clock[0] += 0.3
        return {i: "out" for i in ids}

    monkeypatch.setitem(runner._EXECUTORS, "route.file", no_rows)
    conn = connect()
    try:
        p = pipelines.create(conn, "Weiche", [
            {"node_id": "source", "kind": "source.documents", "params": {}},
            {"node_id": "route", "kind": "route.file",
             "params": {"rules": []}}], [
            {"from_node": "source", "from_port": "out", "to_node": "route",
             "to_port": "in"}])
        route = next(n for n in p["nodes"] if n["node_id"] == "route")
        conn.commit()
        with usage.slice_of(p, route) as spent:
            runner.run(conn, p, route, [1, 2])
        usage.report(conn, spent, [1, 2], "mpa/file")
        flush.flush(conn)
        now = time.time()
        steps = {g: report.steps(conn, now - 3600, now + 60, g)[0]
                 for g in (world["a"], world["b"])}
    finally:
        conn.close()
    assert spent.cpu_rest_ms == 300
    for group in (world["a"], world["b"]):
        assert (steps[group]["kind"], steps[group]["items"],
                steps[group]["cpu_ms"], steps[group]["cpu_items"]) == (
            "route.file", 1, 150, 1)


def test_a_plugin_steps_coverage_stays_with_its_rows(world):
    from backend.data import connect
    from backend.data.usage import flush, report, slices

    conn = connect()
    try:
        slices.account(conn, {
            "pipeline_id": 7, "kind": "pdf:blocks", "started": time.time() - 5,
            "finished": time.time(), "tokens": [], "cpu_rest_ms": 9,
            "metered": False,
            "files": [{"file_id": 1, "items": 3, "cpu_ms": 40,
                       "cpu_items": 1}]})
        flush.flush(conn)
        now = time.time()
        got = report.steps(conn, now - 3600, now + 60, world["a"])[0]
    finally:
        conn.close()
    assert (got["cpu_ms"], got["cpu_items"], got["items"]) == (49, 1, 3)


# --- a comparison is its own purpose ------------------------------------------------

def test_what_a_comparison_spends_is_the_comparisons(world):
    """Lead, workers, Stand, check, search: inside a comparison's turn every
    call is the comparison's, what it was for kept as the detail — also on a
    thread the turn starts. A research turn's side calls keep their names."""
    import threading

    from backend.data import access, connect
    from backend.data.usage import flush, record, report
    from backend.services.agentgraph import graph

    a = world["a"]
    state = {"comparison": True, "filters": {access.GROUP: a}}

    def side_calls():
        with record.spending(record.STAND, a):
            record.spent(MODEL, 10, 1)
        with record.spending(record.WORKER, a):
            record.spent(MODEL, 20, 2)
            record.spent(MODEL, 5, 0, scope=record.searching())

    with graph.turn_spending(state):
        record.spent(MODEL, 100, 10)
        worker = threading.Thread(target=record.carried(side_calls))
        worker.start()
        worker.join()
    with graph.turn_spending({"filters": {access.GROUP: a}}):
        with record.spending(record.WORKER, a):
            record.spent(MODEL, 7, 0)
    flush.flush()
    conn = connect()
    try:
        now = time.time()
        got = {(t["purpose"], t["detail"]): t["prompt"]
               for t in report.tokens(conn, now - 3600, now + 60, a)}
    finally:
        conn.close()
    assert got == {("comparison", "research"): 100, ("comparison", "stand"): 10,
                   ("comparison", "worker"): 20, ("comparison", "search"): 5,
                   ("worker", ""): 7}


def test_a_comparison_column_says_so_and_only_a_comparer_sends_it(
        world, monkeypatch):
    from backend.services import agentgraph

    asked: list[dict] = []

    def run_turn(question, **kw):
        asked.append(kw)
        return {"status": "done", "answer": "", "sources": []}

    monkeypatch.setattr(agentgraph, "run_turn", run_turn)
    client = world["client"]
    _as(client, "carla")
    res = client.post("/api/agent", json={"question": "Kupfer?",
                                          "comparison": True})
    assert res.status_code == 200, res.text
    assert client.post("/api/agent", json={"question": "Kupfer?"}
                       ).status_code == 200
    assert [kw["comparison"] for kw in asked] == [True, False]
    # A member may not compare until the group's admins open it.
    _as(client, "mia")
    assert client.post("/api/agent", json={"question": "Kupfer?",
                                           "comparison": True}
                       ).status_code == 403
