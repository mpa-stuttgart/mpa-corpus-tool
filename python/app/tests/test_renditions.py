"""A whole file, derived — the searchable variant of a scan, a preview.

The platform already had exactly one of these and could not say so. `doc_ocr`
held what each OCR step made, `files.ocr_relpath` held which of them the reader
is served, and a route called `/api/pdf` knew to look. All three spell one
concept for one format, and nothing a plugin produced could join them: a
spreadsheet plugin with a perfectly good PDF preview had nowhere to put it.

All three are gone. The last of them was the route, and it went when the runs
view stopped linking a failed item by filename — `GET /api/content/{id}` with
`?rendition=…` is the one door, for a browser and a plugin alike.
"""
from __future__ import annotations

from tests.support_groups import in_first_group

import pytest
from fastapi.testclient import TestClient

from mpa_corpus import plugins, renditions, runtime, tree

SCAN = b"%PDF-1.4 scan"
SEARCHABLE = b"%PDF-1.4 searchable"

MANIFEST = {
    "id": "sheets", "contract": "1.0", "version": "1",
    "presentation": {"content_types": [{"id": "sheet", "parent": "mpa/file"}]},
    "analysis": {"nodes": [
        {"kind": "preview", "input_type": "mpa/file", "outputs": ["out", "error"],
         "renditions": ["preview"]},
        {"kind": "quiet", "input_type": "mpa/file", "outputs": ["out", "error"]},
    ]},
}


@pytest.fixture()
def scanned(db):                                                 # noqa: F811
    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben A")
    in_first_group(conn, project_id)
    file_id = tree.add_file(conn, project_id, "bericht.pdf", "application/pdf",
                            tree.BUILTIN_STORAGE, "p1/bericht.pdf",
                            filename="bericht.pdf")
    conn.commit()
    blobs = runtime.get_blobs()
    blobs.put("p1/bericht.pdf", SCAN)
    return conn, file_id, blobs


@pytest.fixture(autouse=True)
def _clean():
    yield
    plugins.reset()


# --- the record ---------------------------------------------------------------

def test_only_one_rendition_of_a_kind_is_the_served_one(scanned):
    """Two pipelines may both OCR a scan. Each keeps its own variant under its
    own step key, and exactly one is what a reader gets — the rule
    `files.ocr_relpath` carried and could only carry for OCR."""
    conn, file_id, _blobs = scanned
    common = dict(file_id=file_id, file_version=1, kind=renditions.SEARCHABLE,
                  media_type="application/pdf")

    renditions.put(conn, step_key="aaaa", blob_ref="_ocr/a", live=True, **common)
    renditions.put(conn, step_key="bbbb", blob_ref="_ocr/b", live=False, **common)

    assert renditions.live(conn, file_id, renditions.SEARCHABLE)["blob_ref"] == "_ocr/a"

    # The second pipeline becomes the active one.
    renditions.put(conn, step_key="bbbb", blob_ref="_ocr/b", live=True, **common)

    assert renditions.live(conn, file_id, renditions.SEARCHABLE)["blob_ref"] == "_ocr/b"
    served = [r for r in renditions.of_file(conn, file_id) if r["live"]]
    assert len(served) == 1


def test_a_rendition_of_replaced_bytes_is_never_served(scanned):
    """A searchable copy of a report that has since been replaced is the exact
    thing a reader must not be handed — quietly, because it reads like a
    report."""
    conn, file_id, _blobs = scanned
    renditions.put(conn, file_id=file_id, file_version=1,
                   kind=renditions.SEARCHABLE, step_key="aaaa",
                   media_type="application/pdf", blob_ref="_ocr/old", live=True)
    conn.execute("UPDATE files SET content_version = 2 WHERE id = ?", (file_id,))

    assert renditions.live(conn, file_id, renditions.SEARCHABLE) is None
    # ...and pinned to the generation it belongs to, it is still findable.
    assert renditions.live(conn, file_id, renditions.SEARCHABLE,
                           file_version=1)["blob_ref"] == "_ocr/old"


def test_renditions_of_older_bytes_are_swept(scanned):
    from mpa_corpus import retention

    conn, file_id, _blobs = scanned
    renditions.put(conn, file_id=file_id, file_version=1,
                   kind=renditions.SEARCHABLE, step_key="aaaa",
                   media_type="application/pdf", blob_ref="_ocr/old", live=True)
    renditions.put(conn, file_id=file_id, file_version=2,
                   kind=renditions.SEARCHABLE, step_key="aaaa",
                   media_type="application/pdf", blob_ref="_ocr/new", live=True)

    assert "_ocr/old" in retention.derived_blobs(conn, file_id)
    retention.drop_generations(conn, file_id, below=2)

    kept = renditions.of_file(conn, file_id)
    assert [r["blob_ref"] for r in kept] == ["_ocr/new"]


# --- the door out -------------------------------------------------------------

@pytest.fixture()
def client(db):                                                  # noqa: F811
    from backend.api import app

    with TestClient(app) as c:
        res = c.post("/api/auth/register",
                     json={"username": "admin", "password": "hunter2hunter2"})
        assert res.status_code == 200, res.text
        yield c


