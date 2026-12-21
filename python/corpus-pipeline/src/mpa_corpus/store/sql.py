"""The shipped SQL adapter.

Two things only, because that is all the `Store` port asks for: a connection
and a schema. Everything the engine does with the database it does in its own
SQL, against the tables in `schema_sqlite.sql` — the derivation of open work,
the step results, the vectors. That SQL stays in the package on purpose (see
`mpa_corpus.ports`): "what is still open for this step" is one statement, and
one statement is what makes the scheduler cheap.

Placeholders are `?` throughout. On Postgres the host's connection is expected
to translate them, exactly as the research tool's driver wrapper does — the
engine never writes two dialects of the same query.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Callable

SCHEMA_SQLITE = Path(__file__).with_name("schema_sqlite.sql")


class SqlStore:
    """A `Store` around a connection factory the host provides.

    The usual case in an application that already has a database: it knows how
    to open a connection (pool, credentials, dialect quirks) and only lends it
    to the engine.
    """

    def __init__(self, connect: Callable[[], Any], dialect: str = "sqlite",
                 schema: Path | None = None, triggers: str = "") -> None:
        self._connect = connect
        self.dialect = dialect
        self._schema = schema
        self._triggers = triggers

    def connect(self) -> Any:
        return self._connect()

    def ensure_schema(self) -> None:
        """Apply the schema, if this store owns one.

        A store built without a schema file assumes the host migrates the
        tables itself and does nothing here — the alternative, two owners of
        one schema, is the failure this package exists to avoid."""
        path = self._schema
        if path is None:
            return
        if self.dialect != "sqlite":
            raise NotImplementedError(
                "the packaged schema is the SQLite one; on Postgres the host "
                "migrates the corpus tables and builds SqlStore without a schema")
        conn = self.connect()
        try:
            conn.executescript(path.read_text(encoding="utf-8")
                               + self._triggers)
            conn.commit()
        finally:
            conn.close()


class SqliteStore(SqlStore):
    """A store that owns its file — for a test, a CLI or a small installation.

    Rows come back as `sqlite3.Row`, foreign keys are on, and the schema is the
    one shipped beside this module."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

        def _open() -> sqlite3.Connection:
            conn = sqlite3.connect(self.path)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            return conn

        # The change feed's triggers (`mpa_corpus.changes`), generated from one
        # list rather than written out a hundred lines long in the file.
        from mpa_corpus import changes, result_files
        super().__init__(_open, dialect="sqlite", schema=SCHEMA_SQLITE,
                         triggers=changes.sqlite_triggers()
                         + result_files.sqlite_sql())
