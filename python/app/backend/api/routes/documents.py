"""Routes: /api/admin/documents/* — the holdings, listed and deleted (admin).

What each document IS, cheaply, from the index alone: its name, its metadata,
its size, how many of its pages carry text. Deleting one takes its derived data
with it.

What the pipeline has DONE to a document is deliberately not here. It used to
be: three fields called `ocr`, `vlm` and `meta`, each a named table queried a
named way. A pipeline that did anything else showed nothing about it, a step
contributed by a plugin could not appear at all, and two of the three read
columns that no longer exist (`files.ocr_relpath`, `files.needs_ocr`). The
general answer is per step, from the pipeline's own nodes, and it is asked for
one file at a time:

    GET /api/admin/pipelines/{pipeline_id}/files/{file_id}/steps
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from backend.api.deps import require_admin, require_machine
from backend.data import connect, get_blobs
from backend.data.search import shared
from backend.i18n import normalize, t
from backend.services.corpus import files
from mpa_corpus import tree

router = APIRouter()

#: How many pictures of one document the admin panel lists. A report with two
#: hundred crops is a scroll, not an overview.


def _doc_status(row, facts: list) -> dict:
    """One aggregate row in the display shape.

    The FACTS are the ones this corpus declares a row shows (`display`), under
    one key and already labelled — it was five of the MPA's named here, so an
    archive with a client and a revision got an admin listing of empty
    columns."""
    return {
        "id": row["id"],
        "filename": row["filename"],
        "storage_ref": row["storage_ref"],
        "facts": [{"id": f.id, "name": dict(f.name), "value": str(row[f.id])}
                  for f in facts if row[f.id] not in (None, "")],
        "parts": row["parts"] or 0,
        "part_type": row["part_type"],
        "file_size": row["file_size"],
        "inserted_at": row["inserted_at"],
        "text_pages": row["text_pages"] or 0,
    }


@router.get("/api/admin/documents")
def api_list_documents(request: Request, limit: int = 500,
                       offset: int = 0) -> dict:
    """Per file, how far the analysis got — for the admins of the group one
    reads in, over the files they see there (2026-10-15)."""
    require_machine(request)
    from backend.data import access
    seen, seen_params = access.holdings_clause(access.visible_of(), "d")
    conn = connect()
    try:
        # A folder is a row in `files` and is not a document: it has no bytes,
        # no pages and no analysis, and listing it produced a line with nothing
        # on it. The page is about what the pipeline does to a file.
        total = conn.execute(f"SELECT COUNT(*) FROM files d WHERE"
                             f" d.content_type <> ? AND {seen}",
                             (tree.FOLDER, *seen_params)).fetchone()[0]
        # The admin listing is about the corpus as it is SERVED, so it counts
        # the primary pipeline's projection. Unscoped it would count every
        # pipeline's row and report a 40-page report as having 120 pages of
        # text the day a second graph finished projecting it.
        state = shared.with_state(conn, None)
        steps = shared.text_steps(state)
        text_scope = ("" if steps is None
                      else f" AND ({shared.steps_sql(steps, 'it.step_key')}"
                           f" OR it.step_key = '')")
        # And PASSAGES, not every projected row. A layout block carries text and
        # is projected like anything else, under the empty key when no step
        # publishes its type — so a graph that reads layout put ~290 blocks
        # into this count and a 103-page report read as 503 pages of text.
        # The rule is the retrieval's: the shallowest indexable level of a file
        # is what the corpus offers, and this column is about what it offers.
        passages = shared.passage_types()
        text_scope += (" AND it.item_type IN (%s)"
                       % ",".join("?" for _ in passages)) if passages else ""
        facts = shared.fact_fields(state)
        rows = conn.execute(
            f"""SELECT d.id, d.filename, d.storage_ref, d.parts,
                       d.part_type,
                       d.file_size, d.inserted_at
                       {shared.facts_sql(state)},
                       (SELECT COUNT(*) FROM item_text it
                         WHERE it.file_id = d.id
                           AND it.file_version = d.content_version
                           AND it.text != ''{text_scope}) AS text_pages
                FROM files d
                WHERE d.content_type <> ? AND {seen}
                ORDER BY d.id DESC
                LIMIT ? OFFSET ?""",
            # The passage types bind FIRST: their placeholders sit in the
            # counting subquery, which stands in the SELECT list ahead of the
            # WHERE below.
            (*passages, tree.FOLDER, *seen_params, limit, offset),
        ).fetchall()
    finally:
        conn.close()
    return {"documents": [_doc_status(r, facts) for r in rows],
            "total": total}


# `GET /api/admin/documents/{id}/figures` stood here: a flat list of the
# pictures one document holds, with the statement of record about each. It is
# gone with the surface that read it (2026-08-28) — the projects page shows the
# whole DIVISION of a file now (`GET /api/files/{id}/items`), parts and
# whatever hangs under them, and a list of one item type of one branch was
# always a guess about what a pipeline contains.

@router.delete("/api/admin/documents/{doc_id}")
def api_delete_document(doc_id: int, request: Request,
                        lang: str | None = None) -> dict:
    """Remove a file and everything derived from it. When it was the last file
    of its project, the project goes too — an empty husk in the project list is
    not what "delete this report" means."""
    require_admin(request, normalize(lang))
    conn = connect()
    try:
        if conn.execute("SELECT 1 FROM files WHERE id = ?",
                        (doc_id,)).fetchone() is None:
            raise HTTPException(404, t("err.doc.not_found", normalize(lang)))
        keys = files.purge_file(conn, doc_id)
        conn.commit()
    finally:
        conn.close()
    files.drop_blobs(get_blobs(), keys)
    return {"ok": True, "id": doc_id}
