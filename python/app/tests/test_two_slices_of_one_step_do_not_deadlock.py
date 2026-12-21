"""Two slices of one step do not deadlock (2026-12-18).

Slices of an item-wise step hold disjoint files (`backlog.claim`), but a copy
is proven against its twin (`mpa_corpus.copies`), and the twin is a file the
OTHER slice may hold. Hashed in one transaction and committed at its end, the
two slices wrote each other's digest row in opposite order and Postgres chose
a victim: six `deadlock detected` in ten minutes at 99 slices, each one a lost
slice. A digest is a fact about bytes and is committed the moment it is known,
and no transaction is held open across reading a file's bytes.

The same assertions run on SQLite; the deadlock itself needs Postgres
(`MPA_TEST_DB_BACKEND=postgres`, docs/develop/testing.md).
"""
from __future__ import annotations

import threading

import backend.data as data
from mpa_corpus import copies, runtime, tree


def _twins(conn) -> tuple[int, int]:
    conn.execute("INSERT INTO access_groups (name, created_at)"
                 " VALUES ('Prüfstelle', '2026-12-18')")
    group = conn.execute("SELECT id FROM access_groups"
                         " WHERE name = 'Prüfstelle'").fetchone()["id"]
    blobs = runtime.current().blobs
    made = []
    for name in ("a.xls", "b.xls"):
        project = tree.create_project(conn, f"Vorhaben {name}")
        conn.execute("UPDATE projects SET group_id = ? WHERE id = ?",
                     (group, project))
        ref = f"{project}/{name}"
        blobs.put(ref, b"the same workbook")
        made.append(tree.add_file(conn, project, name,
                                  "application/vnd.ms-excel",
                                  tree.BUILTIN_STORAGE, ref,
                                  content_revision="r1", file_size=17))
    conn.commit()
    return made[0], made[1]


def test_twins_proven_by_two_slices_at_once_do_not_deadlock(db, monkeypatch):
    conn = data.connect()
    first, second = _twins(conn)
    conn.close()

    # Each slice hashes its own file, then waits for the other to have done
    # the same before it turns to its twin: the order in which two slices
    # that hold each other's twins reach the second row.
    both_hashed_one = threading.Barrier(2, timeout=10)
    asked: dict[str, int] = {}
    real = copies.digest

    def digest(conn, file_id):
        name = threading.current_thread().name
        asked[name] = asked.get(name, 0) + 1
        if asked[name] == 2:
            both_hashed_one.wait()
        return real(conn, file_id)

    monkeypatch.setattr(copies, "digest", digest)
    found: dict[int, dict] = {}
    failed: list[BaseException] = []

    def slice_of(file_id: int) -> None:
        own = data.connect()
        try:
            found[file_id] = copies.copies_of(own, [file_id])
        except BaseException as exc:      # noqa: BLE001 -- asserted below
            failed.append(exc)
            both_hashed_one.abort()
        finally:
            own.close()

    threads = [threading.Thread(target=slice_of, args=(f,), name=str(f))
               for f in (first, second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert not failed, failed
    assert found == {first: {first: [second]}, second: {second: [first]}}
    conn = data.connect()
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM file_digests"
                            ).fetchone()["n"] == 2
    finally:
        conn.close()
