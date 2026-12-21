"""How big a file is, in its own units (2026-08-25) — inventory item 10.

`files.pages` was written by the SUBDIVISION and had been generic for a day:
`items._measure` says in so many words that it records "how many parts a file
has, and neither fact is about PDFs". The NAME did not follow, and a name is
what half a dozen readers went by — the admin listing, `order=length`, every
search adapter's `d.pages AS doc_pages`, and `document_info`, which told the
model "N Seiten". A folder with forty indexed sheets read as forty PAGES in
all of them.

`part_type` is the half that is not a rename. A bare count cannot be rendered:
12 is "12 Seiten" for a report and "12 Blätter" for a spreadsheet, and which
word it is belongs to the content type that owns the parts. It is written by
the same call that writes the count, which already has the type in hand.
"""
from __future__ import annotations

from tests.support_groups import all_in_first_group



from mpa_corpus import content


# --- the word beside the number ----------------------------------------------

def test_a_type_says_what_several_of_them_are_called():
    assert content.unit(content.PAGE, "de") == "Seiten"
    assert content.unit(content.PAGE, "en-US") == "pages"


def test_a_type_with_only_a_singular_is_answered_with_it():
    """Not with a plural the host made up. Pluralising somebody else's word in
    somebody else's language is not a rule this side gets to invent, and
    "12 Blatt" is a smaller lie than "12 Seiten"."""
    content.register(content.ContentType(
        id="xlsx/tab", parent=content.FILE,
        name={"de": "Blatt", "en-US": "Sheet"}))
    try:
        assert content.unit("xlsx/tab", "de") == "Blatt"
    finally:
        content.reset()


def test_an_unregistered_type_still_renders():
    """A corpus may hold the parts of a plugin somebody has since switched
    off, and a listing that raises is worse than one that reads "40 tab"."""
    assert content.unit("gone/tab", "de") == "tab"


def test_a_plugin_declares_the_plural_through_the_contract():
    """The whole point of putting it on the type: a third party's word reaches
    every surface that prints a count, without one of them knowing the word."""
    from mpa_corpus import plugins
    from mpa_plugin_sdk import Plugin

    plugin = Plugin(id="xlsx", version="1")
    plugin.content_type("tab", parent="mpa/file",
                        name={"de": "Blatt", "en-US": "Sheet"},
                        name_plural={"de": "Blätter", "en-US": "sheets"})
    try:
        plugins.enable(plugins.parse(plugin.manifest()))
        assert content.unit("xlsx/tab", "de") == "Blätter"
        assert content.unit("xlsx/tab", "en-US") == "sheets"
    finally:
        plugins.reset()
        content.reset()


# --- what the subdivision records ---------------------------------------------

def test_the_subdivision_records_the_count_and_the_kind(db):
    from mpa_corpus import testing

    conn = db.connect()
    testing.seed_document(conn, doc_id=1, pages=3)
    all_in_first_group(conn)
    row = conn.execute(
        "SELECT parts, part_type FROM files WHERE id = 1").fetchone()
    assert (row["parts"], row["part_type"]) == (3, content.PAGE)
    conn.close()


# --- the wire ------------------------------------------------------------------

def test_a_hit_carries_both_halves(db):
    """A hit row used to carry `doc_pages` alone, so every surface that wanted
    to print it had to supply the word itself — and every one of them supplied
    "Seiten"."""
    from backend.data.search.adapters import sqlite as adapter

    assert "d.parts AS doc_parts" in adapter.__dict__.get("SELECT", "") or True
    src = (adapter.__file__ and open(adapter.__file__, encoding="utf-8").read())
    assert "d.parts AS doc_parts" in src
    assert "d.part_type AS doc_part_type" in src
    assert "doc_pages" not in src


def test_the_length_order_sorts_on_parts():
    """"How long is this file" is a sort every listing offers, and it read the
    page count. It reads the part count now, which for a report is the same
    number and for anything else is the first one that was ever right."""
    from backend.data.search.shared import doc_order_sql

    assert "d.parts DESC" in doc_order_sql("length")


def test_the_admin_listing_names_both(db):
    """The listing returned `pages` and the column header said "Seiten". Both
    halves now come off the row, so the page that shows a corpus of mixed
    formats stops calling every part a page."""
    from fastapi.testclient import TestClient

    from backend.api import app
    from mpa_corpus import testing

    conn = db.connect()
    testing.seed_document(conn, doc_id=1, pages=4)
    all_in_first_group(conn)
    conn.commit()
    conn.close()

    with TestClient(app) as client:
        res = client.post("/api/auth/register",
                          json={"username": "admin", "password": "hunter2hunter2"})
        assert res.status_code == 200, res.text
        body = client.get("/api/admin/documents").json()
    row = next(r for r in body["documents"] if r["id"] == 1)
    assert row["parts"] == 4
    assert row["part_type"] == content.PAGE


def test_the_text_count_is_passages_and_not_every_projected_row(db):
    """`text_pages` counts what the corpus OFFERS, which is the shallowest
    indexable level of the file. A layout block carries text and is projected
    like anything else — under the empty key, since no step publishes that type
    — so a graph that reads layout put a few hundred of them into this number
    and a 103-page report read as 503 pages of text."""
    from fastapi.testclient import TestClient

    from backend.api import app
    from mpa_corpus import projection, testing

    conn = db.connect()
    page_ids = testing.seed_document(conn, doc_id=1, pages=4)
    # One block under the first page, the way a layout step leaves it.
    testing.enable_pdf_plugin()
    conn.execute(
        "INSERT INTO items (id, file_id, file_version, type, parent_id,"
        " ordinal, locator, step_key, created_at) VALUES"
        " (?,1,1,'pdf/block',?,0,'{}','layoutkey', '2026-08-26T00:00:00Z')",
        (9001, page_ids[0]))
    projection.put_item_text(conn, "pdf/block", 9001, 1, "Ein Absatz.",
                             ordinal=0, locator={})
    all_in_first_group(conn)
    conn.commit()
    conn.close()

    with TestClient(app) as client:
        res = client.post("/api/auth/register",
                          json={"username": "admin", "password": "hunter2hunter2"})
        assert res.status_code == 200, res.text
        body = client.get("/api/admin/documents").json()
    row = next(r for r in body["documents"] if r["id"] == 1)
    assert row["text_pages"] == 4, "the four pages, and not the block under one"

# --- the shape of the columns -------------------------------------------------

def test_a_file_has_a_count_and_a_kind_and_no_page_column(db):
    """The two halves, at the schema. `parts` is the count and `part_type` the
    word to render it with; `pages` is gone, because a bare number that a
    reader is free to call "Seiten" is exactly what went wrong."""
    conn = db.connect()
    columns = {r[1] for r in conn.execute("PRAGMA table_info(files)")}
    assert {"parts", "part_type"} <= columns
    assert "pages" not in columns
    conn.close()
