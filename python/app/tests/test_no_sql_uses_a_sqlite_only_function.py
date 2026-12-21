"""No SQL in the host or the engine calls a function only SQLite has.

`PATCH /api/projects/{id}` stamped `updated_at` with SQLite's
`strftime('%Y-…', 'now')` from 2026-08-21 on. The tests run on SQLite, so it
passed every one of them; on the deployed Postgres every change to a project —
switching its analysis on, renaming it, its scope — answered 500 with
"function strftime(unknown, unknown) does not exist" (2026-10-24). The rest
of the code makes a timestamp in Python (`time.strftime(...)`) and passes it
as a parameter, and this keeps it that way.

Read from the source, because executing every statement against both
dialects is what `test_the_postgres_schema_runs.py` does for the schema and
nobody does for the queries.
"""
from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
_TREES = [_ROOT / "python" / "app" / "backend",
          _ROOT / "python" / "corpus-pipeline" / "src"]

# A call that is not a method: `time.strftime(` is Python, `strftime(` in a
# string is SQLite. `datetime('now')` and `julianday(` have no Python twin.
_SQLITE_ONLY = re.compile(
    r"(?<![\w.])strftime\(|(?<![\w.])julianday\(|(?<![\w.])datetime\(\s*'now'")


def test_no_query_calls_strftime_julianday_or_datetime_now():
    found = []
    for tree in _TREES:
        for path in tree.rglob("*.py"):
            if path.name == "db_sqlite.py":
                continue
            for no, line in enumerate(path.read_text("utf-8").splitlines(), 1):
                if _SQLITE_ONLY.search(line):
                    found.append(f"{path.relative_to(_ROOT)}:{no}: {line.strip()}")
    assert not found, "SQLite-only SQL function (fails on Postgres):\n" \
        + "\n".join(found)
