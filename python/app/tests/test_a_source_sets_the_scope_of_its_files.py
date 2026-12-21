"""A source sets the scope of its files.

A directory agent's `files:` rules may say what a file is analysed for
(`aspects: [...]`); the entry carries it and the mirror stores it as
`files.source_aspects`. That set is the file's BASE in place of its project's
(`aspects.base_of`): widening the project leaves the file alone, folders still
add on top, and a set the person chooses on the file itself replaces the
source's — lower or higher — until "follow the source" clears it again. The
agent never writes the file's own column, so that choice survives every
listing. A change of the rule's answer alone re-resolves the file and fetches
nothing. A name nothing here knows opens no gate, and the mirror says so.
"""
from __future__ import annotations

import logging

from mpa_corpus import aspects, tree


def _project(conn, base=("standard",)):
    from backend.services.corpus import mirrors
    pid = tree.create_project(conn, "Daten")
    tree.set_project_aspects(conn, pid, list(base))
    mirrors.bind(conn, pid, "dir", "nas-1", "daten")
    conn.commit()
    return pid


def _apply(conn, pid, entries):
    from backend.services.corpus import mirrors
    return mirrors.apply(conn, pid, "dir", "nas-1", entries)


def _id(conn, pid, path):
    return int(conn.execute(
        "SELECT id FROM files WHERE project_id = ? AND path_in_project = ?",
        (pid, path)).fetchone()[0])


def _labels(conn, file_id):
    return {r["aspect"]: r["source"] for r in conn.execute(
        "SELECT aspect, source FROM file_aspects WHERE file_id = ?",
        (file_id,))}


def _share(conn):
    pid = _project(conn)
    _apply(conn, pid, [
        {"path": "logs/gross.txt", "size": 10, "revision": "a",
         "aspects": ["minimal"]},
        {"path": "logs/leer.txt", "size": 10, "revision": "b", "aspects": []},
        {"path": "bericht.pdf", "size": 10, "revision": "c"},
    ])
    return pid


def test_the_source_scope_replaces_the_project_base(db):
    conn = db.connect()
    pid = _share(conn)
    gross, leer, bericht = (_id(conn, pid, p) for p in
                            ("logs/gross.txt", "logs/leer.txt", "bericht.pdf"))
    assert _labels(conn, gross) == {"minimal": aspects.SRC_SOURCE}
    # Empty is an answer, not "no opinion": analysed for nothing.
    assert aspects.granted(conn, leer) == frozenset()
    assert _labels(conn, bericht) == {"standard": aspects.SRC_PROJECT}
    stored = conn.execute("SELECT source_aspects FROM files WHERE id = ?",
                          (leer,)).fetchone()[0]
    assert stored == "[]"
    conn.close()


def test_widening_the_project_leaves_a_source_scoped_file_alone(db):
    conn = db.connect()
    pid = _share(conn)
    gross, bericht = _id(conn, pid, "logs/gross.txt"), _id(conn, pid, "bericht.pdf")
    tree.set_project_aspects(conn, pid, ["standard", "full"])
    conn.commit()
    assert aspects.granted(conn, gross) == {"minimal"}
    assert aspects.granted(conn, bericht) == {"standard", "full"}
    conn.close()


def test_a_folder_still_adds_on_top(db):
    conn = db.connect()
    pid = _share(conn)
    folder = _id(conn, pid, "logs")
    tree.set_file_aspects(conn, folder, ["full"])
    conn.commit()
    assert aspects.granted(conn, _id(conn, pid, "logs/gross.txt")) == \
        {"minimal", "full"}
    assert aspects.granted(conn, _id(conn, pid, "logs/leer.txt")) == {"full"}
    conn.close()


def test_the_files_own_scope_replaces_the_source_and_can_follow_it_again(db):
    conn = db.connect()
    pid = _share(conn)
    gross = _id(conn, pid, "logs/gross.txt")
    # Lower than the source said ...
    tree.set_file_aspects(conn, gross, [])
    assert aspects.granted(conn, gross) == frozenset()
    assert conn.execute("SELECT aspects FROM files WHERE id = ?",
                        (gross,)).fetchone()[0] == "[]"
    # ... higher, and not on top of it ...
    tree.set_file_aspects(conn, gross, ["full"])
    assert _labels(conn, gross) == {"full": aspects.SRC_FILE}
    # ... and back to what the source says.
    tree.set_file_aspects(conn, gross, None)
    assert _labels(conn, gross) == {"minimal": aspects.SRC_SOURCE}
    conn.close()


