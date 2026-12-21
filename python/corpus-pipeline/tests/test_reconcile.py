"""Noticing a changed file — and what that is allowed to cost.

Every test here is about a way the reconciliation loop could destroy work it
had no business destroying. The loop's whole job is to delete derived data at
the right moment, so being approximately right is not good enough: it is either
provably conservative or it quietly eats a night of GPU time.
"""
from __future__ import annotations

import pytest

from mpa_corpus import (content, projection, reconcile, retention, runtime,
                        storage, testing, tree)


def _pdf(pages: list[str]) -> bytes:
    """Bytes standing in for a report of these pages. The engine opens no file
    (2026-08-24): it only notices that the bytes changed, and the pages are
    divided by `testing.divide_into_pages`, as a claimant would."""
    return b"%PDF-1.7\n" + "\f".join(pages).encode() + b"\n%%EOF\n"


@pytest.fixture()
def corpus(db):
    """One report in the tree, its bytes in the built-in store, its pages
    divided — the state every test below starts from."""
    from mpa_corpus import testing

    blobs = runtime.get_blobs()
    storage.register(storage.BlobStorage(blobs))
    key = "p1/bericht.pdf"
    blobs.put(key, _pdf(["Zugversuch an Probe A", "Kerbschlagarbeit 42 J"]))

    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben A")
    file_id = tree.add_file(conn, project_id, "bericht.pdf", "application/pdf",
                            tree.BUILTIN_STORAGE, key, filename="bericht.pdf")
    testing.divide_into_pages(
        conn, file_id, ["Zugversuch an Probe A", "Kerbschlagarbeit 42 J"])
    conn.commit()
    return conn, file_id, key, blobs


def _row(conn, file_id):
    return conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()


def _pages(conn, file_id, version=None):
    """The published text of a file's pages, of one generation or of all."""
    sql = ("SELECT text FROM item_text WHERE file_id = ? AND item_type = ?")
    params: list = [file_id, content.PAGE]
    if version is not None:
        sql += " AND file_version = ?"
        params.append(version)
    return [r["text"] for r in conn.execute(sql + " ORDER BY ordinal", params)]


# --- rule 1: first sight records, it does not adopt --------------------------

def test_a_file_seen_for_the_first_time_is_recorded_and_not_re_derived(corpus):
    """The single most dangerous moment of this feature: switching it on. Every
    file in an existing corpus has no recorded revision, and adopting on that
    basis would drop the derived data of the entire corpus at once."""
    conn, file_id, _key, _blobs = corpus
    before = _pages(conn, file_id)

    outcome = reconcile.check(conn, _row(conn, file_id))

    assert outcome == reconcile.RECORDED
    row = _row(conn, file_id)
    assert row["content_version"] == 1          # nothing was adopted
    assert row["content_revision"]              # but the fact is now recorded
    assert row["content_checked_at"]
    assert row["content_changed_at"] is None
    assert _pages(conn, file_id) == before


def test_bytes_that_did_not_move_are_left_alone(corpus):
    conn, file_id, _key, _blobs = corpus
    reconcile.check(conn, _row(conn, file_id))

    outcome = reconcile.check(conn, _row(conn, file_id))

    assert outcome == reconcile.UNCHANGED
    assert _row(conn, file_id)["content_version"] == 1


def test_the_same_bytes_written_again_are_not_a_change(corpus):
    """A backup restored, a file re-uploaded unchanged, a share re-synced. The
    revision is content-derived precisely so this costs nothing."""
    conn, file_id, key, blobs = corpus
    reconcile.check(conn, _row(conn, file_id))
    blobs.put(key, blobs.read(key))

    assert reconcile.check(conn, _row(conn, file_id)) == reconcile.UNCHANGED


# --- the swap ----------------------------------------------------------------

def test_changed_bytes_begin_a_generation_and_the_old_one_stays_readable(corpus):
    """What adoption does, and what it stopped doing.

    It used to re-read the file inline — `ingest.reindex_document`, in the
    adopting transaction — so the base text was swapped in the same step the
    old one left. That worked because the engine could open a PDF, and the
    engine has stopped opening anything (2026-08-24): a file is divided by
    whoever claims its kind.

    For one stage the parts went at adoption instead, and the file stopped
    being findable until its claimant had divided the new bytes. That was not a
    decision either: `pages` was UNIQUE (doc_id, page_no) and two generations
    could not physically be in it. Since the pages became items they can, so
    adoption raises the version and touches nothing a reader is served — which
    is the plan's rule, and now it holds for the corpus's own reports and not
    only for what a plugin contributes."""
    conn, file_id, key, blobs = corpus
    reconcile.check(conn, _row(conn, file_id))
    blobs.put(key, _pdf(["Zugversuch an Probe B", "Kerbschlagarbeit 51 J",
                         "Nachtrag"]))

    outcome = reconcile.check(conn, _row(conn, file_id))

    assert outcome == reconcile.CHANGED
    row = _row(conn, file_id)
    assert row["content_version"] == 2
    assert row["content_changed_at"]
    # The old generation is still there, index included, until a successor
    # stands on its own — a corpus that goes blank the moment somebody touches
    # a share is a corpus that cannot be trusted to answer.
    assert _pages(conn, file_id, version=1) == ["Zugversuch an Probe A",
                                                "Kerbschlagarbeit 42 J"]
    hits = conn.execute("SELECT COUNT(*) FROM items_fts WHERE items_fts MATCH ?",
                        ("Probe",)).fetchone()[0]
    assert hits == 1


def test_the_derived_work_of_the_previous_generation_is_dropped(corpus):
    """What adoption costs, stated as a test. The descriptions and the vectors
    describe bytes that no longer exist; keeping them is not thrift, it is a
    corpus that answers about a document nobody can open."""
    conn, file_id, key, blobs = corpus
    page_id = conn.execute("SELECT id FROM items WHERE file_id = ? AND type = ?",
                           (file_id, content.PAGE)).fetchone()["id"]
    conn.execute("INSERT INTO item_statements (item_type, item_id, step_key,"
                 " role, text, created_at)"
                 " VALUES (?, ?, 'abc', 'read', 'transkribiert', '')",
                 (content.PAGE, page_id))
    conn.execute("INSERT INTO file_attributes (file_id, step_key, key, value)"
                 " VALUES (?, 'abc', 'customer', 'Musterwerk')", (file_id,))
    conn.execute("INSERT INTO step_results (step_key, target_kind, target_id,"
                 " outcome, created_at) VALUES ('abc', ?, ?, 'out', 'x')",
                 (content.PAGE, page_id))
    conn.commit()
    reconcile.check(conn, _row(conn, file_id))
    blobs.put(key, _pdf(["ganz anderer Inhalt"]))

    reconcile.check(conn, _row(conn, file_id))

    # What hangs off the FILE and carries no generation goes at adoption: it
    # cannot be held twice, and what it says is about bytes that are gone.
    assert conn.execute("SELECT COUNT(*) FROM file_attributes").fetchone()[0] == 0
    # What hangs off a PART stays with the part, until a successor generation
    # stands on its own and the sweep retires both. Three readings: the two the
    # divider gave the pages, and the transcription above.
    assert conn.execute("SELECT COUNT(*) FROM item_statements WHERE role = 'read'").fetchone()[0] == 3

    # And a sweep changes nothing while there is no successor: the claimant has
    # not divided the new bytes yet, so there is nothing to swap to.
    assert retention.sweep(conn)["waiting"] == 1
    assert conn.execute("SELECT COUNT(*) FROM item_statements WHERE role = 'read'").fetchone()[0] == 3

    from mpa_corpus import testing
    testing.divide_into_pages(conn, file_id, ["ganz anderer Inhalt"],
                              step_key="pdfpdfpd", file_version=2)
    projection.rebuild_file_text(conn, file_id, 2)
    conn.commit()
    retention.sweep(conn)

    assert conn.execute("SELECT COUNT(*) FROM item_statements WHERE role = 'read'").fetchone()[0] == 1
    # And the completion record with it. SQLite hands out rowids as max+1, so a
    # new page can inherit a deleted page's id — and a surviving result row
    # would report work as done that was never done on these bytes.
    assert conn.execute("SELECT COUNT(*) FROM step_results").fetchone()[0] == 0


