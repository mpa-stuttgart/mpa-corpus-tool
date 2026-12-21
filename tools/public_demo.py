"""A development instance filled with PUBLIC documents, laid out to show scope.

The fabricated corpus (`fabricate_corpus.py`) shows the machinery; this shows
what the analysis scope (`mpa_corpus.aspects`) does to real documents, one level
at a time, in one project whose files this instance stores:

    Arbeitsschutz beim Schweißen            base: minimal
      TRGS-528_Fachbeitrag.pdf              the base, nothing added
      Merkblätter/                          + standard
        DGUV-209-010_Lichtbogenschweißen.pdf
        DGUV-209-011_Gasschweißen.pdf
      Lüftung/
        FBHM-077_Schweißrauche.pdf          the base again, one folder down
        DGUV-209-077_Lüftung.pdf            + standard, on the FILE
      Scans/                                + full
        DGUV-209-077_Scan.pdf               the same leaflet without a text layer
      Fotos/                                + standard
        three Wikimedia Commons photos (CC BY-SA 4.0)

The second project comes from the directory agent (`data/dev-agent.yaml`, source
`forschung`, arXiv preprints): its base is the YAML's `aspects`, and this script
sets one folder of it to `full`, so a mirrored tree shows the same levels.

Every document is publicly downloadable; the scan is made HERE from one of
them, because a public PDF that has no text layer and is worth reading is rare,
and the VLM arm only has work on a page without letters.

    uv run python tools/public_demo.py --download data/public-download
    uv run python tools/public_demo.py            # download (if missing) + upload

Needs the instance up (`scripts/dev.sh` with MPA_DEV_FABRICATE=0).
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PROJECT = "Arbeitsschutz beim Schweißen"
PROJECT_DESCRIPTION = ("Öffentliche Regeln und Merkblätter von BAuA, IFA und"
                       " DGUV — angelegt, um den Analyse-Umfang je Ebene zu"
                       " zeigen.")
BASE = ["minimal"]
SHARE_NAME = "Rührreibschweißen – Forschung (arXiv)"
SHARE_FOLDER = "Abbildungen-auswerten"

#: (path inside the project, source URL). `None` is made locally.
DOCUMENTS = (
    ("TRGS-528_Fachbeitrag.pdf",
     "https://www.dguv.de/medien/ifa/de/pub/grl/pdf/2009_111.pdf"),
    ("Merkblätter/DGUV-209-010_Lichtbogenschweißen.pdf",
     "https://publikationen.dguv.de/widgets/pdf/download/article/318"),
    ("Merkblätter/DGUV-209-011_Gasschweißen.pdf",
     "https://publikationen.dguv.de/widgets/pdf/download/article/319"),
    ("Lüftung/FBHM-077_Schweißrauche.pdf",
     "https://publikationen.dguv.de/widgets/pdf/download/article/4398"),
    ("Lüftung/DGUV-209-077_Lüftung.pdf",
     "https://publikationen.dguv.de/widgets/pdf/download/article/797"),
    ("Scans/DGUV-209-077_Scan.pdf", None),
    ("Fotos/Schweißgeräte.jpg",
     "https://upload.wikimedia.org/wikipedia/commons/1/14/Schwei%C3%9Fgeraete.jpg"),
    ("Fotos/WIG-Schweißen.jpg",
     "https://upload.wikimedia.org/wikipedia/commons/thumb/4/4d/Tig_Welding.jpg"
     "/1920px-Tig_Welding.jpg"),
    ("Fotos/WIG-Brenner.jpg",
     "https://upload.wikimedia.org/wikipedia/commons/3/3c/Wig-merkle-ein.jpg"),
)

#: What each level ADDS to the base. A folder reaches everything below it.
ADDITIONS = {
    "Merkblätter": ["standard"],
    "Lüftung/DGUV-209-077_Lüftung.pdf": ["standard"],
    "Scans": ["full"],
    "Fotos": ["standard"],
}


def _download(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for path, url in DOCUMENTS:
        local = target / path
        if url is None or local.exists():
            continue
        local.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": "mpa-dev/0.1"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            local.write_bytes(resp.read())
        print(f"downloaded {path}")
    scan = target / "Scans/DGUV-209-077_Scan.pdf"
    if not scan.exists():
        _make_scan(target / "Lüftung/DGUV-209-077_Lüftung.pdf", scan)
        print(f"made {scan.relative_to(target)} (no text layer)")


def _make_scan(source: Path, target: Path) -> None:
    """Every page as a grey JPEG and nothing else — what a scanner hands over.
    Drawn by the PDF plugin's engine (PDFium), written by Pillow, which embeds
    a grey page as a JPEG (DCTDecode) at the page's size."""
    from mpa_pdf_plugin import engine

    target.parent.mkdir(parents=True, exist_ok=True)
    with engine.open(source.read_bytes()) as doc:
        pages = [doc.page(n).render(130).image().convert("L")
                 for n in range(doc.page_count)]
    pages[0].save(target, "PDF", save_all=True, append_images=pages[1:],
                  resolution=130, quality=70)


