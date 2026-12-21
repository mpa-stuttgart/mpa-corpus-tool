"""The project and its file tree.

Two invariants carry the whole structure and both are easy to break silently:
`path_in_project` must follow `parent_id` through every move, and no node may
end up inside its own subtree. A drifted path does not raise — it makes a
listing find nothing and a UNIQUE constraint guard the wrong pair — which is
why they are asserted here rather than trusted.
"""
from __future__ import annotations

import pytest

from mpa_corpus import tree


def _paths(conn, project_id):
    return {r["name"]: r["path_in_project"] for r in conn.execute(
        "SELECT name, path_in_project FROM files WHERE project_id = ?",
        (project_id,))}


def test_a_project_holds_a_multi_level_tree(db):
    conn = db.connect()
    pid = tree.create_project(conn, "Vorhaben A")
    chapters = tree.add_folder(conn, pid, "kapitel")
    anhang = tree.add_folder(conn, pid, "anhang", parent_id=chapters)
    report = tree.add_file(conn, pid, "bericht.pdf", "application/pdf",
                           tree.BUILTIN_STORAGE, "blob/bericht.pdf")
    scan = tree.add_file(conn, pid, "scan.pdf", "application/pdf",
                         tree.BUILTIN_STORAGE, "blob/scan.pdf",
                         parent_id=anhang)

    assert _paths(conn, pid) == {
        "kapitel": "kapitel",
        "anhang": "kapitel/anhang",
        "bericht.pdf": "bericht.pdf",
        "scan.pdf": "kapitel/anhang/scan.pdf",
    }

    roots = tree.tree(conn, pid)
    assert [n["name"] for n in roots] == ["kapitel", "bericht.pdf"]
    assert [n["name"] for n in roots[0]["children"]] == ["anhang"]
    assert [n["name"] for n in roots[0]["children"][0]["children"]] == ["scan.pdf"]
    assert {report, scan} == {n["id"] for n in (roots[1], roots[0]["children"][0]["children"][0])}


def test_a_folder_carries_no_storage(db):
    conn = db.connect()
    pid = tree.create_project(conn, "Vorhaben A")
    folder = tree.add_folder(conn, pid, "kapitel")
    row = conn.execute("SELECT * FROM files WHERE id = ?", (folder,)).fetchone()
    assert row["content_type"] == tree.FOLDER
    assert row["storage_plugin"] is None
    assert row["storage_ref"] is None


def test_moving_a_folder_repaths_its_whole_subtree(db):
    conn = db.connect()
    pid = tree.create_project(conn, "Vorhaben A")
    old_home = tree.add_folder(conn, pid, "alt")
    new_home = tree.add_folder(conn, pid, "neu")
    moved = tree.add_folder(conn, pid, "kapitel", parent_id=old_home)
    tree.add_file(conn, pid, "s.pdf", "application/pdf",
                  tree.BUILTIN_STORAGE, "blob/s.pdf", parent_id=moved)

    tree.move(conn, moved, parent_id=new_home)

    paths = _paths(conn, pid)
    assert paths["kapitel"] == "neu/kapitel"
    assert paths["s.pdf"] == "neu/kapitel/s.pdf"


def test_renaming_repaths_the_subtree_too(db):
    conn = db.connect()
    pid = tree.create_project(conn, "Vorhaben A")
    folder = tree.add_folder(conn, pid, "kapitel")
    tree.add_file(conn, pid, "s.pdf", "application/pdf",
                  tree.BUILTIN_STORAGE, "blob/s.pdf", parent_id=folder)

    tree.move(conn, folder, parent_id=None, name="abschnitte")

    assert _paths(conn, pid)["s.pdf"] == "abschnitte/s.pdf"


def test_a_sibling_with_a_shared_prefix_is_not_dragged_along(db):
    """`kapitel` moving must not repath `kapitel-2` — the LIKE has to match on
    the separator, not on the name."""
    conn = db.connect()
    pid = tree.create_project(conn, "Vorhaben A")
    home = tree.add_folder(conn, pid, "neu")
    folder = tree.add_folder(conn, pid, "kapitel")
    tree.add_folder(conn, pid, "kapitel-2")

    tree.move(conn, folder, parent_id=home)

    paths = _paths(conn, pid)
    assert paths["kapitel"] == "neu/kapitel"
    assert paths["kapitel-2"] == "kapitel-2"


def test_a_node_cannot_move_into_its_own_subtree(db):
    conn = db.connect()
    pid = tree.create_project(conn, "Vorhaben A")
    outer = tree.add_folder(conn, pid, "aussen")
    inner = tree.add_folder(conn, pid, "innen", parent_id=outer)

    with pytest.raises(ValueError, match="own subtree"):
        tree.move(conn, outer, parent_id=inner)
    with pytest.raises(ValueError, match="own subtree"):
        tree.move(conn, outer, parent_id=outer)


