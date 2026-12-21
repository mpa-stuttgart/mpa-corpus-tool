"""A file put into a chat belongs to that chat, and is analysed when the agent
needs it.

The paperclip used to reduce a file to 6 000 characters of text and forget it
(until 2026-10-06). Then a file some plugin claimed became a file in the
holdings, analysed at the uploads project's scope. Since 2026-10-14 it is
neither: stored in a private project, in a folder of its own whose token only
the chat it was put into carries, out of the runs and without a scope — and
nobody else can see it, through the agent's tools or through the routes that
serve a file by id. The folder is its person's account id, not their name:
a name can be registered again.
"""
from __future__ import annotations

import pytest

from backend.services.corpus import uploads

PDF = b"%PDF-1.4 a report"


@pytest.fixture()
def client(db, monkeypatch):
    """A signed-in browser, with PDFs and plain text claimed by plugins."""
    from fastapi.testclient import TestClient

    from backend.api import app
    from mpa_corpus import plugins as contract

    claimed = {"pdf": "application/pdf", "txt": "text/plain",
               "md": "text/markdown"}
    monkeypatch.setattr(contract, "declared_media_type",
                        lambda ext: claimed.get(ext.lstrip(".").lower(), ""))
    with TestClient(app) as c:
        res = c.post("/api/auth/register",
                     json={"username": "carl", "password": "hunter2hunter2"})
        assert res.status_code == 200, res.text
        c.me = res.json()["user"]
        yield c


def _attach(client, name, data=PDF, kind="application/pdf"):
    return client.post("/api/agent/attachment?lang=de",
                       files={"file": (name, data, kind)})


def _as(client, username):
    """The same app, signed in as somebody else (an account the admin made:
    registration is closed after the first)."""
    from backend.services import auth

    client.post("/api/auth/logout")
    client.cookies.clear()
    auth.create_user(username, "hunter2hunter2")
    res = client.post("/api/auth/login",
                      json={"username": username, "password": "hunter2hunter2"})
    assert res.status_code == 200, res.text


def test_it_is_stored_in_a_folder_of_its_own_and_nothing_runs(client, db):
    res = _attach(client, "bericht.pdf")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["stored"] is True
    head, person, token, leaf = body["file"].split("/")
    assert (head, person, leaf) == ("Chat-Uploads", client.me["id"],
                                    "bericht.pdf")
    assert len(token) >= 12, "a token nobody guesses"

    conn = db.connect()
    row = conn.execute(
        "SELECT f.path_in_project, p.private, p.analysis_enabled, p.aspects"
        " FROM files f JOIN projects p ON p.id = f.project_id"
        " WHERE f.id = ?", (body["file_id"],)).fetchone()
    conn.close()
    assert row["path_in_project"] == f"{client.me['id']}/{token}/bericht.pdf"
    # No scope: out of the runs, nothing chosen. The agent asks for what the
    # question needs (`request_analysis`), which passes a paused project.
    assert (row["private"], row["analysis_enabled"], row["aspects"]) == (1, 0, None)


def test_the_same_file_twice_is_two_uploads(client):
    """Each one belongs to the chat it was put into."""
    first = _attach(client, "bericht.pdf").json()
    again = _attach(client, "bericht.pdf").json()
    assert first["file_id"] != again["file_id"]
    assert first["file"] != again["file"]


