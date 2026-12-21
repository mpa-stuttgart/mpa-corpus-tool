"""Where the wanted set comes from, and why it is written down.

Three sources: the project's base, every folder above the file, and the file
itself. Folders are rows in `files` (`content_type = 'inode/directory'`,
`parent_id`), so inheritance costs no new table — and it is the only way
annotating hundreds of files stays something a person does. Annotate `Anlagen/`
and everything under it follows.

The resolved answer is DENORMALISED into `file_aspects`, and that is not an
optimisation to be talked out of: the gating clause runs inside
`work.pending_sql`, which the scheduler evaluates per node per tick over
hundreds of thousands of rows. A recursive walk up `parent_id` per item is not
payable there. So the walk happens once per change, here.

`source` on each row carries the answer to "why is this being computed?", and
the nearest reason wins the label — a file's own annotation reads as `file` even
when the project's base says the same thing.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import aspects
from mpa_corpus.testing import seed_document


def _folder(conn, file_id, name, parent_id=None, project_id=1, wanted=None):
    conn.execute(
        "INSERT INTO files (id, project_id, parent_id, name, path_in_project,"
        " content_type, aspects) VALUES (?,?,?,?,?, 'inode/directory', ?)",
        (file_id, project_id, parent_id, name, name,
         json.dumps(wanted) if wanted else None))
    conn.commit()


def _file(conn, file_id, name, parent_id, project_id=1, wanted=None):
    conn.execute(
        "INSERT INTO files (id, project_id, parent_id, name, path_in_project,"
        " content_type, storage_plugin, storage_ref, aspects)"
        " VALUES (?,?,?,?,?, 'application/pdf', 'builtin', ?, ?)",
        (file_id, project_id, parent_id, name, name, name,
         json.dumps(wanted) if wanted else None))
    conn.commit()


def _base(conn, project_id, wanted):
    conn.execute("UPDATE projects SET aspects = ? WHERE id = ?",
                 (json.dumps(wanted) if wanted else None, project_id))
    conn.commit()


@pytest.fixture
def project(db):
    conn = db.connect()
    seed_document(conn, doc_id=1, pages=1, name="Haupt.pdf")
    yield conn
    conn.close()


def test_the_project_base_reaches_every_file(project):
    conn = project
    _base(conn, 1, ["text", "metadata"])
    aspects.resolve_project(conn, 1)
    conn.commit()
    assert aspects.granted(conn, 1) == frozenset({"text", "metadata"})


def test_a_file_adds_to_the_base_rather_than_replacing_it(project):
    conn = project
    _base(conn, 1, ["text"])
    conn.execute("UPDATE files SET aspects = ? WHERE id = 1",
                 (json.dumps(["figures"]),))
    aspects.resolve_file(conn, 1)
    conn.commit()
    assert aspects.granted(conn, 1) == frozenset({"text", "figures"})


def test_a_folder_hands_its_aspects_to_everything_beneath_it(project):
    """The case that makes annotating a big project practical."""
    conn = project
    _base(conn, 1, ["text"])
    _folder(conn, 10, "Anlagen", wanted=["figures"])
    _folder(conn, 11, "Anlagen/2019", parent_id=10)
    _file(conn, 12, "Anlagen/2019/A.pdf", parent_id=11)
    aspects.resolve_subtree(conn, 10)
    conn.commit()

    # Two levels down, through a folder that declares nothing of its own.
    assert aspects.granted(conn, 12) == frozenset({"text", "figures"})
    # And the report at the project root is untouched by it.
    aspects.resolve_file(conn, 1)
    conn.commit()
    assert aspects.granted(conn, 1) == frozenset({"text"})


def test_the_nearest_reason_wins_the_label(project):
    """`source` answers "why is this computed?", so the useful answer is the
    closest one — a file that asks for `text` itself reads as `file`, not as
    inherited from a base that happens to agree."""
    conn = project
    _base(conn, 1, ["text"])
    _folder(conn, 10, "Anlagen", wanted=["text"])
    _file(conn, 12, "Anlagen/A.pdf", parent_id=10, wanted=["text"])
    aspects.resolve_subtree(conn, 10)
    conn.commit()

    rows = dict(conn.execute(
        "SELECT aspect, source FROM file_aspects WHERE file_id = 12"))
    assert rows == {"text": aspects.SRC_FILE}

    rows = dict(conn.execute(
        "SELECT aspect, source FROM file_aspects WHERE file_id = 10"))
    assert rows == {"text": aspects.SRC_FILE}   # the folder's own annotation


def test_a_folder_annotation_is_a_folder_source_below_it(project):
    conn = project
    _folder(conn, 10, "Anlagen", wanted=["figures"])
    _file(conn, 12, "Anlagen/A.pdf", parent_id=10)
    aspects.resolve_subtree(conn, 10)
    conn.commit()
    rows = dict(conn.execute(
        "SELECT aspect, source FROM file_aspects WHERE file_id = 12"))
    assert rows == {"figures": aspects.SRC_FOLDER}


def test_moving_a_file_changes_what_it_inherits(project):
    """A row that lands under a different parent inherits a different set, and
    nothing else in the system would notice — which is why `resolve_subtree` is
    what a move calls."""
    conn = project
    _folder(conn, 10, "Wichtig", wanted=["figures"])
    _folder(conn, 20, "Ablage", wanted=["text"])
    _file(conn, 12, "Wichtig/A.pdf", parent_id=10)
    aspects.resolve_subtree(conn, 10)
    conn.commit()
    assert aspects.granted(conn, 12) == frozenset({"figures"})

    conn.execute("UPDATE files SET parent_id = 20 WHERE id = 12")
    conn.commit()
    aspects.resolve_subtree(conn, 12)
    conn.commit()
    assert aspects.granted(conn, 12) == frozenset({"text"})


def test_re_resolving_is_idempotent(project):
    """It runs on every change and must not accumulate rows."""
    conn = project
    _base(conn, 1, ["text"])
    for _ in range(3):
        aspects.resolve_file(conn, 1)
    conn.commit()
    count = conn.execute(
        "SELECT COUNT(*) FROM file_aspects WHERE file_id = 1").fetchone()[0]
    assert count == 1


def test_taking_a_folder_annotation_away_leaves_the_base(project):
    """A row per source, so removing one reason cannot remove another's grant."""
    conn = project
    _base(conn, 1, ["text"])
    _folder(conn, 10, "Anlagen", wanted=["figures"])
    _file(conn, 12, "Anlagen/A.pdf", parent_id=10)
    aspects.resolve_subtree(conn, 10)
    conn.commit()
    assert aspects.granted(conn, 12) == frozenset({"text", "figures"})

    conn.execute("UPDATE files SET aspects = NULL WHERE id = 10")
    conn.commit()
    aspects.resolve_subtree(conn, 10)
    conn.commit()
    assert aspects.granted(conn, 12) == frozenset({"text"})


