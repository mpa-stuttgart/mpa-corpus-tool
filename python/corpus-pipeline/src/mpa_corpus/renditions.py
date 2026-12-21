"""A whole file, derived — the searchable variant of a scan, a preview.

Not a part and not an item: a rendition is the SAME file said again, in a form
something can use. The searchable PDF a scan is OCR'd into is one; a PDF
preview of a spreadsheet, an HTML rendering of an email, a normalised export
would all be others. What makes them one idea is that they answer "give me the
bytes of this file" with different bytes, for a stated reason.

The platform already had exactly one of these and could not say so. `doc_ocr`
held what each OCR step made, `files.ocr_relpath` held which of them the reader
is served, and a route named after the format knew to look. All three spell one concept for one
format, and nothing a plugin produced could join them: a spreadsheet plugin
with a perfectly good PDF preview had nowhere to put it.

Two tiers, kept from what the OCR pair already did right:

  * **What a step made** is keyed by the step. Two pipelines that both OCR a
    scan hold two variants and neither disturbs the other, because the step key
    is part of the identity.
  * **Which one is served** is `live`, and only a step of the ACTIVE pipeline
    moves it. That rule is the reason a second pipeline can be built and run
    over a live corpus at all.

`kind` is a bare word chosen by whoever produces it and is not a registry: the
host does not interpret it, it only serves what was asked for by name. The one
the platform itself uses is `searchable`.
"""
from __future__ import annotations

import time

#: What the built-in OCR step produces — the one word the ENGINE uses, because
#: it ships the step that makes it. The host no longer asks for a kind by name:
#: whoever wants a form says which, at `GET /api/content/{id}?rendition=…`.
#: Everything else is a plugin's own word.
SEARCHABLE = "searchable"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def put(conn, *, file_id: int, file_version: int, kind: str, step_key: str,
        media_type: str, blob_ref: str, live: bool = False,
        detail: str | None = None) -> None:
    """Record what one step made, and optionally make it the served one.

    `live` is the caller's decision and not this module's, because the rule is
    about the PIPELINE — only a step of the active one publishes — and that is
    something the runner knows and a table does not.
    """
    conn.execute(
        "INSERT OR REPLACE INTO file_renditions (file_id, file_version, kind,"
        " step_key, media_type, blob_ref, live, detail, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (file_id, file_version, kind, step_key, media_type, blob_ref,
         1 if live else 0, detail, _now()))
    if live:
        # One served rendition per kind and generation. Demoting the others
        # here rather than trusting them to demote themselves is what keeps a
        # re-run from leaving two rows both claiming to be the answer.
        conn.execute(
            "UPDATE file_renditions SET live = 0 WHERE file_id = ? AND kind = ?"
            " AND NOT (file_version = ? AND step_key = ?)",
            (file_id, kind, file_version, step_key))


def live(conn, file_id: int, kind: str, file_version: int | None = None) -> dict | None:
    """The rendition of this kind a reader should be served, or None.

    Pinned to a generation when one is given. Without a pin it answers for the
    file's current bytes — which is what a viewer wants and what a citation
    into an older generation must NOT get, so the caller that has a version
    passes it.
    """
    sql = ("SELECT file_id, file_version, kind, step_key, media_type, blob_ref,"
           " detail FROM file_renditions WHERE file_id = ? AND kind = ?"
           " AND live = 1")
    params: list = [file_id, kind]
    if file_version is not None:
        sql += " AND file_version = ?"
        params.append(file_version)
    else:
        sql += (" AND file_version = (SELECT content_version FROM files"
                " WHERE id = ?)")
        params.append(file_id)
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None


def of_file(conn, file_id: int) -> list[dict]:
    """Everything derived from this file, of every kind and every step."""
    return [dict(r) for r in conn.execute(
        "SELECT file_id, file_version, kind, step_key, media_type, blob_ref,"
        " live, detail FROM file_renditions WHERE file_id = ?"
        " ORDER BY kind, file_version DESC, step_key", (file_id,))]


def blobs_of(conn, file_id: int, below: int | None = None) -> list[str]:
    """The blob keys this file's renditions hold, for the caller to remove.

    Returned rather than deleted: a blob store is a different system from a
    database and a failure in one must not leave the other half-done. The
    caller removes them AFTER its transaction commits, which is the order that
    can only lose bytes nobody points at any more."""
    sql = ("SELECT blob_ref FROM file_renditions WHERE file_id = ?"
           " AND blob_ref IS NOT NULL AND blob_ref != ''")
    params: list = [file_id]
    if below is not None:
        sql += " AND file_version < ?"
        params.append(below)
    return [r["blob_ref"] for r in conn.execute(sql, params)]


def drop_generations(conn, file_id: int, below: int) -> int:
    cur = conn.execute(
        "DELETE FROM file_renditions WHERE file_id = ? AND file_version < ?",
        (file_id, below))
    return cur.rowcount or 0


def drop_file(conn, file_id: int) -> int:
    cur = conn.execute("DELETE FROM file_renditions WHERE file_id = ?",
                       (file_id,))
    return cur.rowcount or 0
