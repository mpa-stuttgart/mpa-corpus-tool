"""The Postgres schema is executed, not just read (2026-08-25).

`CLAUDE.md` names the Postgres schema as one of the maintenance points for a
table change, and it used to be the one with no test coverage at all: `psycopg` is an
optional extra and is not installed, there is no CI, and the three tests that
mention Postgres open no connection (one asserts the fallback is loud, one
parses DSNs, one calls `_prepare` as a pure function). Every change to that
dialect shipped read-but-never-executed, on a dialect where the habits of the
SQLite file next door — `AUTOINCREMENT`, `INSERT OR REPLACE`, a bare `BLOB` —
are syntax errors and not differences of taste.

PGlite is Postgres compiled to WASM: the same parser and the same planner, with
no server, no port and no privileges, which is what makes it fit a pod that
deliberately has none of the three. `js/pgcheck` runs SQL through it.

Two things are checked, and the second is the one that cannot be caught by
reading:

  * `PG_SCHEMA` executes. A missing comma is found by the parser rather than
    by the next deployment.
  * Every conflict target in `_UPSERT_PK` resolves to a real unique index.
    `INSERT OR REPLACE` is rewritten to `ON CONFLICT (<target>) DO UPDATE`, and
    Postgres needs an arbiter index matching that target EXACTLY. A target that
    names a subset of the primary key parses fine, plans fine at first glance,
    and fails at runtime with "there is no unique or exclusion constraint
    matching the ON CONFLICT specification" — on a write path, in production,
    on the dialect nobody can run locally.

What is not covered: the full-text index and its vocabulary
(`store.pg_fulltext`) need Tiger Data's `pg_textsearch`, which is not part of
Postgres and not in PGlite. That is a property of the checker, not a verdict
on the index; `test_the_postgres_search_runs_on_pg_textsearch.py` runs it
against a real Postgres (docs/develop/testing.md).
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from backend.data.store import db_postgres as pg

_ROOT = Path(__file__).resolve().parents[3]
_CHECKER = _ROOT / "js" / "pgcheck" / "pgcheck.mjs"
_PGLITE = _ROOT / "js" / "node_modules" / "@electric-sql" / "pglite"


def _run(statements: list[dict]) -> dict:
    if not _PGLITE.is_dir():
        pytest.skip("pglite not installed — run `npm install` in js/")
    out = subprocess.run(
        ["node", str(_CHECKER)], input=json.dumps({"statements": statements}),
        capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout)


def _schema() -> list[dict]:
    """What `connect()` applies: the schema, and nothing either side of it."""
    return [{"id": "PG_SCHEMA", "sql": pg.PG_SCHEMA}]


def test_the_schema_and_every_upsert_target_survive_a_real_postgres():
    """One database, one pass: the schema, then a probe per conflict target.
    One run rather than two because starting a Postgres — even a
    WASM one — costs seconds, and the checker names the statement that broke,
    so a single failure is as legible as three tests would have been.

    The probes use a row source that yields nothing: Postgres resolves the
    arbiter while PLANNING, so the check needs no values and writes nothing.
    It names the target's columns rather than `*`: a generated column
    (`text_key`) takes no value, not even one copied from its own table."""
    probes = [
        {"id": f"arbiter:{table}",
         "sql": f"INSERT INTO {table} ({target}) SELECT {target} FROM {table}"
                f" WHERE false ON CONFLICT ({target}) DO NOTHING;"}
        for table, target in sorted(pg._UPSERT_PK.items())]
    result = _run(_schema() + probes)
    assert result == {"ok": True}, result


def test_the_checker_reports_a_break():
    """The control. A checker that cannot fail is worse than none: it reads as
    coverage and holds nothing, which is the state this file exists to leave
    behind. Deliberately on a two-line schema of its own — proving the checker
    fails needs a table, not the corpus."""
    result = _run([
        {"id": "toy", "sql": "CREATE TABLE t (a INT, b INT, PRIMARY KEY (a, b));"},
        {"id": "wrong-arbiter",
         "sql": "INSERT INTO t SELECT * FROM t WHERE false"
                " ON CONFLICT (a) DO NOTHING;"}])
    assert result["ok"] is False
    assert result["id"] == "wrong-arbiter"
    assert "ON CONFLICT" in result["error"]


def test_an_old_table_gains_its_text_key_and_every_row_its_md5():
    """`text_key` is what a pending count compares instead of a reading
    (2026-10-27): stored md5, NULL for an empty text. A database from before it
    gets the column on the next start, filled for every row already there —
    a row without its key would read as having said nothing."""
    # The tables as they were: no `text_key`, and none of the added columns.
    old = "\n".join(line for line in pg.PG_SCHEMA.split("DO $$")[0].split("\n")
                    if "text_key" not in line)
    check = """
    DO $$ BEGIN
      IF (SELECT text_key FROM item_statements WHERE step_key = 'a')
         IS DISTINCT FROM md5('Seite 3') THEN
        RAISE EXCEPTION 'old row has no md5';
      END IF;
      IF (SELECT text_key FROM item_statements WHERE step_key = 'b')
         IS NOT NULL THEN
        RAISE EXCEPTION 'empty text has a key';
      END IF;
    END $$;"""
    result = _run([
        {"id": "old", "sql": old},
        {"id": "rows", "sql":
            "INSERT INTO item_statements (item_type, item_id, step_key, role,"
            " text, created_at) VALUES ('mpa/page', 1, 'a', 'read', 'Seite 3',"
            " 'x'), ('mpa/page', 1, 'b', 'read', '', 'x');"},
        {"id": "PG_SCHEMA", "sql": pg.PG_SCHEMA},
        {"id": "check", "sql": check}])
    assert result == {"ok": True}, result


def test_the_change_feed_names_the_file_of_every_write():
    """The backlog asks again only about the files the feed names
    (`mpa_corpus.changes`), so on Postgres too a write names its file through
    the trigger — a page's file, a file's own result, every file of a project
    switched off or shared."""
    expect = """
    DO $$ DECLARE got text; BEGIN
      SELECT string_agg(DISTINCT file_id::text, ',' ORDER BY file_id::text)
        INTO got FROM file_changes;
      IF got IS DISTINCT FROM '%s' THEN
        RAISE EXCEPTION 'feed holds %%, wanted %s', got;
      END IF;
      DELETE FROM file_changes;
    END $$;"""
    result = _run([
        {"id": "PG_SCHEMA", "sql": pg.PG_SCHEMA},
        {"id": "corpus", "sql":
            "INSERT INTO projects (id, name, created_at, updated_at)"
            " VALUES (1, 'P', 'x', 'x');"
            "INSERT INTO files (id, project_id, name, path_in_project,"
            " content_type) VALUES (1, 1, 'a', 'a', 'application/pdf'),"
            " (2, 1, 'b', 'b', 'application/pdf');"
            "INSERT INTO items (id, file_id, type, created_at)"
            " VALUES (10, 2, 'mpa/page', 'x');"
            "DELETE FROM file_changes;"},
        {"id": "statement", "sql":
            "INSERT INTO item_statements (item_type, item_id, step_key, role,"
            " text, created_at) VALUES ('mpa/page', 10, 's', 'read', 't', 'x');"},
        {"id": "page", "sql": expect % ("2", "2")},
        {"id": "result", "sql":
            "INSERT INTO step_results (step_key, target_kind, target_id,"
            " outcome, created_at) VALUES ('s', 'document', 1, 'out', 'x');"},
        {"id": "file", "sql": expect % ("1", "1")},
        {"id": "checked", "sql":
            "UPDATE files SET content_checked_at = 'now' WHERE id = 1;"},
        {"id": "nothing", "sql":
            "DO $$ BEGIN IF EXISTS (SELECT 1 FROM file_changes) THEN"
            " RAISE EXCEPTION 'a check of the bytes named a file';"
            " END IF; END $$;"},
        {"id": "paused", "sql":
            "UPDATE projects SET analysis_enabled = 0 WHERE id = 1;"},
        {"id": "project", "sql": expect % ("1,2", "1,2")}])
    assert result == {"ok": True}, result


def _narrow_schema_and_checks():
    """The schema as it was before the widening, plus the two checks that
    it is narrow and that a start made it wide."""
    old = pg.PG_SCHEMA
    for table, columns in pg.WIDENED_COLUMNS:
        for column in columns:
            old, n = re.subn(rf"(\n    {column}\s+)BIGINT", r"\1INTEGER", old)
    old = old.replace(pg.widened_columns_sql(pg.WIDENED_COLUMNS), "")
    narrow = """
    DO $$ BEGIN
      IF (SELECT data_type FROM information_schema.columns
          WHERE table_name = 'files' AND column_name = 'file_size')
         <> 'integer' THEN RAISE EXCEPTION 'the old schema is not narrow';
      END IF;
    END $$;"""
    wide = """
    DO $$ DECLARE narrow text; BEGIN
      SELECT string_agg(table_name || '.' || column_name, ', ') INTO narrow
        FROM information_schema.columns
       WHERE table_schema = current_schema() AND data_type = 'integer'
         AND (table_name, column_name) IN (%s);
      IF narrow IS NOT NULL THEN RAISE EXCEPTION 'still narrow: %%', narrow;
      END IF;
    END $$;""" % ", ".join(f"('{t}', '{c}')" for t, cs in pg.WIDENED_COLUMNS
                           for c in cs)
    return old, narrow, wide


def test_an_old_database_widens_every_narrow_column_and_holds_a_big_file():
    """`files.file_size` was int4, and one file of 2 GiB and up failed every
    inventory message that named it — a whole share never registered
    (corpus.11, 2026-10-27). A database from before keeps its rows, gets the
    columns widened on the next start (triggers already on the tables, as
    they are on a deployed one, and back after it), and then takes a 5 GB
    file; a second start finds nothing narrow and changes nothing."""
    old, narrow, wide = _narrow_schema_and_checks()
    result = _run([
        {"id": "old", "sql": old},
        {"id": "narrow", "sql": narrow},
        {"id": "rows", "sql":
            "INSERT INTO projects (id, name, created_at, updated_at)"
            " VALUES (1, 'P', 'x', 'x');"
            "INSERT INTO files (id, project_id, name, path_in_project,"
            " content_type, file_size) VALUES"
            " (1, 1, 'a', 'a', 'application/pdf', 1800842811);"
            "INSERT INTO file_attributes (file_id, step_key, key, value)"
            " VALUES (1, 's', 'year', '1998');"},
        {"id": "PG_SCHEMA", "sql": pg.PG_SCHEMA},
        {"id": "wide", "sql": wide},
        {"id": "big", "sql":
            "INSERT INTO files (id, project_id, name, path_in_project,"
            " content_type, file_size) VALUES"
            " (2, 1, 'b', 'b', 'application/zip', 5000000000);"},
        {"id": "kept", "sql":
            "DO $$ BEGIN IF (SELECT file_size FROM files WHERE id = 1)"
            " <> 1800842811 OR (SELECT count(*) FROM file_attributes) <> 1"
            " THEN RAISE EXCEPTION 'rows lost'; END IF; END $$;"},
        # The feed's triggers had to go for the retype and are back.
        {"id": "feed", "sql":
            "DO $$ BEGIN IF (SELECT count(*) FROM pg_trigger WHERE tgname IN"
            " ('mpa_changed_pipelines', 'mpa_changed_file_attributes',"
            " 'mpa_changed_files')) <> 3"
            " THEN RAISE EXCEPTION 'a feed trigger is gone'; END IF; END $$;"},
        {"id": "again", "sql": pg.PG_SCHEMA}])
    assert result == {"ok": True}, result


def test_a_step_result_knows_its_file_on_postgres():
    """`step_results.file_id` (`mpa_corpus.result_files`): filled before the
    row is written, also by an upsert over a row from before the column; the
    feed's trigger no longer fires on it, and one from before — on any column —
    is made again on the next start; the backfill's statement runs, past
    locked rows."""
    from mpa_corpus import result_files

    def check(condition: str, message: str) -> dict:
        return {"id": message, "sql":
                f"DO $$ BEGIN IF NOT ({condition}) THEN"
                f" RAISE EXCEPTION '{message}'; END IF; END $$;"}

    fill = result_files._fill_sql("postgres")
    for value in ("'s'", "'mpa/page'", "-1", "100"):
        fill = fill.replace("?", value, 1)
    feed_columns = ("SELECT count(*) FROM pg_trigger t, unnest(t.tgattr::int2[])"
                    " a WHERE t.tgname = 'mpa_changed_step_results'")
    result = _run([
        {"id": "PG_SCHEMA", "sql": pg.PG_SCHEMA},
        {"id": "corpus", "sql":
            "INSERT INTO projects (id, name, created_at, updated_at)"
            " VALUES (1, 'P', 'x', 'x');"
            "INSERT INTO files (id, project_id, name, path_in_project,"
            " content_type) VALUES (1, 1, 'a', 'a', 'application/pdf'),"
            " (2, 1, 'b', 'b', 'application/pdf');"
            "INSERT INTO items (id, file_id, type, created_at)"
            " VALUES (10, 2, 'mpa/page', 'x');"
            "INSERT INTO step_results (step_key, target_kind, target_id,"
            " outcome, created_at) VALUES ('s', 'mpa/page', 10, 'out', 'x'),"
            " ('s', 'document', 1, 'out', 'x'), ('s', 'mpa/page', 99, 'out', 'x');"},
        check("(SELECT string_agg(coalesce(file_id::text, '-'), ','"
              " ORDER BY target_id) FROM step_results) = '1,2,-'",
              "an insert left the file out"),
        {"id": "old", "sql":
            "ALTER TABLE step_results DISABLE TRIGGER mpa_step_result_file;"
            "UPDATE step_results SET file_id = NULL;"
            "ALTER TABLE step_results ENABLE TRIGGER mpa_step_result_file;"
            "DELETE FROM file_changes;"},
        {"id": "fill", "sql": fill},
        check("(SELECT file_id FROM step_results WHERE target_id = 10) = 2",
              "the backfill left the page empty"),
        check("NOT EXISTS (SELECT 1 FROM file_changes)",
              "filling the file named it to the feed"),
        {"id": "upsert", "sql":
            "INSERT INTO step_results (step_key, target_kind, target_id,"
            " outcome, created_at) VALUES ('s', 'document', 1, 'error', 'x')"
            " ON CONFLICT (step_key, target_kind, target_id)"
            " DO UPDATE SET outcome = EXCLUDED.outcome;"},
        check("(SELECT file_id FROM step_results WHERE target_kind ="
              " 'document') = 1", "an upsert over an old row left it empty"),
        check(f"({feed_columns}) = 8", "the feed fires on the file"),
        {"id": "old feed", "sql":
            "DROP TRIGGER mpa_changed_step_results ON step_results;"
            "CREATE TRIGGER mpa_changed_step_results AFTER INSERT OR UPDATE"
            " OR DELETE ON step_results FOR EACH ROW EXECUTE FUNCTION"
            " mpa_changed_step_results();"},
        {"id": "again", "sql": pg.PG_SCHEMA},
        check(f"({feed_columns}) = 8", "an old feed trigger was kept"),
        check("NOT EXISTS (SELECT 1 FROM pg_indexes"
              " WHERE indexname = 'idx_step_results_outcome')",
              "the narrower index is still there")])
    assert result == {"ok": True}, result