def test_two_siblings_may_not_share_a_name_but_two_projects_may(db):
    import sqlite3

    conn = db.connect()
    one = tree.create_project(conn, "Vorhaben A")
    two = tree.create_project(conn, "Vorhaben B")
    tree.add_file(conn, one, "bericht.pdf", "application/pdf",
                  tree.BUILTIN_STORAGE, "a/bericht.pdf")
    # The same name in another project is a different file, which is the whole
    # point of dropping the old UNIQUE on filename.
    tree.add_file(conn, two, "bericht.pdf", "application/pdf",
                  tree.BUILTIN_STORAGE, "b/bericht.pdf")

    with pytest.raises(sqlite3.IntegrityError):
        tree.add_file(conn, one, "bericht.pdf", "application/pdf",
                      tree.BUILTIN_STORAGE, "a/bericht-2.pdf")


def test_a_file_may_only_hang_under_a_folder_of_its_own_project(db):
    conn = db.connect()
    one = tree.create_project(conn, "Vorhaben A")
    two = tree.create_project(conn, "Vorhaben B")
    foreign = tree.add_folder(conn, two, "kapitel")
    leaf = tree.add_file(conn, one, "bericht.pdf", "application/pdf",
                         tree.BUILTIN_STORAGE, "a/bericht.pdf")

    with pytest.raises(ValueError, match="not in project"):
        tree.add_file(conn, one, "s.pdf", "application/pdf",
                      tree.BUILTIN_STORAGE, "a/s.pdf", parent_id=foreign)
    with pytest.raises(ValueError, match="not a folder"):
        tree.add_file(conn, one, "s.pdf", "application/pdf",
                      tree.BUILTIN_STORAGE, "a/s.pdf", parent_id=leaf)


def test_the_primary_file_must_be_a_file_of_this_project(db):
    conn = db.connect()
    one = tree.create_project(conn, "Vorhaben A")
    two = tree.create_project(conn, "Vorhaben B")
    folder = tree.add_folder(conn, one, "kapitel")
    mine = tree.add_file(conn, one, "bericht.pdf", "application/pdf",
                         tree.BUILTIN_STORAGE, "a/bericht.pdf")
    theirs = tree.add_file(conn, two, "bericht.pdf", "application/pdf",
                           tree.BUILTIN_STORAGE, "b/bericht.pdf")

    tree.set_primary(conn, one, mine)
    assert conn.execute("SELECT primary_file_id FROM projects WHERE id = ?",
                        (one,)).fetchone()[0] == mine

    with pytest.raises(ValueError, match="not in project"):
        tree.set_primary(conn, one, theirs)
    with pytest.raises(ValueError, match="is a folder"):
        tree.set_primary(conn, one, folder)

    tree.set_primary(conn, one, None)
    assert conn.execute("SELECT primary_file_id FROM projects WHERE id = ?",
                        (one,)).fetchone()[0] is None


def test_unknown_file_fields_are_refused_rather_than_dropped(db):
    """A misspelt column would otherwise vanish without a trace and the row
    would silently lack the value the caller thought it had written."""
    conn = db.connect()
    pid = tree.create_project(conn, "Vorhaben A")
    with pytest.raises(ValueError, match="unknown file fields"):
        tree.add_file(conn, pid, "b.pdf", "application/pdf",
                      tree.BUILTIN_STORAGE, "a/b.pdf", page_count=12)


def test_children_lists_folders_before_files(db):
    conn = db.connect()
    pid = tree.create_project(conn, "Vorhaben A")
    tree.add_file(conn, pid, "a.pdf", "application/pdf",
                  tree.BUILTIN_STORAGE, "a.pdf")
    tree.add_folder(conn, pid, "zzz")
    assert [r["name"] for r in tree.children(conn, pid)] == ["zzz", "a.pdf"]


# --- placement ----------------------------------------------------------------
# `sort_index` is an override on the natural order, and the two ways it can go
# wrong are both silent: an untouched project whose listing quietly changes, and
# a group where some rows are placed and others are not, which cannot say which
# of two rows comes first.

def _names(conn, pid, parent_id=None):
    return [n["name"] for n in tree.children(conn, pid, parent_id)]


def _seed(conn):
    pid = tree.create_project(conn, "Vorhaben A")
    folder = tree.add_folder(conn, pid, "anhang")
    for name in ("c.pdf", "a.pdf", "b.pdf"):
        tree.add_file(conn, pid, name, "application/pdf",
                      tree.BUILTIN_STORAGE, f"blob/{name}")
    return pid, folder


def test_nothing_placed_means_the_old_order(db):
    conn = db.connect()
    pid, _ = _seed(conn)
    # Exactly what the listing was before placements existed: folders, then by
    # name. Every row is 0 and every 0 defers.
    assert _names(conn, pid) == ["anhang", "a.pdf", "b.pdf", "c.pdf"]
    assert {r[0] for r in conn.execute(
        "SELECT sort_index FROM files WHERE project_id = ?", (pid,))} == {0}


