"""A tree somebody else owns, reflected into this one.

The rules under test are the ones that decide whether a mirror can be trusted
with a corpus: a partial listing may not delete, an unchanged file may not
re-derive, a changed one must start a new generation, and a path from outside
may not reach outside.
"""
from __future__ import annotations

from mpa_corpus import mirror, tree


def _entry(path, revision="r1", size=10):
    return mirror.Entry(path=path, size=size, revision=revision,
                        content_type="text/csv")


def _project(conn, name="Freigabe"):
    return tree.create_project(conn, name)


def _paths(conn, project_id):
    return sorted(r["path_in_project"] for r in conn.execute(
        "SELECT path_in_project FROM files WHERE project_id = ?", (project_id,)))


def test_a_listing_becomes_a_tree(db):     # noqa: F811
    conn = db.connect()
    pid = _project(conn)
    result = mirror.apply_inventory(
        conn, pid, "dir", "labor/vorhaben-1",
        [_entry("notizen.md"), _entry("messwerte/zugversuch.csv")])
    assert len(result.added) == 2
    assert _paths(conn, pid) == ["messwerte", "messwerte/zugversuch.csv",
                                 "notizen.md"]
    row = conn.execute(
        "SELECT storage_plugin, storage_ref FROM files"
        " WHERE path_in_project = 'messwerte/zugversuch.csv'").fetchone()
    # The key is the whole way to the file: the holder resolves it without
    # knowing which project asked.
    assert row["storage_plugin"] == "dir"
    assert row["storage_ref"] == "labor/vorhaben-1/messwerte/zugversuch.csv"
    conn.close()


def test_reflecting_twice_derives_nothing_twice(db):     # noqa: F811
    """An unchanged revision is an unchanged file. Without this, every sync
    would raise every generation and throw away every night of analysis."""
    conn = db.connect()
    pid = _project(conn)
    entries = [_entry("a.csv"), _entry("b.csv")]
    mirror.apply_inventory(conn, pid, "dir", "w", entries)
    again = mirror.apply_inventory(conn, pid, "dir", "w", entries)
    assert (again.added, again.changed, again.removed) == ([], [], [])
    assert again.unchanged == 2
    versions = {r["content_version"] for r in conn.execute(
        "SELECT content_version FROM files WHERE project_id = ?", (pid,))}
    assert versions == {1}
    conn.close()


def test_a_path_named_twice_in_one_message_is_applied_once(db):     # noqa: F811
    """A holder that repeats itself is not a broken holder.

    A file watcher reports one save as a create and two modifies, and they are
    collected into one message. Until 2026-09-09 the second entry for a path
    the first one had just made hit the UNIQUE index on (project, path) — and
    the failure cost the WHOLE message, so everything after it in the batch
    was lost too. Found end to end (`tools/e2e_dir_agent.py`): a file put on
    the share never reached the corpus at all."""
    conn = db.connect()
    pid = _project(conn)
    result = mirror.apply_inventory(
        conn, pid, "dir", "w",
        [_entry("neu.csv"), _entry("neu.csv"), _entry("spaet.csv")],
        final=False)
    # Two rows made, three entries: the repetition reads as the file it
    # already is, not as a second file and not as an error.
    assert len(result.added) == 2
    assert result.unchanged == 1
    # And what came after the repetition is there, which is the part that
    # actually broke.
    assert _paths(conn, pid) == ["neu.csv", "spaet.csv"]
    conn.close()


def test_new_bytes_start_a_new_generation(db):     # noqa: F811
    conn = db.connect()
    pid = _project(conn)
    mirror.apply_inventory(conn, pid, "dir", "w", [_entry("a.csv", "r1")])
    result = mirror.apply_inventory(
        conn, pid, "dir", "w", [_entry("a.csv", "r2", size=99)])
    assert len(result.changed) == 1
    row = conn.execute("SELECT content_version, file_size, content_revision,"
                       " content_changed_at FROM files"
                       " WHERE path_in_project = 'a.csv'").fetchone()
    assert row["content_version"] == 2
    assert row["file_size"] == 99
    assert row["content_revision"] == "r2"
    assert row["content_changed_at"]
    conn.close()