class Api:
    def __init__(self, base: str, user: str, password: str) -> None:
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.call("POST", "/api/auth/login",
                  {"username": user, "password": password})

    def call(self, method: str, path: str, body: object = None,
             raw: bytes | None = None) -> dict:
        data = raw if raw is not None else (
            None if body is None else json.dumps(body).encode())
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if raw is None and body is not None:
            req.add_header("Content-Type", "application/json")
        with self.opener.open(req, timeout=120) as resp:
            text = resp.read()
        return json.loads(text) if text else {}


def _walk(nodes: list[dict], prefix: str = "") -> dict[str, int]:
    """Path inside the project -> file id, folders included."""
    found: dict[str, int] = {}
    for node in nodes:
        path = f"{prefix}{node['name']}"
        found[path] = node["id"]
        found.update(_walk(node.get("children") or [], path + "/"))
    return found


def _upload(api: Api, source: Path) -> None:
    listing = api.call("GET", "/api/projects")["projects"]
    existing = next((p for p in listing if p["name"] == PROJECT), None)
    if existing:
        project_id = existing["id"]
        print(f"{PROJECT}: exists (id {project_id})")
    else:
        project_id = api.call("POST", "/api/projects", {
            "name": PROJECT, "description": PROJECT_DESCRIPTION,
            "aspects": BASE})["id"]
        print(f"{PROJECT}: created (id {project_id}), base {BASE}")
    held = _walk(api.call("GET", f"/api/projects/{project_id}")["tree"])
    for path, _url in DOCUMENTS:
        if path in held:
            continue
        quoted = urllib.parse.quote(path)
        api.call("PUT", f"/api/projects/{project_id}/files/{quoted}",
                 raw=(source / path).read_bytes())
        print(f"  uploaded {path}")
    held = _walk(api.call("GET", f"/api/projects/{project_id}")["tree"])
    for path, names in ADDITIONS.items():
        api.call("PATCH", f"/api/files/{held[path]}", {"aspects": names})
        print(f"  {path}: + {', '.join(names)}")

    share = next((p for p in listing if p["name"] in ("fsw-forschung", SHARE_NAME)),
                 None)
    if share is None:
        print("the share project is not there (is the dir-agent pane up?)")
        return
    if share["name"] != SHARE_NAME:
        api.call("PATCH", f"/api/projects/{share['id']}", {"name": SHARE_NAME})
    folder = _walk(api.call("GET", f"/api/projects/{share['id']}")["tree"]) \
        .get(SHARE_FOLDER)
    if folder:
        api.call("PATCH", f"/api/files/{folder}", {"aspects": ["full"]})
        print(f"{SHARE_NAME}: {SHARE_FOLDER}/ + full")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--download", default=str(ROOT / "data" / "public-download"),
                    help="where the documents are kept")
    ap.add_argument("--api", default="http://127.0.0.1:8040")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="admin")
    ap.add_argument("--no-upload", action="store_true")
    args = ap.parse_args()
    source = Path(args.download).resolve()
    _download(source)
    if not args.no_upload:
        _upload(Api(args.api, args.user, args.password), source)
    return 0


if __name__ == "__main__":
    sys.exit(main())
