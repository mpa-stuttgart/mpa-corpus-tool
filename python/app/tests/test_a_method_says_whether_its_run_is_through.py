"""A method says whether its run is really through, and what it is made of.

The comparison of analysis methods (`/compare/methods`) rests on one question
asked before any ranking: is the state behind a column what it claims to be?
`done` does not answer it. A run closes when nothing is PENDING, and an item
that exhausted its attempts is not pending — it is settled, as a final error,
with no vector behind it. And a closed run stops seeing the corpus grow; only
the adopted one reopens for new files. Both are read from the rows here, and
both are tested as the lie they would otherwise be.

The second half is the description: which step the vectors' text comes from,
which model embeds it, which runs hold the very same vectors, and what the
catalog evaluation — which retrieves against a pipeline's HEAD — would read.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.data import methods
from mpa_corpus import graph as pipelines
from mpa_corpus import runner, runs, testing

_READ = "Zugversuch am Feinkornbaustahl, Probe 3, Streckgrenze 355 MPa"


def _graph(model: str = "qwen3-embedding:4b"):
    nodes = [{"node_id": "source", "kind": "source.documents", "params": {}},
             {"node_id": "transcribe", "kind": "pdf:transcribe",
              "params": {"model": "qwen3.6:35b-a3b"}},
             {"node_id": "project", "kind": "store.item",
              "params": {"model": model}}]
    edges = [{"from_node": "source", "from_port": "out",
              "to_node": "transcribe", "to_port": "in"},
             {"from_node": "transcribe", "from_port": "out",
              "to_node": "project", "to_port": "in"}]
    return nodes, edges


@pytest.fixture
def conn(db, no_live_embedder):
    c = db.connect()
    methods.reset_cache()
    yield c
    c.close()
    methods.reset_cache()


def _through(conn, p: dict, page_ids: list[int], *, fail: int | None = None):
    """Read every page, publish and embed it — the way the worker leaves a run
    behind. `fail` takes one page's vector away and settles it as a final
    error, which is what `runner._attempt` writes after the last try of the
    vector half: its text is published, its vector never came."""
    by_id = {n["node_id"]: n for n in p["nodes"]}
    for page in page_ids:
        testing.seed_page_text(conn, page, by_id["transcribe"]["step_key"],
                               _READ)
    runner.run(conn, p, by_id["project"], page_ids)
    if fail is not None:
        conn.execute("DELETE FROM item_vectors WHERE item_id = ?"
                     " AND step_key = ?", (fail, by_id["project"]["step_key"]))
        conn.execute(
            "INSERT INTO step_results (step_key, target_kind, target_id,"
            " outcome, detail, created_at) VALUES (?, 'mpa/page', ?, 'error',"
            " '{}', '2026-09-27T00:00:00Z')",
            (by_id["project"]["step_key"], fail))
    conn.commit()


def _close(conn, p: dict, run: dict) -> None:
    runs.reconcile(conn, p, runs.get_run(conn, run["id"]), pending_total=0)


def _entry(conn, run_id: int) -> dict:
    payload = methods.compute(conn)
    return next(e for e in payload["runs"] if e["run_id"] == run_id)


def _page_channel(entry: dict) -> dict:
    return next(c for c in entry["channels"] if c["kind"] == "store.item")


def test_a_run_whose_every_page_has_a_vector_is_complete(conn):
    pages = testing.seed_document(conn, pages=4)
    nodes, edges = _graph()
    p = pipelines.create(conn, "Nativ", nodes, edges)
    run = runs.start(conn, p)
    _through(conn, p, pages)
    _close(conn, p, run)

    entry = _entry(conn, run["id"])
    channel = _page_channel(entry)

    assert entry["status"] == runs.DONE
    assert entry["verdict"] == "complete"
    assert (channel["total"], channel["pending"], channel["errors"]) == (4, 0, 0)
    assert channel["vectors"] == 4
    assert channel["model"] == "qwen3-embedding:4b"
    assert channel["dim"] > 0


def test_done_with_a_final_error_is_not_complete(conn):
    """The lie of `done`: a page that failed for good is settled, so the run
    closes — and that page has no vector, so no research will ever find it."""
    pages = testing.seed_document(conn, pages=4)
    nodes, edges = _graph()
    p = pipelines.create(conn, "Nativ", nodes, edges)
    run = runs.start(conn, p)
    _through(conn, p, pages, fail=pages[-1])
    _close(conn, p, run)

    entry = _entry(conn, run["id"])
    channel = _page_channel(entry)

    assert entry["status"] == runs.DONE, "the premise: the run did close"
    assert entry["verdict"] == "failures"
    assert channel["pending"] == 0
    assert channel["errors"] == 1
    assert channel["vectors"] == 3
    # A failure port makes no step a branch: the projection routes nothing.
    assert not [r for r in entry["routers"] if r["kind"] == "store.item"]


def test_a_closed_run_that_the_corpus_outgrew_is_incomplete(conn):
    """Only the adopted run reopens for new files. Every other closed run keeps
    its `done` while reports arrive that it has never read — and two methods
    compared over different corpora compare the corpora, not the methods."""
    pages = testing.seed_document(conn, pages=2)
    nodes, edges = _graph()
    p = pipelines.create(conn, "Nativ", nodes, edges)
    run = runs.start(conn, p)
    _through(conn, p, pages)
    _close(conn, p, run)
    testing.seed_document(conn, doc_id=2, pages=3, name="MPA_903_4712.pdf")
    conn.commit()

    entry = _entry(conn, run["id"])

    assert entry["status"] == runs.DONE
    assert entry["verdict"] == "incomplete"
    assert _page_channel(entry)["vectors"] == 2
    assert entry["steps"]["pending"] > 0


def test_a_running_run_says_so(conn):
    pages = testing.seed_document(conn, pages=2)
    nodes, edges = _graph()
    p = pipelines.create(conn, "Nativ", nodes, edges)
    run = runs.start(conn, p)
    _through(conn, p, pages[:1])

    assert _entry(conn, run["id"])["verdict"] == "running"


def test_the_text_of_a_vector_is_traced_to_the_step_that_read_it(conn):
    """What a method IS: the vectors of this one are made of a model's
    transcription, and the page says which model and how many pages it read."""
    pages = testing.seed_document(conn, pages=3)
    nodes, edges = _graph()
    p = pipelines.create(conn, "VLM", nodes, edges)
    run = runs.start(conn, p)
    _through(conn, p, pages)
    _close(conn, p, run)

    channel = _page_channel(_entry(conn, run["id"]))

    assert [s["kind"] for s in channel["sources"]] == ["pdf:transcribe"]
    assert channel["sources"][0]["model"] == "qwen3.6:35b-a3b"
    assert channel["sources"][0]["readings"] == 3
    assert channel["texts"]["texts"] == 3
    assert channel["texts"]["short"] == 0


def test_two_runs_over_one_embedding_step_share_their_vectors(conn):
    """Vectors are keyed by step, not by run: an edit that leaves the
    embedding step alone makes a second run that holds the SAME vectors, and
    comparing the two compares nothing about the embedding."""
    pages = testing.seed_document(conn, pages=2)
    nodes, edges = _graph()
    p = pipelines.create(conn, "Nativ", nodes, edges)
    first = runs.start(conn, p)
    _through(conn, p, pages)
    _close(conn, p, first)
    # A second version that changes nothing the vectors depend on: a new
    # branch off the source. Same projection step key.
    nodes.append({"node_id": "extra", "kind": "pdf:transcribe",
                  "params": {"model": "qwen3.6:35b-a3b", "dpi_text": 150}})
    edges.append({"from_node": "source", "from_port": "out",
                  "to_node": "extra", "to_port": "in"})
    second = runs.start(conn, pipelines.save_graph(conn, p["id"], nodes, edges))

    a = _page_channel(_entry(conn, first["id"]))
    b = _page_channel(_entry(conn, second["id"]))

    assert a["step_key"] == b["step_key"]
    assert a["shared_with"] == [second["id"]]
    assert b["shared_with"] == [first["id"]]


def test_the_head_the_catalogs_read_is_named(conn):
    """The catalog evaluation retrieves against a pipeline's head. When the
    head is a run's graph, that run is named; when it was edited after, its
    own keys are counted — here a new embedding model nothing has run yet."""
    pages = testing.seed_document(conn, pages=2)
    nodes, edges = _graph()
    p = pipelines.create(conn, "Nativ", nodes, edges)
    run = runs.start(conn, p)
    _through(conn, p, pages)
    _close(conn, p, run)

    head = next(h for h in methods.compute(conn)["pipelines"]
                if h["id"] == p["id"])["head"]
    assert head["current_run_id"] == run["id"]
    assert head["channels"] == []

    nodes2, edges2 = _graph(model="nemotron-3-embed:8b")
    pipelines.save_graph(conn, p["id"], nodes2, edges2)
    head = next(h for h in methods.compute(conn)["pipelines"]
                if h["id"] == p["id"])["head"]

    assert head["current_run_id"] is None
    channel = next(c for c in head["channels"] if c["kind"] == "store.item")
    assert channel["model"] == "nemotron-3-embed:8b"
    assert channel["vectors"] == 0


def test_the_terminal_report_says_the_same(conn):
    """`tools/methods_report.py` is the tab without a browser — and the way
    to read an instance the tab is not deployed to. It prints the verdict
    and the numbers the tab shows, not a second derivation of them."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[3] / "tools" / "methods_report.py"
    spec = importlib.util.spec_from_file_location("methods_report", path)
    report = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(report)

    pages = testing.seed_document(conn, pages=4)
    nodes, edges = _graph()
    p = pipelines.create(conn, "Nativ", nodes, edges)
    run = runs.start(conn, p)
    _through(conn, p, pages, fail=pages[-1])
    _close(conn, p, run)

    text = report.render(methods.compute(conn), ["pdf"], 0.1)

    assert "-> FAILURES" in text
    assert "vectors 3 / scope 4" in text
    assert "failed 1" in text
    assert "text from: pdf:transcribe(qwen3.6:35b-a3b) 4" in text
    assert f"catalogs read run 1 (id {run['id']})" in text