def test_what_a_listing_removes_comes_back_deepest_first(db):     # noqa: F811
    """A folder whose contents are gone is gone too — and it can only be taken
    out after them. `tree.remove` refuses a folder that still holds something,
    so a list in the wrong order takes the whole message down and leaves the
    project holding files the holder no longer has. Found end to end
    (`tools/e2e_dir_agent.py`) with a folder deleted on the share."""
    conn = db.connect()
    pid = _project(conn)
    mirror.apply_inventory(conn, pid, "dir", "w",
                           [_entry("anhang/messwerte/zug.csv")])
    result = mirror.apply_inventory(conn, pid, "dir", "w", [], final=True)

    order = [conn.execute("SELECT path_in_project FROM files WHERE id = ?",
                          (i,)).fetchone()["path_in_project"]
             for i in result.removed]
    assert order == ["anhang/messwerte/zug.csv", "anhang/messwerte", "anhang"]
    # And applying it in that order is what the caller actually does.
    for file_id in result.removed:
        tree.remove(conn, file_id)
    assert _paths(conn, pid) == []
    conn.close()


def test_a_partial_listing_may_not_delete(db):     # noqa: F811
    """The failure this guard exists for: a walk that stopped halfway — a share
    that unmounted, a socket that dropped — would otherwise read as an empty
    directory and take the project with it."""
    conn = db.connect()
    pid = _project(conn)
    mirror.apply_inventory(conn, pid, "dir", "w",
                           [_entry("a.csv"), _entry("b.csv")])
    partial = mirror.apply_inventory(conn, pid, "dir", "w", [_entry("a.csv")],
                                     final=False)
    assert partial.removed == []
    complete = mirror.apply_inventory(conn, pid, "dir", "w", [_entry("a.csv")],
                                      final=True)
    assert len(complete.removed) == 1
    conn.close()


def test_a_listing_in_several_messages_is_one_listing(db):     # noqa: F811
    """A listing too long for one message arrives as several, and only the
    last says `final`. Judged by itself, that last message said everything
    the others named was gone: an agent restarted over a share of 1 501 files
    deleted 1 503 rows, its files with their folders (2026-10-04). What
    decides is what all of them named together."""
    conn = db.connect()
    pid = _project(conn)
    names = [f"ordner-{i // 2}/datei-{i}.csv" for i in range(6)]
    mirror.apply_inventory(conn, pid, "dir", "w", [_entry(n) for n in names])
    before = {r["path_in_project"]: r["id"] for r in conn.execute(
        "SELECT id, path_in_project FROM files WHERE project_id = ?", (pid,))}

    # The same share, one file gone, in three messages of two.
    listed: set[str] = set()
    still = [n for n in names if n != "ordner-1/datei-2.csv"]
    first = mirror.apply_inventory(conn, pid, "dir", "w",
                                   [_entry(n) for n in still[:2]],
                                   final=False, listed=listed)
    second = mirror.apply_inventory(conn, pid, "dir", "w",
                                    [_entry(n) for n in still[2:4]],
                                    final=False, listed=listed)
    last = mirror.apply_inventory(conn, pid, "dir", "w",
                                  [_entry(n) for n in still[4:]],
                                  final=True, listed=listed)
    assert first.removed == [] and second.removed == []
    assert last.removed == [before["ordner-1/datei-2.csv"]]
    assert first.unchanged + second.unchanged + last.unchanged == 5
    conn.close()


def test_a_message_reads_only_what_it_names(db, monkeypatch):     # noqa: F811
    """Each message loaded the whole project, and a listing is hundreds of
    messages: 125,000 files in 500-entry messages were some 31 million row
    loads for one listing (2026-12-16). A message reads the paths it names and
    their folders; the whole project is read once, by the final message."""
    conn = db.connect()
    pid = _project(conn)
    names = [f"ordner-{i % 4}/datei-{i}.csv" for i in range(40)]
    mirror.apply_inventory(conn, pid, "dir", "w", [_entry(n) for n in names])
    reads: list[int | None] = []
    real = mirror._existing

    def counted(conn, project_id, paths=None):
        found = real(conn, project_id, paths)
        reads.append(None if paths is None else len(found))
        return found

    monkeypatch.setattr(mirror, "_existing", counted)
    listed: set[str] = set()
    pages = [names[i:i + 10] for i in range(0, len(names), 10)]
    for n, page in enumerate(pages):
        mirror.apply_inventory(conn, pid, "dir", "w",
                               [_entry(p) for p in page],
                               final=n == len(pages) - 1, listed=listed)
    # Ten files and at most four folders per message, one full read at the end.
    assert reads.count(None) == 1 and reads[-1] is None
    assert all(r <= 14 for r in reads if r is not None)
    conn.close()