def test_a_cycle_in_the_tree_does_not_hang(project):
    """A parent chain should not loop, and if a bad write makes one, resolving
    must return rather than spin — this walks a tree the scheduler depends on."""
    conn = project
    _folder(conn, 10, "A", wanted=["x"])
    _folder(conn, 11, "B", parent_id=10)
    conn.execute("UPDATE files SET parent_id = 11 WHERE id = 10")
    conn.commit()
    assert aspects.resolve_file(conn, 11) == frozenset({"x"})


def test_a_deleted_file_leaves_no_rows_behind(project):
    """`tree.remove` clears the set, and it has to: `file_aspects.file_id` is a
    real foreign key, so rows left behind would refuse the delete.

    Deliberately NOT in `retention.purge`, which also runs when a file's bytes
    move — a new generation of the same file is analysed for the same things,
    and clearing the set there would quietly stop the pipeline computing
    anything about it. See `test_a_new_generation_keeps_its_aspects`.
    """
    from mpa_corpus import tree
    conn = project
    _base(conn, 1, ["text"])
    aspects.resolve_file(conn, 1)
    conn.commit()
    # The report's parts reference it, so take them first — the host's
    # `purge_file` does this through `retention.purge`.
    conn.execute("DELETE FROM item_text")
    conn.execute("DELETE FROM item_statements")
    conn.execute("DELETE FROM items WHERE file_id = 1")
    conn.commit()
    tree.remove(conn, 1)
    conn.commit()
    assert conn.execute(
        "SELECT COUNT(*) FROM file_aspects WHERE file_id = 1").fetchone()[0] == 0
    assert aspects.resolve_file(conn, 1) == frozenset()


def test_a_new_generation_keeps_its_aspects(project):
    """A file whose bytes moved is still analysed for the same things. The other
    half of the rule above: `retention.purge` drops what was derived FROM the
    bytes and must leave the configuration alone, or a re-imported report would
    silently stop being computed."""
    from mpa_corpus import retention
    conn = project
    _base(conn, 1, ["text", "figures"])
    aspects.resolve_file(conn, 1)
    conn.commit()
    retention.purge(conn, 1)
    conn.commit()
    assert aspects.granted(conn, 1) == frozenset({"text", "figures"})