def test_only_the_chat_that_carries_its_path_sees_it(client, db):
    """The composer sends `file` as a `#` reference; read_page, find_figures,
    document_info and request_analysis must all find exactly this file — in
    the conversation it belongs to, and in no other."""
    from backend.data.search import shared
    from backend.services.agentgraph import tools
    from backend.services.agentgraph.tools import _one_file, _resolve_file

    body = _attach(client, "bericht.pdf").json()
    other = _attach(client, "anderes.pdf", data=b"%PDF-1.4 other").json()
    conn = db.connect()
    me = {"id": client.me["id"], "username": "carl"}
    own = uploads.chat_files(conn, [body["file"]], me)
    assert own == [body["file_id"]]
    # Not by its bare name, not by a path without the token.
    assert uploads.chat_files(conn, ["bericht.pdf"], me) == []
    assert uploads.chat_files(conn, ["Chat-Uploads/carl/bericht.pdf"], me) == []
    # A name is not the person: the same name without the id is nobody.
    assert uploads.chat_files(conn, [body["file"]], {"username": "carl"}) == []

    token = tools._SEEN.set({shared.CHAT_FILES: tuple(own)})
    try:
        doc, refusal = _one_file(conn, _resolve_file(conn, body["file"]), "de", "d.id")
        assert refusal is None and int(doc["id"]) == body["file_id"]
        # The other upload is another chat's, though the same person's.
        stranger, _ = _one_file(conn, _resolve_file(conn, other["file"]), "de", "d.id")
        assert stranger is None
    finally:
        tools._SEEN.reset(token)

    elsewhere, _ = _one_file(conn, _resolve_file(conn, body["file"]), "de", "d.id")
    conn.close()
    assert elsewhere is None, "a chat without the reference does not see it"


def test_only_its_person_can_name_it_into_a_chat(client, db):
    """A reference is text a client sends; a path that travelled does not
    open somebody else's file."""
    body = _attach(client, "bericht.pdf").json()
    conn = db.connect()
    assert uploads.chat_files(conn, [body["file"]], {"id": "fremd",
                                                    "username": "berta"}) == []
    assert uploads.chat_files(conn, [body["file"]], None) == []
    conn.close()


def test_it_is_not_in_the_holdings(client, db):
    """No project list, no project tree, no document list, no search shows
    it — unless the search is the conversation's own (`shared.CHAT_FILES`)."""
    from backend.data.search import list_documents, shared

    body = _attach(client, "bericht.pdf").json()
    projects = client.get("/api/projects").json()
    assert body["project_id"] not in {p["id"] for p in projects["projects"]}
    assert client.get(f"/api/projects/{body['project_id']}").status_code == 404

    conn = db.connect()
    listed, _ = list_documents(conn, shared.with_state(conn, None), limit=50)
    own, _ = list_documents(conn, shared.with_state(
        conn, {shared.CHAT_FILES: [body["file_id"]]}), limit=50)
    conn.close()
    assert body["file_id"] not in {int(h["file_id"]) for h in listed}
    assert body["file_id"] in {int(h["file_id"]) for h in own}


def test_nobody_else_opens_it_by_id_or_by_name(client):
    """The routes that serve a file are open by id, and ids count up. Its
    person opens it; anybody else is told it does not exist."""
    body = _attach(client, "bericht.pdf").json()
    fid = body["file_id"]
    assert client.get(f"/api/content/{fid}").status_code == 200
    assert client.get("/api/doc", params={"file": body["file"]}).status_code == 200

    _as(client, "berta")
    assert client.get(f"/api/content/{fid}").status_code == 404
    assert client.get(f"/api/files/{fid}/items").status_code == 404
    assert client.get("/api/doc", params={"file_id": fid}).status_code == 404
    assert client.get("/api/doc", params={"file": "bericht.pdf"}).status_code == 404
    assert client.get("/api/doc", params={"file": body["file"]}).status_code == 404

    client.post("/api/auth/logout")
    client.cookies.clear()
    # Nobody signed in: the gate answers before the file is looked at.
    assert client.get(f"/api/content/{fid}").status_code == 401


def test_a_cursor_cannot_say_whose_files_it_sees(client):
    """`CHAT_FILES` widens; a client hands cursors back and must not."""
    from backend.data.search import encode_cursor, shared

    body = _attach(client, "bericht.pdf").json()
    cursor = encode_cursor({"mode": "list", "limit": 50, "offset": 0,
                            "filters": {shared.CHAT_FILES: [body["file_id"]]}})
    res = client.get("/api/search", params={"cursor": cursor})
    assert res.status_code == 200, res.text
    found = {int(h["file_id"]) for h in res.json().get("hits") or []}
    assert body["file_id"] not in found


