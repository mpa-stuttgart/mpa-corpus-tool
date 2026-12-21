"""A file is registered whatever its size, and a size nobody can store is
unknown rather than fatal.

`files.file_size` was int4 on Postgres (`db_postgres.WIDENED_COLUMNS` widens
it), and one file of 2 GiB and up failed every inventory message that named
it: the agent's share never registered a single file (corpus.11, 2026-10-27).
"""
from __future__ import annotations

from mpa_corpus import tree


def test_sizes_past_four_bytes_are_kept_and_impossible_ones_are_unknown(db):  # noqa: F811
    from backend.services.corpus import mirrors

    conn = db.connect()
    pid = tree.create_project(conn, "Archiv")
    mirrors.bind(conn, pid, "dir", "nas-1", "archiv")
    conn.commit()
    report = mirrors.apply(conn, pid, "dir", "nas-1", [
        {"path": "gross.zip", "size": 5_000_000_000, "revision": "a"},
        {"path": "negativ.bin", "size": -1, "revision": "b"},
        {"path": "text.bin", "size": "12", "revision": "c"},
        {"path": "riesig.bin", "size": 2**70, "revision": "d"},
        {"path": "wahr.bin", "size": True, "revision": "e"},
    ])
    assert report["added"] == 5 and report["refused"] == 0
    sizes = {r["path_in_project"]: r["file_size"] for r in conn.execute(
        "SELECT path_in_project, file_size FROM files WHERE project_id = ?",
        (pid,))}
    assert sizes == {"gross.zip": 5_000_000_000, "negativ.bin": None,
                     "text.bin": None, "riesig.bin": None, "wahr.bin": None}
    conn.close()
