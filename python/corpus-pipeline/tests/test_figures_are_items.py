"""A crop is an item, and an item is not a table.

`mpa/figure` kept six tables of its own until 2026-08-24 — the rows, their
keyword index, the edges back to the passages that mention them, what a model
said about them, and two kinds of vector. None of that was a property of a
crop. It was a property of the crop being the only picture the platform had
ever had, and the cost was that every reader had to know which KIND of picture
it was holding before it could ask a question about it.

What is tested here is what the move had to preserve and what it had to fix:

  * a table is findable by its NUMBERS before a model has described it, and
    still findable afterwards — which `figures_fts`'s three columns did and one
    text column cannot, so there are two (`item_text.label`),
  * a detection RE-RUN over a page replaces the crops of that page and takes
    what was said about them with it, which is `items.make`'s first guarantee
    and used to be six statements in the executor,
  * a crop is grounded in the text of the PART it was cut from, read through
    that part's own type. Read through the CROP's type it found nothing where
    the tables were narrow and, where they are general, whatever item happened
    to share the number.
"""
from __future__ import annotations



from mpa_corpus import content, projection, retention, runner, testing, visuals, work
from mpa_corpus.testing import (create_pipeline, seed_document, seed_figure,
                                seed_page_text, seed_statement)


# --- what the maker knows -----------------------------------------------------

def test_a_table_is_findable_by_its_cells_before_anything_described_it(db):
    """`figures_fts` indexed caption, description and cell content as three
    columns. In one text column the caption disappears the moment a description
    is published — so there are two, and only one of them is projected."""
    conn = db.connect()
    p, by_id = create_pipeline(conn, advanced=True)
    pages = seed_document(conn, pages=1)
    seed_figure(conn, 1, pages[0], by_id["detect"]["step_key"],
                caption="Tabelle 3: Zugfestigkeit")

    [part] = projection.parts_of(conn, 1, testing.FIGURE)
    assert part["text"] == "", "nothing has described it yet"
    row = conn.execute(
        "SELECT label FROM item_text WHERE item_type = ? AND item_id = 1",
        (testing.FIGURE,)).fetchone()
    assert row["label"] == "Tabelle 3: Zugfestigkeit"
    assert _matches(conn, "Zugfestigkeit") == [1]

    # And the description arrives without taking the caption out of the index.
    seed_statement(conn, 1, by_id["describe"]["step_key"], "interpret",
                   "Ein Balkendiagramm der Bruchdehnung.")
    runner.run(conn, p, by_id["figure_store"], [1])
    assert _matches(conn, "Zugfestigkeit") == [1]
    assert _matches(conn, "Bruchdehnung") == [1]
    conn.close()


def test_the_projection_republishes_the_statement_and_not_the_label(db):
    """The projection step's pending set is "the projected value differs from
    the wanted one". Folding the caption into the same column would make that
    comparison never true again — the label is beside it, and untouched."""
    conn = db.connect()
    p, by_id = create_pipeline(conn, advanced=True)
    pages = seed_document(conn, pages=1)
    seed_figure(conn, 1, pages[0], by_id["detect"]["step_key"], caption="Bild 1")
    seed_statement(conn, 1, by_id["describe"]["step_key"], "interpret", "Erst")
    store = by_id["figure_store"]

    runner.run(conn, p, store, [1])
    assert work.pending_count(conn, p, store, active=True) == 0
    row = conn.execute(
        "SELECT text, label FROM item_text WHERE item_type = ? AND item_id = 1",
        (testing.FIGURE,)).fetchone()
    assert (row["text"], row["label"]) == ("Erst", "Bild 1")
    conn.close()


def _matches(conn, term: str) -> list[int]:
    return [int(r[0]) for r in conn.execute(
        "SELECT it.item_id FROM items_fts JOIN item_text it"
        " ON it.id = items_fts.rowid"
        " WHERE items_fts MATCH ? AND it.item_type = ?"
        " ORDER BY it.item_id", (term, testing.FIGURE))]


# --- the one door -------------------------------------------------------------