def test_the_agent_is_told_it_is_not_analysed_yet(client, db):
    """Analysed only when asked for: the reference note and the tools say so,
    and name the request that reads it."""
    from backend.data.search import shared
    from backend.services.agentgraph import tools
    from backend.services.agentgraph.notes import _reference_note

    body = _attach(client, "bericht.pdf").json()
    note = _reference_note([body["file"]], "de", [body["file_id"]])
    assert "in diesen Chat gelegt" in note
    assert "noch nicht analysiert" in note and "request_analysis" in note

    conn = db.connect()
    token = tools._SEEN.set({shared.CHAT_FILES: (body["file_id"],)})
    try:
        said, _, _ = tools.tool_page(conn, {}, {"file": body["file"], "page": 1},
                                     "de", None)
    finally:
        tools._SEEN.reset(token)
        conn.close()
    assert "request_analysis" in said


def test_storing_needs_a_name(client, db):
    client.post("/api/auth/logout")
    client.cookies.clear()
    res = _attach(client, "bericht.pdf")
    # Refused at the gate since 2026-10-14, like every other corpus route.
    assert res.status_code == 401
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
    conn.close()


def test_a_claimed_text_file_is_stored_like_any_other(client, db):
    """A `.txt` or `.md` a plugin claims is a file like a PDF: stored in its
    chat's folder, analysed when the agent needs it — not reduced to a
    quote (since 2026-12-16, when the plain-text plugin came)."""
    for name, kind in (("notiz.txt", "text/plain"),
                       ("notiz.md", "text/markdown")):
        res = _attach(client, name, data="Kehlnaht a=4 mm".encode(), kind=kind)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["stored"] is True and "text" not in body
        assert body["file"].endswith("/" + name)
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM files WHERE content_type IN"
                        " ('text/plain', 'text/markdown')").fetchone()[0] == 2
    conn.close()


def test_text_nobody_claims_is_still_a_quote(client, db):
    """What no plugin claims needs no analysis to be read: its text becomes a
    quote, and nothing is stored."""
    res = _attach(client, "protokoll.log", data="Kehlnaht a=4 mm".encode(),
                  kind="text/plain")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["stored"] is False and "Kehlnaht" in body["text"]
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
    conn.close()


def test_a_deleted_uploads_project_is_made_again(client, db):
    first = _attach(client, "bericht.pdf").json()
    conn = db.connect()
    conn.execute("DELETE FROM files WHERE project_id = ?", (first["project_id"],))
    conn.execute("DELETE FROM projects WHERE id = ?", (first["project_id"],))
    conn.commit()
    conn.close()

    again = _attach(client, "bericht.pdf").json()
    assert again["stored"] is True
    conn = db.connect()
    project = conn.execute(
        "SELECT name, private, analysis_enabled, aspects FROM projects"
        " WHERE id = ?", (again["project_id"],)).fetchone()
    conn.close()
    assert tuple(project) == ("Chat-Uploads", 1, 0, None)


def test_an_uploads_project_from_before_is_taken_out(client, db):
    """One made before 2026-10-14 had the lowest level and ran."""
    first = _attach(client, "bericht.pdf").json()
    conn = db.connect()
    conn.execute("UPDATE projects SET private = 0, analysis_enabled = 1,"
                 " aspects = '[\"minimal\"]' WHERE id = ?", (first["project_id"],))
    conn.commit()
    conn.close()
    _attach(client, "zweiter.pdf")
    conn = db.connect()
    row = conn.execute("SELECT private, analysis_enabled, aspects FROM projects"
                       " WHERE id = ?", (first["project_id"],)).fetchone()
    conn.close()
    assert tuple(row) == (1, 0, None)