def test_a_long_count_answers_while_it_runs(db, monkeypatch):
    """Thirteen thousand pages and a dozen runs are minutes of counting. The
    request does not sit silent through them: it waits a little, then says
    `computing` with what there is, and the count lands in the next answer."""
    import threading

    methods.reset_cache()
    gate = threading.Event()

    def slow(_conn):
        gate.wait(10)
        return {**methods._empty(), "runs": [{"run_id": 7}]}

    monkeypatch.setattr(methods, "compute", slow)

    first = methods.overview(db.connect, wait_s=0.05)
    assert first["computing"] is True
    assert first["runs"] == []

    worker = methods._state["thread"]
    gate.set()
    worker.join(5)

    second = methods.overview(db.connect)
    assert second["computing"] is False
    assert second["runs"] == [{"run_id": 7}]


def test_a_failed_count_says_why(db, monkeypatch):
    methods.reset_cache()

    def broken(_conn):
        raise RuntimeError("relation item_vectors does not exist")

    monkeypatch.setattr(methods, "compute", broken)

    out = methods.overview(db.connect, wait_s=5)

    assert out["computing"] is False
    assert "item_vectors does not exist" in out["error"]
    assert out["runs"] == []


def test_one_unreadable_run_costs_its_own_row(conn, monkeypatch):
    """A graph naming something this build cannot read — a plugin that is
    gone, a kind renamed — takes its own row down, not the comparison."""
    pages = testing.seed_document(conn, pages=2)
    nodes, edges = _graph()
    good = pipelines.create(conn, "Gut", nodes, edges)
    ran = runs.start(conn, good)
    _through(conn, good, pages)
    _close(conn, good, ran)
    nodes2, edges2 = _graph(model="nemotron-3-embed:8b")
    bad = pipelines.create(conn, "Kaputt", nodes2, edges2)
    broken = runs.start(conn, bad)

    real = methods._routers

    def routers(c, pipeline):
        if pipeline["name"] == "Kaputt":
            raise RuntimeError("unknown kind pdf:vanished")
        return real(c, pipeline)

    monkeypatch.setattr(methods, "_routers", routers)

    by_id = {e["run_id"]: e for e in methods.compute(conn)["runs"]}

    assert by_id[broken["id"]]["verdict"] == "unknown"
    assert "pdf:vanished" in by_id[broken["id"]]["error"]
    assert by_id[ran["id"]]["verdict"] == "complete"
    assert by_id[ran["id"]]["error"] == ""


def test_looking_at_an_empty_instance_does_not_seed_it(conn):
    """`list_pipelines` draws, starts and adopts the default graph on an
    instance that has none. A comparison is a read: it must not be the thing
    that creates what it compares."""
    payload = methods.compute(conn)

    assert payload["runs"] == [] and payload["pipelines"] == []
    assert conn.execute("SELECT COUNT(*) FROM pipelines").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM pipeline_runs").fetchone()[0] == 0


@pytest.fixture()
def client(db, no_live_embedder):
    from backend.api import app
    methods.reset_cache()
    with TestClient(app) as c:
        yield c
    methods.reset_cache()


def test_the_overview_is_admin_material(client):
    """Step keys, parameters and every model a graph spends: the same material
    the pipeline editor keeps behind the admin flag."""
    assert client.get("/api/admin/methods").status_code == 401
