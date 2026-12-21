"""A projected row remembers whether it went into the keyword index.

`projection.indexed()` answers from the content-type registry, and a plugin's
type is `known` there only while that plugin's manifest is registered in this
process. So the same row could be written with the plugin up — stored, not
indexed, because a layout block has no business being a search hit — and
dropped with the plugin disabled, where an unknown type used to be assumed
indexed. That drop unindexes a row the index never had, and FTS5 reports it
much later, on an unrelated search, as "database disk image is malformed".

So the question is asked once, at the insert, and written into
`item_text.indexed`. What follows obeys the row.
"""
from __future__ import annotations

import sqlite3

import pytest

from backend.data.store.db_sqlite import SCHEMA
from mpa_corpus import content, projection

BLOCK = "plug/block"        # contributed, and NOT indexable
PAGE = content.PAGE


@pytest.fixture
def corpus():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO files (id, project_id, path_in_project, name,"
                 " filename, content_type) VALUES (1, 1, 'B.pdf', 'B.pdf',"
                 " 'B.pdf', 'application/pdf')")
    conn.commit()
    yield conn
    conn.close()


@pytest.fixture
def block_type():
    """A plugin's non-indexable type, registered and then taken away again —
    which is what disabling its plugin does."""
    content.register(content.ContentType(
        id=BLOCK, name={"de": "Block", "en-US": "Block"},
        parent=PAGE, indexable=False))
    yield BLOCK
    content.reset()


def _indexed_rows(conn) -> set:
    return {r[0] for r in conn.execute("SELECT id FROM items_fts_docsize")}


def test_a_non_indexable_row_is_stored_and_marked(corpus, block_type):
    projection.put_item_text(corpus, BLOCK, 1, 1, "ein Absatz", step_key="s")
    row = corpus.execute("SELECT indexed FROM item_text").fetchone()
    assert row["indexed"] == 0
    assert _indexed_rows(corpus) == set()


def test_an_indexable_row_is_marked_too(corpus):
    projection.put_item_text(corpus, PAGE, 1, 1, "Seite eins", step_key="s")
    row = corpus.execute("SELECT id, indexed FROM item_text").fetchone()
    assert row["indexed"] == 1
    assert _indexed_rows(corpus) == {row["id"]}


def test_the_drop_obeys_the_row_and_not_the_registry(corpus, block_type):
    """The regression. The plugin goes away between the write and the drop —
    the row still knows it was never indexed."""
    projection.put_item_text(corpus, BLOCK, 1, 1, "ein Absatz", step_key="s")
    content.reset()
    assert not content.known(BLOCK)          # as if its plugin were disabled

    projection.drop_item_text(corpus, BLOCK, 1)      # used to raise

    assert corpus.execute("SELECT COUNT(*) FROM item_text").fetchone()[0] == 0
    corpus.execute("INSERT INTO items_fts(items_fts) VALUES('integrity-check')")


def test_dropping_a_whole_file_obeys_the_row_too(corpus, block_type):
    projection.put_item_text(corpus, PAGE, 1, 1, "Seite eins", step_key="s")
    projection.put_item_text(corpus, BLOCK, 1, 1, "ein Absatz", step_key="s")
    content.reset()

    projection.drop_file(corpus, 1)

    assert corpus.execute("SELECT COUNT(*) FROM item_text").fetchone()[0] == 0
    corpus.execute("INSERT INTO items_fts(items_fts) VALUES('integrity-check')")


def test_a_generation_drop_obeys_the_row_too(corpus, block_type):
    projection.put_item_text(corpus, BLOCK, 1, 1, "alt", file_version=1,
                             step_key="s")
    content.reset()

    projection.drop_generations(corpus, 1, below=2)

    assert corpus.execute("SELECT COUNT(*) FROM item_text").fetchone()[0] == 0
    corpus.execute("INSERT INTO items_fts(items_fts) VALUES('integrity-check')")


def test_an_update_reindexes_by_the_row(corpus, block_type):
    """A block's text changing must not put it into the index by the back
    door, and a page's must still be reindexed."""
    projection.put_item_text(corpus, BLOCK, 1, 1, "erst so", step_key="s")
    projection.put_item_text(corpus, PAGE, 1, 1, "erst so", step_key="s")
    content.reset()

    projection.put_item_text(corpus, BLOCK, 1, 1, "dann so", step_key="s")
    projection.put_item_text(corpus, PAGE, 1, 1, "dann so", step_key="s")

    page_id = corpus.execute(
        "SELECT id FROM item_text WHERE item_type = ?", (PAGE,)).fetchone()[0]
    assert _indexed_rows(corpus) == {page_id}
    hits = corpus.execute(
        "SELECT rowid FROM items_fts WHERE items_fts MATCH 'dann'").fetchall()
    assert [r[0] for r in hits] == [page_id]
