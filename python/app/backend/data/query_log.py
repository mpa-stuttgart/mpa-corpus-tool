"""Query log (query_log) -- measuring instrument of the retrieval evaluation.

Every query over the API is recorded locally in mpa.db: query, filters,
hit count, whether the answer stayed empty. On that basis it is later decided
with evidence rather than gut feeling whether dense embeddings are needed
(docs/ARCHITEKTUR.md: judge BM25 quality only against real queries) -- and the
logged queries are the question candidates for the retrieval benchmark.

No user tracking: no names, no IPs, only the query itself.
The data stays in mpa.db in house (GDPR line -- queries may contain
customer names).
"""
from __future__ import annotations

import json
import time

from backend.data import connect


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def log_query(mode: str, query: str, *, filters: dict | None = None,
              hits: int | None = None, empty: bool = False,
              hint: str | None = None,
              duration_s: float | None = None) -> None:
    """Log a query. Must NEVER let a query fail -- errors (e.g. a lock
    collision with the ingest) are swallowed."""
    try:
        conn = connect()
        conn.execute(
            """INSERT INTO query_log (ts, mode, query, filters, hits,
                                      empty, hint, duration_s)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (_utc_now(), mode, query,
             json.dumps(filters, ensure_ascii=False) if filters else None,
             hits, 1 if empty else 0, hint,
             round(duration_s, 2) if duration_s is not None else None),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass
