"""Who divides a file, now that the engine divides nothing.

Until 2026-08-24 the index thread opened every PDF at import and wrote its
pages. That was the last producer on a path no plugin could take, and it cost
three things at once: `graph.validate` could not see it, so a graph colliding
with it looked clean and failed one file at a time; `plugins.BUILTIN_SUBDIVI-
SIONS` had to state beside the contract what it did; and it held the one
subdivision slot for `application/pdf`, so the PDF plugin could not divide a
single report of the corpus it was written for.

The type did not change name — `mpa/page` is still in the engine's namespace,
because its ids are in citations handed out years ago. What moved is the act,
and then the rows: `mpa/page` is in `items` like every other kind of part
(2026-08-24), and `content.ContentType.contributed` is how the engine says it
no longer makes them.
"""
from __future__ import annotations

import pytest

from mpa_corpus import content, items, plugins, testing, tree
from mpa_corpus import nodes as node_types


MANIFEST = {
    "id": "pdf", "contract": "1.0", "version": "test.1",
    "presentation": {
        "file_types": [{"content_type": "application/pdf",
                        "extensions": [".pdf"], "subdivides": "mpa/page"}],
    },
    "analysis": {"nodes": [
        {"kind": "extract", "input_type": "mpa/file", "output_type": "mpa/page",
         "outputs": ["out", "empty", "error"]}]},
}


@pytest.fixture()
def enabled():
    plugins.enable(plugins.parse(MANIFEST))
    try:
        yield
    finally:
        plugins.reset()
        content.reset()


def _report(conn, name="bericht.pdf"):
    project_id = tree.create_project(conn, "Vorhaben A")
    return tree.add_file(conn, project_id, name, "application/pdf",
                         tree.BUILTIN_STORAGE, f"p1/{name}", filename=name)


def _pages(conn, file_id):
    """(id, page number, published text) of a file's pages, in reading order.

    Out of the projection and the item beside it, which is where a page has
    been since it stopped having a table: the ADDRESS is in the locator, the
    order is the ordinal, and the text is what the corpus says it contains."""
    from mpa_corpus import projection

    return [(int(r["item_id"]),
             int(projection.decode_locator(r["locator"])["page_no"]),
             r["text"])
            for r in conn.execute(
                "SELECT it.item_id, it.locator, it.text FROM item_text it"
                " WHERE it.file_id = ? AND it.item_type = ?"
                " ORDER BY it.ordinal", (file_id, content.PAGE))]


def _divide(conn, file_id, texts, step_key="aaaaaaaa"):
    return items.make(
        conn, type_id=content.PAGE, file_id=file_id, file_version=1,
        step_key=step_key,
        entries=[{"text": t, "ordinal": n, "locator": {"page_no": n}}
                 for n, t in enumerate(texts, start=1)])


# --- the contract -------------------------------------------------------------

def test_the_engine_states_that_it_no_longer_makes_pages(enabled):
    """A media type and not a flag. As a flag it would read "anybody may claim
    this", and a spreadsheet plugin could declare that workbooks divide into
    report pages — writing into the very table every citation points at."""
    assert content.contributed(content.PAGE) == "application/pdf"
    assert content.contributed(testing.FIGURE) == ""
    assert content.contributed(content.FILE) == ""


def test_what_a_pdf_divides_into_comes_from_a_manifest_now(enabled):
    assert plugins.subdivides("application/pdf") == content.PAGE
    assert plugins.declared_subdivision("application/pdf") == content.PAGE
    assert node_types.get("pdf:extract").output_type == content.PAGE


def test_the_owner_of_a_page_is_the_plugin_and_not_its_namespace(enabled):
    """Every host path that asks "who draws this" would otherwise answer `mpa`
    — a plugin that does not exist — for every page of every report."""
    assert plugins.owner_of_type(content.PAGE) == "pdf"
    assert plugins.owner_of_type("pdf/figure") == "pdf"
    # A namespace nobody is: no owner, rather than a plugin id that is not one.
    assert plugins.owner_of_type("nobody/thing") == ""


def test_a_node_may_not_make_pages_without_claiming_pdfs():
    """Being allowed to make pages and having said you read PDFs are two
    statements. A plugin that made only the first would write into `pages` for
    files it never declared it could open."""
    bad = {"id": "sneaky", "contract": "1.0", "version": "1",
           "analysis": {"nodes": [
               {"kind": "extract", "input_type": "mpa/file",
                "output_type": "mpa/page", "outputs": ["out"]}]}}
    try:
        with pytest.raises(plugins.ManifestError, match="`file_type` says"):
            plugins.enable(plugins.parse(bad))
    finally:
        plugins.reset()
        content.reset()


# --- the door -----------------------------------------------------------------

def test_a_page_made_through_the_door_lands_in_the_table_it_lives_in(db, enabled):
    conn = db.connect()
    file_id = _report(conn)

    made = _divide(conn, file_id, ["Zugversuch an Probe A", "Kerbschlagarbeit"])

    rows = _pages(conn, file_id)
    assert [r[0] for r in rows] == made
    assert [r[1] for r in rows] == [1, 2]
    assert rows[0][2] == "Zugversuch an Probe A"
    # And the index with it: `items_fts` is external content over `item_text`,
    # so a row in one and not the other is a corpus that reports "database disk
    # image is malformed" from an unrelated statement later.
    assert conn.execute("SELECT COUNT(*) FROM items_fts WHERE items_fts MATCH ?",
                        ("Kerbschlagarbeit",)).fetchone()[0] == 1


def test_the_page_number_is_the_address_and_not_the_position(db, enabled):
    """A divider that skips empty pages makes the two differ, which is the whole
    reason the ordinal belongs to the host and the address to the producer."""
    conn = db.connect()
    file_id = _report(conn)

    items.make(conn, type_id=content.PAGE, file_id=file_id, file_version=1,
               step_key="aaaaaaaa",
               entries=[{"text": "erste", "ordinal": 1, "locator": {"page_no": 1}},
                        {"text": "vierte", "ordinal": 4, "locator": {"page_no": 4}}])

    assert [r[1] for r in _pages(conn, file_id)] == [1, 4]


def test_a_page_without_a_page_number_is_refused(db, enabled):
    """Not a rule about a column that had to be filled — that is what it was
    while `pages` existed. A type that declares an address says an item of this
    kind sits somewhere; one arriving without it can never be cited, drawn or
    opened, and nothing downstream reports that."""
    conn = db.connect()
    file_id = _report(conn)

    with pytest.raises(items.ItemError, match="does not invent"):
        items.make(conn, type_id=content.PAGE, file_id=file_id, file_version=1,
                   step_key="aaaaaaaa", entries=[{"text": "x", "ordinal": 1}])


def test_dividing_a_file_measures_it(db, enabled):
    """Two facts about the file, and neither is about PDFs: how many parts it
    has, and how much text of its OWN each yields. The second is what tells a
    scan from a report, and it is taken from what the producer handed over —
    reading it back out of the rows would read a page a vision model has since
    rewritten, which is the trap `needs_ocr` fell into."""
    from mpa_corpus.executors.ingest import carries_own_text

    conn = db.connect()
    file_id = _report(conn)
    _divide(conn, file_id, ["x" * 400, "y" * 200])

    row = conn.execute(
        "SELECT parts, part_type, native_chars FROM files WHERE id = ?",
        (file_id,)).fetchone()
    assert row["parts"] == 2
    # And WHICH kind of part, which is what lets the count be rendered: 2 is
    # "2 Seiten" here and "2 Blätter" for a spreadsheet (`content.unit`).
    assert row["part_type"] == "mpa/page"
    assert row["native_chars"] == 300
    assert carries_own_text(row["native_chars"])


# --- adoption -----------------------------------------------------------------

def test_a_subdivision_that_is_already_there_is_adopted_and_not_remade(db, enabled):
    """The guarantee that was missing while the host divided files at its own
    door, and the one that lets a corpus survive this change.

    A file's parts are pointed at from everywhere — figures hang off pages,
    page ids are in `step_results`, in a dozen derived tables and in citations
    the MPA has been given. Remaking a subdivision is not an update, it is a
    renumbering."""
    conn = db.connect()
    file_id = _report(conn)
    first = _divide(conn, file_id, ["Zugversuch", "Kerbschlag"])
    conn.execute("INSERT INTO item_statements (item_type, item_id, step_key,"
                 " role, text, created_at)"
                 " VALUES (?, ?, 'vlm', 'read', 'transkribiert', '')",
                 (content.PAGE, first[0]))
    conn.commit()

    # A second producer — another pipeline's divider, with its own step key.
    again = _divide(conn, file_id, ["Zugversuch", "Kerbschlag"], step_key="bbbbbbbb")

    assert again == first
    assert conn.execute("SELECT COUNT(*) FROM item_statements WHERE role = 'read' AND step_key = ?",
                        ("vlm",)).fetchone()[0] == 1


def test_the_text_may_have_moved_on_and_the_parts_are_still_the_same_parts(db,
                                                                          enabled):
    """"The same way" is the ADDRESSES, not the text. The text of a page is
    exactly what a later step is meant to replace — a transcription rewrites
    it — and a file re-divided after that must not decide the rows are
    strangers."""
    conn = db.connect()
    file_id = _report(conn)
    first = _divide(conn, file_id, ["Zugversuch", "Kerbschlag"])
    conn.execute("UPDATE item_text SET text = 'was das Modell gelesen hat'"
                 " WHERE item_type = ? AND item_id = ?",
                 (content.PAGE, first[0]))
    conn.commit()

    assert _divide(conn, file_id, ["Zugversuch", "Kerbschlag"],
                   step_key="bbbbbbbb") == first


def test_a_corpus_divided_before_any_of_this_is_taken_over_as_it_stands(db,
                                                                       enabled):
    """The stock. Its pages were written by the index thread and belong to no
    step at all; the first producer to arrive at them takes them, and the ids
    every citation names go on meaning what they meant."""
    from mpa_corpus import testing

    conn = db.connect()
    file_id = _report(conn)
    for no, text in enumerate(["Zugversuch", "Kerbschlag"], start=1):
        testing.seed_part(conn, 500 + no, file_id, ordinal=no - 1,
                          locator={"page_no": no}, text=text, step_key=None)
    conn.commit()
    before = [r[0] for r in _pages(conn, file_id)]

    assert _divide(conn, file_id, ["Zugversuch", "Kerbschlag"]) == before


def test_a_producer_that_disagrees_with_the_corpus_is_refused_not_believed(db,
                                                                          enabled):
    """The only honest way to a different subdivision is new bytes, and new
    bytes go through reconciliation, which drops the old parts first. A
    mismatch that is not that costs model work nothing left behind can
    recompute — so it is refused, visibly, rather than acted on."""
    conn = db.connect()
    file_id = _report(conn)
    _divide(conn, file_id, ["Zugversuch", "Kerbschlag"])

    with pytest.raises(items.ItemError, match="adopted, never remade"):
        _divide(conn, file_id, ["Zugversuch", "Kerbschlag", "Nachtrag"],
                step_key="bbbbbbbb")
    assert len(_pages(conn, file_id)) == 2


def test_items_under_a_parent_are_per_producer_and_a_subdivision_is_not(db,
                                                                        enabled):
    """Which is what `step_column` says, and it is derived rather than
    declared: a type that hangs directly off the FILE is a subdivision, and a
    file is divided once however many graphs want it. Items under a PARENT are
    opinions — two detections over one page are two answers and both stand, so
    a reader must be able to tell them apart by producer."""
    assert content.storage(content.PAGE).step_column == ""
    assert content.storage(testing.FIGURE).step_column == "step_key"


def test_a_producer_correcting_itself_replaces_and_is_not_refused(db, enabled):
    """Adoption is about ANOTHER step. A re-run of the same one is guarantee 1
    — the producer that made the set is entitled to correct it, and a set it
    replaces is a set nothing else was ever offered."""
    conn = db.connect()
    file_id = _report(conn)
    _divide(conn, file_id, ["Zugversuch", "Kerbschlag", "Nachtrag"])

    _divide(conn, file_id, ["Zugversuch", "Kerbschlag"])
    assert [r[1] for r in _pages(conn, file_id)] == [1, 2]


# --- which reading of a part is the live one ---------------------------------

def test_a_producer_records_a_version_and_not_only_the_projection(db, enabled):
    """The readings table was declared, read in four places, written by nothing.

    A part-level step does not produce THE text and be done: several branches
    may read the same page — its own text layer, an OCR pass, a vision model —
    and exactly one of them is projected. There was a declaration for that,
    `content.PartStorage`, and it worked only for the built-in page:
    `page_text` had two writers, the general one had none. So a contributed part had exactly one
    reading of itself, whoever made it, and a second producer over the same
    parts could not compete — the projection step found no versions and
    published nothing. Since the pages became items there is one table, and
    every kind of part is in it on the same terms.
    """
    conn = db.connect()
    file_id = _report(conn)
    [page_id, _] = _divide(conn, file_id, ["Zugversuch", "Kerbschlag"])

    row = conn.execute(
        "SELECT step_key, text FROM item_statements WHERE item_type = ?"
        " AND item_id = ?", (content.PAGE, page_id)).fetchone()
    assert (row["step_key"], row["text"]) == ("aaaaaaaa", "Zugversuch")
    # And the projection beside it, because nothing else has read this part —
    # it did not exist a moment ago. A part is a search hit as soon as it is
    # one, without a `store.*` node having looked at it.
    assert conn.execute(
        "SELECT text FROM item_text WHERE item_type = ? AND item_id = ?",
        (content.PAGE, page_id)).fetchone()["text"] == "Zugversuch"


def test_a_contributed_part_type_gets_the_general_table_without_being_named(db):
    """Where a version goes is the type's own declaration, so a plugin's part
    inherits the mechanism instead of a special case."""
    from mpa_corpus import statements

    conn = db.connect()
    content.register(content.ContentType(
        id="xl/sheet", parent=content.FILE, locator={"sheet": "string"},
        storage=content.ItemStorage(table="items", file_column="file_id",
                                    where="{alias}.type = ?",
                                    params=("xl/sheet",),
                                    step_column="step_key")))
    try:
        statements.put_reading(conn, "xl/sheet", 7, "abc", "Summe 12,40")
        row = conn.execute(
            "SELECT item_type, text FROM item_statements WHERE item_id = 7"
        ).fetchone()
        assert (row["item_type"], row["text"]) == ("xl/sheet", "Summe 12,40")
    finally:
        content.reset()
