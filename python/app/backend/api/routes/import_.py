"""Routes: bulk import — store file blobs, load reference sources.

Replaces the old "drop PDFs into the Berichte-PDF directory + ingest": in the
deploy the PDFs live in object storage (rustfs), which is never exposed
directly to the user — every upload goes through this backend (no pre-signed
URLs). In dev too the bootstrap script (tools/import_data.py) is the canonical
way. Protection via MPA_IMPORT_TOKEN (header X-Import-Token).

The document upload only *stores* the PDF; all processing (index, OCR, metadata,
figure graph) is platform-internal (backend.services.analysis_worker).
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from backend.api.deps import check_import_or_admin
from backend.data import access, connect, get_blobs
from backend.i18n import normalize, t
from mpa_corpus.executors.importer import (import_reference, save_reference_file,
                                       store_document)
from mpa_corpus.executors.ingest import media_type_of, register_file
from mpa_corpus.plugins import claimant_of

router = APIRouter()


def _suffix(relpath: str) -> str:
    return "." + relpath.rsplit(".", 1)[-1].lower() if "." in relpath else ""


@router.put("/api/import/document/{relpath:path}")
async def api_import_document(relpath: str, request: Request,
                             group: str | None = None,
                             x_import_token: str | None = Header(None),
                             lang: str | None = None) -> dict:
    """Upload one file (raw body) and store it in the BlobStore — nothing else.
    relpath is the storage key (= files.storage_ref, e.g. subfolder/xy.pdf).
    Access: the import token (mass-import script) OR a signed-in admin (UI).
    All processing (full-text index, OCR, metadata, figure graph) happens
    platform-internally: the analysis worker discovers the new blob and picks it
    up (backend.services.analysis_worker). The upload never touches the LLM.

    **What may come through this door is not a list of extensions.** It used to
    be `.pdf` and a `%PDF-` sniff, which meant the platform that ships an image
    plugin could not import an image into itself. The question is now the one
    the corpus can answer — does anything here READ this kind of file. A blob
    nobody claims would be stored, paid for and invisible, because the index
    thread would never pick it up.

    There was one exception until 2026-08-24, and it was `application/pdf`: the
    host read PDFs itself, so a report came in whether or not anything claimed
    it. The host reads nothing now — a file is divided by whoever claims its
    kind — so the exception has no meaning and would only mean that a
    deployment without a PDF plugin accepts reports it can never open.

    A file that CALLS itself a PDF is still held to being one. That check is
    not about which formats are allowed; it is about a name that lies, and a
    lying name would send it to the one reader that cannot cope with it.

    **A file comes in with its group** (`group`, by name; 2026-11-13). There
    is no default group to catch a project nobody named one for, so the door
    registers the file itself — its project, in that group — instead of
    leaving the blob for the index thread, which knows no groups. A file
    already in the tree keeps the group it has."""
    lang = normalize(lang)
    check_import_or_admin(request, x_import_token)
    group_id = await run_in_threadpool(_import_group, group, lang)
    media = media_type_of(relpath)
    if not claimant_of(media, _suffix(relpath)):
        raise HTTPException(400, t("err.import.unclaimed", lang).format(media=media))
    data = await request.body()
    if not data:
        raise HTTPException(400, t("err.import.empty_body", lang))
    if relpath.lower().endswith(".pdf") and not data[:5].startswith(b"%PDF-"):
        raise HTTPException(400, t("err.import.no_pdf", lang))
    store_document(get_blobs(), relpath, data)
    status = await run_in_threadpool(_register, relpath, data, media, group_id)
    return {"relpath": relpath, "status": status, "bytes": len(data),
            "group_id": group_id}


def _import_group(name: str | None, lang: str) -> int:
    if not (name or "").strip():
        raise HTTPException(400, t("err.import.no_group", lang))
    conn = connect()
    try:
        found = access.group_by_name(conn, name)
    finally:
        conn.close()
    if found is None:
        raise HTTPException(404, t("err.group.unknown", lang))
    return found


def _register(relpath: str, data: bytes, media: str, group_id: int) -> str:
    """Put the stored file in the tree, in its group. Should the index thread
    have registered the blob first, its project has no group yet and gets this
    one; a file that was in the tree before keeps its own."""
    conn = connect()
    try:
        status = register_file(conn, relpath, data, media)
        conn.execute(
            "UPDATE projects SET group_id = ? WHERE group_id IS NULL"
            " AND private = 0 AND id IN"
            " (SELECT project_id FROM files WHERE storage_ref = ?)",
            (int(group_id), relpath))
        conn.commit()
        return status
    finally:
        conn.close()


@router.put("/api/import/reference/{name}")
async def api_import_reference_file(name: str, request: Request,
                                   x_import_token: str | None = Header(None),
                                   lang: str | None = None) -> dict:
    """Upload one reference JSON (auftragsregister/mdb_*). Only taken into
    register/vocabulary with /api/import/reference-reload."""
    check_import_or_admin(request, x_import_token)
    data = await request.body()
    if not data:
        raise HTTPException(400, t("err.import.empty_body", lang))
    if not save_reference_file(name, data):
        raise HTTPException(400, t("err.import.unknown_reference", lang, name=name))
    return {"name": name, "bytes": len(data)}


@router.get("/api/import/reference/{name}")
def api_export_reference_file(name: str, request: Request,
                              x_import_token: str | None = Header(None),
                              lang: str | None = None) -> list:
    """One vocabulary group as `mdb_<group>.json` reads (key column, label),
    so the vocabulary round-trips through a file edited outside the tool
    (2026-11-30). Other spellings of a value are search rings since
    2026-12-04, exported on the group's Research tab."""
    from mpa_corpus.executors import ingest
    check_import_or_admin(request, x_import_token)
    group = Path(name).name.removeprefix("mdb_").removesuffix(".json")
    conn = connect()
    try:
        rows = ingest.export_vokabular(conn, group)
    finally:
        conn.close()
    if rows is None:
        raise HTTPException(404, t("err.import.unknown_reference", lang, name=name))
    return rows


@router.post("/api/import/reference-reload")
def api_import_reference_load(request: Request,
                             x_import_token: str | None = Header(None)) -> dict:
    """(Re)load register/vocabulary from the uploaded JSONs."""
    check_import_or_admin(request, x_import_token)
    conn = connect()
    try:
        result = import_reference(conn)
    finally:
        conn.close()
    # Which ring spells which value depends on the values: read anew.
    from backend.data.search import rings
    rings.forget()
    return result
