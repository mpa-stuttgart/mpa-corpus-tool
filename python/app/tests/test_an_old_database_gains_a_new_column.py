"""A database built before a column was added gains it on connect.

`CREATE TABLE IF NOT EXISTS` never reaches a table that is already there, so a
deployed database would lack a column added to SCHEMA since — and every query
naming it would fail. The columns go into `db_sqlite.ADDED_COLUMNS`: SQLite
adds them behind `PRAGMA table_info`, Postgres through `ADD COLUMN IF NOT
EXISTS` at the end of PG_SCHEMA. The list was emptied by the fresh install of
2026-10-15; the first column since is the group a chat reads in.
"""
from __future__ import annotations

import sqlite3

from backend.data.store import db_postgres, db_sqlite

#: A column the way the list would carry it.
EXTRA = (("projects", "later_column", "INTEGER NOT NULL DEFAULT 1"),)


def _columns(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def test_an_old_sqlite_database_gains_a_listed_column(tmp_path):
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.executescript(db_sqlite.SCHEMA)
    conn.execute("INSERT INTO projects (id, name, created_at, updated_at)"
                 " VALUES (1, 'Alt', '2026-09-01', '2026-09-01')")
    db_sqlite.add_missing_columns(conn, EXTRA)
    assert "later_column" in _columns(conn, "projects")
    assert conn.execute(
        "SELECT later_column FROM projects WHERE id = 1").fetchone()[0] == 1
    # Twice is harmless: the column is there now.
    db_sqlite.add_missing_columns(conn, EXTRA)
    conn.close()


def test_every_listed_column_is_in_the_schema_a_new_database_gets():
    conn = sqlite3.connect(":memory:")
    conn.executescript(db_sqlite.SCHEMA)
    for table, column, _ in db_sqlite.ADDED_COLUMNS:
        assert column in _columns(conn, table), (table, column)
    conn.close()


def test_postgres_adds_every_listed_column_to_an_existing_table():
    sql = db_postgres.added_columns_sql(EXTRA)
    assert ("ALTER TABLE projects ADD COLUMN later_column"
            " INTEGER NOT NULL DEFAULT 1;") in sql
    assert db_postgres.added_columns_sql(db_sqlite.ADDED_COLUMNS) \
        in db_postgres.PG_SCHEMA


def test_postgres_asks_the_catalog_before_it_locks_the_table():
    """`ADD COLUMN IF NOT EXISTS` takes ACCESS EXCLUSIVE even when the column
    is there: a restart on 8040 queued six minutes behind an old pod's count.
    The ALTER runs only when the catalog says the column is missing."""
    sql = db_postgres.added_columns_sql(EXTRA)
    assert "IF NOT EXISTS (SELECT 1 FROM information_schema.columns" in sql
    assert "ADD COLUMN IF NOT EXISTS" not in sql


def test_a_dialect_column_is_in_both_lists_and_both_schemas():
    sqlite_cols = {(t, c) for t, c, _ in db_sqlite.DIALECT_COLUMNS}
    pg_cols = {(t, c) for t, c, _ in db_postgres.DIALECT_COLUMNS}
    assert sqlite_cols == pg_cols
    conn = sqlite3.connect(":memory:")
    conn.executescript(db_sqlite.SCHEMA)
    for table, column in sqlite_cols:
        have = {r[1] for r in conn.execute(f"PRAGMA table_xinfo({table})")}
        assert column in have, (table, column)
    conn.close()
    assert db_postgres.added_columns_sql(db_postgres.DIALECT_COLUMNS) \
        in db_postgres.PG_SCHEMA


def test_an_old_sqlite_database_gains_the_text_key(tmp_path):
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.execute("CREATE TABLE item_statements (id INTEGER PRIMARY KEY,"
                 " text TEXT)")
    conn.execute("INSERT INTO item_statements (text) VALUES ('a'), ('')")
    db_sqlite.add_missing_columns(conn, db_sqlite.DIALECT_COLUMNS[:1])
    assert [r[0] for r in conn.execute(
        "SELECT text_key FROM item_statements ORDER BY id")] == ["a", None]
    db_sqlite.add_missing_columns(conn, db_sqlite.DIALECT_COLUMNS[:1])
    conn.close()
