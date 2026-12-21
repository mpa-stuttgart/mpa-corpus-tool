"""Bootstrap import: load reference sources + all PDFs through the backend.

The canonical way to populate a fresh instance — in dev as in deploy. Runs over
HTTP against the /api/import endpoints (no direct access to the DB or object
store), so that "everything through the backend" also holds for the import.
The PDF upload only stores the blob — the backend's analysis worker then indexes
and analyses it, so a freshly imported instance fills in over the next minutes.

Example (explicit paths, e.g. a second holding):
  python tools/import_data.py \
      --api http://127.0.0.1:8040 --token secret --group Allgemein \
      --pdfs /pfad/Berichte-PDF --quellen /pfad/quellen

Every document goes into the group named by `--group` (2026-11-13: there is no
default group to catch it).

Defaults to the existing repo layout (Berichte-PDF/ + data/quellen/).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

REFERENCE_FILES = (
    "auftragsregister.json",
    "mdb_VerfahrenHauptgruppe.json",
    "mdb_VerfahrenUntergruppe.json",
    "mdb_Werkstoffgruppe.json",
    "mdb_Themen.json",
    "mdb_QuellentextArt.json",
    "mdb_Sprache.json",
)


def _request(method: str, url: str, token: str, data: bytes | None = None,
             ctype: str = "application/octet-stream") -> dict:
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("X-Import-Token", token)
    if data is not None:
        req.add_header("Content-Type", ctype)
    with urllib.request.urlopen(req, timeout=300) as r:
        body = r.read().decode()
    return json.loads(body) if body else {}


def _error_text(exc: urllib.error.HTTPError) -> str:
    try:
        return json.loads(exc.read().decode()).get("detail", str(exc))
    except Exception:
        return str(exc)


def import_references(api: str, token: str, sources: Path) -> None:
    uploaded = 0
    for name in REFERENCE_FILES:
        path = sources / name
        if not path.exists():
            continue
        _request("PUT", f"{api}/api/import/reference/{quote(name)}", token,
                 path.read_bytes(), "application/json")
        uploaded += 1
    if not uploaded:
        print(f"  no reference JSONs found in {sources} — skipped")
        return
    res = _request("POST", f"{api}/api/import/reference-reload", token)
    print(f"  reference loaded: register={res.get('register')} "
          f"vocabulary={res.get('vocabulary')}")


def import_pdfs(api: str, token: str, pdfs: Path, group: str) -> None:
    files = sorted(p for p in pdfs.rglob("*.pdf") if p.is_file())
    print(f"  {len(files)} PDFs in {pdfs}")
    # The upload stores the blob and registers the file in its group; analysis
    # is the platform worker's job, so there is nothing to report per file
    # beyond stored vs. HTTP error.
    counts = {"stored": 0, "errors": 0}
    t0 = time.time()
    for i, p in enumerate(files, 1):
        relpath = p.relative_to(pdfs).as_posix()
        url = (f"{api}/api/import/document/{quote(relpath)}"
               f"?group={quote(group)}")
        try:
            _request("PUT", url, token, p.read_bytes(), "application/pdf")
            counts["stored"] += 1
        except urllib.error.HTTPError as exc:
            counts["errors"] += 1
            print(f"    ERROR {relpath}: {_error_text(exc)}")
        if i % 25 == 0 or i == len(files):
            print(f"    {i}/{len(files)} ({time.time()-t0:.0f}s) "
                  f"stored={counts['stored']} errors={counts['errors']}")


def main() -> None:
    ap = argparse.ArgumentParser(description="MPA-Corpus: bulk import through the backend")
    ap.add_argument("--api", default=os.environ.get("MPA_API", "http://127.0.0.1:8040"),
                    help="backend base URL (default http://127.0.0.1:8040)")
    ap.add_argument("--token", default=os.environ.get("MPA_IMPORT_TOKEN", ""),
                    help="import token (or env MPA_IMPORT_TOKEN)")
    ap.add_argument("--pdfs", type=Path, default=Path("Berichte-PDF"),
                    help="directory of PDFs (recursive; relpath = path below it)")
    ap.add_argument("--quellen", type=Path, default=Path("data/quellen"),
                    help="directory of reference JSONs")
    ap.add_argument("--group", default=os.environ.get("MPA_IMPORT_GROUP", ""),
                    help="the group every document goes into, by name"
                         " (or env MPA_IMPORT_GROUP); required for documents")
    ap.add_argument("--nur-referenz", action="store_true", help="load reference only")
    ap.add_argument("--nur-pdfs", action="store_true", help="load PDFs only")
    args = ap.parse_args()

    if not args.token:
        sys.exit("Error: --token (or MPA_IMPORT_TOKEN) required")
    if not args.nur_referenz and not args.group.strip():
        sys.exit("Error: --group (or MPA_IMPORT_GROUP) required for documents")
    api = args.api.rstrip("/")

    if not args.nur_pdfs:
        print("Reference sources:")
        import_references(api, args.token, args.quellen)
    if not args.nur_referenz:
        print("Documents:")
        import_pdfs(api, args.token, args.pdfs, args.group.strip())
    print("done.")


if __name__ == "__main__":
    main()
