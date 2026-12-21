"""The one way to a byte.

Every reader of a file's content comes through here — the browser, a plugin
doing analysis, a plugin delegating to another. So this is the single place
where what may be served is decided, and the tests are about what a caller
gets and what is refused: the generation asked for, the slice asked for, a name
that survives the header it travels in.

WHO is asking stopped being one of those questions on 2026-09-01. Signing in
buys a person their own chats, and a reader who has not signed in is still a
reader; the write door next to this one (`test_renditions`) is still plugins
only, and that is where identity is proved by value.
"""
from __future__ import annotations

from tests.support_groups import in_first_group

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from mpa_corpus import storage, tree

BODY = b"%PDF-1.4 " + bytes(range(256)) * 8      # 2057 bytes, easy to slice


@pytest.fixture()
def stored(db):                                                  # noqa: F811
    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben A")
    in_first_group(conn, project_id)
    file_id = tree.add_file(conn, project_id, "bericht.pdf", "application/pdf",
                            tree.BUILTIN_STORAGE, "p1/bericht.pdf",
                            file_size=len(BODY))
    conn.commit()
    storage.get("builtin").put("p1/bericht.pdf", BODY)
    return conn, file_id


@pytest.fixture()
def client(db):                                                  # noqa: F811
    from backend.api import app

    with TestClient(app) as c:
        res = c.post("/api/auth/register",
                     json={"username": "admin", "password": "hunter2hunter2"})
        assert res.status_code == 200, res.text
        yield c


def test_a_signed_in_reader_gets_the_file(stored, client):
    _, file_id = stored
    res = client.get(f"/api/content/{file_id}")
    assert res.status_code == 200
    assert res.content == BODY
    assert res.headers["accept-ranges"] == "bytes"
    assert res.headers["content-type"].startswith("application/pdf")


def test_a_signed_out_reader_gets_nothing(stored, db):            # noqa: F811
    """Open until 2026-10-14, when who may read a project became a property of
    a person: without one, the gate answers before the door is asked."""
    from backend.api import app

    with TestClient(app) as c:
        res = c.get(f"/api/content/{stored[1]}")
        assert res.status_code == 401


def test_a_plugin_reads_through_the_same_door(stored, db, monkeypatch):  # noqa: F811
    """A plugin holding its secret reads what a browser reads — one door, one
    answer. What the secret still buys is the WRITE door beside it, where a
    plugin says who it is by value and a signed-in person is refused
    (test_renditions)."""
    from backend.api import app
    from backend.services.corpus import plugins as host_plugins

    monkeypatch.setenv("MPA_PLUGINS", "sheets=http://sheets:8080")
    monkeypatch.setenv("MPA_PLUGIN_SECRETS", "sheets=s3cret")
    host_plugins.set_transport(None)
    try:
        with TestClient(app) as c:
            ok = c.get(f"/api/content/{stored[1]}",
                       headers={"X-Plugin-Secret": "s3cret"})
            assert ok.status_code == 200 and ok.content == BODY
    finally:
        host_plugins.set_transport(None)


def test_a_ranged_read_gets_exactly_its_slice(stored, client):
    """Part of the contract, not an optimisation: a page-level executor must be
    able to ask for its own slice of a 1.5 GB report."""
    _, file_id = stored
    res = client.get(f"/api/content/{file_id}",
                     headers={"Range": "bytes=100-199"})
    assert res.status_code == 206
    assert res.content == BODY[100:200]
    assert res.headers["content-range"] == f"bytes 100-199/{len(BODY)}"
    assert res.headers["content-length"] == "100"


def test_an_open_ended_range_runs_to_the_end(stored, client):
    _, file_id = stored
    res = client.get(f"/api/content/{file_id}", headers={"Range": "bytes=2000-"})
    assert res.status_code == 206
    assert res.content == BODY[2000:]


def test_a_range_past_the_end_is_refused_rather_than_truncated(stored, client):
    _, file_id = stored
    res = client.get(f"/api/content/{file_id}",
                     headers={"Range": f"bytes={len(BODY)}-"})
    assert res.status_code == 416


def test_asking_for_a_version_that_is_not_the_stored_one_is_a_conflict(stored,
                                                                      client):
    """The version is part of what a citation names. Serving a different one
    under it would answer a question nobody asked."""
    _, file_id = stored
    assert client.get(f"/api/content/{file_id}?version=1").status_code == 200
    res = client.get(f"/api/content/{file_id}?version=7")
    assert res.status_code == 409
    assert "7" in res.json()["detail"]


def test_a_file_without_stored_content_is_a_404_and_not_empty_bytes(db, client):  # noqa: F811
    """A folder, or a file the platform holds only a reference to. Both are
    legitimate states and neither is something to fake bytes for."""
    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben A")
    in_first_group(conn, project_id)
    folder_id = tree.add_folder(conn, project_id, "kapitel")
    conn.commit()
    res = client.get(f"/api/content/{folder_id}")
    assert res.status_code == 404


def test_an_unknown_file_is_a_404(client):
    assert client.get("/api/content/9999").status_code == 404