def test_a_changed_file_that_cannot_be_read_keeps_the_generation_it_had(corpus):
    """Rule 3, back where it belongs.

    "Nothing old is dropped before the new bytes are proved readable" used to
    be implemented by the TRANSACTION: adoption dropped the old parts and then
    re-read the file, and a `fitz.open` that raised rolled the whole thing
    back. The proof was the engine opening a PDF, which is exactly what a host
    that does not read formats cannot do — so the guarantee was lost when the
    engine gave up reading.

    It is not proved any more, it is not NEEDED any more: nothing old is
    dropped at adoption at all. The old generation stands until a successor has
    projected, and a claimant that cannot read the new bytes produces no
    successor, so the sweep never comes."""
    conn, file_id, key, blobs = corpus
    reconcile.check(conn, _row(conn, file_id))
    before = _pages(conn, file_id)
    blobs.put(key, b"%PDF-1.7 abgeschnitten")

    reconcile.check(conn, _row(conn, file_id))

    assert _pages(conn, file_id) == before


# --- rule 2: unreachable is not gone -----------------------------------------

def test_a_provider_that_does_not_answer_changes_nothing(corpus):
    """A plugin restarting must not mark its entire share as missing."""
    conn, file_id, _key, _blobs = corpus
    reconcile.check(conn, _row(conn, file_id))

    class Down:
        id = tree.BUILTIN_STORAGE

        def accepts(self, *a, **kw):
            return None

        def head(self, ref):
            raise OSError("connection refused")

    storage.register(Down())

    outcome = reconcile.check(conn, _row(conn, file_id))

    assert outcome == reconcile.UNREACHABLE
    row = _row(conn, file_id)
    assert row["state"] == "ready" and row["content_version"] == 1


def test_a_file_the_holder_no_longer_has_is_marked_missing_not_deleted(corpus):
    conn, file_id, key, blobs = corpus
    original = blobs.read(key)
    reconcile.check(conn, _row(conn, file_id))
    blobs.delete(key)

    assert reconcile.check(conn, _row(conn, file_id)) == reconcile.MISSING
    row = _row(conn, file_id)
    assert row["state"] == "missing"
    # The row and its pages stay: a citation into this report still resolves to
    # something, and the file coming back must not cost a re-derivation.
    assert _pages(conn, file_id)
    assert row["content_version"] == 1

    blobs.put(key, original)
    assert reconcile.check(conn, _row(conn, file_id)) == reconcile.RETURNED
    assert _row(conn, file_id)["state"] == "ready"


def test_a_provider_that_cannot_name_a_revision_is_never_adopted(corpus):
    """No revision means no comparison, and no comparison must never be read as
    'changed' — the direction that deletes nothing."""
    conn, file_id, _key, _blobs = corpus

    class Silent:
        id = tree.BUILTIN_STORAGE

        def accepts(self, *a, **kw):
            return None

        def head(self, ref):
            return {"size": 12}

    storage.register(Silent())

    assert reconcile.check(conn, _row(conn, file_id)) == reconcile.UNSUPPORTED
    assert _row(conn, file_id)["content_version"] == 1


def test_a_folder_is_not_a_thing_to_reconcile(corpus):
    conn, file_id, _key, _blobs = corpus
    project_id = _row(conn, file_id)["project_id"]
    tree.add_folder(conn, project_id, "Anhang")
    conn.commit()

    assert [int(r["id"]) for r in reconcile.due(conn, 10)] == [file_id]


# --- retention: the deferred half --------------------------------------------