def test_placing_one_node_numbers_the_whole_group(db):
    conn = db.connect()
    pid, folder = _seed(conn)
    order = {n["name"]: n["id"] for n in tree.children(conn, pid)}
    tree.place(conn, order["c.pdf"], order["a.pdf"])

    assert _names(conn, pid) == ["anhang", "c.pdf", "a.pdf", "b.pdf"]
    # Not just the one that moved: a half-numbered group would let a placed row
    # win over a neighbour nobody ever touched.
    assert sorted(r[0] for r in conn.execute(
        "SELECT sort_index FROM files WHERE project_id = ? AND parent_id IS NULL",
        (pid,))) == [1, 2, 3, 4]


def test_a_file_may_be_placed_above_a_folder(db):
    conn = db.connect()
    pid, folder = _seed(conn)
    order = {n["name"]: n["id"] for n in tree.children(conn, pid)}
    tree.place(conn, order["b.pdf"], folder)
    # Folders-first is the DEFAULT, not a rule: somebody who drags a file to
    # the top means the top.
    assert _names(conn, pid) == ["b.pdf", "anhang", "a.pdf", "c.pdf"]


def test_placing_before_nothing_is_placing_last(db):
    conn = db.connect()
    pid, _ = _seed(conn)
    order = {n["name"]: n["id"] for n in tree.children(conn, pid)}
    tree.place(conn, order["anhang"], None)
    assert _names(conn, pid) == ["a.pdf", "b.pdf", "c.pdf", "anhang"]


def test_a_new_file_joins_an_arranged_group_at_the_end(db):
    conn = db.connect()
    pid, _ = _seed(conn)
    order = {n["name"]: n["id"] for n in tree.children(conn, pid)}
    tree.place(conn, order["c.pdf"], order["a.pdf"])
    tree.add_file(conn, pid, "d.pdf", "application/pdf",
                  tree.BUILTIN_STORAGE, "blob/d.pdf")
    assert _names(conn, pid) == ["anhang", "c.pdf", "a.pdf", "b.pdf", "d.pdf"]


def test_a_new_file_in_an_unarranged_group_changes_nothing(db):
    conn = db.connect()
    pid, _ = _seed(conn)
    tree.add_file(conn, pid, "aa.pdf", "application/pdf",
                  tree.BUILTIN_STORAGE, "blob/aa.pdf")
    assert _names(conn, pid) == ["anhang", "a.pdf", "aa.pdf", "b.pdf", "c.pdf"]


def test_moving_into_another_folder_drops_the_old_placement(db):
    conn = db.connect()
    pid, folder = _seed(conn)
    order = {n["name"]: n["id"] for n in tree.children(conn, pid)}
    tree.place(conn, order["c.pdf"], order["a.pdf"])   # c.pdf is number 2
    tree.move(conn, order["c.pdf"], folder)
    # The folder was never arranged, so nothing there is arranged now either —
    # carrying "number 2" into a group it has never been in would drop it into
    # the middle of one for a reason nobody could see.
    assert conn.execute("SELECT sort_index FROM files WHERE id = ?",
                        (order["c.pdf"],)).fetchone()[0] == 0


def test_a_move_within_the_same_folder_keeps_the_placement(db):
    conn = db.connect()
    pid, _ = _seed(conn)
    order = {n["name"]: n["id"] for n in tree.children(conn, pid)}
    tree.place(conn, order["c.pdf"], order["a.pdf"])
    tree.move(conn, order["c.pdf"], None, "z.pdf")   # a rename, nothing else
    assert _names(conn, pid) == ["anhang", "z.pdf", "a.pdf", "b.pdf"]


def test_a_node_cannot_be_placed_before_a_stranger(db):
    conn = db.connect()
    pid, folder = _seed(conn)
    order = {n["name"]: n["id"] for n in tree.children(conn, pid)}
    inside = tree.add_file(conn, pid, "x.pdf", "application/pdf",
                           tree.BUILTIN_STORAGE, "blob/x.pdf",
                           parent_id=folder)
    with pytest.raises(ValueError, match="sibling"):
        tree.place(conn, order["a.pdf"], inside)
    with pytest.raises(ValueError, match="itself"):
        tree.place(conn, order["a.pdf"], order["a.pdf"])


def test_placing_holds_inside_a_folder_too(db):
    conn = db.connect()
    pid, folder = _seed(conn)
    ids = [tree.add_file(conn, pid, f"{n}.pdf", "application/pdf",
                         tree.BUILTIN_STORAGE, f"blob/f{n}.pdf",
                         parent_id=folder) for n in ("p", "q", "r")]
    tree.place(conn, ids[2], ids[0])
    assert _names(conn, pid, folder) == ["r.pdf", "p.pdf", "q.pdf"]
    # And the root is untouched: numbering one group numbers one group.
    assert {r[0] for r in conn.execute(
        "SELECT sort_index FROM files WHERE project_id = ? AND parent_id IS NULL",
        (pid,))} == {0}
