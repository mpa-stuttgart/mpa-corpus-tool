"""Deleting a file takes its resolved aspect set with it.

`file_aspects.file_id` is a real foreign key on Postgres. `tree.remove` clears
the rows, but `purge_file` deletes an ordinary file past `tree.remove` (it runs
`retention.purge` first, which deliberately keeps the set: a new generation of
the same file is analysed for the same things). Without its own delete the
row would refuse the purge on Postgres — SQLite only notices with foreign keys
switched on, which is why this test switches them on.
"""
from __future__ import annotations

import json

from mpa_corpus import aspects
from mpa_corpus.testing import seed_document

from backend.services.corpus.files import purge_file


def test_a_purged_file_leaves_no_aspect_rows(db):
    conn = db.connect()
    try:
        seed_document(conn, doc_id=1, pages=1, name="Bericht.pdf")
        conn.execute("UPDATE projects SET aspects = ? WHERE id = 1",
                     (json.dumps(["standard"]),))
        aspects.resolve_project(conn, 1)
        conn.commit()
        assert conn.execute(
            "SELECT COUNT(*) FROM file_aspects WHERE file_id = 1"
        ).fetchone()[0] > 0

        conn.execute("PRAGMA foreign_keys = ON")
        purge_file(conn, 1)
        conn.commit()

        assert conn.execute(
            "SELECT COUNT(*) FROM file_aspects WHERE file_id = 1"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM files WHERE id = 1").fetchone()[0] == 0
    finally:
        conn.close()