def test_a_plugin_hands_the_host_bytes_and_gets_a_key(client, scanned, monkeypatch):
    """Bytes never travel in a run payload in either direction, so a plugin
    that has made a variant needs somewhere to put it — and somewhere has to be
    the host: its blob store, its sweep, its decision about what a confidential
    corpus may hold."""
    _conn, file_id, blobs = scanned
    monkeypatch.setattr("backend.services.corpus.plugins.plugin_for_secret",
                        lambda secret: "sheets" if secret == "s3cret" else None)

    res = client.put(f"/api/content/{file_id}/rendition/preview",
                     content=b"%PDF preview",
                     headers={"X-Plugin-Secret": "s3cret",
                              "Content-Type": "application/pdf"})

    assert res.status_code == 200, res.text
    key = res.json()["blob_ref"]
    # Keyed by WHO made it, so two plugins deriving the same thing from the
    # same file do not overwrite each other.
    assert key.startswith("_rendition/sheets/preview/")
    assert blobs.read(key) == b"%PDF preview"


def test_a_signed_in_user_may_not_write_through_that_door(client, scanned):
    _conn, file_id, _blobs = scanned

    res = client.put(f"/api/content/{file_id}/rendition/preview",
                     content=b"anything")

    assert res.status_code == 403


def test_a_kind_that_would_escape_the_store_is_refused(client, scanned, monkeypatch):
    """The kind becomes part of a storage key, so one with a slash in it would
    put bytes wherever the plugin liked."""
    _conn, file_id, _blobs = scanned
    monkeypatch.setattr("backend.services.corpus.plugins.plugin_for_secret",
                        lambda secret: "sheets")

    res = client.put(f"/api/content/{file_id}/rendition/..%2Fescape",
                     content=b"x", headers={"X-Plugin-Secret": "s3cret"})

    assert res.status_code in (400, 404)


# --- what the host will and will not record -----------------------------------

def test_a_step_that_did_not_declare_a_rendition_may_not_write_one(db):  # noqa: F811
    """A step that publishes has to SAY so, or the canvas cannot show where
    bytes a reader is served come from."""
    from mpa_corpus import nodes

    plugins.enable(plugins.parse(MANIFEST))
    assert nodes.writes_rendition(nodes.get("sheets:preview")) is True
    assert nodes.writes_rendition(nodes.get("sheets:quiet")) is False


# --- the door back in ---------------------------------------------------------

def test_the_one_door_serves_a_rendition_when_asked(client, scanned):
    """A viewer wants the searchable copy, not the scan — and it must not need
    a second door to get it. The decision about who may read a confidential
    corpus is the same decision whichever form of the bytes is asked for."""
    conn, file_id, blobs = scanned
    blobs.put("_ocr/live", SEARCHABLE)
    renditions.put(conn, file_id=file_id, file_version=1,
                   kind=renditions.SEARCHABLE, step_key="aaaa",
                   media_type="application/pdf", blob_ref="_ocr/live", live=True)
    conn.commit()

    res = client.get(f"/api/content/{file_id}?rendition=searchable")

    assert res.status_code == 200, res.text
    assert res.content == SEARCHABLE
    assert res.headers["X-Content-Rendition"] == "searchable"

    # ...and the untouched original is what the same door answers when nobody
    # asks for a form — which is what a download and an open-in-new-tab want.
    plain = client.get(f"/api/content/{file_id}")
    assert plain.status_code == 200 and plain.content == SCAN


def test_a_rendition_nobody_made_is_answered_with_the_file_and_says_so(client, scanned):
    """A scan nobody has OCR'd yet still shows, unsearchable, rather than
    404ing in a viewer. What must not happen is the viewer believing it got the
    searchable copy: it would offer a search that finds nothing, and a person
    reads that as an empty corpus rather than as one unread file."""
    _conn, file_id, _blobs = scanned

    res = client.get(f"/api/content/{file_id}?rendition=searchable")

    assert res.status_code == 200, res.text
    assert res.content == SCAN
    assert res.headers["X-Content-Rendition"] == "original"


def test_a_rendition_of_replaced_bytes_is_not_served_through_the_door(client, scanned):
    """The generation clause of `renditions.live`, reached through the route:
    the searchable copy of what the file USED to be is not this file."""
    conn, file_id, blobs = scanned
    blobs.put("_ocr/old", SEARCHABLE)
    renditions.put(conn, file_id=file_id, file_version=1,
                   kind=renditions.SEARCHABLE, step_key="aaaa",
                   media_type="application/pdf", blob_ref="_ocr/old", live=True)
    conn.execute("UPDATE files SET content_version = 2 WHERE id = ?", (file_id,))
    blobs.put("p1/bericht.pdf", b"%PDF-1.4 rescan")
    conn.commit()

    res = client.get(f"/api/content/{file_id}?rendition=searchable")

    assert res.content == b"%PDF-1.4 rescan"
    assert res.headers["X-Content-Rendition"] == "original"


def test_a_kind_that_would_escape_the_store_is_refused_on_the_way_out(client, scanned):
    """The same constraint as the way in, for the same reason: a kind is a bare
    word, and one with a slash in it is a question about somebody else's key."""
    _conn, file_id, _blobs = scanned

    res = client.get(f"/api/content/{file_id}?rendition=../escape")

    assert res.status_code == 400
