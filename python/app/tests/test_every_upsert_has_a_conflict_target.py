"""Every `INSERT OR REPLACE` this repo can run against Postgres has an arbiter.

SQLite understands `INSERT OR REPLACE` natively. Postgres does not, so
`_rewrite_dialect` turns it into `ON CONFLICT (...) DO UPDATE`, and the
conflict target has to come from `_UPSERT_PK` — a hand-kept map. A table
missing from it does not degrade: the rewrite raises `ValueError` and the
statement never runs.

`test_the_postgres_schema_runs` already checks the other direction, that every
target in the map matches a real arbiter index. Nothing checked that every
table needing a target has one, and the gap cost a whole deployment:
`projection.rebuild_file_text` writes `file_text` at the end of every
projection slice, `file_text` was not in the map, and so `pdf:extract` — the
divider every PDF goes through — failed on the first slice of a fresh Postgres
instance with

    INSERT OR REPLACE without a known conflict target: file_text

Nothing downstream of the divider ever ran. On SQLite it is invisible by
construction, which is where all the development happens.

The go-forward migration chain is empty; both backends are brought up by
their own schema script.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from backend.data.store.db_postgres import _UPSERT_PK

ROOT = Path(__file__).resolve().parents[3]

#: Everything that can execute SQL against a Postgres-configured deployment.
#: `tools/` is in because the tools follow whatever the .env configures, and a
#: dev instance on Postgres is a supported thing to have.
SCOPE = (
    ROOT / "python" / "corpus-pipeline" / "src",
    ROOT / "python" / "app" / "backend",
    ROOT / "python" / "app" / "tests" / "e2e",
    ROOT / "tools",
)

#: SQLite-only by construction — see the module docstring.
EXCLUDED = (ROOT / "python" / "app" / "backend" / "data" / "migrations",)

_UPSERT = re.compile(r"INSERT\s+OR\s+REPLACE\s+INTO\s+([A-Za-z_][A-Za-z0-9_]*)",
                     re.I)


def _sources():
    for base in SCOPE:
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            if any(str(path).startswith(str(x)) for x in EXCLUDED):
                continue
            yield path


def _written() -> dict[str, list[str]]:
    """table -> where it is written, for everything in scope."""
    found: dict[str, list[str]] = {}
    for path in _sources():
        text = path.read_text(encoding="utf-8", errors="replace")
        for line_no, line in enumerate(text.splitlines(), start=1):
            for match in _UPSERT.finditer(line):
                table = match.group(1).lower()
                # An f-string target (`INTO {table}`) resolves at runtime; the
                # tables it can name are on the list through their own module.
                if table.startswith("{"):
                    continue
                found.setdefault(table, []).append(
                    f"{path.relative_to(ROOT)}:{line_no}")
    return found


def test_the_sweep_finds_something():
    """A guard whose scan silently matches nothing guards nothing — a moved
    directory or a changed idiom would make this file pass for ever."""
    written = _written()
    assert len(written) >= 5, f"only found {sorted(written)}"
    assert "file_text" in written, "the table this test exists for"


@pytest.mark.parametrize("table", sorted(_written()))
def test_the_table_has_a_conflict_target(table):
    where = ", ".join(_written()[table])
    assert table in _UPSERT_PK, (
        f"`INSERT OR REPLACE INTO {table}` at {where} has no entry in"
        " _UPSERT_PK, so it raises on Postgres and runs fine on SQLite."
        " Add the table's primary key or a UNIQUE constraint over exactly"
        " the columns that decide identity.")


def test_the_target_columns_are_spelt_as_the_schema_spells_them():
    """The arbiter has to match an index exactly. A target naming a column the
    table does not have fails at statement time, not at start-up — and only on
    the deployment nobody develops against."""
    from backend.data.store.db_postgres import PG_SCHEMA

    for table, target in sorted(_UPSERT_PK.items()):
        create = re.search(
            rf"CREATE TABLE IF NOT EXISTS {table}\s*\((.*?)\n\);",
            PG_SCHEMA, re.S | re.I)
        assert create is not None, (
            f"_UPSERT_PK names {table!r}, which PG_SCHEMA does not create")
        body = create.group(1).lower()
        for column in (c.strip().lower() for c in target.split(",")):
            assert re.search(rf"\b{re.escape(column)}\b", body), (
                f"_UPSERT_PK[{table!r}] names {column!r}, which is not a"
                f" column of {table} in PG_SCHEMA")