def test_the_slicer_does_not_hold_the_file_in_memory(db):        # noqa: F811
    """The generator skips to the offset chunk by chunk. Asserted directly,
    because the property is invisible from the response."""
    from backend.api.routes.content import _slice

    chunks = [b"a" * 10, b"b" * 10, b"c" * 10]
    assert b"".join(_slice(iter(chunks), 0, None)) == b"a" * 10 + b"b" * 10 + b"c" * 10
    assert b"".join(_slice(iter(chunks), 5, 10)) == b"aaaaa" + b"bbbbb"
    assert b"".join(_slice(iter(chunks), 25, None)) == b"ccccc"
    assert b"".join(_slice(iter(chunks), 10, 10)) == b"b" * 10


def test_an_unstored_file_never_reaches_a_provider(stored, client, monkeypatch):
    """The 404 is decided from the row, before anything is asked of storage."""
    from mpa_corpus import storage as pkg_storage

    def refuse(_provider_id):
        raise AssertionError("storage was asked about a file with no content")

    conn, file_id = stored
    conn.execute("UPDATE files SET storage_ref = NULL WHERE id = ?", (file_id,))
    conn.commit()
    monkeypatch.setattr(pkg_storage, "get", refuse)
    assert client.get(f"/api/content/{file_id}").status_code == 404
    assert HTTPException is not None


def test_a_german_file_name_does_not_break_the_response(db, client):  # noqa: F811
    """Every second report here is called something like
    `Reibrührschweißen`. HTTP header values are latin-1, so a raw UTF-8 name
    in Content-Disposition does not merely look wrong — the response cannot be
    encoded at all and the request dies inside the server. Found by running the
    real product against a fabricated corpus, not by any unit test."""
    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben A")
    in_first_group(conn, project_id)
    name = "945942_Bericht_Reibrührschweißen_2024.pdf"
    file_id = tree.add_file(conn, project_id, name, "application/pdf",
                            tree.BUILTIN_STORAGE, "p1/bericht.pdf",
                            file_size=len(BODY))
    conn.commit()
    storage.get("builtin").put("p1/bericht.pdf", BODY)

    res = client.get(f"/api/content/{file_id}")

    assert res.status_code == 200 and res.content == BODY
    disposition = res.headers["content-disposition"]
    # The header survives as latin-1, with the real name beside an ASCII
    # fallback for anything that does not read RFC 5987.
    disposition.encode("latin-1")
    assert "filename*=UTF-8''" in disposition
    assert "Reibr%C3%BChrschwei%C3%9Fen" in disposition


def test_a_name_with_a_quote_cannot_break_out_of_the_header(db, client):  # noqa: F811
    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben A")
    in_first_group(conn, project_id)
    file_id = tree.add_file(conn, project_id, 'a"; drop.pdf', "application/pdf",
                            tree.BUILTIN_STORAGE, "p1/x.pdf", file_size=len(BODY))
    conn.commit()
    storage.get("builtin").put("p1/x.pdf", BODY)

    disposition = client.get(f"/api/content/{file_id}").headers["content-disposition"]
    assert disposition.count('"') == 2


def test_a_document_that_could_run_scripts_is_served_sandboxed(db, client):  # noqa: F811
    """An SVG opened straight from its URL is a document on this origin, and
    its `<script>` would run with the reader's session. Served with a policy
    that lets it draw and nothing else — and the PDF beside it is untouched,
    because a sandboxed PDF is a blank tab in Chrome."""
    conn = db.connect()
    project_id = tree.create_project(conn, "Vorhaben S")
    in_first_group(conn, project_id)
    body = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    file_id = tree.add_file(conn, project_id, "skizze.svg", "image/svg+xml",
                            tree.BUILTIN_STORAGE, "ps/skizze.svg",
                            file_size=len(body))
    conn.commit()
    storage.get("builtin").put("ps/skizze.svg", body)
    res = client.get(f"/api/content/{file_id}")
    assert res.status_code == 200
    assert res.content == body
    policy = res.headers["content-security-policy"]
    assert "sandbox" in policy and "default-src 'none'" in policy
    assert res.headers["x-content-type-options"] == "nosniff"


def test_an_inert_file_gets_no_policy(stored, client):
    res = client.get(f"/api/content/{stored[1]}")
    assert "content-security-policy" not in res.headers
    assert res.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("ranged", [False, True])
def test_a_file_whose_holder_is_away_is_a_503_not_a_500(stored, client,
                                                        monkeypatch, ranged):
    """A directory agent that is not connected holds files that are still in
    the corpus. Reading one is a 503 the reader can retry — it was a 500 with
    a traceback in the log (2026-10-24), and a 404 would say the file is gone.
    Both ways to the bytes are covered: a whole read and a ranged one."""
    from backend.services.corpus.channel import ChannelError

    def away(*_args, **_kwargs):
        raise ChannelError("the holder 'laptop' is not connected")

    provider = storage.get("builtin")
    monkeypatch.setattr(provider, "stream", away)
    monkeypatch.setattr(provider, "stream_range", away, raising=False)
    headers = {"Range": "bytes=0-9"} if ranged else {}
    res = client.get(f"/api/content/{stored[1]}", headers=headers)
    assert res.status_code == 503, res.text
    assert res.headers["retry-after"] == "30"
    assert "nicht verbunden" in res.json()["detail"] \
        or "not connected" in res.json()["detail"]