#: A part of a file that a PLUGIN made, which is what the generic `items` table
#: is for. Deliberately not `mpa/page`: a page of the engine's own is stored in
#: `pages` and carries a `pages` id, so writing one into `items` would model a
#: corpus the engine cannot produce — and its id would collide with a real
#: page's in the projection, which keys on (type, id).
_PART = "sheets/sheet"


@pytest.fixture(autouse=True)
def _part_type():
    """Register that type for the whole file: a part only counts towards a
    generation's projection when the registry knows it is a direct, indexable
    child of the file — which is exactly what a plugin's manifest declares."""
    content.register(content.ContentType(
        id=_PART, parent=content.FILE, name={"de": "Blatt", "en-US": "Sheet"},
        locator={"sheet": "string"}))
    try:
        yield
    finally:
        content.reset()


def _sheet(conn, file_id, version, text, ordinal=0):
    cur = conn.execute(
        "INSERT INTO items (file_id, file_version, type, ordinal)"
        " VALUES (?,?,?,?)", (file_id, version, _PART, ordinal))
    item_id = int(cur.lastrowid)
    projection.put_item_text(conn, _PART, item_id, file_id, text,
                             ordinal=ordinal, file_version=version)
    conn.execute("INSERT INTO step_results (step_key, target_kind, target_id,"
                 " outcome, created_at) VALUES ('k', ?, ?, 'out', 'x')",
                 (_PART, item_id))
    return item_id


def test_the_previous_generation_survives_until_the_new_one_is_projected(corpus):
    """The plan's rule, exactly: the swap drops the old generation when the new
    one COMPLETES, not when it starts. Until then the old text is still
    readable and still citable."""
    conn, file_id, _key, _blobs = corpus
    old_item = _sheet(conn, file_id, 1, "alter Absatz")
    projection.rebuild_file_text(conn, file_id, 1)
    conn.execute("UPDATE files SET content_version = 2 WHERE id = ?", (file_id,))
    conn.commit()

    # Generation 2 has begun and has derived nothing yet.
    report = retention.sweep(conn)
    assert report["waiting"] == 1 and report["files"] == 0
    # `in`, not `==`: the fixture's ingest divides the report into pages, so
    # the assembled text of generation 1 is those plus this.
    assert "alter Absatz" in projection.file_text(conn, file_id, 1)

    # Generation 2 finishes projecting; now the old one goes.
    _sheet(conn, file_id, 2, "neuer Absatz")
    projection.rebuild_file_text(conn, file_id, 2)
    report = retention.sweep(conn)

    # Three `items` rows go — the sheet and the report's two pages, which are
    # items like everything else since 2026-08-24 — and their projection with
    # them.
    assert report["files"] == 1 and report["items"] == 3 and report["parts"] == 3
    assert projection.file_text(conn, file_id, 1) == ""
    assert projection.file_text(conn, file_id, 2) == "neuer Absatz"
    assert conn.execute("SELECT COUNT(*) FROM items WHERE id = ?",
                        (old_item,)).fetchone()[0] == 0
    # Its completion record goes with it, for the id-reuse reason.
    assert conn.execute("SELECT COUNT(*) FROM step_results WHERE target_id = ?",
                        (old_item,)).fetchone()[0] == 0


def test_the_index_stays_consistent_when_a_generation_is_retired(corpus):
    """FTS5 external content: a row has to leave the index under the text it was
    indexed with. Getting this wrong reports 'database disk image is malformed'
    on some later search, nowhere near the cause."""
    conn, file_id, _key, _blobs = corpus
    _sheet(conn, file_id, 1, "Streckgrenze gemessen")
    projection.rebuild_file_text(conn, file_id, 1)
    conn.execute("UPDATE files SET content_version = 2 WHERE id = ?", (file_id,))
    _sheet(conn, file_id, 2, "Streckgrenze neu gemessen")
    projection.rebuild_file_text(conn, file_id, 2)
    conn.commit()

    retention.sweep(conn)
    conn.execute("INSERT INTO items_fts (items_fts) VALUES ('integrity-check')")

    hits = [r[0] for r in conn.execute(
        "SELECT text FROM item_text WHERE id IN (SELECT rowid FROM items_fts"
        " WHERE items_fts MATCH ?)", ("Streckgrenze",))]
    assert hits == ["Streckgrenze neu gemessen"]


