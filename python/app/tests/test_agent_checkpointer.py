"""The checkpointer seam must not lie about where threads live (2026-08-17).

The deploy asked for Postgres checkpoints (MPA_DB_BACKEND=postgres) and got
container-local SQLite instead, for weeks and in silence: the image lacked the
`agent-postgres` extra AND the code imported a helper (`postgres_dsn`) that
never existed — and the fallback swallowed both errors with a bare `pass`.
Every agent thread, including pending release gates, died with each redeploy.

What is pinned here is the part a unit test can hold: the fallback still works
(the app matters more than the agent's memory) but SAYS SO, and the plain
SQLite default stays untouched. The healthy Postgres path needs a running
Postgres and is verified against the deploy stack instead.
"""
from __future__ import annotations

import logging

import pytest

pytest.importorskip("langgraph")

from langgraph.checkpoint.sqlite import SqliteSaver  # noqa: E402

from backend.services.agentgraph import graph as G  # noqa: E402


def test_a_failed_postgres_saver_falls_back_loudly(tmp_path, monkeypatch, caplog):
    """Postgres wanted but not available (package missing or DSN empty — both
    were the case live): SQLite fallback, and a warning that names the loss."""
    from backend.data.store import config as store_config

    monkeypatch.setenv("MPA_DB_BACKEND", "postgres")
    monkeypatch.setattr(store_config, "PG_DSN", "")
    monkeypatch.setattr(G, "CHECKPOINT_SQLITE", str(tmp_path / "cp.db"))
    with caplog.at_level(logging.WARNING, logger=G.__name__):
        saver = G._make_saver()
    assert isinstance(saver, SqliteSaver)
    assert any("falling back" in r.message for r in caplog.records)


def test_the_sqlite_default_stays_quiet(tmp_path, monkeypatch, caplog):
    monkeypatch.delenv("MPA_DB_BACKEND", raising=False)
    monkeypatch.setattr(G, "CHECKPOINT_SQLITE", str(tmp_path / "cp.db"))
    with caplog.at_level(logging.WARNING, logger=G.__name__):
        saver = G._make_saver()
    assert isinstance(saver, SqliteSaver)
    assert not caplog.records
