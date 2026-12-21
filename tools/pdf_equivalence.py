"""Snapshot what the PDF and image plugins make of a set of files, and compare
two snapshots.

When a plugin changes the engine underneath it, whether a page still reads the
same is a question about OUTPUT. So this asks only the plugins' public
module-level functions, the same ones the step handlers call (`CONTRACT`), and
records what they answer. Run it on the old code and on the new, and `compare`
says per function and per page how far the two drift.

    uv run python tools/pdf_equivalence.py snapshot --out DIR [--ocr all|scans|none]
        [--jobs N] [--keep-png] [--at COMMIT] FILE_OR_DIR...
    uv run python tools/pdf_equivalence.py compare BASE NEW [--report FILE.md]

A snapshot is a directory: `manifest.json` (git commit, environment, options,
and the contract: every function called, with its signature) and one JSON per
distinct file under `files/`, keyed by the SHA-256 of its bytes, so the same
bytes under two paths are read once and a renamed file still pairs. A PDF is
recognised by its magic bytes, an image by its suffix. The files read are
holdings: write snapshots OUTSIDE the repository.

Every call is wrapped: an exception is recorded (type and message) and the run
goes on. A picture is kept as its size, digest and a grayscale thumbnail
`THUMB_W` pixels wide (`--keep-png` also writes the page renders), compared by
mean absolute difference. `--ocr scans` recognises the pages that have no text
layer to speak of (and builds the searchable copy of a file that needs one),
`--ocr all` every page, which is what a baseline for an OCR change wants.
`--at COMMIT` snapshots the plugin sources of that commit instead of the
working tree's (exported with `git archive`, nothing is checked out), so a
baseline can be taken, and taken again, while the tree is being changed.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import importlib
import inspect
import io
import json
import os
import re
import statistics
import subprocess
import sys
import time
import unicodedata
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict, is_dataclass
from multiprocessing import get_context
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORMAT = 1
PDF = "mpa_pdf_plugin."
IMG = "mpa_image_plugin."
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".webp",
                  ".bmp"}
SVG_SUFFIXES = {".svg", ".svgz"}
THUMB_W = 64
#: How many detected figures and tables of a page are cropped.
MAX_CROPS = 6
#: Below this score a record counts as drifted in the summary.
DRIFT = 0.999

#: The plugins' public API this tool calls: what a migration keeps stable.
#: The manifest records each one's signature at snapshot time.
CONTRACT = (
    PDF + "pdf.pages", PDF + "pdf.is_scan", PDF + "pdf.page_box",
    PDF + "pdf.render", PDF + "pdf.render_region",
    PDF + "layout.page_rect", PDF + "layout.page_text_health",
    PDF + "layout.extract_native_blocks", PDF + "layout.extract_scan_blocks",
    PDF + "layout.read_scan_page", PDF + "layout.read_copy_page",
    PDF + "layout.compose_page_text", PDF + "layout.ocr_weakness",
    PDF + "graphics.has_graphics", PDF + "graphics.page_graphics",
    PDF + "graphics.crop",
    PDF + "searchable.available", PDF + "searchable.needs_ocr",
    PDF + "searchable.sample_lang", PDF + "searchable.build",
    PDF + "searchable.made_with",
    IMG + "image.facts", IMG + "image.render", IMG + "image.decodable",
    IMG + "svg.inflate", IMG + "svg.words", IMG + "svg.facts",
    IMG + "svg.render", IMG + "svg.decodable",
)
#: Module constants the calls are parameterised with, read where they live.
CONSTANTS = (PDF + "pdf.OCR_THRESHOLD_CHARS", PDF + "pdf.DEFAULT_DPI",
             PDF + "searchable.DPI", PDF + "searchable.LANG",
             PDF + "graphics.CROP_DPI", IMG + "image.DEFAULT_MAX_PX",
             IMG + "svg.DEFAULT_MAX_PX")
#: Where the plugin sources live, for `--at`.
SOURCES = ("python/pdf-plugin/src", "python/image-plugin/src",
           "python/plugin-sdk/src")
#: Set by `--at` for the interpreter it starts: the commit the plugins are from.
SOURCE_ENV = "MPA_EQUIVALENCE_PLUGINS_COMMIT"
#: Package versions the manifest records; one that is not installed is
#: recorded as None. `pymupdf` left the repository on 2026-12-16 and stays on
#: the list so that a baseline taken before says which version it was made by.
PACKAGES = ("pymupdf", "pypdfium2", "pdfplumber", "pypdf", "pillow",
            "reportlab", "resvg-py", "mpa-pdf-plugin", "mpa-image-plugin",
            "mpa-plugin-sdk")


# --- Recording ----------------------------------------------------------------

def _api(name: str):
    module, _, attr = name.rpartition(".")
    return getattr(importlib.import_module(module), attr)


def _constant(name: str, default):
    try:
        return _api(name)
    except Exception:  # noqa: BLE001 — a constant that moved is the default
        return default


def _short(name: str) -> str:
    return name.removeprefix(PDF).removeprefix(IMG)


def _plain(value):
    """JSON for whatever a plugin function answers: bytes as their length and
    digest, dataclasses and rectangles as plain fields and lists."""
    if isinstance(value, (bytes, bytearray)):
        return {"bytes": len(value),
                "sha256": hashlib.sha256(value).hexdigest()}
    if is_dataclass(value) and not isinstance(value, type):
        return _plain(asdict(value))
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, float):
        return round(value, 4)
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, (list, tuple)) or hasattr(value, "__iter__"):
        return [_plain(v) for v in value]
    return repr(value)


def _picture(png: bytes) -> dict:
    """A rendered image as size, digest and a grayscale thumbnail."""
    from PIL import Image
    with Image.open(io.BytesIO(png)) as img:
        img.load()
        width, height = img.size
        fmt, mode = img.format, img.mode
        thumb_h = max(1, round(THUMB_W * height / max(1, width)))
        thumb = img.convert("L").resize((THUMB_W, thumb_h),
                                        Image.Resampling.BOX)
    return {"format": fmt, "mode": mode, "w": width, "h": height,
            "bytes": len(png), "sha256": hashlib.sha256(png).hexdigest(),
            "thumb_h": thumb_h, "thumb": list(thumb.tobytes())}


def _count(found) -> dict:
    return {"pages": len(found)}


class Calls:
    """The records of one scope, a file or a page: label → what came back."""

    def __init__(self) -> None:
        self.records: dict[str, dict] = {}

    def call(self, label: str, name: str, *args, keep=_plain, **kwargs):
        """`name(*args, **kwargs)`, timed; the answer is returned raw and
        recorded through `keep`. An exception is recorded, never raised."""
        started = time.perf_counter()
        record = {"fn": _short(name)}
        try:
            value = _api(name)(*args, **kwargs)
            record.update(ok=True, ms=_ms(started), value=keep(value))
        except Exception as exc:  # noqa: BLE001 — recorded, the run goes on
            value = None
            record.update(ok=False, ms=_ms(started),
                          error=f"{type(exc).__name__}: {exc}"[:500])
        self.records[label] = record
        return value

    def put(self, label: str, name: str, value) -> None:
        """A value one call answered for many scopes (one page of `pages`)."""
        self.records[label] = {"fn": _short(name), "ok": True, "value": value}


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)


# --- One PDF --------------------------------------------------------------------

def _spread(pages: dict[int, Calls], label: str, found) -> None:
    """Each page's text of a `pdf.pages` answer, onto its page."""
    for page in found or []:
        if page.number in pages:
            pages[page.number].put(label, PDF + "pdf.pages", page.text)


