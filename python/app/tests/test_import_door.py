"""What may come in through the bulk-import door.

The question used to be spelled `.pdf`, in two places — the upload route and
the index thread that turns a stored blob into a file of the tree. So the
platform that ships an image plugin could not import an image into itself, and
anything that got past the first check would have sat in object storage
unclaimed by any `files` row: stored, paid for and invisible.

The question is now the one the corpus can actually answer: does anything here
READ this kind of file. The host still reads a PDF; a plugin reads whatever its
manifest claims.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mpa_corpus import plugins, storage

MANIFEST = {
    "id": "pics",
    "contract": "1.0",
    "version": "2026-08-23.1",
    "presentation": {
        "content_types": [{"id": "picture", "parent": "mpa/file",
                           "visual": "file"}],
        # A deployment with the two things a report corpus needs: something
        # that reads PDFs and something that reads pictures. Since 2026-08-24
        # the host reads NEITHER itself, so `application/pdf` is here for the
        # same reason `image/png` is — because a plugin claims it.
        "file_types": [{"content_type": "image/png", "extensions": [".png"]},
                       {"content_type": "application/pdf", "extensions": [".pdf"],
                        "subdivides": "mpa/page"}],
    },
    "analysis": {"nodes": [
        {"kind": "extract", "input_type": "mpa/file", "output_type": "picture",
         "outputs": ["out", "error"]}]},
}


@pytest.fixture()
def client(db):                                                  # noqa: F811
    from backend.api import app

    plugins.enable(plugins.parse(MANIFEST))
    with TestClient(app) as c:
        res = c.post("/api/auth/register",
                     json={"username": "admin", "password": "hunter2hunter2"})
        assert res.status_code == 200, res.text
        yield c
    plugins.reset()


def _put(client, relpath, body, group="Allgemein"):
    query = f"?group={group}" if group is not None else ""
    return client.put(f"/api/import/document/{relpath}{query}", content=body)


def test_a_report_still_comes_in(client):
    assert _put(client, "p/bericht.pdf", b"%PDF-1.4 x").status_code == 200


def test_a_file_comes_in_with_its_group(client):
    """There is no default group to catch it (2026-11-13): the door registers
    the file itself, its project in the group the import names, instead of
    leaving the blob to the index thread, which knows no groups."""
    from backend.data import connect

    assert _put(client, "p/bericht.pdf", b"%PDF-1.4 x").status_code == 200
    conn = connect()
    try:
        row = conn.execute(
            "SELECT g.name FROM files f JOIN projects p ON p.id = f.project_id"
            " JOIN access_groups g ON g.id = p.group_id"
            " WHERE f.storage_ref = ?", ("p/bericht.pdf",)).fetchone()
    finally:
        conn.close()
    assert row is not None and row["name"] == "Allgemein"


def test_a_file_without_a_known_group_is_refused(client):
    assert _put(client, "p/bericht.pdf", b"%PDF-1.4 x", group=None).status_code == 400
    assert _put(client, "p/bericht.pdf", b"%PDF-1.4 x",
                group="Nirgendwo").status_code == 404
    assert not storage.get("builtin").exists("p/bericht.pdf")


def test_a_file_type_a_plugin_claims_comes_in(client):
    """The platform ships an image plugin and could not import an image."""
    assert _put(client, "p/probe.png", b"\x89PNG\r\n\x1a\n").status_code == 200
    assert storage.get("builtin").exists("p/probe.png")


def test_a_file_type_nobody_reads_is_refused(client):
    """Not squeamishness about formats — a blob the index thread will never
    pick up is one nobody can ever see or delete through the interface."""
    res = _put(client, "p/notizen.docx", b"PK\x03\x04")
    assert res.status_code == 400
    assert "docx" in res.text or "officedocument" in res.text


def test_a_name_that_lies_about_being_a_pdf_is_still_refused(client):
    """This check was never about which formats are allowed. A file CALLING
    itself a PDF goes to the one reader that cannot cope with anything else."""
    res = _put(client, "p/bericht.pdf", b"\x89PNG\r\n\x1a\n")
    assert res.status_code == 400


def test_the_index_thread_picks_up_what_a_plugin_claims(db):
    """The second half of the same door. A blob that gets in and is then never
    turned into a file of the tree is worse than one that was refused."""
    from mpa_corpus import runtime, scheduler

    plugins.enable(plugins.parse(MANIFEST))
    try:
        blobs = runtime.get_blobs()
        blobs.put("p/bericht.pdf", b"%PDF-1.4 x")
        blobs.put("p/probe.png", b"\x89PNG\r\n\x1a\n")
        blobs.put("p/notizen.docx", b"PK\x03\x04")
        conn = db.connect()

        todo = scheduler._unindexed_keys(conn, blobs)

        assert sorted(todo) == ["p/bericht.pdf", "p/probe.png"]
    finally:
        plugins.reset()


def test_a_claimed_file_is_registered_without_being_read(db):
    """The host does not open it. It gets a project, a row, a size and a type —
    what it is DIVIDED INTO is decided by whoever claims it, in a pipeline."""
    from mpa_corpus.executors import ingest

    conn = db.connect()
    assert ingest.register_file(conn, "p/probe.png", b"\x89PNG\r\n\x1a\n") == "neu"
    conn.commit()

    row = conn.execute(
        "SELECT name, content_type, file_size, parts FROM files"
        " WHERE storage_ref = ?", ("p/probe.png",)).fetchone()
    assert (row["name"], row["content_type"]) == ("probe.png", "image/png")
    assert row["file_size"] == 8 and not row["parts"]
    # Idempotent by storage key, the same way the PDF path is by name.
    assert ingest.register_file(conn, "p/probe.png", b"x") == "bekannt"
