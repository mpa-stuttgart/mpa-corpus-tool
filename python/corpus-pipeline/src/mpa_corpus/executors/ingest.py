"""Getting a file INTO the corpus — and nothing about what is in it.

Call:  python tools/corpus_cli.py ingest   (registers every unclaimed blob)
Idempotent: a blob a `files` row already points at is skipped; a deleted one
does not disappear on its own (on purpose — rebuilding the index is deleting
the DB).

The source is the BlobStore (MPA_BLOB_BACKEND: a local directory in dev,
S3/rustfs in deploy).

**What is no longer here**, in two rounds, and they are the same argument made
twice:

  * 2026-08-21 — reading a document type, an MPA number and a year out of the
    file's NAME, and matching that number against the order register. Tables of
    one archive's vocabulary, compiled into the import path, running once,
    fingerprinted by nothing and changeable only by a deploy. They are nodes
    now (`attr.regex`, `attr.lookup`), with the vocabulary in their parameters.
  * 2026-08-24 — opening a PDF and writing its pages. That is a SUBDIVISION,
    and which kind of file divides into what belongs to whoever claims the kind
    (`plugins.subdivides`). Doing it here made the engine a producer the graph
    could not see: `graph.validate` could not refuse a pipeline that collided
    with it, and it held the one subdivision slot for `application/pdf`, so the
    PDF plugin could not divide a single report of the corpus it was written
    for. `pymupdf` left this module with it.

What is left is what "import" honestly means: a project, a `files` row, a size,
a storage reference. The register stays too — `load_register` fills the table a
lookup node reads, because loading reference data is import and interpreting it
is derivation.
"""
from __future__ import annotations

import json
import logging
import mimetypes
import re
import sys
import time
from pathlib import Path

from mpa_corpus import tree
from mpa_corpus.runtime import connect, get_blobs, sources_dir

_log = logging.getLogger(__name__)

#: Below this many characters per part, a file carries no usable text of its
#: own — it is a scan, and everything readable about it has to be derived. The
#: THRESHOLD lives here and the MEASUREMENT lives on the file (`native_chars`),
#: which is the way round that lets a reader change its mind: there used to be
#: a `needs_ocr` boolean instead, decided once at import, named after the one
#: step that cared, and zeroed by a different step that had read the pages —
#: after which, as the OCR module put it, it "can no longer be trusted".
OCR_THRESHOLD_CHARS = 50


def carries_own_text(native_chars: int | float | None) -> bool:
    """Does this file bring readable text of its own? The one place the
    threshold is applied, so a caller cannot disagree with another."""
    return (native_chars or 0) >= OCR_THRESHOLD_CHARS


def load_register(conn, quellen_dir: Path | None = None) -> list[tuple[str, str]]:
    """Load the order register from the JSON export. Returns (nr_digits, project)."""
    quellen_dir = quellen_dir or sources_dir()
    path = quellen_dir / "auftragsregister.json"
    if not path.exists():
        print(f"WARNING: {path} missing - register matching is skipped")
        return []
    entries = json.loads(path.read_text(encoding="utf-8-sig"))
    conn.execute("DELETE FROM register")
    rows = []
    for e in entries:
        no = (e.get("auftragsnr") or "").strip()
        project = re.sub(r"\s+", " ", (e.get("vorhaben") or "")).strip()
        if not no or not project:
            continue
        # One cell can contain several numbers ("871401/002 und 871401/200")
        for single in re.findall(r"\d[\d/.\- ]*\d", no):
            digits = re.sub(r"\D", "", single)
            if len(digits) >= 4:
                rows.append((single.strip(), digits, project))
    conn.executemany(
        "INSERT INTO register (order_no, nr_digits, project) VALUES (?,?,?)", rows
    )
    return [(r[1], r[2]) for r in rows]



# group values ("VerfahrenHauptgruppe", ...) are external MDB identifiers —
# keep them; they double as the mdb_<group>.json export file names. The second
# name is the key column the export writes (the loader reads by position).
VOCABULARY_GROUPS = (
    ("VerfahrenHauptgruppe", "Hauptgruppe"),
    ("VerfahrenUntergruppe", "Untergruppe"),
    ("Werkstoffgruppe", "Werkstoffgruppe"),
    ("Themen", "Themen"),
    ("QuellentextArt", "BuchJournalDissertation"),
    ("Sprache", "Sprache"),
)


