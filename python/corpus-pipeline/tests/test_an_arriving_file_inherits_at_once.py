"""The resolved set is maintained by the tree, not by whoever calls it.

`file_aspects` is denormalised, and every denormalisation has the same failure
mode: the one write path that forgot to refresh it. Here that failure is
invisible in the worst way — a file whose set was never resolved is a file no
gated step will ever compute, and it looks exactly like a file nobody wants
anything from. No error, no warning, an empty progress bar that is arguably
correct.

So the refresh sits inside `tree`, at the three points where the answer can
change: a row arrives, a row moves to a different parent, or somebody changes an
annotation. This file is the guard on all three.
"""
from __future__ import annotations

import pytest

from mpa_corpus import aspects, tree


@pytest.fixture
def conn(db):
    c = db.connect()
    yield c
    c.close()


def test_a_file_that_arrives_inherits_the_base_without_being_asked(conn):
    """The important one: `add_file` is what ingest calls, and nothing downstream
    of it knows about aspects."""
    project_id = tree.create_project(conn, "P", aspects=["text", "metadata"])
    file_id = tree.add_file(conn, project_id, "A.pdf", "application/pdf",
                            storage_plugin="builtin", storage_ref="A.pdf")
    conn.commit()
    assert aspects.granted(conn, file_id) == frozenset({"text", "metadata"})


def test_a_file_that_arrives_in_an_annotated_folder_inherits_both(conn):
    project_id = tree.create_project(conn, "P", aspects=["text"])
    folder_id = tree.add_folder(conn, project_id, "Anlagen")
    tree.set_file_aspects(conn, folder_id, ["figures"])
    file_id = tree.add_file(conn, project_id, "A.pdf", "application/pdf",
                            parent_id=folder_id, storage_plugin="builtin",
                            storage_ref="A.pdf")
    conn.commit()
    assert aspects.granted(conn, file_id) == frozenset({"text", "figures"})


def test_a_project_created_without_a_base_grants_nothing(conn):
    """None is not `[]`: nobody chose. Such a project runs only the steps no
    aspect gates — which is every step, in a graph with no annotations, and is
    how everything made before this feature reads."""
    project_id = tree.create_project(conn, "P")
    file_id = tree.add_file(conn, project_id, "A.pdf", "application/pdf",
                            storage_plugin="builtin", storage_ref="A.pdf")
    conn.commit()
    assert aspects.granted(conn, file_id) == frozenset()
    assert conn.execute("SELECT aspects FROM projects WHERE id = ?",
                        (project_id,)).fetchone()["aspects"] is None


def test_changing_the_base_re_resolves_every_file_and_says_how_many(conn):
    """Changing a base is the one gesture that can put thousands of items into
    the backlog, so it reports what it touched."""
    project_id = tree.create_project(conn, "P", aspects=["text"])
    ids = [tree.add_file(conn, project_id, f"{n}.pdf", "application/pdf",
                         storage_plugin="builtin", storage_ref=f"{n}.pdf")
           for n in "abc"]
    conn.commit()

    touched = tree.set_project_aspects(conn, project_id, ["text", "figures"])
    conn.commit()
    assert touched == 3
    for file_id in ids:
        assert aspects.granted(conn, file_id) == frozenset({"text", "figures"})


def test_annotating_a_folder_reaches_everything_under_it(conn):
    project_id = tree.create_project(conn, "P")
    folder_id = tree.add_folder(conn, project_id, "Anlagen")
    inner_id = tree.add_folder(conn, project_id, "2019", parent_id=folder_id)
    file_id = tree.add_file(conn, project_id, "A.pdf", "application/pdf",
                            parent_id=inner_id, storage_plugin="builtin",
                            storage_ref="A.pdf")
    conn.commit()
    assert aspects.granted(conn, file_id) == frozenset()

    touched = tree.set_file_aspects(conn, folder_id, ["figures"])
    conn.commit()
    assert touched == 3          # the folder, the folder inside it, the file
    assert aspects.granted(conn, file_id) == frozenset({"figures"})


def test_moving_a_file_re_resolves_it(conn):
    """A different parent is a different inheritance, and nothing else in the
    system would notice — the resolved set is keyed by file and says nothing
    about where the file sits."""
    project_id = tree.create_project(conn, "P")
    wanted_id = tree.add_folder(conn, project_id, "Wichtig")
    other_id = tree.add_folder(conn, project_id, "Ablage")
    tree.set_file_aspects(conn, wanted_id, ["figures"])
    tree.set_file_aspects(conn, other_id, ["text"])
    file_id = tree.add_file(conn, project_id, "A.pdf", "application/pdf",
                            parent_id=wanted_id, storage_plugin="builtin",
                            storage_ref="A.pdf")
    conn.commit()
    assert aspects.granted(conn, file_id) == frozenset({"figures"})

    tree.move(conn, file_id, other_id)
    conn.commit()
    assert aspects.granted(conn, file_id) == frozenset({"text"})


def test_moving_a_folder_re_resolves_its_contents(conn):
    project_id = tree.create_project(conn, "P")
    wanted_id = tree.add_folder(conn, project_id, "Wichtig")
    tree.set_file_aspects(conn, wanted_id, ["figures"])
    loose_id = tree.add_folder(conn, project_id, "Neu")
    file_id = tree.add_file(conn, project_id, "A.pdf", "application/pdf",
                            parent_id=loose_id, storage_plugin="builtin",
                            storage_ref="A.pdf")
    conn.commit()
    assert aspects.granted(conn, file_id) == frozenset()

    tree.move(conn, loose_id, wanted_id)
    conn.commit()
    assert aspects.granted(conn, file_id) == frozenset({"figures"})


def test_an_empty_annotation_is_stored_as_nothing_chosen(conn):
    """Clearing an annotation has to leave NULL and not `[]`, or the row would
    read as "analysed for nothing" to anything that looks at it directly."""
    project_id = tree.create_project(conn, "P", aspects=["text"])
    file_id = tree.add_file(conn, project_id, "A.pdf", "application/pdf",
                            storage_plugin="builtin", storage_ref="A.pdf")
    tree.set_file_aspects(conn, file_id, ["figures"])
    conn.commit()
    assert aspects.granted(conn, file_id) == frozenset({"text", "figures"})

    tree.set_file_aspects(conn, file_id, [])
    conn.commit()
    assert conn.execute("SELECT aspects FROM files WHERE id = ?",
                        (file_id,)).fetchone()["aspects"] is None
    # The project's base survives: a row per source, so clearing one reason
    # cannot take another's grant away.
    assert aspects.granted(conn, file_id) == frozenset({"text"})


def test_blank_and_duplicate_names_are_cleaned(conn):
    project_id = tree.create_project(conn, "P",
                                     aspects=["  text ", "text", "", "  "])
    file_id = tree.add_file(conn, project_id, "A.pdf", "application/pdf",
                            storage_plugin="builtin", storage_ref="A.pdf")
    conn.commit()
    assert aspects.granted(conn, file_id) == frozenset({"text"})
