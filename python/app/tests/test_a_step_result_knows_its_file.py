"""A step result knows its file (2026-12-18, `mpa_corpus.result_files`).

Every page that shows a pipeline's results keeps to the files of its domain,
and found a result's file per row through a correlated subquery into `items`.
The edge counts of an open editor ran that every five seconds per port: 70 %
of the house database's time over 52 days. The file is on the row now, filled
by the database on every insert, so no writer can leave it out; rows from
before the column are filled once by `backfill`.

What has to hold: the column says what the lookup said, for every kind of row
and every way of writing one; the backfill fills old rows and names no file to
the change feed (filling a column is nothing the derivation has not seen);
and the scoped counts read the same numbers they read before.
"""
from __future__ import annotations

from mpa_corpus import changes, content, result_files, testing

from backend.api.routes.pipelines import _common

#: The derivation the pages used before the column, verbatim.
_LOOKUP = ("COALESCE((SELECT si.file_id FROM items si WHERE si.id = target_id"
           " AND si.type = target_kind), CASE WHEN target_kind = 'document'"
           " THEN target_id END)")


def _corpus(conn) -> None:
    """Two files of one project; a page of the second, a figure on it."""
    conn.execute("INSERT INTO projects (id, name, created_at, updated_at)"
                 " VALUES (1, 'P', 'x', 'x')")
    conn.execute("INSERT INTO files (id, project_id, name, path_in_project,"
                 " content_type) VALUES (1, 1, 'a', 'a', 'application/pdf'),"
                 " (2, 1, 'b', 'b', 'application/pdf')")
    testing.seed_part(conn, 10, 2, ordinal=0, locator={"page_no": 1},
                      text="Seite eins")
    testing.seed_figure(conn, 100, 10, "detect")
    conn.commit()


def _results(conn) -> None:
    """Every way a result is written: a plain insert, an upsert, an upsert
    over an existing row, a file's own result, and one about nothing."""
    conn.execute("INSERT INTO step_results (step_key, target_kind, target_id,"
                 " outcome, created_at) VALUES ('s', ?, 10, 'out', 'x')",
                 (content.PAGE,))
    for outcome in ("error", "out"):
        conn.execute("INSERT OR REPLACE INTO step_results (step_key,"
                     " target_kind, target_id, outcome, created_at)"
                     " VALUES ('s', ?, 100, ?, 'x')", (testing.FIGURE, outcome))
    conn.execute("INSERT INTO step_results (step_key, target_kind, target_id,"
                 " outcome, created_at) VALUES ('s', 'document', 1, 'out', 'x')")
    conn.execute("INSERT INTO step_results (step_key, target_kind, target_id,"
                 " outcome, created_at) VALUES ('s', ?, 999, 'out', 'x')",
                 (content.PAGE,))
    conn.commit()


def _stored_and_looked_up(conn) -> list[tuple]:
    return [(r[0], r[1], r[2], r[3]) for r in conn.execute(
        f"SELECT target_kind, target_id, file_id, {_LOOKUP} FROM step_results"
        " ORDER BY target_kind, target_id")]


def test_the_row_says_what_the_lookup_said(db):
    conn = db.connect()
    _corpus(conn)
    _results(conn)

    rows = _stored_and_looked_up(conn)

    assert [(kind, tid, stored) for kind, tid, stored, _ in rows] == [
        ("document", 1, 1), (content.PAGE, 10, 2), (content.PAGE, 999, None),
        (testing.FIGURE, 100, 2)]
    assert all(stored == looked_up for _, _, stored, looked_up in rows)


def test_old_rows_are_filled_once_and_name_no_file_to_the_feed(db):
    conn = db.connect()
    _corpus(conn)
    _results(conn)
    conn.execute("UPDATE step_results SET file_id = NULL")
    conn.execute(f"DELETE FROM {changes.TABLE}")
    conn.commit()

    assert result_files.backfill(conn, "sqlite") == 3

    assert all(stored == looked_up
               for _, _, stored, looked_up in _stored_and_looked_up(conn))
    assert conn.execute(f"SELECT COUNT(*) FROM {changes.TABLE}").fetchone()[0] == 0
    # The row about nothing stays empty, and a second start finds nothing.
    assert result_files.backfill(conn, "sqlite") == 0


def test_the_backfill_walks_in_batches(db, monkeypatch):
    conn = db.connect()
    _corpus(conn)
    for page in range(11, 18):
        testing.seed_part(conn, page, 1, ordinal=page, locator={"page_no": page},
                          text="Seite")
        conn.execute("INSERT INTO step_results (step_key, target_kind,"
                     " target_id, outcome, created_at) VALUES ('s', ?, ?,"
                     " 'out', 'x')", (content.PAGE, page))
    conn.execute("UPDATE step_results SET file_id = NULL")
    conn.commit()
    monkeypatch.setattr(result_files, "BATCH", 3)

    assert result_files.backfill(conn, "sqlite") == 7
    assert conn.execute("SELECT COUNT(*) FROM step_results"
                        " WHERE file_id IS NULL").fetchone()[0] == 0


def test_a_scoped_count_reads_the_same_numbers(db):
    """The scope clause of every results page reads the column; the counts
    it gives are the counts the lookup gave."""
    conn = db.connect()
    _corpus(conn)
    _results(conn)
    pipeline = {"domain": None}
    scoped, params = _common._target_in_scope(pipeline)
    assert scoped, "the installation's domain has a scope"
    assert "file_id" in scoped and "items" not in scoped
    looked_up, _ = _common._in_scope(pipeline, _LOOKUP)

    for outcome in ("out", "error"):
        by_column = conn.execute(
            f"SELECT COUNT(*) FROM step_results WHERE outcome = ?{scoped}",
            (outcome, *params)).fetchone()[0]
        by_lookup = conn.execute(
            f"SELECT COUNT(*) FROM step_results WHERE outcome = ?{looked_up}",
            (outcome, *params)).fetchone()[0]
        assert by_column == by_lookup
