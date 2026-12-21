"""Feedback carries the place it was written from (2026-11-24).

The rail's dialog sends a note with where its writer was — the page, the
chat, the document. Anyone signed in may send one; only the global admin
lists, closes and deletes them, and a note keeps its writer's name even when
the account is gone.
"""
from __future__ import annotations

import pytest

PLACE = {"path": "/chat/abc?x=1", "route": "chat", "url": "http://h/chat/abc?x=1",
         "chat": "abc", "document": {"file": "Bericht.pdf", "fileId": 7,
                                     "place": "Seite 3"}}


@pytest.fixture()
def client(db):
    from fastapi.testclient import TestClient

    from backend.api import app
    with TestClient(app) as c:
        yield c


def _as_reader(client, sign_in):
    client.post("/api/auth/logout")
    client.cookies.clear()
    return sign_in(client, "leserin", admin=False)


def test_a_note_is_stored_with_its_place(client, sign_in):
    _as_reader(client, sign_in)
    res = client.post("/api/feedback?lang=de",
                      json={"text": "  Der Filter vergisst das Jahr.  ",
                            "location": PLACE})
    assert res.status_code == 200, res.text

    client.post("/api/auth/logout")
    client.cookies.clear()
    sign_in(client)
    notes = client.get("/api/admin/feedback").json()["feedback"]
    assert len(notes) == 1
    note = notes[0]
    assert note["text"] == "Der Filter vergisst das Jahr."
    assert note["username"] == "leserin"
    assert note["location"] == PLACE
    assert note["doneAt"] is None


def test_an_empty_or_oversized_note_is_refused(client, sign_in):
    _as_reader(client, sign_in)
    assert client.post("/api/feedback?lang=de",
                       json={"text": "   ", "location": {}}).status_code == 422
    assert client.post("/api/feedback", json={
        "text": "x" * 10_001, "location": {}}).status_code == 422
    assert client.post("/api/feedback", json={
        "text": "ok", "location": {"blob": "y" * 9_000}}).status_code == 422


def test_sending_needs_a_sign_in(client):
    res = client.post("/api/feedback", json={"text": "hallo", "location": {}})
    assert res.status_code == 401


def test_only_the_global_admin_reads_and_closes(client, sign_in):
    _as_reader(client, sign_in)
    nid = client.post("/api/feedback", json={
        "text": "Bitte dunkler", "location": {"path": "/"}}).json()["id"]
    assert client.get("/api/admin/feedback").status_code == 403
    assert client.put(f"/api/admin/feedback/{nid}",
                      json={"done": True}).status_code == 403
    assert client.delete(f"/api/admin/feedback/{nid}").status_code == 403

    client.post("/api/auth/logout")
    client.cookies.clear()
    sign_in(client)
    done = client.put(f"/api/admin/feedback/{nid}", json={"done": True})
    assert done.status_code == 200, done.text
    assert done.json()["feedback"]["doneBy"] == "pruefer"
    assert done.json()["feedback"]["doneAt"]
    reopened = client.put(f"/api/admin/feedback/{nid}", json={"done": False})
    assert reopened.json()["feedback"]["doneAt"] is None

    assert client.delete(f"/api/admin/feedback/{nid}").status_code == 200
    assert client.get("/api/admin/feedback").json()["feedback"] == []
    assert client.delete(f"/api/admin/feedback/{nid}").status_code == 404


def test_open_notes_come_first(client, sign_in):
    sign_in(client)
    first = client.post("/api/feedback", json={"text": "eins"}).json()["id"]
    client.post("/api/feedback", json={"text": "zwei"})
    client.put(f"/api/admin/feedback/{first}", json={"done": True})
    client.post("/api/feedback", json={"text": "drei"})
    texts = [n["text"] for n in client.get("/api/admin/feedback").json()["feedback"]]
    assert texts[-1] == "eins"
    assert set(texts[:2]) == {"zwei", "drei"}


def test_a_person_reads_back_what_they_sent_and_nothing_else(client, sign_in):
    """Their own notes, newest first, with the page and whether it was dealt
    with — never who dealt with it, never somebody else's (2026-11-26)."""
    sign_in(client)
    client.post("/api/feedback", json={"text": "vom Admin", "location": {}})
    _as_reader(client, sign_in)
    first = client.post("/api/feedback", json={
        "text": "eins", "location": PLACE}).json()["id"]
    client.post("/api/feedback", json={"text": "zwei", "location": {"path": "/"}})

    client.post("/api/auth/logout")
    client.cookies.clear()
    sign_in(client)
    client.put(f"/api/admin/feedback/{first}", json={"done": True})

    _as_reader(client, sign_in)
    mine = client.get("/api/feedback/mine").json()["feedback"]
    assert [n["text"] for n in mine] == ["zwei", "eins"]
    assert mine[1]["path"] == PLACE["path"] and mine[1]["doneAt"]
    assert mine[0]["doneAt"] is None
    assert not any("doneBy" in n or "username" in n for n in mine)


def test_reading_back_needs_a_sign_in(client):
    assert client.get("/api/feedback/mine").status_code == 401
