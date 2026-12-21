"""No statement is server-side prepared (2026-10-27).

psycopg prepares a query after five executions, and Postgres with the default
`plan_cache_mode = auto` switches a prepared statement to a generic plan after
five more. For the pending counts of `work.pending_sql` that plan was 159x the
custom one (correlated subplans, a seq scan of `file_aspects` per outer row,
JIT on every call): 28 s per count on 8040, and the planner never reached
dispatch. `prepare_threshold=None` keeps every execution on a custom plan.

`psycopg` is an optional extra and not installed here, so the connect is
observed through a stand-in module.
"""
from __future__ import annotations

import sys
import types

from backend.data.store import db_postgres, pg_fulltext


def test_the_connection_never_prepares(monkeypatch):
    seen = {}

    def connect(dsn, **kwargs):
        seen.update(kwargs, dsn=dsn)
        return object()

    monkeypatch.setitem(sys.modules, "psycopg",
                        types.SimpleNamespace(connect=connect))
    dsn = "postgresql://mpa@nowhere/mpa"
    monkeypatch.setattr(db_postgres, "_initialized", {dsn})
    monkeypatch.setattr(pg_fulltext, "_ready", {dsn})

    db_postgres.connect(dsn)

    assert seen["dsn"] == dsn
    assert "prepare_threshold" in seen and seen["prepare_threshold"] is None
