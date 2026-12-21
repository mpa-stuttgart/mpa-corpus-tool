"""Test setup — run before any test module is imported.

The API tests drive the app in-process, and so its background worker runs
in-process too: at startup the analysis worker opens every PDF of the corpus to
find the scans that still lack OCR. That is
roughly ten seconds of CPU holding the GIL, and a request measured against it
is measuring the worker.

It cost a real test: the regex scan does 0,2 s of Python work over the page
text, ran at a thirtieth of its speed next to the sweep, and answered with the
query ceiling's timeout hint instead of hits.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

# setdefault, not assignment: a run that deliberately wants the worker still can.
os.environ.setdefault("MPA_ANALYSIS_WORKER", "0")
# The comparison-lab worker would pick up eval runs the route tests create and
# start answering them with a real LLM — the tests drive the items themselves.
os.environ.setdefault("MPA_EVAL_WORKER", "0")
# The swarm narrator would ask a real model (qwen3:8b through the default
# Ollama base, i.e. the live orchestrator) for a line about every worker step
# of every scripted swarm. Assignment, not setdefault: a shell that exported
# the variable for a dev instance must not turn the suite into a client of
# the cluster. The narrator's own tests switch it on with a scripted model.
os.environ["MPA_SWARM_NARRATOR_MODEL"] = ""
# The running Stand (agentgraph/stand.py) folds every research round on a
# thread of its own, on the narrator's model when none is named — the same
# door to a live pod, the same assignment. Its own tests script the model.
os.environ["MPA_STAND_MODEL"] = ""
# Hermetic by default: the suite runs against a throwaway SQLite file. The
# store resolves its default path when it is first imported, so the redirect
# has to happen here — inside a test module it comes too late. Without it the
# suite hits the developer's data/mpa.db — which is somebody's real corpus,
# and `connect()` lays the schema and applies migrations on it.
_SCRATCH = Path(tempfile.mkdtemp(prefix="mpa-tests-"))
os.environ.setdefault("MPA_SQLITE_PATH", str(_SCRATCH / "mpa.db"))
# The blob store needs the same redirect, and for a sharper reason: its default
# is the report holdings at the repository root (`Berichte-PDF/`), which hold
# CONFIDENTIAL customer PDFs. A test that stores a file would write into them.
os.environ.setdefault("MPA_BLOB_DIR", str(_SCRATCH / "blobs"))

@pytest.fixture(scope="session", autouse=True)
def _engine_host():
    """Hand the analysis engine its host before any test touches it.

    In the running application this happens in the FastAPI lifespan
    (python/app/backend/api/__init__.py). A unit test that calls into mpa_corpus without
    starting the app would otherwise meet the engine's "not configured" refusal
    — which is the right behaviour, and the wrong moment."""
    from backend.services import corpus

    corpus.configure()


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """A fresh database AND a fresh blob store, brought up through THIS tool's
    migrations — the schema a route reads is the one the deploy has, not the
    one the engine ships for hosts that bring none.

    The blobs are per-test for the same reason the database is: a file stored
    under `p1/bericht.pdf` by one test is a file the next test's project 1
    would find, and ids restart at 1 in every fresh database."""
    import backend.data as data
    import backend.data.store as store
    from backend.data.store import db_sqlite
    from backend.data.store.blobs import LocalBlobStore

    monkeypatch.setattr(db_sqlite, "DB_PATH", tmp_path / "test.db")
    fresh = LocalBlobStore(tmp_path / "blobs")
    monkeypatch.setattr(store, "_blobs", fresh)
    # The engine holds its own reference, handed over at configure() — and the
    # storage provider registered over it holds a third. All three must be the
    # same store, or a route writes where a test cannot look.
    _reconfigure_engine(fresh)
    if os.environ.get("MPA_TEST_DB_BACKEND") == "postgres":
        yield from _postgres_database(monkeypatch)
        return
    data.connect().close()
    yield data


def _postgres_database(monkeypatch):
    """The same fresh database on a real Postgres, for a run that asks for it:
    `MPA_TEST_DB_BACKEND=postgres` and `MPA_TEST_PG_DSN` naming a server with
    pg_textsearch preloaded and a role that may create databases (the
    deployment page says how to start one). One database per test, dropped
    afterwards. Without both variables the suite stays on SQLite."""
    import uuid
    from dataclasses import replace

    import psycopg
    from psycopg.conninfo import make_conninfo

    import backend.data as data
    import backend.data.store as store
    from backend.data.store import db_postgres
    from mpa_corpus import runtime
    from mpa_corpus.store.sql import SqlStore

    admin = os.environ.get("MPA_TEST_PG_DSN")
    if not admin:
        pytest.skip("MPA_TEST_DB_BACKEND=postgres needs MPA_TEST_PG_DSN")
    name = f"mpa_test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}"')
    monkeypatch.setattr(store, "DB_BACKEND", "postgres")
    monkeypatch.setattr(db_postgres, "PG_DSN", make_conninfo(admin, dbname=name))
    before = runtime.current()
    runtime.configure(replace(before, store=SqlStore(data.connect,
                                                     dialect="postgres")))
    try:
        data.connect().close()
        yield data
    finally:
        runtime.configure(before)
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture()
def no_live_embedder(monkeypatch):
    """Vectors without a model service. A test that runs a projection
    (`store.item`) embeds what it publishes; one about which rows exist, and
    not about the vectors, asks no service — the suite runs where no service
    is awake and no control token is set, and a wake there is a 403."""
    import numpy as np

    from mpa_corpus import embed

    monkeypatch.setattr(embed, "embed_texts",
                        lambda texts, **kw: [np.ones(3, dtype=np.float32) for _ in texts])


def _reconfigure_engine(blobs) -> None:
    from dataclasses import replace

    from mpa_corpus import runtime

    runtime.configure(replace(runtime.current(), blobs=blobs))


@pytest.fixture(autouse=True)
def _pdf_plugin():
    """The same stand-in the engine's suite runs with, and for the same reason.

    Since the detection moved out (2026-08-24) the engine declares no picture
    type of its own, so a route that serves a picture, a search arm that reads
    one and the seeded pipeline all need a plugin contributing one to have
    anything to be about.
    """
    from mpa_corpus import content, plugins, testing

    testing.enable_pdf_plugin()
    yield
    plugins.reset()
    content.reset()


@pytest.fixture(autouse=True)
def _no_progress_aside(monkeypatch):
    """The status aside is silent in the suite.

    It is the one thing in a research turn that talks to the model service on
    its OWN thread, outside the `make_llm` stub every agent test installs
    (services/agentgraph/progress.py). Left alone it turned the suite into a
    client of a GPU pod: reachable from the dev pod, so nothing failed — the
    run just got slower and quietly depended on a machine that is not part of
    the test.

    A test that wants the aside stubs it
    itself, and its monkeypatch runs after this one. A test that wants the real
    `ask` binds it at import time, before any fixture can replace it.
    """
    from backend.services.agentgraph import progress

    monkeypatch.setattr(progress, "ask", lambda *a, **kw: None)


@pytest.fixture(autouse=True)
def _no_state_prewarm(monkeypatch):
    """A research turn warms its data state's services on a thread of its own
    (`engine._prewarm_state`). Left running, that thread waits for a service
    while it holds the wake lock (`llm._awake_lock`), and whichever later test
    takes the same lock hung behind it, depending on the order the suite ran
    in. The warm-up has its own tests (`test_agent_prewarm.py`), which put the
    real one back."""
    from backend.services.agentgraph import engine

    monkeypatch.setattr(engine, "_prewarm_state",
                        lambda run_id, config_id: None)


@pytest.fixture(autouse=True)
def _counts_inline(monkeypatch):
    """Every count a route draws, counted on the spot: a test writes a row and
    reads the number in the next line, which the counter thread
    (`backend.data.counts`) would answer from memory. The thread itself is
    tested in `test_the_counts_are_counted_off_the_page.py`."""
    from backend.data import counts
    monkeypatch.setattr(counts, "INLINE", True)
    yield


@pytest.fixture(autouse=True)
def _prompts_unremembered():
    """Every test reads a group's prompts and search rings, and the
    vocabulary spellings the rings give, from its own database: the caches
    (`research_prompts.CACHE_S`, `rings.CACHE_S`, `vocabulary.CACHE_S`) are
    keyed by group id, and the next test's database has a group of the same
    id holding something else."""
    from mpa_corpus import vocabulary
    from backend.data.search import rings
    from backend.services.agentgraph import research_prompts
    research_prompts.forget()
    rings.forget()
    vocabulary.forget()
    yield
    research_prompts.forget()
    rings.forget()
    vocabulary.forget()


@pytest.fixture()
def sign_in():
    """Sign a `TestClient` in — every corpus route needs a session since
    2026-10-14 (`backend.api.gate`).

    `sign_in(client)` makes (once) and signs in an ADMIN account, which reads
    every project of the instance's first group (it is made its admin,
    2026-11-06):
    what an anonymous reader read before the gate, so a test about something
    else keeps testing that. `admin=False` is an ordinary
    account in no group, for the tests about who sees what. Returns the user
    as `/api/auth/me` has it."""
    def _sign_in(client, username: str = "pruefer", admin: bool = True,
                 password: str = "lange-passphrase") -> dict:
        from backend.services import auth

        try:
            made = auth.create_user(username, password, is_admin=admin)
        except auth.AuthError as exc:
            if exc.code != "taken":
                raise
            made = None
        if made is not None and admin:
            # The admin reads where they belong, like everybody (2026-11-06):
            # in the instance's first group, which they administer.
            from backend.data import connect
            conn = connect()
            try:
                _first_group(conn, made["id"])
            finally:
                conn.close()
        res = client.post("/api/auth/login",
                          json={"username": username, "password": password})
        assert res.status_code == 200, res.text
        return res.json()["user"]
    return _sign_in


def _first_group(conn, admin_id: str | None = None) -> int:
    """`support_groups.first_group`: the instance's first group, with
    `admin_id` as its admin."""
    from tests.support_groups import first_group
    return first_group(conn, admin_id)


@pytest.fixture()
def first_group():
    """`_first_group`, for a test that lays its own admin."""
    return _first_group


@pytest.fixture()
def as_root(monkeypatch):
    """The project routes called as functions by the global admin, who may
    do everything — for tests about the payload, not the permission (that is
    `test_a_group_sees_only_its_projects.py`). Lays the first group, with
    the admin in it: a new project goes into the group its maker reads in."""
    import backend.api.routes.projects as api
    from backend.data import connect

    root = {"id": "root", "username": "root", "isAdmin": True}
    monkeypatch.setattr(api, "require_admin", lambda *a, **k: root)
    monkeypatch.setattr(api, "require_machine", lambda *a, **k: root)
    monkeypatch.setattr(api, "require_user", lambda *a, **k: root)
    monkeypatch.setattr(api, "require_project", lambda *a, **k: root)
    conn = connect()
    try:
        _first_group(conn, root["id"])
    finally:
        conn.close()
    return api
