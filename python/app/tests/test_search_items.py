"""What a search hit is since stage 7: an item with an address.

The passage search reads the generic projection (`item_text` / `items_fts`),
not `pages`. That buys three things this module pins, because all three fail
QUIETLY if they break — with results that look like results:

  * a hit carries the file, the GENERATION those bytes were, the item and its
    locator, so a citation can be resolved by whoever owns the type;
  * a generation that has been replaced is not answered from, although its text
    is still in the projection while the new one is being derived;
  * a content type a plugin contributes is searched by the same ladder, without
    a line in the search knowing about it.

The `page_no` assertions are the compatibility projection stage 7 carries while
its readers move over — they go with it, in the last commit of the stage.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, projection, testing

pytestmark = pytest.mark.usefixtures("db")

TEXT_A = "Die Zugfestigkeit der Schweißnaht betrug 480 MPa im Querzugversuch."
TEXT_B = "Das Gefüge der Wärmeeinflusszone zeigt keine Aufhärtung."


@pytest.fixture()
def conn(db):
    connection = db.connect()
    connection.execute(
        "INSERT INTO projects (id, name, created_at, updated_at)"
        " VALUES (1, 'Test', '2026-08-21', '2026-08-21')")
    yield connection
    connection.close()


def add_file(conn, file_id: int, filename: str, version: int = 1) -> int:
    conn.execute(
        "INSERT INTO files (id, project_id, name, path_in_project,"
        " content_type, storage_plugin, storage_ref, content_version,"
        " filename, mpa_no, doc_type, inserted_at)"
        " VALUES (?, 1, ?, ?, 'application/pdf', 'local', ?, ?, ?, ?,"
        " 'Bericht', '2026-08-21')",
        (file_id, filename, f"/{filename}", f"blob/{file_id}", version,
         filename, f"MPA-{file_id}"))
    return file_id


def search(conn, query: str, **kwargs):
    from backend.data.search import search_pages_tolerant

    hits, _hints, _ladder = search_pages_tolerant(conn, query, **kwargs)
    return hits


def test_a_hit_carries_its_own_address(conn):
    add_file(conn, 1, "1998-0421.pdf")
    projection.put_item_text(conn, content.PAGE, 7, 1, TEXT_A, ordinal=12,
                             locator={"page_no": 12}, file_version=1)
    conn.commit()

    hits = search(conn, "Zugfestigkeit")
    assert len(hits) == 1
    hit = hits[0]
    assert hit["item_type"] == content.PAGE
    assert hit["item_id"] == 7
    assert hit["file_id"] == 1
    assert hit["file_version"] == 1
    # The locator is JSON in the row and a dict in the hit — a reader that has
    # to parse it would be a second place that knows the shape.
    assert hit["locator"] == {"page_no": 12}
    # And nothing beside it. A hit used to carry the page number copied out of
    # its own address, which is the arrangement the address replaced.
    assert "page_no" not in hit
    assert ">>" in hit["snippet"]


def test_a_divided_report_is_findable_without_a_projection_step(db):
    """Dividing a file makes its parts findable, then and there.

    This test used to be called "findable without a PIPELINE", and it asserted
    that the import path wrote the projection itself — which it did, because
    the import path opened every PDF and wrote its pages. That producer is gone
    (2026-08-24): a file is divided by whoever claims its kind, through the
    graph, and until that has run a freshly imported report is in the tree with
    nothing in it. That is the honest state, and it is the same one a
    spreadsheet has always been in.

    What survives is the half that matters and is easy to lose: the projection
    is written by the DOOR (`items.make`), not by a `store.*` node downstream.
    A part is a search hit the moment it exists, whoever made it."""
    from mpa_corpus import testing, tree

    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben A")
    file_id = tree.add_file(conn, project_id, "9911_Bericht_2011.pdf",
                            "application/pdf", tree.BUILTIN_STORAGE,
                            "9911_Bericht_2011.pdf",
                            filename="9911_Bericht_2011.pdf")
    conn.commit()
    assert search(conn, "Kerbschlagarbeit") == []

    testing.divide_into_pages(conn, file_id,
                              ["Kerbschlagarbeit bei minus 20 Grad"])

    hits = search(conn, "Kerbschlagarbeit")
    assert len(hits) == 1
    assert hits[0]["item_type"] == content.PAGE
    assert hits[0]["locator"] == {"page_no": 1}
    conn.close()


def test_a_replaced_generation_is_not_answered_from(conn):
    """The projection holds two generations while the new one is derived. Only
    the current one may be found — the old text reads exactly like a report."""
    add_file(conn, 1, "1998-0421.pdf", version=2)
    projection.put_item_text(conn, content.PAGE, 7, 1, TEXT_A, ordinal=1,
                             locator={"page_no": 1}, file_version=1)
    conn.commit()
    assert search(conn, "Zugfestigkeit") == []

    projection.put_item_text(conn, content.PAGE, 8, 1, TEXT_A, ordinal=1,
                             locator={"page_no": 3}, file_version=2)
    conn.commit()
    hits = search(conn, "Zugfestigkeit")
    assert [h["item_id"] for h in hits] == [8]
    assert hits[0]["file_version"] == 2


def test_a_figure_is_not_a_passage(conn):
    """A figure hangs off the page it sits on, so its description is already
    part of what the page offers. Both in one list is the same statement twice;
    the figure search is its own door."""
    add_file(conn, 1, "1998-0421.pdf")
    projection.put_item_text(conn, testing.FIGURE, 3, 1, TEXT_B, ordinal=0,
                             locator={"page_no": 4, "x0": 10.0, "y0": 20.0,
                                      "x1": 90.0, "y1": 60.0}, file_version=1)
    conn.commit()
    assert search(conn, "Wärmeeinflusszone") == []


def test_a_plugin_type_is_searched_by_the_same_ladder(conn):
    """The scope comes from the content registry, so a type a plugin
    contributes is in the corpus search the moment it is configured."""
    add_file(conn, 1, "tabelle.xlsx")
    sheet = content.ContentType(
        id="demo/sheet", parent=content.FILE,
        name={"de": "Blatt", "en-US": "Sheet"},
        locator={"sheet": "str"})
    content.register(sheet)
    try:
        projection.put_item_text(conn, "demo/sheet", 1, 1, TEXT_A, ordinal=0,
                                 locator={"sheet": "Zugversuch"},
                                 file_version=1)
        conn.commit()
        hits = search(conn, "Zugfestigkeit")
        assert [h["item_type"] for h in hits] == ["demo/sheet"]
        assert hits[0]["locator"] == {"sheet": "Zugversuch"}
        # And no page number anywhere near it: a sheet is not on page 1, and a
        # hit that says it is turns into a citation pointing at nothing.
        assert "page_no" not in hits[0]
    finally:
        content.reset()


def test_a_filename_hit_addresses_the_file_itself(conn):
    add_file(conn, 1, "1998-0421.pdf")
    conn.commit()
    hits = search(conn, "1998-0421")
    assert [h["item_type"] for h in hits] == [content.FILE]
    assert hits[0]["file_id"] == 1 and hits[0]["item_id"] == 1
    assert hits[0]["locator"] == {}
    assert hits[0]["file_match"] is True
    # The report is what matched, and a report is not on a page.
    assert "page_no" not in hits[0]


# --- The scan ----------------------------------------------------------------
#
# A regular expression has no index behind it, so it reads the text row by row.
# That made it the one retrieval path that could quietly stay behind: it would
# have kept scanning report pages while the ladder searched everything, and a
# `/Riss/` that finds nothing in a spreadsheet reads as "not in there".

def scan(conn, pattern: str, **kwargs):
    from backend.data.search.scan import scan_pages

    hits, _more = scan_pages(conn, [pattern], None, "relevance", 10, 0, **kwargs)
    return hits


def test_a_scan_hit_carries_the_same_address_as_an_index_hit(conn):
    add_file(conn, 1, "1998-0421.pdf")
    projection.put_item_text(conn, content.PAGE, 7, 1, TEXT_A, ordinal=12,
                             locator={"page_no": 12}, file_version=1)
    conn.commit()

    hits = scan(conn, "Zugfestigkeit")
    assert len(hits) == 1
    assert hits[0]["item_type"] == content.PAGE and hits[0]["item_id"] == 7
    assert hits[0]["locator"] == {"page_no": 12}
    # The snippet is marked the same way FTS5 marks one, so the viewer's yellow
    # highlighting takes the same path for both.
    assert ">>Zugfestigkeit<<" in hits[0]["snippet"]
    assert hits[0]["score"] == 1.0


def test_a_scan_reaches_a_plugin_type(conn):
    add_file(conn, 1, "tabelle.xlsx")
    content.register(content.ContentType(
        id="demo/sheet", parent=content.FILE, locator={"sheet": "str"}))
    try:
        projection.put_item_text(conn, "demo/sheet", 1, 1, TEXT_A, ordinal=0,
                                 locator={"sheet": "Zugversuch"}, file_version=1)
        conn.commit()
        assert [h["item_type"] for h in scan(conn, "Zug.estigkeit")] \
            == ["demo/sheet"]
    finally:
        content.reset()


def test_a_scan_does_not_read_a_replaced_generation(conn):
    add_file(conn, 1, "1998-0421.pdf", version=2)
    projection.put_item_text(conn, content.PAGE, 7, 1, TEXT_A, ordinal=1,
                             locator={"page_no": 1}, file_version=1)
    conn.commit()
    assert scan(conn, "Zugfestigkeit") == []


# --- Where a hit sits, for the text a model reads ----------------------------

def test_the_place_of_a_hit_is_named_by_its_type():
    """One rendering for the prompt, the reranker's candidate list and the
    retrieval trace — three places that would otherwise each spell a citation
    their own way."""
    from backend.data.search import shared

    # A page too, from the template `mpa/page` declares — the host has no
    # spelling of its own left. It had one, `S.{page_no}`, written into this
    # function for the one type that carried no template, and it disagreed
    # with the "S. 7" `pdf/figure` has always rendered for a crop on the same
    # page of the same report.
    assert shared.place_of({"item_type": content.PAGE,
                            "locator": {"page_no": 7}}) == "S. 7"
    # A report is not on a page, and nothing is invented for it.
    assert shared.place_of({"item_type": content.FILE, "locator": {}}) == ""

    content.register(content.ContentType(
        id="demo/sheet", parent=content.FILE, locator={"sheet": "str"},
        label={"de": "Blatt {sheet}"}))
    try:
        assert shared.place_of({"item_type": "demo/sheet",
                                "locator": {"sheet": "Zugversuch"}},
                               "de") == "Blatt Zugversuch"
    finally:
        content.reset()
