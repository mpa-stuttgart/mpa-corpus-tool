"""Which file a step result is about, kept on the row (`step_results.file_id`).

Every page that shows a step's results shows only the files of its pipeline's
domain (`domains.analysed_sql`), and a result row names an item, not a file.
The file was looked up per row: a correlated subquery into `items` for every
row a count touched. The edge counts of an open editor ran that over a table
of 3.7 million rows against one of 4.7 million every five seconds per port,
and on the house installation it was 70 % of everything the database did in
52 days (2026-12-18, `pg_stat_statements`).

The answer is fixed when the row is written: an item never changes its file,
and a result goes with its item (`retention.drop_items`). So the database
writes it, not the writers — a trigger fills `file_id` on every insert that
leaves it empty, the way the change feed names a row's file
(`mpa_corpus.changes`): the engine has many writers, and a writer that forgets
is a result that silently drops out of every page that shows it.

The derivation is the one the pages used (`FILE_OF`): an item's file, or for
the target kind `document` the file itself. A row whose item is gone keeps
NULL, which no scope holds — as before.

Rows written before the column existed are filled once, in the background,
by the process that schedules (`backfill`): in batches along the primary key,
each committed on its own, and on Postgres past any row a slice holds (`SKIP
LOCKED`), so the backfill never waits on a slice and never holds one for
long. Until it is through, an old row reads as about no file.
"""
from __future__ import annotations

import logging
import threading

_log = logging.getLogger("mpa_corpus.result_files")

#: The file of the step result `{row}`.
FILE_OF = ("COALESCE((SELECT i.file_id FROM items i WHERE i.id = {row}.target_id"
           " AND i.type = {row}.target_kind), CASE WHEN {row}.target_kind ="
           " 'document' THEN {row}.target_id END)")

#: The index the scoped counts read: step, port, file.
INDEX = ("CREATE INDEX IF NOT EXISTS idx_step_results_file"
         " ON step_results (step_key, outcome, file_id);\n"
         # Its prefix, which the wider index answers just as well.
         "DROP INDEX IF EXISTS idx_step_results_outcome;\n")

_TRIGGER = "mpa_step_result_file"

#: Rows one backfill statement fills.
BATCH = 5000


def sqlite_sql() -> str:
    """The index and the trigger, for after the column exists. SQLite cannot
    change NEW, so the row is filled right after it is written."""
    return INDEX + (
        f"CREATE TRIGGER IF NOT EXISTS {_TRIGGER} AFTER INSERT ON step_results"
        " WHEN NEW.file_id IS NULL BEGIN UPDATE step_results SET file_id ="
        f" {FILE_OF.format(row='NEW')} WHERE rowid = NEW.rowid; END;\n")


def postgres_sql() -> str:
    """The index and the trigger. BEFORE, so the row is written once; on
    UPDATE too, because an upsert of a row from before the column keeps the
    column it does not name. The trigger is created only when the catalog does
    not have it (`CREATE TRIGGER` locks the table)."""
    return INDEX + (
        f"CREATE OR REPLACE FUNCTION {_TRIGGER}() RETURNS trigger"
        " LANGUAGE plpgsql AS $fn$ BEGIN IF NEW.file_id IS NULL THEN"
        f" NEW.file_id := {FILE_OF.format(row='NEW')}; END IF;"
        " RETURN NEW; END $fn$;\n"
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_trigger"
        f" WHERE tgname = '{_TRIGGER}'"
        " AND tgrelid = 'step_results'::regclass) THEN"
        f" CREATE TRIGGER {_TRIGGER} BEFORE INSERT OR UPDATE ON step_results"
        f" FOR EACH ROW EXECUTE FUNCTION {_TRIGGER}(); END IF; END $$;\n")


def _fill_sql(dialect: str) -> str:
    """Fill the rows of one step and target kind in `(after, upto]` whose
    file is known; a row about a vanished item is left as it is."""
    file_of = FILE_OF.format(row="step_results")
    pick = ("SELECT step_key, target_kind, target_id FROM step_results"
            " WHERE step_key = ? AND target_kind = ? AND target_id > ?"
            f" AND target_id <= ? AND file_id IS NULL AND {file_of} IS NOT NULL")
    if dialect == "postgres":
        where = ("(step_key, target_kind, target_id) IN"
                 f" ({pick} FOR UPDATE SKIP LOCKED)")
    else:
        where = pick.split(" WHERE ", 1)[1]
    return (f"UPDATE step_results SET file_id = {file_of}"
            f" WHERE {where}")


def _fill_step(conn, dialect: str, step_key: str, kind: str,
               stop: threading.Event | None) -> int:
    """Walk one (step, target kind) along the key, `BATCH` rows a statement."""
    fill = _fill_sql(dialect)
    after, filled = -1, 0
    while stop is None or not stop.is_set():
        ids = [int(r[0]) for r in conn.execute(
            "SELECT target_id FROM step_results WHERE step_key = ?"
            " AND target_kind = ? AND target_id > ? AND file_id IS NULL"
            " ORDER BY target_id LIMIT ?",
            (step_key, kind, after, BATCH)).fetchall()]
        if not ids:
            conn.commit()
            break
        cur = conn.execute(fill, (step_key, kind, after, ids[-1]))
        conn.commit()
        filled += max(int(getattr(cur, "rowcount", 0) or 0), 0)
        after = ids[-1]
    return filled


def backfill(conn, dialect: str, stop: threading.Event | None = None) -> int:
    """Fill `file_id` on every row that has none and whose file is known.
    Returns how many rows it filled. A row whose item is gone stays empty
    and is looked at again by the next start's backfill."""
    groups = [(r[0], r[1]) for r in conn.execute(
        "SELECT DISTINCT step_key, target_kind FROM step_results"
        " WHERE file_id IS NULL").fetchall()]
    conn.commit()
    filled = 0
    for step_key, kind in groups:
        if stop is not None and stop.is_set():
            break
        filled += _fill_step(conn, dialect, step_key, kind, stop)
    if filled:
        _log.info("step results: filled the file of %d rows", filled)
    return filled


def backfill_in_background(stop: threading.Event) -> None:
    """`backfill` over the runtime's store, logged and never raised."""
    from mpa_corpus import runtime

    conn = None
    try:
        rt = runtime.current()
        conn = rt.store.connect()
        backfill(conn, getattr(rt.store, "dialect", "sqlite"), stop)
    except Exception:       # noqa: BLE001 -- the next start tries again
        _log.exception("step results: filling the file failed")
    finally:
        if conn is not None:
            conn.close()


__all__ = ["BATCH", "FILE_OF", "INDEX", "backfill", "backfill_in_background",
           "postgres_sql", "sqlite_sql"]
