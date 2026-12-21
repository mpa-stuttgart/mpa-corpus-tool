"""A citation into bytes that are gone, rendered honestly.

Stage 4b keeps ONE generation of a file, so a report that is re-read takes its
previous text with it. What survives is every citation ever written against
that text — and a citation names a report and a page, both of which still
exist. That is what makes this quiet: nothing about the stored answer looks
wrong, and the passage it quotes may simply not be on that page any more.
"""
from __future__ import annotations

import pytest

from backend.services import chat_history


@pytest.fixture()
def chat(db):
    """A signed-in user's chat with one answer citing two reports."""
    conn = db.connect()
    from mpa_corpus import tree

    project_id = tree.create_project(conn, "Vorhaben A")
    for name in ("bericht-a.pdf", "bericht-b.pdf"):
        tree.add_file(conn, project_id, name, "application/pdf",
                      tree.BUILTIN_STORAGE, f"p1/{name}", filename=name)
    conn.commit()
    conn.close()

    chat_id = chat_history.create_chat("u1", "Zugversuche", lang="de")["id"]
    chat_history.add_nodes("u1", chat_id, [
        {"id": "m1", "parent_id": None, "role": "user", "content": "Frage"},
        {"id": "m2", "parent_id": "m1", "role": "agent", "content": "[Quelle 1]",
         "sources": [
             {"no": 1, "file": "bericht-a.pdf", "page": 7},
             {"no": 2, "file": "bericht-b.pdf", "page": 3},
         ]},
    ])
    return chat_id


def _sources(chat_id: str) -> dict[int, dict]:
    loaded = chat_history.get_chat("u1", chat_id)
    answer = [n for n in loaded["nodes"] if n["role"] == "agent"][0]
    return {s["no"]: s for s in answer["sources"]}


def _mark_changed(db, filename: str, when: str) -> None:
    conn = db.connect()
    conn.execute("UPDATE files SET content_changed_at = ? WHERE filename = ?",
                 (when, filename))
    conn.commit()
    conn.close()


def test_a_citation_into_a_report_that_has_not_moved_carries_no_mark(chat, db):
    marks = _sources(chat)
    assert not any(s.get("dead") or s.get("missing") for s in marks.values())


def test_a_report_re_read_after_the_answer_makes_its_citation_dead(chat, db):
    _mark_changed(db, "bericht-a.pdf", "2099-01-01T00:00:00Z")

    marks = _sources(chat)

    assert marks[1]["dead"] is True
    # And only that one: the other report is untouched, and marking a whole
    # answer stale because one of its sources moved would be its own lie.
    assert "dead" not in marks[2]


def test_a_report_that_changed_before_the_answer_was_written_is_not_dead(chat, db):
    """The answer was written against the NEW bytes. Dating the citation is the
    whole mechanism — without it every file that ever changed would poison
    every citation into it, including the ones made afterwards."""
    _mark_changed(db, "bericht-a.pdf", "2000-01-01T00:00:00Z")

    assert "dead" not in _sources(chat)[1]


def test_a_report_the_holder_no_longer_has_is_marked_missing(chat, db):
    conn = db.connect()
    conn.execute("UPDATE files SET state = 'missing' WHERE filename = ?",
                 ("bericht-b.pdf",))
    conn.commit()
    conn.close()

    assert _sources(chat)[2]["missing"] is True


# --- The address, since stage 7 ----------------------------------------------
#
# A citation now carries the file and the generation it was written against, so
# the question stops being "was this answer written before the file moved" and
# becomes "is this the generation that is current". The timestamp path above
# stays for everything cited before that — the two tests below are the same
# fact asked the new way.

@pytest.fixture()
def addressed(db):
    """An answer whose citation names the file id and the generation."""
    conn = db.connect()
    from mpa_corpus import tree

    project_id = tree.create_project(conn, "Vorhaben B")
    file_id = tree.add_file(conn, project_id, "bericht-c.pdf",
                            "application/pdf", tree.BUILTIN_STORAGE,
                            "p1/bericht-c.pdf", filename="bericht-c.pdf")
    conn.commit()
    conn.close()

    chat_id = chat_history.create_chat("u1", "Gefüge", lang="de")["id"]
    chat_history.add_nodes("u1", chat_id, [
        {"id": "n1", "parent_id": None, "role": "user", "content": "Frage"},
        {"id": "n2", "parent_id": "n1", "role": "agent", "content": "[Quelle 1]",
         "sources": [
             {"no": 1, "file": "bericht-c.pdf", "page": 7,
              "file_id": file_id, "file_version": 1,
              "item_type": "mpa/page", "item_id": 42,
              "locator": {"page_no": 7}},
         ]},
    ])
    return chat_id, file_id


def test_an_addressed_citation_survives_a_check_that_finds_no_new_generation(
        addressed, db):
    chat_id, _file_id = addressed
    assert "dead" not in _sources(chat_id)[1]


def test_an_addressed_citation_dies_with_its_generation(addressed, db):
    """No clock involved. The answer may have been written a second ago; if the
    file has been re-read since, the bytes it quoted are gone — and a chat from
    a machine whose time is wrong gets the same answer as one whose is right."""
    chat_id, file_id = addressed
    conn = db.connect()
    conn.execute("UPDATE files SET content_version = 2 WHERE id = ?", (file_id,))
    conn.commit()
    conn.close()

    source = _sources(chat_id)[1]
    assert source["dead"] is True
    # The address survives the mark: the answer still says WHAT it quoted, and
    # the reader can be told which generation that was.
    assert source["item_type"] == "mpa/page" and source["file_version"] == 1
