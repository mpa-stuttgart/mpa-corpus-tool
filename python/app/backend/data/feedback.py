"""Feedback — what a person tells the people who look after the tool.

The rail's feedback button opens a dialog on any page; what is written there
arrives here with the place it was written from (`location`): the page and
its query, the open chat, the document in the reader and where in it, the
group, the columns on the workbench. The browser assembles that object
(`js/app/src/lib/feedbackLocation.ts`) because only the browser knows it; the
server keeps it as it came, bounded in size, and adds who wrote it and when.

A note stays in the house like everything else (`feedback` table, nowhere
else). The global admin reads the notes and closes them; nobody else lists
them, and a person does not read back what others wrote.
"""
from __future__ import annotations

import json
import time

from backend.data import connect

#: Longest note accepted, in characters — a page of prose, not an attachment.
MAX_TEXT_CHARS = 10_000
#: Longest location accepted, serialized. What the browser sends is a few
#: hundred bytes; the bound keeps a misbehaving client from storing a blob.
MAX_LOCATION_CHARS = 8_000


class FeedbackError(ValueError):
    """A note the table does not take; `code` names why."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def submit(user: dict, text: str, location: dict) -> int:
    """Store one note from `user`, written at `location`; its id."""
    text = (text or "").strip()
    if not text:
        raise FeedbackError("empty")
    if len(text) > MAX_TEXT_CHARS:
        raise FeedbackError("too_long")
    where = json.dumps(location or {}, ensure_ascii=False, sort_keys=True)
    if len(where) > MAX_LOCATION_CHARS:
        raise FeedbackError("location_too_long")
    conn = connect()
    try:
        cur = conn.execute(
            "INSERT INTO feedback (user_id, username, text, location,"
            " created_at) VALUES (?, ?, ?, ?, ?)",
            (str(user.get("id") or "") or None,
             str(user.get("username") or ""), text, where, _now()))
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def _row(r) -> dict:
    try:
        where = json.loads(r["location"] or "{}")
    except json.JSONDecodeError:
        where = {}
    return {"id": int(r["id"]), "userId": r["user_id"],
            "username": r["username"], "text": r["text"],
            "location": where if isinstance(where, dict) else {},
            "createdAt": r["created_at"], "doneAt": r["done_at"],
            "doneBy": r["done_by"]}


def list_all() -> list[dict]:
    """Every note, the open ones first, each part newest first."""
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT id, user_id, username, text, location, created_at,"
            " done_at, done_by FROM feedback"
            " ORDER BY CASE WHEN done_at IS NULL THEN 0 ELSE 1 END,"
            " created_at DESC, id DESC").fetchall()
        return [_row(r) for r in rows]
    finally:
        conn.close()


def list_of(user_id: str) -> list[dict]:
    """What one person sent, newest first: the words, the page they were on,
    when, and whether it has been dealt with."""
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT id, text, location, created_at, done_at FROM feedback"
            " WHERE user_id = ? ORDER BY created_at DESC, id DESC",
            (str(user_id),)).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        try:
            where = json.loads(r["location"] or "{}")
        except json.JSONDecodeError:
            where = {}
        path = where.get("path") if isinstance(where, dict) else None
        out.append({"id": int(r["id"]), "text": r["text"],
                    "path": path if isinstance(path, str) else None,
                    "createdAt": r["created_at"], "doneAt": r["done_at"]})
    return out


def set_done(feedback_id: int, done: bool, by: dict) -> dict:
    """Close a note, or open it again; the note as it now stands."""
    conn = connect()
    try:
        cur = conn.execute(
            "UPDATE feedback SET done_at = ?, done_by = ? WHERE id = ?",
            (_now() if done else None,
             str(by.get("username") or "") if done else None,
             int(feedback_id)))
        if not cur.rowcount:
            raise FeedbackError("not_found")
        conn.commit()
        row = conn.execute(
            "SELECT id, user_id, username, text, location, created_at,"
            " done_at, done_by FROM feedback WHERE id = ?",
            (int(feedback_id),)).fetchone()
        return _row(row)
    finally:
        conn.close()


def delete(feedback_id: int) -> None:
    """Remove a note for good (a test, a duplicate, something sent by mistake)."""
    conn = connect()
    try:
        cur = conn.execute("DELETE FROM feedback WHERE id = ?",
                           (int(feedback_id),))
        if not cur.rowcount:
            raise FeedbackError("not_found")
        conn.commit()
    finally:
        conn.close()