def test_what_another_path_wrote_between_two_messages_is_known(db):     # noqa: F811
    """Nothing is carried from one message to the next but the paths named:
    a change report applied between two messages of a listing made a row, and
    the next message that names it finds it rather than inserting it twice."""
    conn = db.connect()
    pid = _project(conn)
    listed: set[str] = set()
    mirror.apply_inventory(conn, pid, "dir", "w", [_entry("a/eins.csv")],
                           final=False, listed=listed)
    # The watcher, between two messages of the listing.
    mirror.apply_inventory(conn, pid, "dir", "w", [_entry("a/zwei.csv")],
                           final=False)
    last = mirror.apply_inventory(conn, pid, "dir", "w", [_entry("a/zwei.csv")],
                                  final=True, listed=listed)
    assert last.unchanged == 1 and not last.added and not last.refused
    assert last.removed == []
    assert _paths(conn, pid) == ["a", "a/eins.csv", "a/zwei.csv"]
    conn.close()


def test_a_path_may_not_leave_the_project(db):     # noqa: F811
    """A holder is not trusted with a path. Neither `..` nor an absolute one
    may name a place outside the project it is mirroring into."""
    conn = db.connect()
    pid = _project(conn)
    result = mirror.apply_inventory(
        conn, pid, "dir", "w",
        [_entry("../../etc/passwd"), _entry("/etc/shadow"), _entry("ok.csv")])
    assert len(result.added) == 2      # the absolute one lands as `etc/shadow`
    assert all(".." not in p for p in _paths(conn, pid))
    assert "etc/shadow" in _paths(conn, pid)
    conn.close()


def test_a_folder_of_the_holder_is_a_folder_here(db):     # noqa: F811
    """The tree is the corpus's own; only the bytes stay away. A mirrored
    directory therefore produces real folder rows, not names with slashes."""
    conn = db.connect()
    pid = _project(conn)
    mirror.apply_inventory(conn, pid, "dir", "w",
                           [_entry("bilder/schliff/naht.png")])
    rows = {r["path_in_project"]: r["content_type"] for r in conn.execute(
        "SELECT path_in_project, content_type FROM files WHERE project_id = ?",
        (pid,))}
    assert rows["bilder"] == tree.FOLDER
    assert rows["bilder/schliff"] == tree.FOLDER
    assert rows["bilder/schliff/naht.png"] == "text/csv"   # what the entry said
    conn.close()


def test_an_entry_that_cannot_be_written_costs_only_itself(db, monkeypatch):     # noqa: F811
    """One file of 2 GiB in an int4 column failed every message that named it,
    on Postgres the whole transaction with it: an agent's share never
    registered a single file, and the only trace was a warning per message
    (corpus.11, 2026-10-27). Now the entry is rolled back to its own savepoint
    and named; the folder made for it goes with it, and the next file in that
    folder makes the folder again. A complete listing does not take away a
    file whose new bytes could not be written — it is there at the holder."""
    conn = db.connect()
    pid = _project(conn)
    mirror.apply_inventory(conn, pid, "dir", "w", [_entry("alt.csv")])

    real = tree.add_file

    def add_file(conn, project_id, name, *args, **kwargs):
        if name in ("riesig.zip", "neu.csv"):
            raise OverflowError("integer out of range")
        return real(conn, project_id, name, *args, **kwargs)

    monkeypatch.setattr(tree, "add_file", add_file)

    result = mirror.apply_inventory(
        conn, pid, "dir", "w",
        [_entry("archiv/riesig.zip"), _entry("archiv/klein.csv"),
         _entry("neu.csv"), _entry("alt.csv", revision="r2", size=10),
         _entry("b.csv")])
    assert [path for path, _ in result.refused] == ["archiv/riesig.zip",
                                                   "neu.csv"]
    assert "integer out of range" in result.refused[0][1]
    assert len(result.added) == 2 and len(result.changed) == 1
    assert result.removed == []
    assert _paths(conn, pid) == ["alt.csv", "archiv", "archiv/klein.csv",
                                 "b.csv"]
    conn.close()


def test_a_message_is_one_transaction_and_not_one_per_entry(db):     # noqa: F811
    """The savepoint around the message is what keeps it whole on SQLite,
    where releasing an outermost savepoint commits: a message the caller does
    not commit leaves nothing behind."""
    conn = db.connect()
    pid = _project(conn)
    conn.commit()
    mirror.apply_inventory(conn, pid, "dir", "w",
                           [_entry("a.csv"), _entry("x/b.csv")])
    conn.rollback()
    assert _paths(conn, pid) == []
    conn.close()
