"""Bulk import: PDFs into the BlobStore + index, load reference sources.

Shared service layer behind the /api/import endpoints (api.py) and the bootstrap
script (tools/import_data.py). Replaces the old "put PDFs into the report PDF
directory + python -m mpa_corpus.executors.ingest": in deploy the PDFs no longer sit
as a directory but in object storage (rustfs), and every upload runs through our
backend (no pre-signed URLs).

Initial setup needs two things:
  1. the original PDFs                -> blob only (upload just stores bytes)
  2. data/quellen/*.json (reference)  -> register / vocabulary
The import deliberately does NO processing of a PDF: the full-text index, OCR,
LLM metadata and the figure/table graph are all built platform-internally by
mpa_corpus.scheduler, which picks up freshly stored blobs on its
own. The mass-import script (tools/import_data.py) is therefore pure upload.
"""
from __future__ import annotations

from pathlib import Path

from mpa_corpus.executors import ingest
from mpa_corpus.runtime import sources_dir
from mpa_corpus.ports import Blobs as BlobStore

# Reference file names import_reference knows (the rest is ignored).
REFERENZ_DATEIEN = (
    "auftragsregister.json",
    "mdb_VerfahrenHauptgruppe.json",
    "mdb_VerfahrenUntergruppe.json",
    "mdb_Werkstoffgruppe.json",
    "mdb_Themen.json",
    "mdb_QuellentextArt.json",
    "mdb_Sprache.json",
)


def store_document(blobs: BlobStore, relpath: str, data: bytes) -> None:
    """Store one PDF's raw bytes under its blob key (= files.storage_ref).
    Nothing else: indexing, OCR, metadata and the figure graph are the internal
    worker's job (mpa_corpus.scheduler), which discovers the new
    blob and processes it. Overwriting an existing key is fine — re-uploading a
    corrected scan keeps object storage authoritative, the worker re-derives."""
    blobs.put(relpath, data)


def save_reference_file(name: str, data: bytes,
                        quellen_dir: Path | None = None) -> bool:
    """Store an uploaded reference JSON. Unknown names are rejected (False) so
    the endpoint does not write anything arbitrary to disk."""
    if Path(name).name not in REFERENZ_DATEIEN:
        return False
    quellen_dir = quellen_dir or sources_dir()
    quellen_dir.mkdir(parents=True, exist_ok=True)
    (quellen_dir / Path(name).name).write_bytes(data)
    return True


def import_reference(conn, quellen_dir: Path | None = None) -> dict:
    """(Re)load register / vocabulary from the stored JSONs.
    Idempotent — the loaders clear their tables beforehand."""
    quellen_dir = quellen_dir or sources_dir()
    register = ingest.load_register(conn, quellen_dir)
    n_vok = ingest.load_vokabular(conn, quellen_dir)
    conn.commit()
    return {"register": len(register), "vocabulary": n_vok}