def test_a_second_detection_over_a_page_replaces_its_crops(db):
    """Guarantee 1 of `items.make`, which the detection used to keep by hand in
    six statements — the FTS delete, the reference edges, the statements, the
    vectors, the rows, the marker. What a step made for a parent before is gone
    with everything said about it, or the new set is not written."""
    conn = db.connect()
    p, by_id = create_pipeline(conn, advanced=True)
    pages = seed_document(conn, pages=1)
    detect = by_id["detect"]["step_key"]
    seed_figure(conn, 1, pages[0], detect, caption="Bild 1")
    seed_statement(conn, 1, by_id["describe"]["step_key"], "interpret", "Alt")

    from mpa_corpus import items
    made = items.make(
        conn, type_id=testing.FIGURE, file_id=1, file_version=1,
        step_key=detect, parent_id=pages[0],
        entries=[{"ordinal": 0, "label": "Bild 1 (neu)",
                  "locator": {"page_no": 1, "x0": 0.0, "y0": 0.0,
                              "x1": 10.0, "y1": 10.0}}])
    conn.commit()

    assert conn.execute(
        "SELECT COUNT(*) FROM items WHERE type = ?",
        (testing.FIGURE,)).fetchone()[0] == 1
    assert made != [1], "the crop that went is still there"
    # What was SAID about the crop that went, went with it. An id comes back —
    # SQLite hands the highest one out again — so a statement left behind is
    # the description the next crop inherits.
    assert conn.execute(
        "SELECT COUNT(*) FROM item_statements WHERE item_type = ?",
        (testing.FIGURE,)).fetchone()[0] == 0
    # And the projection is the NEW crop's alone — not two rows, and not the
    # old one's text with a new caption bolted on.
    rows = conn.execute(
        "SELECT item_id, text, label FROM item_text WHERE item_type = ?",
        (testing.FIGURE,)).fetchall()
    assert [(r["item_id"], r["text"], r["label"]) for r in rows] == \
        [(made[0], "", "Bild 1 (neu)")]
    conn.close()


def test_an_items_own_bytes_are_a_derived_blob_of_its_file(db):
    """The delete path collects an item's OWN bytes, whatever type it is. It
    read `figures.image_key`, so a delete took the report and left the bytes of
    anything else behind — nothing points at them and nothing will collect
    them.

    The crops no longer demonstrate this: a `pdf/figure` is DRAWN from the
    report on demand and holds no bytes at all (2026-08-24). What does is any
    item whose type says its picture is its own blob — a frame a plugin
    extracted, a page a converter rasterised once. So the test states the rule
    against such an item, which is what it was always about."""
    conn = db.connect()
    _, by_id = create_pipeline(conn, advanced=True)
    pages = seed_document(conn, pages=1)
    conn.execute(
        "INSERT INTO items (id, file_id, file_version, type, parent_id,"
        " ordinal, step_key, blob_ref, created_at)"
        " VALUES (7, 1, 1, ?, ?, 0, ?, '_frames/7.png', '2026-08-24')",
        (testing.FIGURE, pages[0], by_id["detect"]["step_key"]))
    conn.commit()

    assert "_frames/7.png" in retention.derived_blobs(conn, 1)
    conn.close()


# --- grounding ----------------------------------------------------------------

def test_a_crop_is_grounded_in_the_text_of_the_page_it_sits_on(db):
    """Through the PARENT's type. Asked under the crop's OWN type it read the
    page's text version under `mpa/figure` — and found nothing while the
    tables were narrow, or the row of whatever item shared the number once they
    were general."""
    conn = db.connect()
    p, by_id = create_pipeline(conn, advanced=True)
    pages = seed_document(conn, pages=1)
    seed_page_text(conn, pages[0], by_id["transcribe"]["step_key"],
                   "Bild 1 zeigt die Bruchfläche der Probe 3.")
    # A reading of the page under the CROP's type, at the crop's own id: what
    # the mistyped lookup used to find. Nothing may read it.
    seed_page_text(conn, 7, by_id["transcribe"]["step_key"],
                   "Ein anderer Text", type_id=testing.FIGURE)
    seed_figure(conn, 7, pages[0], by_id["detect"]["step_key"],
                caption="Bild 1: Bruchfläche")
    conn.commit()

    ctx = runner.Ctx(conn, p, by_id["describe"])
    [crop] = visuals.load(ctx, [7])
    assert crop.parent_type == content.PAGE and crop.parent_id == pages[0]
    assert "anderer Text" not in visuals.context_for(ctx, crop)
    assert "Bruchfläche der Probe 3" in visuals.context_for(ctx, crop)
    conn.close()


# --- the registry -------------------------------------------------------------

def test_a_crop_has_no_tables_and_no_word_of_its_own_left(db):
    """The two declarations that made `mpa/figure` a special case, gone: its
    items are in `items`, what is said about them in the general trio, and
    `step_results` carries its type id like anybody else's."""
    assert content.storage(testing.FIGURE).table == "items"
    derived = content.derived(testing.FIGURE)
    assert derived.statements == ("item_statements", "item_id")
    assert derived.vectors == ("item_vectors", "item_id")
    assert derived.visual_vectors == ("item_visual_vectors", "item_id")
    assert content.target_kind(testing.FIGURE) == testing.FIGURE


def test_a_described_type_is_retrievable_without_being_a_passage(db):
    """A picture hangs off something other than the file, so it is not a
    passage — and it IS reachable, through the picture entry point. The rule
    used to be `if type_id == FIGURE: return True`, which is true of the one
    picture type there was and false of the next one."""
    assert content.retrievable(testing.FIGURE) is True
    assert testing.FIGURE not in _passages()

    content.register(content.ContentType(
        id="cam/photo", parent=content.FILE, visual=content.VISUAL_FILE))
    try:
        assert content.retrievable("cam/photo") is True
    finally:
        content.reset()


def _passages() -> list[str]:
    return [t.id for t in content.all_types()
            if t.indexable and t.parent == content.FILE]
