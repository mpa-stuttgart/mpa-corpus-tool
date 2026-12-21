"""A blob is asked whether it is claimed (2026-12-18, `mpa_corpus.blob_refs`).

The index loop read every `files.storage_ref`, `file_renditions.blob_ref` and
`items.blob_ref` into one set each pass — 5.1 million rows every twenty
seconds on the house installation — to ask whether the keys it listed were
claimed. It asks per key now, by index, and only about keys it has not seen
claimed within `FORGET_S`.
"""
from __future__ import annotations

from mpa_corpus import blob_refs, plugins, scheduler, testing

MANIFEST = {
    "id": "reader", "contract": "1.0", "version": "2026-12-18.1",
    "presentation": {"file_types": [{"content_type": "application/pdf",
                                     "extensions": [".pdf"]}]},
}


class _Counting:
    """A connection that counts the statements that ask about blob keys."""

    def __init__(self, conn):
        self.conn, self.asked = conn, 0

    def execute(self, sql, params=()):
        if "storage_ref IN" in sql or "blob_ref IN" in sql:
            self.asked += 1
        return self.conn.execute(sql, params)

    def commit(self):
        self.conn.commit()


def _corpus(conn) -> None:
    """A file, a rendition of it and a crop, each claiming its own key."""
    conn.execute("INSERT INTO projects (id, name, created_at, updated_at)"
                 " VALUES (1, 'P', 'x', 'x')")
    conn.execute("INSERT INTO files (id, project_id, name, path_in_project,"
                 " content_type, storage_ref) VALUES (1, 1, 'a', 'a',"
                 " 'application/pdf', 'p/a.pdf')")
    conn.execute("INSERT INTO file_renditions (file_id, kind, file_version,"
                 " step_key, media_type, blob_ref, live, created_at) VALUES"
                 " (1, 'searchable', 1, 's', 'application/pdf',"
                 " 'derived/a.pdf', 1, 'x')")
    testing.seed_part(conn, 10, 1, ordinal=0, locator={"page_no": 1},
                      text="Seite")
    conn.execute("INSERT INTO items (id, file_id, type, blob_ref, created_at)"
                 " VALUES (11, 1, 'pdf/figure', 'crops/a.pdf', 'x')")
    conn.commit()


def test_each_kind_of_row_claims_its_key(db):
    conn = db.connect()
    _corpus(conn)
    keys = ["p/a.pdf", "derived/a.pdf", "crops/a.pdf", "p/new.pdf", ""]

    assert blob_refs.claimed(conn, keys) == {
        "p/a.pdf", "derived/a.pdf", "crops/a.pdf"}


def test_many_keys_are_asked_in_pieces(db, monkeypatch):
    conn = db.connect()
    _corpus(conn)
    monkeypatch.setattr(blob_refs, "PROBE", 2)
    keys = [f"p/{n}.pdf" for n in range(5)] + ["p/a.pdf", "crops/a.pdf"]

    assert blob_refs.claimed(conn, keys) == {"p/a.pdf", "crops/a.pdf"}


def test_a_claimed_key_is_not_asked_again_until_it_is_forgotten(db):
    conn = db.connect()
    _corpus(conn)
    now = [0.0]
    claims = blob_refs.Claims(forget_s=60, clock=lambda: now[0])
    counting = _Counting(conn)
    keys = ["p/a.pdf", "derived/a.pdf", "p/new.pdf"]

    assert claims.unclaimed(counting, keys) == ["p/new.pdf"]
    first = counting.asked
    assert claims.unclaimed(counting, keys) == ["p/new.pdf"]
    # Only the one key nobody claims is asked about again.
    assert counting.asked - first <= len(blob_refs.SOURCES)

    # A row that goes while its blob stays: found once the claim is forgotten.
    conn.execute("UPDATE files SET storage_ref = NULL WHERE id = 1")
    conn.commit()
    assert claims.unclaimed(counting, keys) == ["p/new.pdf"]
    now[0] = 61
    assert claims.unclaimed(counting, keys) == ["p/a.pdf", "p/new.pdf"]


def test_the_index_loop_takes_up_only_what_nobody_claims(db):
    from mpa_corpus import runtime

    conn = db.connect()
    _corpus(conn)
    plugins.enable(plugins.parse(MANIFEST))
    try:
        blobs = runtime.get_blobs()
        for key in ("p/a.pdf", "derived/a.pdf", "crops/a.pdf", "p/new.pdf",
                    "p/notes.txt"):
            blobs.put(key, b"%PDF-1.4 x")
        claims = blob_refs.Claims()

        assert scheduler._unindexed_keys(conn, blobs, claims) == ["p/new.pdf"]
        assert scheduler._unindexed_keys(conn, blobs) == ["p/new.pdf"]
    finally:
        plugins.reset()
