"""The generic projection: parts, the index over them, and the whole file.

Two things here are easy to get wrong and silent when you do. The FTS index is
external-content, so a row must leave it under the text it was indexed with —
get that backwards and SQLite reports "database disk image is malformed" much
later, from an unrelated query. And `file_text` concatenates a file's DIRECT
parts only: a figure hangs off a page, so including it would put the same
statement in twice and scramble the reading order.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, projection, testing, tree


@pytest.fixture()
def corpus(db):
    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben A")
    file_id = tree.add_file(conn, project_id, "bericht.pdf", "application/pdf",
                            tree.BUILTIN_STORAGE, "p1/bericht.pdf")
    conn.commit()
    return conn, file_id


def _fts(conn, query: str) -> list[int]:
    return [r[0] for r in conn.execute(
        "SELECT item_id FROM item_text WHERE id IN"
        " (SELECT rowid FROM items_fts WHERE items_fts MATCH ?)"
        " ORDER BY item_id", (query,))]


def test_a_part_is_projected_with_its_address(corpus):
    conn, file_id = corpus
    projection.put_item_text(conn, content.PAGE, 10, file_id,
                             "Zugversuch bei Raumtemperatur", ordinal=7,
                             locator={"page_no": 7})
    [part] = projection.parts_of(conn, file_id)
    assert part["item_type"] == content.PAGE
    assert part["item_id"] == 10
    assert part["ordinal"] == 7
    # The address travels with the hit — that is what makes it resolvable
    # without knowing which table the item came from.
    assert part["locator"] == {"page_no": 7}
    assert part["char_count"] == len("Zugversuch bei Raumtemperatur")


def test_every_kind_of_part_shares_one_index(corpus):
    conn, file_id = corpus
    projection.put_item_text(conn, content.PAGE, 10, file_id,
                             "Kerbschlagbiegeversuch", ordinal=1,
                             locator={"page_no": 1})
    projection.put_item_text(conn, testing.FIGURE, 10, file_id,
                             "Bild 1: Kerbschlagbiegeversuch, Bruchfläche",
                             ordinal=0,
                             locator={"page_no": 1, "x0": 10.0, "y0": 20.0,
                                      "x1": 30.0, "y1": 40.0})
    # Same numeric id, different type: the two are distinct rows, and one BM25
    # index finds both.
    assert conn.execute("SELECT COUNT(*) FROM item_text").fetchone()[0] == 2
    assert _fts(conn, "Kerbschlagbiegeversuch") == [10, 10]
    assert _fts(conn, "Bruchfläche") == [10]


def test_changing_a_text_leaves_no_phantom_in_the_index(corpus):
    """The external-content rule: out under the OLD text, in under the new."""
    conn, file_id = corpus
    projection.put_item_text(conn, content.PAGE, 10, file_id, "Kerbschlag",
                             ordinal=1, locator={"page_no": 1})
    assert _fts(conn, "Kerbschlag") == [10]

    projection.put_item_text(conn, content.PAGE, 10, file_id, "Zugversuch",
                             ordinal=1, locator={"page_no": 1})
    assert _fts(conn, "Kerbschlag") == []
    assert _fts(conn, "Zugversuch") == [10]
    # And the index is still coherent — an FTS5 integrity check is the only
    # thing that catches a phantom entry before an unrelated query does.
    conn.execute("INSERT INTO items_fts (items_fts) VALUES ('integrity-check')")


def test_an_unchanged_text_still_refreshes_the_address(corpus):
    """A page may be renumbered by a reprocess without its text changing, and a
    stale locator cites the wrong place."""
    conn, file_id = corpus
    projection.put_item_text(conn, content.PAGE, 10, file_id, "gleich",
                             ordinal=1, locator={"page_no": 1})
    changed = projection.put_item_text(conn, content.PAGE, 10, file_id,
                                       "gleich", ordinal=2,
                                       locator={"page_no": 2})
    assert changed is False
    [part] = projection.parts_of(conn, file_id)
    assert part["ordinal"] == 2 and part["locator"] == {"page_no": 2}


def test_the_whole_file_is_its_direct_parts_in_order(corpus):
    conn, file_id = corpus
    for page_no, text in ((2, "zweite Seite"), (1, "erste Seite"),
                          (3, "dritte Seite")):
        projection.put_item_text(conn, content.PAGE, page_no * 10, file_id,
                                 text, ordinal=page_no,
                                 locator={"page_no": page_no})
    # A figure hangs off a PAGE, not off the file: its text belongs to the page
    # it sits on and must not appear a second time in the document text.
    projection.put_item_text(conn, testing.FIGURE, 500, file_id,
                             "Bild 1: Bruchfläche", ordinal=0,
                             locator={"page_no": 1})

    parts = projection.rebuild_file_text(conn, file_id)
    assert parts == 3
    assert projection.file_text(conn, file_id) == (
        "erste Seite\n\nzweite Seite\n\ndritte Seite")
    assert "Bruchfläche" not in projection.file_text(conn, file_id)


def test_an_empty_part_does_not_become_a_blank_gap(corpus):
    conn, file_id = corpus
    projection.put_item_text(conn, content.PAGE, 10, file_id, "erste",
                             ordinal=1, locator={"page_no": 1})
    projection.put_item_text(conn, content.PAGE, 20, file_id, "", ordinal=2,
                             locator={"page_no": 2})
    projection.put_item_text(conn, content.PAGE, 30, file_id, "dritte",
                             ordinal=3, locator={"page_no": 3})
    assert projection.rebuild_file_text(conn, file_id) == 2
    assert projection.file_text(conn, file_id) == "erste\n\ndritte"


def test_a_type_that_is_not_indexable_is_stored_but_not_searchable(corpus):
    """A layout block is real and addressable and has no business being a
    search hit of its own."""
    conn, file_id = corpus
    content.register(content.ContentType(id="pdf/block", parent=content.PAGE,
                                         citable=False, indexable=False))
    try:
        projection.put_item_text(conn, "pdf/block", 1, file_id,
                                 "Überschrift", ordinal=0)
        assert len(projection.parts_of(conn, file_id, "pdf/block")) == 1
        assert _fts(conn, "Überschrift") == []
    finally:
        content.reset()


def test_dropping_a_file_empties_its_projection_and_the_index(corpus):
    conn, file_id = corpus
    projection.put_item_text(conn, content.PAGE, 10, file_id, "Zugversuch",
                             ordinal=1, locator={"page_no": 1})
    projection.rebuild_file_text(conn, file_id)

    projection.drop_file(conn, file_id)

    assert projection.parts_of(conn, file_id) == []
    assert projection.file_text(conn, file_id) == ""
    assert _fts(conn, "Zugversuch") == []
    conn.execute("INSERT INTO items_fts (items_fts) VALUES ('integrity-check')")


def test_dropping_one_part_leaves_the_others_alone(corpus):
    conn, file_id = corpus
    projection.put_item_text(conn, content.PAGE, 10, file_id, "erste",
                             ordinal=1, locator={"page_no": 1})
    projection.put_item_text(conn, content.PAGE, 20, file_id, "zweite",
                             ordinal=2, locator={"page_no": 2})
    projection.drop_item_text(conn, content.PAGE, 10)
    assert [p["item_id"] for p in projection.parts_of(conn, file_id)] == [20]
    assert _fts(conn, "erste") == []
    assert _fts(conn, "zweite") == [20]


# --- through the real projection steps ----------------------------------------
#
# The tests above drive `projection` directly. These drive the STEPS, because
# the claim of this slice is that the generic projection is filled by the same
# run that fills the narrow one — not by a separate pass somebody has to
# remember to start.

def test_the_page_projection_publishes_the_version_the_step_picked(db):  # noqa: F811
    from mpa_corpus import runner
    from mpa_corpus.testing import create_pipeline, seed_document, seed_page_text

    conn = db.connect()
    p, by_id = create_pipeline(conn)
    page_ids = seed_document(conn, pages=2)
    step = by_id["transcribe"]["step_key"]
    seed_page_text(conn, page_ids[0], step, "Seite eins, Zugversuch")
    seed_page_text(conn, page_ids[1], step, "Seite zwei, Kerbschlag")

    runner.run(conn, p, by_id["project"], page_ids)

    published = {x["item_id"]: x["text"]
                 for x in projection.parts_of(conn, 1, content.PAGE)}
    assert published == {page_ids[0]: "Seite eins, Zugversuch",
                         page_ids[1]: "Seite zwei, Kerbschlag"}
    # And the whole-file text is assembled in reading order, once.
    assert projection.file_text(conn, 1) == (
        "Seite eins, Zugversuch\n\nSeite zwei, Kerbschlag")
    assert conn.execute("SELECT parts FROM file_text WHERE file_id = 1"
                        ).fetchone()[0] == 2
    conn.close()


def test_the_page_projection_carries_the_page_number_as_the_address(db):  # noqa: F811
    from mpa_corpus import runner
    from mpa_corpus.testing import create_pipeline, seed_document, seed_page_text

    conn = db.connect()
    p, by_id = create_pipeline(conn)
    page_ids = seed_document(conn, pages=2)
    for page_id in page_ids:
        seed_page_text(conn, page_id, by_id["transcribe"]["step_key"], "Text")

    runner.run(conn, p, by_id["project"], page_ids)

    parts = projection.parts_of(conn, 1, content.PAGE)
    # 1-based, as in the PDF viewer — the convention the whole tool cites in.
    # The ORDINAL is a position and counts from zero; the two are different
    # facts and a divider that skips an empty page makes them differ.
    assert [x["locator"] for x in parts] == [{"page_no": 1}, {"page_no": 2}]
    assert [x["ordinal"] for x in parts] == [0, 1]
    conn.close()


def test_the_figure_projection_step_carries_the_rectangle(db):     # noqa: F811
    from mpa_corpus import runner
    from mpa_corpus.testing import (create_pipeline, seed_document, seed_figure,
                                    seed_statement)

    conn = db.connect()
    p, by_id = create_pipeline(conn, advanced=True)
    page_ids = seed_document(conn, pages=1)
    seed_figure(conn, 1, page_ids[0], by_id["detect"]["step_key"])
    seed_statement(conn, 1, by_id["describe"]["step_key"], "interpret",
                   "Bruchfläche, wabenförmig")
    conn.commit()

    runner.run(conn, p, by_id["figure_store"], [1])

    [part] = projection.parts_of(conn, 1, testing.FIGURE)
    assert part["text"] == "Bruchfläche, wabenförmig"
    # A crop's address is its rectangle ON a page, so both travel with it.
    assert part["locator"]["page_no"] == 1
    assert set(part["locator"]) == {"page_no", "x0", "y0", "x1", "y1"}
    conn.close()