def _regions(box) -> dict[str, tuple]:
    """Fixed rectangles to draw, the same on every engine: the middle of the
    page, one hanging over its corner, one wholly off it (`clip_rect` draws the
    whole page for that)."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    return {"center": (x0 + w / 4, y0 + h / 4, x1 - w / 4, y1 - h / 4),
            "overhang": (x0 - 20, y0 - 20, x0 + w / 3, y0 + h / 3),
            "outside": (x1 + 10, y1 + 10, x1 + 60, y1 + 60)}


def _derived(page: Calls, tag: str, blocks) -> None:
    """What the handlers make of a block list: page text and OCR verdict."""
    if blocks is None:
        return
    page.call(f"layout.compose_page_text[{tag}]",
              PDF + "layout.compose_page_text", blocks)
    page.call(f"layout.ocr_weakness[{tag}]", PDF + "layout.ocr_weakness",
              blocks)


def _drawn(page: Calls, data: bytes, n: int, png_dir: Path | None) -> None:
    """The page and fixed regions of it, rendered."""
    png = page.call("pdf.render", PDF + "pdf.render", data, n, keep=_picture)
    if png and png_dir is not None:
        png_dir.mkdir(parents=True, exist_ok=True)
        (png_dir / f"{n:04d}.png").write_bytes(png)
    box = page.call("pdf.page_box", PDF + "pdf.page_box", data, n)
    if box is None:
        return
    for name, rect in _regions(box).items():
        page.call(f"pdf.render_region[{name}]", PDF + "pdf.render_region",
                  data, n, rect, keep=_picture)
        page.call(f"graphics.crop[{name}]", PDF + "graphics.crop", data, n,
                  rect, keep=_picture)


def _native_page(page: Calls, data: bytes, n: int, png_dir: Path | None):
    """Everything about one page that needs no OCR; answers its `page_rect`."""
    rect = page.call("layout.page_rect", PDF + "layout.page_rect", data, n)
    _drawn(page, data, n, png_dir)
    page.call("layout.page_text_health", PDF + "layout.page_text_health",
              data, n)
    blocks = page.call("layout.extract_native_blocks",
                       PDF + "layout.extract_native_blocks", data, n)
    _derived(page, "native", blocks)
    page.call("graphics.has_graphics", PDF + "graphics.has_graphics", data, n)
    found = page.call("graphics.page_graphics", PDF + "graphics.page_graphics",
                      data, n)
    for index, entry in enumerate((found or [])[:MAX_CROPS], start=1):
        page.call(f"graphics.crop[found {index}]", PDF + "graphics.crop",
                  data, n, tuple(entry["bbox"]), keep=_picture)
    return rect


def _past_end(file: Calls, data: bytes, n: int) -> None:
    """What the page functions say of a page the document does not have."""
    for name in ("pdf.render", "pdf.page_box", "layout.page_rect",
                 "layout.page_text_health", "layout.extract_native_blocks"):
        file.call(f"{name}[past end]", PDF + name, data, n,
                  keep=lambda v: _plain(v) if not isinstance(v, bytes)
                  else _picture(v))


def _thin(page: Calls) -> bool:
    health = page.records.get("layout.page_text_health", {}).get("value")
    limit = _constant(PDF + "pdf.OCR_THRESHOLD_CHARS", 50)
    return not health or health[0] < limit


def _ocr_page(page: Calls, data: bytes, n: int, lang: str, dpi: int,
              copy: bytes | None, rect) -> None:
    page.call("layout.extract_scan_blocks", PDF + "layout.extract_scan_blocks",
              data, n, lang, dpi)
    blocks = page.call("layout.read_scan_page", PDF + "layout.read_scan_page",
                       data, n, lang, dpi)
    _derived(page, "scan", blocks)
    if copy is None or rect is None:
        return
    blocks = page.call("layout.read_copy_page", PDF + "layout.read_copy_page",
                       copy, n, rect)
    _derived(page, "copy", blocks)
    page.call("pdf.render[copy]", PDF + "pdf.render", copy, n, keep=_picture)


def _ocr(file: Calls, pages: dict[int, Calls], rects: dict, data: bytes,
         whole: bool) -> None:
    """Tesseract: the language sample, the searchable copy (of a file that
    needs one, or of every file with `whole`) read back, and the pages."""
    lang = file.call("searchable.sample_lang", PDF + "searchable.sample_lang",
                     data) or _constant(PDF + "searchable.LANG", "deu")
    dpi = _constant(PDF + "searchable.DPI", 200)
    copy = None
    if whole:
        copy = file.call("searchable.build", PDF + "searchable.build", data,
                         lang=lang, dpi=dpi)
    if copy is not None:
        file.call("searchable.made_with[copy]", PDF + "searchable.made_with",
                  copy)
        _spread(pages, "pdf.pages[copy]",
                file.call("pdf.pages[copy]", PDF + "pdf.pages", copy,
                          keep=_count))
    for n, page in pages.items():
        if whole or _thin(page):
            _ocr_page(page, data, n, lang, dpi, copy, rects.get(n))


def snapshot_pdf(data: bytes, ocr: str = "scans",
                 png_dir: Path | None = None) -> dict:
    """Every recorded answer about one PDF: `file` and `pages` (1-based)."""
    file = Calls()
    found = file.call("pdf.pages", PDF + "pdf.pages", data, keep=_count)
    shown = file.call("pdf.pages[shown]", PDF + "pdf.pages", data, shown=True,
                      keep=_count)
    file.call("pdf.is_scan", PDF + "pdf.is_scan", found or [])
    needs = file.call("searchable.needs_ocr", PDF + "searchable.needs_ocr",
                      found or [])
    file.call("searchable.made_with[original]", PDF + "searchable.made_with",
              data)
    count = len(found or shown or [])
    pages = {n: Calls() for n in range(1, count + 1)}
    _spread(pages, "pdf.pages", found)
    _spread(pages, "pdf.pages[shown]", shown)
    _past_end(file, data, count + 1)
    rects = {n: _native_page(page, data, n, png_dir)
             for n, page in pages.items()}
    if ocr != "none":
        _ocr(file, pages, rects, data, whole=ocr == "all" or bool(needs))
    return {"file": file.records,
            "pages": {str(n): page.records for n, page in pages.items()}}


def snapshot_image(data: bytes, svg: bool) -> dict:
    """Every recorded answer about one raster image or drawing."""
    one = Calls()
    if svg:
        one.call("svg.inflate", IMG + "svg.inflate", data)
        one.call("svg.words", IMG + "svg.words", data)
        one.call("svg.facts", IMG + "svg.facts", data)
        one.call("svg.render", IMG + "svg.render", data, keep=_picture)
    else:
        one.call("image.facts", IMG + "image.facts", data)
        one.call("image.render", IMG + "image.render", data, keep=_picture)
    return {"file": one.records, "pages": {}}


# --- A snapshot ------------------------------------------------------------------

def _kind(path: Path) -> str | None:
    suffix = path.suffix.lower()
    if suffix in SVG_SUFFIXES:
        return "svg"
    if suffix in IMAGE_SUFFIXES:
        return "image"
    with path.open("rb") as fh:
        return "pdf" if fh.read(5) == b"%PDF-" else None


def find_inputs(paths: list[str]) -> dict[str, dict]:
    """Distinct files under `paths`, by content: sha256 → kind and paths."""
    found: dict[str, dict] = {}
    for given in paths:
        root = Path(given).expanduser()
        candidates = [root] if root.is_file() else sorted(
            p for p in root.rglob("*") if p.is_file())
        for path in candidates:
            kind = _kind(path)
            if kind is None:
                continue
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            entry = found.setdefault(sha, {"kind": kind, "paths": []})
            entry["paths"].append(str(path.resolve()))
    return found


def snapshot_one(sha: str, entry: dict, out: str, ocr: str,
                 keep_png: bool) -> dict:
    """One file into `out/files/<sha>.json`; answers its manifest entry."""
    path = Path(entry["paths"][0])
    data = path.read_bytes()
    started = time.perf_counter()
    if entry["kind"] == "pdf":
        png_dir = Path(out) / "png" / sha[:16] if keep_png else None
        found = snapshot_pdf(data, ocr, png_dir)
    else:
        found = snapshot_image(data, svg=entry["kind"] == "svg")
    found.update(sha256=sha, kind=entry["kind"], paths=entry["paths"],
                 bytes=len(data))
    target = Path(out) / "files" / f"{sha}.json"
    target.write_text(json.dumps(found, ensure_ascii=False))
    records = [*found["file"].values(),
               *(r for page in found["pages"].values() for r in page.values())]
    return {"sha256": sha, "kind": entry["kind"], "paths": entry["paths"],
            "name": path.name, "pages": len(found["pages"]),
            "seconds": round(time.perf_counter() - started, 2),
            "errors": sum(1 for r in records if not r["ok"])}


def _git() -> dict:
    def run(*args: str) -> str:
        proc = subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                              text=True)
        return proc.stdout.strip()
    return {"commit": run("rev-parse", "HEAD"),
            "plugins_commit": os.environ.get(SOURCE_ENV),
            "dirty": run("status", "--porcelain", "--", "python/pdf-plugin",
                         "python/image-plugin", "python/plugin-sdk")
            .splitlines()}


def _module_files() -> dict[str, dict]:
    """Which source the plugins were imported from, and its digest."""
    found = {}
    for name in sorted({n.rsplit(".", 1)[0] for n in CONTRACT}):
        try:
            path = Path(importlib.import_module(name).__file__)
            found[name] = {"file": str(path), "sha256": hashlib.sha256(
                path.read_bytes()).hexdigest()}
        except Exception as exc:  # noqa: BLE001
            found[name] = {"error": f"{type(exc).__name__}: {exc}"}
    return found


def _tesseract() -> dict:
    exe = _constant(PDF + "searchable.resolve_tesseract", lambda: None)()
    if not exe:
        return {"exe": None}
    proc = subprocess.run([exe, "--version"], capture_output=True, text=True)
    first = (proc.stdout or proc.stderr).splitlines()
    return {"exe": exe, "version": first[0] if first else "",
            "tessdata": os.environ.get("TESSDATA_PREFIX")}


def _environment() -> dict:
    from importlib import metadata
    versions = {}
    for name in PACKAGES:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = None
    probes = Calls()
    for name in (PDF + "searchable.available", IMG + "image.decodable",
                 IMG + "svg.decodable"):
        probes.call(_short(name), name)
    return {"python": sys.version.split()[0], "packages": versions,
            "tesseract": _tesseract(), "probes": probes.records,
            "constants": {_short(n): _plain(_constant(n, None))
                          for n in CONSTANTS},
            "modules": _module_files(),
            "ocr_seats": os.environ.get("MPA_PDF_OCR_SEATS")}


def contract() -> list[dict]:
    """Every function the snapshot calls, with its signature."""
    out = []
    for name in CONTRACT:
        try:
            out.append({"name": name,
                        "signature": str(inspect.signature(_api(name)))})
        except Exception as exc:  # noqa: BLE001
            out.append({"name": name, "error": f"{type(exc).__name__}: {exc}"})
    return out


def _run_all(inputs: dict, out: Path, ocr: str, jobs: int,
             keep_png: bool) -> list[dict]:
    if jobs <= 1:
        return [snapshot_one(sha, e, str(out), ocr, keep_png)
                for sha, e in inputs.items()]
    done = []
    with ProcessPoolExecutor(max_workers=jobs,
                             mp_context=get_context("spawn")) as pool:
        futures = [pool.submit(snapshot_one, sha, e, str(out), ocr, keep_png)
                   for sha, e in inputs.items()]
        for future in as_completed(futures):
            done.append(future.result())
            print(f"  {done[-1]['name']}: {done[-1]['pages']} pages, "
                  f"{done[-1]['seconds']} s, {done[-1]['errors']} errors",
                  file=sys.stderr)
    return sorted(done, key=lambda d: d["sha256"])


def snapshot(paths: list[str], out: Path, ocr: str = "scans", jobs: int = 1,
             keep_png: bool = False) -> dict:
    """Snapshot every PDF and image under `paths` into `out`; answers the
    manifest, which is also written to `out/manifest.json`."""
    (out / "files").mkdir(parents=True, exist_ok=True)
    inputs = find_inputs(paths)
    started = time.perf_counter()
    files = _run_all(inputs, out, ocr, jobs, keep_png)
    manifest = {"format": FORMAT, "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "seconds": round(time.perf_counter() - started, 1),
                "git": _git(), "options": {"ocr": ocr, "jobs": jobs},
                "inputs": [str(Path(p).expanduser().resolve()) for p in paths],
                "environment": _environment(), "contract": contract(),
                "files": files}
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1))
    return manifest


# --- Comparing -------------------------------------------------------------------

def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "")).strip()


def similarity(a: str, b: str) -> float:
    """difflib ratio after NFC and whitespace collapse; by characters, by
    words where both texts are long (the quadratic matcher's limit)."""
    a, b = _norm(a), _norm(b)
    if a == b:
        return 1.0
    if len(a) * len(b) > 4_000_000:
        a, b = a.split(), b.split()
    return round(difflib.SequenceMatcher(None, a, b, autojunk=False).ratio(), 4)


def iou(a, b) -> float:
    ax0, ax1 = sorted((a[0], a[2]))
    ay0, ay1 = sorted((a[1], a[3]))
    bx0, bx1 = sorted((b[0], b[2]))
    by0, by1 = sorted((b[1], b[3]))
    w = min(ax1, bx1) - max(ax0, bx0)
    h = min(ay1, by1) - max(ay0, by0)
    inter = max(0.0, w) * max(0.0, h)
    union = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
    if union <= 0:
        return 1.0 if list(a) == list(b) else 0.0
    return inter / union


def match(a: list, b: list) -> list[tuple[int, int, float]]:
    """Greedy one-to-one pairing of two box lists by IoU, best pair first."""
    pairs = sorted(((iou(x, y), i, j) for i, x in enumerate(a)
                    for j, y in enumerate(b)), reverse=True)
    used_a, used_b, out = set(), set(), []
    for overlap, i, j in pairs:
        if overlap <= 0:
            break
        if i not in used_a and j not in used_b:
            used_a.add(i)
            used_b.add(j)
            out.append((i, j, overlap))
    return out


def _mean(values) -> float:
    values = [v for v in values if v is not None]
    return round(statistics.fmean(values), 4) if values else 1.0


def _texts(a, b) -> dict:
    if not (isinstance(a, str) and isinstance(b, str)):
        return _equal(a, b)
    return {"score": similarity(a, b), "chars": f"{len(a)}→{len(b)}"}


def _equal(a, b) -> dict:
    if a == b:
        return {"score": 1.0}
    return {"score": 0.0, "was": json.dumps(a, ensure_ascii=False)[:80],
            "now": json.dumps(b, ensure_ascii=False)[:80]}


def _grid(a: list, b: list) -> tuple[int, int]:
    """(equal cells, cells) of two cell grids, position by position."""
    equal = 0
    total = max(len(a), len(b))
    cells = 0
    for r in range(total):
        row_a = a[r] if r < len(a) else []
        row_b = b[r] if r < len(b) else []
        cells += max(len(row_a), len(row_b))
        equal += sum(1 for x, y in zip(row_a, row_b) if _norm(x) == _norm(y))
    return equal, cells


def _cells_of(block: dict) -> list:
    return ((block.get("detail") or {}).get("cells") or []
            if block.get("kind") == "table" else [])


def _cell_share(a: list, b: list, pairs) -> float | None:
    """Share of equal table cells over every table on either side."""
    partner = {i: j for i, j, _ in pairs}
    equal = cells = 0
    for i, block in enumerate(a):
        grid = _cells_of(block)
        other = _cells_of(b[partner[i]]) if i in partner else []
        e, c = _grid(grid, other) if grid else (0, len(sum(other, [])))
        equal, cells = equal + e, cells + c
    matched = set(partner.values())
    cells += sum(len(sum(_cells_of(blk), [])) for j, blk in enumerate(b)
                 if j not in matched)
    return round(equal / cells, 4) if cells else None


def _blocks(a, b) -> dict:
    """Two block lists: text of the whole, boxes, kinds and table cells."""
    if not (isinstance(a, list) and isinstance(b, list)):
        return _equal(a, b)
    if not a and not b:
        return {"score": 1.0, "count": "0→0"}
    pairs = match([x["bbox"] for x in a], [y["bbox"] for y in b])
    text = similarity("\n\n".join(x.get("text") or "" for x in a),
                      "\n\n".join(y.get("text") or "" for y in b))
    box = round(sum(o for _, _, o in pairs) / max(len(a), len(b)), 4)
    kinds = (round(sum(a[i]["kind"] == b[j]["kind"] for i, j, _ in pairs)
                   / len(pairs), 4) if pairs else 0.0)
    cells = _cell_share(a, b, pairs)
    return {"score": _mean([text, box, kinds, cells]),
            "count": f"{len(a)}→{len(b)}", "text": text, "bbox_iou": box,
            "kinds": kinds, "cells": cells}


def _graphics(a, b) -> dict:
    """Two `page_graphics` answers: rectangles, kinds, captions, table text."""
    if not (isinstance(a, list) and isinstance(b, list)):
        return _equal(a, b)
    if not a and not b:
        return {"score": 1.0, "count": "0→0"}
    pairs = match([x["bbox"] for x in a], [y["bbox"] for y in b])
    box = round(sum(o for _, _, o in pairs) / max(len(a), len(b)), 4)
    same = [(a[i], b[j]) for i, j, _ in pairs]
    kinds = _mean([float(x["kind"] == y["kind"]) for x, y in same]) \
        if same else 0.0
    captions = _mean([float(_norm(x.get("caption") or "")
                            == _norm(y.get("caption") or "")) for x, y in same])
    tables = [similarity(x.get("content_md") or "", y.get("content_md") or "")
              for x, y in same if x["kind"] == "table" or y["kind"] == "table"]
    md = _mean(tables) if tables else None
    return {"score": _mean([box, kinds, captions, md]),
            "count": f"{len(a)}→{len(b)}", "rect_iou": box, "kinds": kinds,
            "captions": captions, "table_md": md}


def _thumb_mad(a: dict, b: dict) -> float:
    """Mean absolute difference of two thumbnails, the second sampled onto
    the first's grid when their heights differ."""
    wa, ha, wb, hb = THUMB_W, a["thumb_h"], THUMB_W, b["thumb_h"]
    total = 0
    for y in range(ha):
        yb = min(hb - 1, y * hb // ha)
        for x in range(wa):
            total += abs(a["thumb"][y * wa + x] - b["thumb"][yb * wb + x])
    return total / (wa * ha)


def _picture_score(a, b) -> dict:
    if not (isinstance(a, dict) and isinstance(b, dict) and "thumb" in a
            and "thumb" in b):
        return _equal(a, b)
    if a["sha256"] == b["sha256"]:
        return {"score": 1.0, "mad": 0.0}
    mad = round(_thumb_mad(a, b), 2)
    out = {"score": round(1 - mad / 255, 4), "mad": mad}
    if (a["w"], a["h"]) != (b["w"], b["h"]):
        out["size"] = f"{a['w']}x{a['h']}→{b['w']}x{b['h']}"
    return out


def _health(a, b) -> dict:
    if not (isinstance(a, list) and isinstance(b, list)):
        return _equal(a, b)
    chars = min(a[0], b[0]) / max(a[0], b[0]) if max(a[0], b[0]) else 1.0
    garbled = abs(a[1] - b[1])
    return {"score": round(chars * (1 - min(1.0, garbled)), 4),
            "chars": f"{a[0]}→{b[0]}", "garbled": f"{a[1]}→{b[1]}"}


def _box(a, b) -> dict:
    if not (isinstance(a, list) and isinstance(b, list) and len(a) == 4
            and len(b) == 4):
        return _equal(a, b)
    return {"score": round(iou(a, b), 4)} if a != b else {"score": 1.0}


def _bytes(a, b) -> dict:
    """Bytes kept as length and digest: what they READ as is compared by the
    records made from them; here only whether they are the same, and size."""
    if not (isinstance(a, dict) and isinstance(b, dict) and "bytes" in a
            and "bytes" in b):
        return _equal(a, b)
    if a["sha256"] == b["sha256"]:
        return {"score": 1.0}
    size = min(a["bytes"], b["bytes"]) / max(a["bytes"], b["bytes"], 1)
    return {"score": round(size, 4), "bytes": f"{a['bytes']}→{b['bytes']}",
            "same_bytes": False}


BLOCK_LABELS = ("layout.extract_native_blocks", "layout.extract_scan_blocks",
                "layout.read_scan_page", "layout.read_copy_page")
PICTURE_LABELS = ("pdf.render", "pdf.render_region", "graphics.crop",
                  "image.render", "svg.render")


def comparator(label: str):
    """The metric for a record, by its label."""
    stem = label.split("[")[0]
    if stem in ("pdf.pages", "layout.compose_page_text"):
        return _texts
    if stem in BLOCK_LABELS:
        return _blocks
    if stem == "graphics.page_graphics":
        return _graphics
    if stem in PICTURE_LABELS:
        return _picture_score
    if stem == "layout.page_text_health":
        return _health
    if stem in ("pdf.page_box", "layout.page_rect"):
        return _box
    if stem in ("searchable.build", "svg.inflate"):
        return _bytes
    return _equal


def compare_record(label: str, a: dict | None, b: dict | None) -> dict:
    """One record of the base against the same record of the new snapshot."""
    if a is None or b is None:
        return {"status": "only in base" if b is None else "only in new",
                "score": None}
    out = {"status": "ok"}
    if a.get("ms") and b.get("ms"):
        out.update(ms_base=a["ms"], ms_new=b["ms"])
    if a["ok"] and b["ok"]:
        out.update(comparator(label)(a["value"], b["value"]))
    elif a["ok"] != b["ok"]:
        out.update(status="error appeared" if a["ok"] else "error gone",
                   score=0.0, error=(b if a["ok"] else a)["error"][:200])
    else:
        same = a["error"].split(":")[0] == b["error"].split(":")[0]
        out.update(score=1.0 if same else 0.0, status="error both",
                   error=b["error"][:200])
    return out


def _compare_scope(rows: list, name: str, page: str, a: dict, b: dict) -> None:
    for label in sorted(set(a) | set(b)):
        row = compare_record(label, a.get(label), b.get(label))
        row.update(label=label, file=name, page=page)
        rows.append(row)


def _load_file(snap: Path, sha: str) -> dict:
    return json.loads((snap / "files" / f"{sha}.json").read_text())


def _display(entry: dict) -> str:
    return f"{entry.get('name') or Path(entry['paths'][0]).name} ({entry['sha256'][:8]})"


def compare(base: Path, new: Path) -> dict:
    """Every record of two snapshots against each other."""
    mb = json.loads((base / "manifest.json").read_text())
    mn = json.loads((new / "manifest.json").read_text())
    by_base = {f["sha256"]: f for f in mb["files"]}
    by_new = {f["sha256"]: f for f in mn["files"]}
    rows: list[dict] = []
    for sha in sorted(set(by_base) & set(by_new)):
        fa, fb = _load_file(base, sha), _load_file(new, sha)
        name = _display(by_base[sha])
        _compare_scope(rows, name, "-", fa["file"], fb["file"])
        for page in sorted(set(fa["pages"]) | set(fb["pages"]), key=int):
            _compare_scope(rows, name, page, fa["pages"].get(page, {}),
                           fb["pages"].get(page, {}))
    return {"base": mb, "new": mn, "rows": rows,
            "only_base": [_display(by_base[s]) for s in set(by_base) - set(by_new)],
            "only_new": [_display(by_new[s]) for s in set(by_new) - set(by_base)]}


# --- The report --------------------------------------------------------------------

def _fn(row: dict) -> str:
    return row["label"]


def _per_function(rows: list[dict]) -> list[dict]:
    """One summary line per record label."""
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(_fn(row), []).append(row)
    out = []
    for label, group in sorted(groups.items()):
        scores = [r["score"] for r in group if r["score"] is not None]
        ratios = [r["ms_new"] / r["ms_base"] for r in group
                  if r.get("ms_base", 0) >= 0.05 and "ms_new" in r]
        out.append({
            "label": label, "records": len(group),
            "identical": sum(1 for s in scores if s >= 1.0),
            "mean": _mean(scores) if scores else None,
            "min": min(scores) if scores else None,
            "appeared": sum(r["status"] == "error appeared" for r in group),
            "gone": sum(r["status"] == "error gone" for r in group),
            "missing": sum(r["status"].startswith("only") for r in group),
            "ratio": round(statistics.median(ratios), 2) if ratios else None,
            "ms_base": round(sum(r.get("ms_base", 0) for r in group)),
            "ms_new": round(sum(r.get("ms_new", 0) for r in group))})
    return out


def _worst_pages(rows: list[dict], limit: int) -> list[dict]:
    pages: dict[tuple, list[dict]] = {}
    for row in rows:
        if row["score"] is not None:
            pages.setdefault((row["file"], row["page"]), []).append(row)
    out = []
    for (name, page), group in pages.items():
        worst = min(group, key=lambda r: r["score"])
        out.append({"file": name, "page": page, "min": worst["score"],
                    "worst": worst["label"],
                    "mean": _mean([r["score"] for r in group]),
                    "drifted": sum(r["score"] < DRIFT for r in group)})
    out.sort(key=lambda p: (p["min"], p["mean"]))
    return [p for p in out if p["min"] < DRIFT][:limit]


def _metrics(row: dict) -> str:
    skip = {"status", "score", "label", "file", "page", "ms_base", "ms_new"}
    return "; ".join(f"{k}={v}" for k, v in row.items()
                     if k not in skip and v is not None).replace("|", "/")


def _table(head: list[str], lines: list[list]) -> list[str]:
    def cell(v):
        return "–" if v is None else str(v).replace("|", "/").replace("\n", " ")
    return (["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
            + ["| " + " | ".join(cell(v) for v in line) + " |"
               for line in lines])


def _signature_changes(result: dict) -> list[list]:
    old = {c["name"]: c.get("signature", c.get("error")) for c in
           result["base"].get("contract", [])}
    new = {c["name"]: c.get("signature", c.get("error")) for c in
           result["new"].get("contract", [])}
    return [[_short(n), old.get(n), new.get(n)] for n in sorted(set(old) | set(new))
            if old.get(n) != new.get(n)]


def _source(manifest: dict) -> str:
    """Where the plugin code a snapshot ran came from."""
    if manifest["git"].get("plugins_commit"):
        return f"plugins from commit {manifest['git']['plugins_commit'][:10]}"
    files = [m.get("file", "") for m in
             manifest["environment"]["modules"].values()]
    if any(not f.startswith(str(ROOT)) for f in files):
        where = sorted({str(Path(f).parents[2]) for f in files if f})
        return "plugins imported from " + ", ".join(where)
    dirty = [d for d in manifest["git"]["dirty"] if d.endswith(".py")]
    return f"working tree, {len(dirty)} changed .py" if dirty else "clean tree"


def _head(result: dict) -> list[str]:
    rows = result["rows"]
    scored = [r["score"] for r in rows if r["score"] is not None]
    same = sum(1 for s in scored if s >= 1.0)
    share = f"{100 * same / len(scored):.2f} %" if scored else "–"

    def side(m: dict) -> str:
        return (f"commit `{m['git']['commit'][:10]}` ({_source(m)}), "
                f"{m['created']}, ocr={m['options']['ocr']}, "
                f"jobs={m['options']['jobs']}")
    return ["# PDF and image equivalence", "",
            f"- base: {side(result['base'])}", f"- new: {side(result['new'])}",
            f"- records compared: {len(rows)}, scored {len(scored)}, identical "
            f"{same} ({share}); drifted below {DRIFT}: "
            f"{sum(1 for s in scored if s < DRIFT)}",
            f"- files only in base: {len(result['only_base'])}, only in new: "
            f"{len(result['only_new'])}", ""]


def report(result: dict, worst: int = 30) -> str:
    """The comparison as Markdown: worst pages first, then per function."""
    rows = result["rows"]
    lines = _head(result) + ["## Worst pages", ""]
    lines += _table(["min score", "file", "page", "worst function",
                     "mean score", "records < 1"],
                    [[p["min"], p["file"], p["page"], p["worst"], p["mean"],
                      p["drifted"]] for p in _worst_pages(rows, worst)])
    lines += ["", "## Per function", ""]
    lines += _table(["function", "records", "identical", "mean", "min",
                     "errors appeared", "errors gone", "missing",
                     "median time new/base", "ms base", "ms new"],
                    [[f["label"], f["records"], f["identical"], f["mean"],
                      f["min"], f["appeared"], f["gone"], f["missing"],
                      f["ratio"], f["ms_base"], f["ms_new"]]
                     for f in _per_function(rows)])
    lines += _details(result, rows, worst)
    return "\n".join(lines) + "\n"


def _details(result: dict, rows: list[dict], worst: int) -> list[str]:
    lowest = sorted((r for r in rows if r["score"] is not None
                     and r["score"] < DRIFT), key=lambda r: r["score"])
    lines = ["", "## Lowest records", ""]
    lines += _table(["score", "function", "file", "page", "metrics"],
                    [[r["score"], r["label"], r["file"], r["page"], _metrics(r)]
                     for r in lowest[:worst * 2]])
    changed = [r for r in rows if r["status"] in ("error appeared",
                                                  "error gone")
               or (r["status"] == "error both" and r["score"] < 1)]
    lines += ["", "## Exceptions that changed", ""]
    lines += _table(["status", "function", "file", "page", "error"],
                    [[r["status"], r["label"], r["file"], r["page"],
                      r.get("error")] for r in changed])
    lines += ["", "## Contract signatures that changed", ""]
    lines += _table(["function", "base", "new"], _signature_changes(result))
    missing = [r for r in rows if r["status"].startswith("only")]
    lines += ["", "## Records on one side only", ""]
    lines += _table(["status", "function", "file", "page"],
                    [[r["status"], r["label"], r["file"], r["page"]]
                     for r in missing[:200]])
    lines += ["", f"Files only in base: {', '.join(result['only_base']) or '–'}",
              "", f"Files only in new: {', '.join(result['only_new']) or '–'}"]
    return lines


# --- Command line ------------------------------------------------------------------

def snapshot_at(commit: str, args: argparse.Namespace) -> int:
    """The same snapshot, of the plugin sources as they are at `commit`:
    exported with `git archive` (no checkout, the working tree is left alone)
    into `OUT/source`, put first on the path of a fresh interpreter, and named
    in the manifest. What a baseline wants while the tree is being changed."""
    def git(*a: str) -> bytes:
        return subprocess.run(["git", *a], cwd=ROOT, check=True,
                              capture_output=True).stdout
    full = git("rev-parse", "--verify", f"{commit}^{{commit}}").decode().strip()
    target = args.out.resolve() / "source"
    target.mkdir(parents=True, exist_ok=True)
    subprocess.run(["tar", "-x", "-C", str(target)], check=True,
                   input=git("archive", full, *SOURCES))
    env = dict(os.environ, **{SOURCE_ENV: full}, PYTHONPATH=os.pathsep.join(
        [str(target / s) for s in SOURCES]
        + [p for p in [os.environ.get("PYTHONPATH")] if p]))
    rest = ["snapshot", "--out", str(args.out), "--ocr", args.ocr,
            "--jobs", str(args.jobs), *(["--keep-png"] if args.keep_png
                                        else []), *args.paths]
    return subprocess.run([sys.executable, __file__, *rest], env=env).returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    snap = sub.add_parser("snapshot", help="record what the plugins answer")
    snap.add_argument("--out", required=True, type=Path)
    snap.add_argument("--ocr", choices=("all", "scans", "none"),
                      default="scans")
    snap.add_argument("--jobs", type=int, default=1)
    snap.add_argument("--keep-png", action="store_true",
                      help="also write each page render as a PNG")
    snap.add_argument("--at", metavar="COMMIT",
                      help="snapshot the plugin sources of this commit")
    snap.add_argument("paths", nargs="+")
    comp = sub.add_parser("compare", help="compare two snapshots")
    comp.add_argument("base", type=Path)
    comp.add_argument("new", type=Path)
    comp.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    if args.command == "snapshot" and args.at:
        return snapshot_at(args.at, args)
    if args.command == "snapshot":
        made = snapshot(args.paths, args.out, args.ocr, args.jobs,
                        args.keep_png)
        print(f"{len(made['files'])} files, "
              f"{sum(f['pages'] for f in made['files'])} pages, "
              f"{sum(f['errors'] for f in made['files'])} failed calls, "
              f"{made['seconds']} s → {args.out}")
        return 0
    text = report(compare(args.base, args.new))
    if args.report:
        args.report.write_text(text)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