def test_a_file_without_a_source_scope_keeps_adding(db):
    conn = db.connect()
    pid = _share(conn)
    bericht = _id(conn, pid, "bericht.pdf")
    tree.set_file_aspects(conn, bericht, ["full"])
    assert aspects.granted(conn, bericht) == {"standard", "full"}
    tree.set_file_aspects(conn, bericht, [])
    assert aspects.granted(conn, bericht) == {"standard"}
    assert conn.execute("SELECT aspects FROM files WHERE id = ?",
                        (bericht,)).fetchone()[0] is None
    conn.close()


def test_a_changed_rule_arrives_without_a_refetch(db):
    conn = db.connect()
    pid = _share(conn)
    gross = _id(conn, pid, "logs/gross.txt")
    version = conn.execute("SELECT content_version FROM files WHERE id = ?",
                           (gross,)).fetchone()[0]
    report = _apply(conn, pid, [
        {"path": "logs/gross.txt", "size": 10, "revision": "a",
         "aspects": ["standard"]}])
    assert report["changed"] == 0 and report["rescoped"] == 1
    assert conn.execute("SELECT content_version FROM files WHERE id = ?",
                        (gross,)).fetchone()[0] == version
    assert aspects.granted(conn, gross) == {"standard"}
    # A rule that no longer says anything gives the file back to its project.
    report = _apply(conn, pid, [
        {"path": "logs/gross.txt", "size": 10, "revision": "a"}])
    assert report["rescoped"] == 1
    assert _labels(conn, gross) == {"standard": aspects.SRC_PROJECT}
    # And the same answer twice is no change at all.
    assert _apply(conn, pid, [
        {"path": "logs/gross.txt", "size": 10, "revision": "a"}])["rescoped"] == 0
    conn.close()


def test_a_choice_on_the_file_survives_the_next_listing(db):
    conn = db.connect()
    pid = _share(conn)
    gross = _id(conn, pid, "logs/gross.txt")
    tree.set_file_aspects(conn, gross, ["full"])
    conn.commit()
    _apply(conn, pid, [
        {"path": "logs/gross.txt", "size": 10, "revision": "a",
         "aspects": ["standard"]}])
    assert aspects.granted(conn, gross) == {"full"}
    # New bytes do not take it away either.
    _apply(conn, pid, [
        {"path": "logs/gross.txt", "size": 20, "revision": "z",
         "aspects": ["standard"]}])
    assert aspects.granted(conn, gross) == {"full"}
    tree.set_file_aspects(conn, gross, None)
    assert aspects.granted(conn, gross) == {"standard"}
    conn.close()


def test_an_unknown_name_opens_nothing_and_is_said(db, caplog):
    conn = db.connect()
    pid = _project(conn)
    with caplog.at_level(logging.WARNING, logger="backend.mirrors"):
        _apply(conn, pid, [{"path": "a.txt", "size": 1, "revision": "a",
                            "aspects": ["minmal"]}])
    file_id = _id(conn, pid, "a.txt")
    granted = aspects.granted(conn, file_id)
    assert granted == {"minmal"}
    assert not aspects.wants(frozenset({"minimal"}), granted)
    assert not aspects.wants(frozenset({"standard"}), granted)
    assert any("minmal" in r.getMessage() for r in caplog.records)
    conn.close()


def test_the_preview_reads_the_right_base_per_file(db):
    conn = db.connect()
    pid = _share(conn)
    gross = _id(conn, pid, "logs/gross.txt")
    # Lowering the project's base reaches only the file that follows it.
    out = aspects.preview_change(conn, pid, [])
    assert out["documents"] == 1
    assert out["aspects"] == [{"aspect": "standard", "documents": 1}]
    # Lowering a file below its source scope is asked about like any loss ...
    out = aspects.preview_change(conn, pid, [], file_id=gross)
    assert out["aspects"] == [{"aspect": "minimal", "documents": 1}]
    # ... and so is following the source again from above it.
    tree.set_file_aspects(conn, gross, ["full"])
    out = aspects.preview_change(conn, pid, None, file_id=gross)
    assert out["aspects"] == [{"aspect": "full", "documents": 1}]
    conn.close()
