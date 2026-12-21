"""A page is an item — the last content type with a table of its own, retired.

`pages` predates everything here: the type system, the pipeline graph, the
plugins. Every generalisation of the last two stages went around it, and what
that cost is written in four places at once — `page_text` beside the
general readings table,
`page_vectors` beside `item_vectors`, `pages_fts` beside `items_fts`, and a
`typed` flag threaded through every reader of a part's text so it would know
which of the two shapes it was holding.

The expensive part does not show in any of those. `pages` was
UNIQUE (doc_id, page_no), so two generations of a report could not be in it at
once — and the plan's rule, derive the new generation while the old one is
still readable, held for everything a plugin contributed and not for the
corpus's own thirteen thousand pages. A changed report stopped being findable
the moment somebody touched the share.

The tests below are the four things that were true only for a page and are now
true for every kind of part.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, items, projection, retention, testing, work
from mpa_corpus.testing import (create_pipeline, divide_into_pages,
                                seed_document, seed_page_text)

pytestmark = pytest.mark.usefixtures("db")

SHEET = "xl/sheet"


@pytest.fixture()
def sheet_type():
    """A part type a plugin would contribute — the control. Whatever holds for
    a page has to hold for this one in the same words, or it is not a rule."""
    content.register(content.ContentType(
        id=SHEET, parent=content.FILE, locator={"sheet": "string"}))
    try:
        yield SHEET
    finally:
        content.reset()


# --- the registry -------------------------------------------------------------

def test_a_page_has_no_table_and_no_word_of_its_own_left(db, sheet_type):
    """The three declarations that made `mpa/page` a special case, gone: its
    items are in `items`, its readings in `item_statements`, and `step_results`
    carries its type id like anybody else's."""
    for type_id in (content.PAGE, SHEET):
        assert content.storage(type_id).table == "items"
        assert content.derived(type_id).statements == ("item_statements",
                                                       "item_id")
        assert content.target_kind(type_id) == type_id


def test_the_engine_still_says_it_does_not_make_them(db):
    """What is left of the exception is the NAME. `mpa/page` sits in the
    engine's namespace because its ids are in citations handed out years ago,
    and `contributed` is the engine saying it keeps the name and not the act —
    a media type and not a flag, so only a manifest claiming `application/pdf`
    may name it."""
    assert content.contributed(content.PAGE) == "application/pdf"
    assert content.contributed(testing.FIGURE) == ""


# --- two generations at once --------------------------------------------------

def test_two_generations_of_a_report_stand_side_by_side(db):
    """What `pages` could not do, and the reason this move is worth its ids.

    UNIQUE (doc_id, page_no) meant a file's pages were one set, full stop. So
    reconciliation had to drop them the moment it noticed a change, and the
    report was unfindable until its claimant had divided the new bytes.
    """
    conn = db.connect()
    seed_document(conn, pages=0)
    conn.execute("UPDATE files SET content_version = 2 WHERE id = 1")
    old = divide_into_pages(conn, 1, ["Zugversuch an Probe A"],
                            step_key="aaaaaaaa", file_version=1)
    new = divide_into_pages(conn, 1, ["Zugversuch an Probe B"],
                            step_key="aaaaaaaa", file_version=2)
    conn.commit()

    assert old != new
    assert [p["text"] for p in projection.parts_of(conn, 1, content.PAGE,
                                                   file_version=1)] \
        == ["Zugversuch an Probe A"]
    assert [p["text"] for p in projection.parts_of(conn, 1, content.PAGE,
                                                   file_version=2)] \
        == ["Zugversuch an Probe B"]
    conn.close()


def test_the_older_generation_goes_when_the_newer_one_stands(db):
    """And not before. The sweep is the deferred half of the swap — a file
    whose new generation is still being derived is left alone and picked up
    later, which is why this is a sweep and not a step in the adoption."""
    conn = db.connect()
    seed_document(conn, pages=0)
    divide_into_pages(conn, 1, ["alte Fassung"], step_key="aaaaaaaa",
                      file_version=1)
    projection.rebuild_file_text(conn, 1, 1)
    conn.execute("UPDATE files SET content_version = 2 WHERE id = 1")
    conn.commit()

    assert retention.sweep(conn)["waiting"] == 1
    assert projection.parts_of(conn, 1, content.PAGE, file_version=1)

    divide_into_pages(conn, 1, ["neue Fassung"], step_key="aaaaaaaa",
                      file_version=2)
    projection.rebuild_file_text(conn, 1, 2)
    conn.commit()
    tally = retention.sweep(conn)

    assert tally["files"] == 1 and tally["items"] == 1
    assert projection.parts_of(conn, 1, content.PAGE, file_version=1) == []
    conn.close()


