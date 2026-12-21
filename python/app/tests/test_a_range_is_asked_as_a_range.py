"""A range request is asked of the store as a range.

The content route served every range by streaming the object from byte 0 and
skipping to the offset. A viewer reads a large report in dozens of ranges, some
at once, so a 118 MB scan meant dozens of full reads side by side — and the
store behind the live system was killed for its memory mid-body while a
citation opened (2026-09-26, rustfs OOMKilled; the reader said "Dokument wird
geladen …" forever). The built-in stores now seek.
"""
from __future__ import annotations

from tests.support_groups import in_first_group

import pytest
from fastapi.testclient import TestClient

from mpa_corpus import storage, tree

BODY = bytes(range(256)) * 64          # 16 KiB


@pytest.fixture()
def stored(db):                                                  # noqa: F811
    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben A")
    in_first_group(conn, project_id)
    file_id = tree.add_file(conn, project_id, "gross.pdf", "application/pdf",
                            tree.BUILTIN_STORAGE, "p1/gross.pdf",
                            file_size=len(BODY))
    conn.commit()
    storage.get("builtin").put("p1/gross.pdf", BODY)
    return file_id


def test_a_range_never_reads_from_the_start(stored, db, monkeypatch, sign_in):
    from backend.api import app
    from backend.data.store.blobs.local import LocalBlobStore

    def whole(*_a, **_k):
        raise AssertionError("a range was served by reading the whole object")
    monkeypatch.setattr(LocalBlobStore, "stream", whole)
    with TestClient(app) as client:
        sign_in(client)
        res = client.get(f"/api/content/{stored}",
                         headers={"Range": "bytes=15000-15099"})
        assert res.status_code == 206
        assert res.content == BODY[15000:15100]
        tail = client.get(f"/api/content/{stored}",
                          headers={"Range": "bytes=16000-"})
        assert tail.content == BODY[16000:]


def test_the_local_store_seeks_in_chunks(tmp_path):
    from backend.data.store.blobs.local import LocalBlobStore

    store = LocalBlobStore(tmp_path)
    store.put("k", BODY)
    parts = list(store.stream_range("k", 1000, 5000, chunk=1024))
    assert b"".join(parts) == BODY[1000:6000]
    assert max(len(p) for p in parts) <= 1024
    assert b"".join(store.stream_range("k", len(BODY) - 10, 100)) == BODY[-10:]


def test_the_s3_store_sends_the_range_on():
    from backend.data.store.blobs.s3 import S3BlobStore

    seen = {}

    class Body:
        def iter_chunks(self, chunk_size):
            yield b"xyz"

        def close(self):
            seen["closed"] = True

    class Client:
        def get_object(self, **kw):
            seen.update(kw)
            return {"Body": Body()}

    store = S3BlobStore.__new__(S3BlobStore)
    store._s3 = Client()
    store.bucket = "b"
    assert b"".join(store.stream_range("p1/gross.pdf", 100, 50)) == b"xyz"
    assert seen["Range"] == "bytes=100-149"
    assert seen["closed"] is True


def test_a_provider_that_cannot_seek_is_still_served(stored, db, monkeypatch, sign_in):
    """No `stream_range` on the store: the old read-past, correct if costly."""
    from backend.api import app
    from backend.data.store.blobs.local import LocalBlobStore

    monkeypatch.delattr(LocalBlobStore, "stream_range")
    with TestClient(app) as client:
        sign_in(client)
        res = client.get(f"/api/content/{stored}",
                         headers={"Range": "bytes=15000-15099"})
    assert res.content == BODY[15000:15100]