def test_a_file_that_changes_fifty_times_costs_one_generation(corpus):
    """The point of the whole stage, at scale."""
    conn, file_id, _key, _blobs = corpus
    for version in range(1, 51):
        conn.execute("UPDATE files SET content_version = ? WHERE id = ?",
                     (version, file_id))
        _sheet(conn, file_id, version, f"Fassung {version}")
        projection.rebuild_file_text(conn, file_id, version)
        retention.sweep(conn)
    conn.commit()

    assert conn.execute("SELECT COUNT(*) FROM items WHERE file_id = ?",
                        (file_id,)).fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM file_text WHERE file_id = ?",
                        (file_id,)).fetchone()[0] == 1
    assert projection.file_text(conn, file_id, 50) == "Fassung 50"


# --- the delete path, which is retention with no successor --------------------

def _items_under_the_page(conn, file_id, page_id):
    """A figure with its text, a layout block and an evidence unit, all under
    the page; their ids."""
    fig = conn.execute(
        "INSERT INTO items (file_id, file_version, type, parent_id, ordinal,"
        " locator, step_key, blob_ref, meta_json) VALUES (?, 1, ?, ?, 0,"
        " '{\"page_no\": 1}', 'abc', 'fig/1.png',"
        " '{\"kind\": \"figure\", \"caption\": \"Bild 1\"}')",
        (file_id, testing.FIGURE, page_id))
    figure_id = int(fig.lastrowid)
    projection.put_item_text(conn, testing.FIGURE, figure_id, file_id,
                             "Ein Diagramm", ordinal=0,
                             locator={"page_no": 1}, label="Bild 1")
    # A layout block: an item under the page, not indexable. `page_blocks`
    # until 2026-08-25 — it is here because a purge that forgets it leaves
    # rows pointing at a page id that comes back.
    block = conn.execute(
        "INSERT INTO items (file_id, file_version, type, parent_id, ordinal,"
        " locator, step_key) VALUES (?, 1, ?, ?, 0,"
        " '{\"page_no\": 1, \"kind\": \"text\"}', 'abc')",
        (file_id, testing.BLOCK, page_id))
    block_id = int(block.lastrowid)
    # An evidence unit: an item under the page it begins on, not indexable —
    # `evidence_units` until 2026-08-25, and here for the same reason the block
    # is.
    unit = conn.execute(
        "INSERT INTO items (file_id, file_version, type, parent_id, ordinal,"
        " step_key) VALUES (?, 1, ?, ?, 0, 'abc')",
        (file_id, content.EVIDENCE, page_id))
    unit_id = int(unit.lastrowid)
    return figure_id, block_id, unit_id


def _file_rows(file_id, page_id):
    """Rows derived from the file and its page, by table."""
    return {
        "item_statements": (
            "INSERT INTO item_statements (item_type, item_id, step_key, role,"
            " text, created_at) VALUES (?, ?, 'abc', 'read', 't', '')",
            (content.PAGE, page_id)),

        "file_renditions": ("INSERT INTO file_renditions (file_id, file_version,"
                            " kind, step_key, media_type, blob_ref)"
                            " VALUES (?, 1, 'searchable', 'abc',"
                            " 'application/pdf', '_ocr/bericht.pdf')",
                            (file_id,)),
        "file_attributes": ("INSERT INTO file_attributes (file_id, step_key,"
                            " key, value) VALUES (?, 'abc', 'material', 'Al')",
                            (file_id,)),
        "doc_graphs": ("INSERT INTO doc_graphs (file_id, step_key)"
                       " VALUES (?, 'abc')", (file_id,)),
        "doc_evidence_vectors": ("INSERT INTO doc_evidence_vectors (file_id,"
                                 " step_key) VALUES (?, 'abc')", (file_id,)),
        "doc_sections": ("INSERT INTO doc_sections (file_id, step_key, level,"
                         " title, seq) VALUES (?, 'abc', 1, 'Einleitung', 0)",
                         (file_id,)),
    }