def load_vokabular(conn, quellen_dir: Path | None = None) -> int:
    """(Re)load the vocabulary from the reference files. A row is the value
    and its label by position. Other spellings of a value are search rings
    since 2026-12-04 (`mpa_corpus.vocabulary`): a row that still carries
    `aliases` (2026-11-30 to 2026-12-04) loads without them, and the load
    says so once per file."""
    from mpa_corpus import vocabulary
    quellen_dir = quellen_dir or sources_dir()
    n = 0
    conn.execute("DELETE FROM vocabulary")
    for group_name, _keycol in VOCABULARY_GROUPS:
        path = quellen_dir / f"mdb_{group_name}.json"
        if not path.exists():
            continue
        ignored = 0
        for e in json.loads(path.read_text(encoding="utf-8-sig")):
            e = dict(e)
            if e.pop("aliases", None):
                ignored += 1
            vals = [v for v in e.values() if v is not None]
            if not vals:
                continue
            abbreviation = str(vals[0]).strip()
            label = str(vals[1]).strip() if len(vals) > 1 else None
            conn.execute(
                "INSERT OR IGNORE INTO vocabulary (group_name, abbreviation, label) VALUES (?,?,?)",
                (group_name, abbreviation, label),
            )
            n += 1
        if ignored:
            _log.warning("%s: the aliases of %d values are ignored — other"
                         " spellings of a value are search rings now (the"
                         " group's Research tab)", path.name, ignored)
    vocabulary.forget()
    return n


def export_vokabular(conn, group_name: str) -> list[dict] | None:
    """One vocabulary group in the shape `load_vokabular` reads — key column
    and label — so it can be edited outside the tool and loaded again. None
    for a group the loader does not know."""
    keycol = dict(VOCABULARY_GROUPS).get(group_name)
    if keycol is None:
        return None
    return [{keycol: r["abbreviation"], "label": r["label"]}
            for r in conn.execute(
                "SELECT abbreviation, label FROM vocabulary WHERE group_name = ?"
                " ORDER BY abbreviation", (group_name,))]


def media_type_of(relpath: str) -> str:
    """What a stored blob is, from its key. Best effort and honest about it —
    `application/octet-stream` is the answer when nobody can tell, and
    `plugins.claimant_of` falls back to the extension for exactly that case."""
    guessed, _ = mimetypes.guess_type(Path(relpath).name)
    return guessed or "application/octet-stream"


def register_file(conn, relpath: str, data: bytes,
                  media_type: str = "") -> str:
    """Put a file in the tree without reading it.

    A project, a `files` row, a size, a storage reference — the whole of what
    getting a file INTO a corpus means. What the file is DIVIDED INTO is not
    decided here and by design: whoever claims its media type decides that,
    through a pipeline, at its own pace. A picture, a spreadsheet and a report
    all arrive the same way now; until 2026-08-24 the report did not, and the
    exception is what kept the PDF plugin from dividing one.

    Returns a status word, because the loops that call it report one."""
    filename = Path(relpath).name
    known = conn.execute(
        "SELECT 1 FROM files WHERE storage_ref = ?", (relpath,)).fetchone()
    if known:
        return "bekannt"
    project_id = tree.create_project(conn, filename)
    file_id = tree.add_file(
        conn, project_id, name=filename,
        content_type=media_type or media_type_of(relpath),
        storage_plugin=tree.BUILTIN_STORAGE, storage_ref=relpath,
        filename=filename, file_size=len(data),
        inserted_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    tree.set_primary(conn, project_id, file_id)
    return "neu"


def register_all(conn, blobs=None) -> None:
    """Put every blob nobody claims into the tree, without opening any of it.

    What this used to do — open each PDF and write its pages — is a
    SUBDIVISION, and a subdivision belongs to whoever claims the kind of file
    (`plugins.subdivides`). Doing it here made the engine the producer of the
    corpus's own reports on a path no plugin could take, which is what kept
    the PDF plugin from dividing a single one of them. Pages arrive when a
    pipeline runs, like sheets and slides always have.
    """
    from mpa_corpus import blob_refs
    from mpa_corpus import plugins as contract

    blobs = blobs or get_blobs()
    readable = []
    for key in blobs.iter_keys():
        media = media_type_of(key)
        suffix = "." + key.rsplit(".", 1)[-1].lower() if "." in key else ""
        if contract.claimant_of(media, suffix):
            readable.append(key)
    # Asked of the files, per key and by index (`blob_refs`).
    claimed = blob_refs.claimed(conn, readable, blob_refs.SOURCES[:1])
    todo = [key for key in readable if key not in claimed]
    print(f"{len(todo)} blobs nobody claims yet, of a kind somebody reads")

    t0 = time.time()
    for i, key in enumerate(todo, 1):
        register_file(conn, key, blobs.read(key))
        if i % 25 == 0 or i == len(todo):
            print(f"  {i}/{len(todo)} ({time.time()-t0:.0f}s)")
        conn.commit()


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    conn = connect()
    register = load_register(conn)
    print(f"Auftragsregister: {len(register)} Nummern")
    n_vok = load_vokabular(conn)
    print(f"Vokabular: {n_vok} Begriffe")
    register_all(conn)
    conn.commit()

    docs = conn.execute("SELECT COUNT(*) FROM files WHERE content_type <> ?",
                        (tree.FOLDER,)).fetchone()[0]
    undivided = conn.execute(
        "SELECT COUNT(*) FROM files WHERE content_type <> ? AND"
        " COALESCE(pages, 0) = 0", (tree.FOLDER,)).fetchone()[0]
    print(
        f"\nregistered: {docs} files, {undivided} of them not divided yet. "
        f"Dividing them, and everything that can be read out of them, is the "
        f"pipeline's — run one."
    )
    conn.close()


if __name__ == "__main__":
    main()