def test_a_step_is_never_offered_a_superseded_generation(db):
    """The hazard the versioned path brings with it, and the one clause that
    answers it.

    Two generations stand side by side, and only the newer one is what the
    corpus holds bytes for. A step that were offered the older one would open
    the CURRENT bytes at the OLD item's address — page 3 of a report that has
    since gained a page — and record the answer as done. Open work is derived,
    so this is a WHERE clause and not a check somebody has to remember.
    """
    from mpa_corpus import graph as pipelines

    conn = db.connect()
    p, by_id = create_pipeline(conn)
    seed_document(conn, pages=0)
    old = divide_into_pages(conn, 1, ["alte Fassung", "auch alt"],
                            step_key="aaaaaaaa", file_version=1)
    conn.execute("UPDATE files SET content_version = 2 WHERE id = 1")
    new = divide_into_pages(conn, 1, ["neue Fassung"], step_key="aaaaaaaa",
                            file_version=2)
    conn.commit()
    pipelines.set_active(conn, p["id"])

    assert work.next_items(conn, p, by_id["transcribe"], limit=10) == new
    assert work.pending_count(conn, p, by_id["transcribe"]) == 1
    assert not set(old) & set(new)
    conn.close()


# --- the derivation reads one shape -------------------------------------------

def test_a_page_and_a_sheet_are_derived_by_the_same_sql(db, sheet_type):
    """`work._from` builds the scope off the type's declaration. While a page
    named a table of its own, that declaration had two shapes and every builder
    around it carried the branch."""
    page = work._from(content.PAGE, alias="u")
    sheet = work._from(SHEET, alias="u")
    assert page[:1] == sheet[:1] == ("items",)
    assert page[2] == sheet[2] == "u.type = ?"


def test_a_pages_text_versions_are_read_where_a_sheets_are(db, sheet_type):
    """`store.item` picks between the readings of a part. It found none for a
    contributed type until the readings table had a writer (2026-08-24), and
    none for a page now unless the two tables really are one."""
    conn = db.connect()
    p, by_id = create_pipeline(conn)
    [page_id, _] = seed_document(conn, pages=2)
    step = by_id["transcribe"]["step_key"]
    seed_page_text(conn, page_id, step, "Was das Modell gelesen hat")

    row = conn.execute(
        "SELECT text FROM item_statements WHERE item_type = ? AND item_id = ?"
        " AND step_key = ?", (content.PAGE, page_id, step)).fetchone()
    assert row["text"] == "Was das Modell gelesen hat"

    from mpa_corpus import statements
    joins, picked, params = statements.pick_sql(content.PAGE, [step], alias="u")
    got = conn.execute(
        f"SELECT {picked} AS text FROM items u{joins} WHERE u.id = ?",
        (*params, page_id)).fetchone()
    assert got["text"] == "Was das Modell gelesen hat"
    conn.close()


# --- the address --------------------------------------------------------------

def test_the_page_number_is_an_address_and_the_ordinal_is_a_position(db):
    """They were one column and a position. A divider that skips empty pages
    makes them differ, which is the whole reason the ordinal belongs to the
    host and the address to the producer."""
    conn = db.connect()
    seed_document(conn, pages=0)
    made = items.make(
        conn, type_id=content.PAGE, file_id=1, file_version=1,
        step_key="aaaaaaaa",
        entries=[{"text": "erste", "ordinal": 1, "locator": {"page_no": 1}},
                 {"text": "vierte", "ordinal": 4, "locator": {"page_no": 4}}])
    conn.commit()

    parts = projection.parts_of(conn, 1, content.PAGE)
    assert [x["item_id"] for x in parts] == made
    assert [x["ordinal"] for x in parts] == [0, 1]
    assert [x["locator"]["page_no"] for x in parts] == [1, 4]
    conn.close()


def test_a_part_of_an_addressable_type_arrives_with_an_address(db, sheet_type):
    """It was one line in the writer for `pages` — a page without a `page_no`
    was refused, because the column had to be filled. The rule was never about
    a column: a type that declares an address says an item of this kind sits
    somewhere, and one without can never be cited, drawn or opened."""
    conn = db.connect()
    seed_document(conn, pages=0)
    for type_id in (content.PAGE, SHEET):
        with pytest.raises(items.ItemError, match="does not invent"):
            items.make(conn, type_id=type_id, file_id=1, file_version=1,
                       step_key="aaaaaaaa", entries=[{"text": "x"}])
    conn.close()