def _item_rows(figure_id, block_id, unit_id):
    """Rows derived from the items under the page, by table."""
    return {
        # The trailing space is how this table appears twice: the reading of a
        # page in `_file_rows` and a figure's interpretation here. `table.strip()`
        # in the test takes it off again.
        "item_statements ": ("INSERT INTO item_statements (item_type, item_id,"
                             " step_key, role, text, created_at)"
                             " VALUES (?, ?, 'abc', 'interpret', 'd', 'x')",
                             (testing.FIGURE, figure_id)),
        "item_vectors": ("INSERT INTO item_vectors (item_type, item_id,"
                         " step_key, dim, vector, embedded_at)"
                         " VALUES (?, ?, 'abc', 1, x'00', 'x')",
                         (testing.FIGURE, figure_id)),
        "item_visual_vectors": ("INSERT INTO item_visual_vectors (item_type,"
                                " item_id, step_key, dim, vector, embedded_at)"
                                " VALUES (?, ?, 'abc', 1, x'00', 'x')",
                                (testing.FIGURE, figure_id)),
        "item_links": ("INSERT INTO item_links (step_key, from_type, from_id,"
                       " to_type, to_id, kind) VALUES ('abc', ?, ?, ?, ?,"
                       " 'refers_to')",
                       (testing.BLOCK, block_id, testing.BLOCK, block_id)),
        # The block membership of a unit: a link, cleaned at both ends like
        # every other. It was `evidence_unit_blocks`, a table for the one kind
        # of membership the platform had.
        "item_links ": ("INSERT INTO item_links (step_key, from_type, from_id,"
                        " to_type, to_id, kind) VALUES ('abc', ?, ?, ?, ?,"
                        " 'member_of')",
                        (testing.BLOCK, block_id, content.EVIDENCE, unit_id)),
        "item_vectors ": ("INSERT INTO item_vectors (item_type, item_id,"
                          " step_key, dim, vector, embedded_at)"
                          " VALUES (?, ?, 'abc', 1, x'00', 'x')",
                          (content.EVIDENCE, unit_id)),
        "step_results": ("INSERT INTO step_results (step_key, target_kind,"
                         " target_id, outcome, created_at)"
                         " VALUES ('abc', ?, ?, 'out', 'x')",
                         (testing.FIGURE, figure_id)),
    }


def test_purging_a_file_leaves_none_of_its_derived_rows_behind(corpus):
    """`purge` and the swap are the same question — "everything derived from
    these bytes" — so they are the same code. This is the list, spelled out:
    before retention gathered them, eleven of these tables were missed by the
    delete path and left rows pointing at a file that no longer existed."""
    conn, file_id, _key, _blobs = corpus
    page_id = int(conn.execute(
        "SELECT id FROM items WHERE file_id = ? AND type = ?",
        (file_id, content.PAGE)).fetchone()["id"])
    figure_id, block_id, unit_id = _items_under_the_page(conn, file_id, page_id)
    rows = {**_file_rows(file_id, page_id),
            **_item_rows(figure_id, block_id, unit_id)}
    for sql, params in rows.values():
        conn.execute(sql, params)
    _sheet(conn, file_id, 1, "ein Absatz")
    projection.rebuild_file_text(conn, file_id, 1)
    conn.commit()

    keys = retention.purge(conn, file_id)

    assert "fig/1.png" in keys
    left = {table.strip(): conn.execute(
        f"SELECT COUNT(*) FROM {table.strip()}").fetchone()[0]
        for table in (*rows, "items", "item_text", "file_text")}
    assert left == {table: 0 for table in left}
    conn.execute("INSERT INTO items_fts (items_fts) VALUES ('integrity-check')")


def _vectored(conn, file_id, item_type, n=1):
    """`n` items of `item_type` with a statement and a vector each."""
    ids = []
    for ordinal in range(n):
        item_id = int(conn.execute(
            "INSERT INTO items (file_id, file_version, type, ordinal)"
            " VALUES (?, 1, ?, ?)", (file_id, item_type, ordinal)).lastrowid)
        conn.execute("INSERT INTO item_statements (item_type, item_id,"
                     " step_key, role, text, created_at)"
                     " VALUES (?, ?, 'abc', 'read', 't', 'x')",
                     (item_type, item_id))
        conn.execute("INSERT INTO item_vectors (item_type, item_id, step_key,"
                     " dim, vector, embedded_at) VALUES (?, ?, 'abc', 1,"
                     " x'00', 'x')", (item_type, item_id))
        ids.append(item_id)
    return ids


def _count(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_a_purge_takes_the_rows_of_a_type_it_does_not_know(corpus):
    """2026-12-19: a purge run while a plugin's types were not registered
    skipped their statements and vectors — 1,136,278 and 566,658 rows left
    under ids that come back. Every type keeps them in the general tables."""
    conn, file_id, _key, _blobs = corpus
    _vectored(conn, file_id, "office/section", n=3)
    conn.commit()
    assert not content.known("office/section")

    retention.purge(conn, file_id)

    assert _count(conn, "item_statements") == 0
    assert _count(conn, "item_vectors") == 0


def test_a_file_of_many_items_is_purged(corpus, monkeypatch):
    """One PDF of 35,288 items could not be purged at all: every id went into
    one statement, twice, past the 65,535 parameters Postgres takes. Here the
    chunk is made small instead of the file large."""
    from mpa_corpus import links
    monkeypatch.setattr(links, "DROP_CHUNK", 3)
    conn, file_id, _key, _blobs = corpus
    ids = _vectored(conn, file_id, _PART, n=8)
    for a, b in zip(ids, ids[1:]):
        conn.execute("INSERT INTO item_links (step_key, from_type, from_id,"
                     " to_type, to_id, kind) VALUES ('abc', ?, ?, ?, ?,"
                     " 'refers_to')", (_PART, a, _PART, b))
    conn.commit()
    retention.purge(conn, file_id)
    assert _count(conn, "item_links") == 0
    assert _count(conn, "item_vectors") == 0


def test_rows_whose_item_is_gone_are_found_and_taken(corpus):
    """Whatever left them, rows about items that no longer exist are reached
    by nothing else (`retention.orphans`, `tools/drop_orphaned_rows.py`)."""
    conn, file_id, _key, _blobs = corpus
    kept, gone = _vectored(conn, file_id, _PART, n=2)
    conn.execute("INSERT INTO step_results (step_key, target_kind, target_id,"
                 " outcome, created_at) VALUES ('abc', ?, ?, 'out', 'x')",
                 (_PART, gone))
    # A step result about the FILE stays: the file is there.
    conn.execute("INSERT INTO step_results (step_key, target_kind, target_id,"
                 " outcome, created_at) VALUES ('abc', ?, ?, 'out', 'x')",
                 (content.FILE, file_id))
    conn.execute("DELETE FROM items WHERE id = ?", (gone,))
    conn.commit()

    counted = retention.orphans(conn)
    assert counted == {"item_statements": 1, "item_vectors": 1,
                       "item_visual_vectors": 0, "step_results": 1}
    assert _count(conn, "item_vectors") == 2           # counting deletes nothing

    taken = retention.orphans(conn, apply=True, batch=1)
    assert taken == counted
    assert retention.orphans(conn) == {t: 0 for t in counted}
    assert conn.execute("SELECT item_id FROM item_vectors").fetchone()[0] == kept
    assert _count(conn, "step_results") >= 1
