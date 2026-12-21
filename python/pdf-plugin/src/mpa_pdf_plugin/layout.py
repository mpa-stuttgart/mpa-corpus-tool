"""Atomic layout blocks per page — the level below the page text.

A page is read as ONE text lump by everything above this module, so a citation
stops at the page. Here is the physical structure underneath: text blocks,
headings, tables, embedded figures, captions — each with coordinates and a
stable reading order. That is what makes a derived retrieval object traceable
all the way down to report + page + bounding box.

This was `mpa_corpus.executors.layout`, the last thing the engine did to a PDF
itself and the reason `pymupdf` was a dependency of the core. It is here now,
on the same contract a third party has. Nothing in it needed the host: it takes
bytes and a page number and returns dicts.

Three sources, and the split matches how a report arrives:

  * **Native** (`extract_native_blocks`): the PDF's own text layer through
    the engine (PDFium) — blocks, lines and spans built by `textlayout` for
    text/heading/caption blocks, `tables.find` for tables (exact cell text),
    the embedded rasters for figures. Deterministic, local, no model. The
    primary source for a digitally produced report.
  * **Scan / broken text layer** (`extract_scan_blocks`): the page is rendered
    and OCR'd (Tesseract, in a seat of its own: `ocr_seats` — Tesseract's
    layout segmentation is the GEOMETRY source), then the same block builder
    runs over the OCR'd copy with the coordinates scaled back onto the
    original page. The content of those regions is then re-read by a model.
    The recognised page is read like any other: PDFium reads invisible text
    (render mode 3) as it reads ink.
  * **The full PaddleOCR-VL pipeline** (`parse_page_full`): PP-DocLayoutV3
    detects, classifies and orders the blocks and the VL model recognises each
    region. What the Tesseract-geometry route stood in for.

A block, before it becomes an item: `{kind, source, text, bbox: (x0,y0,x1,y1)
in PDF points of the ORIGINAL page as shown (`engine`: rotated pages too —
MuPDF measured their text on the unrotated paper), detail: dict|None}`. Kinds: text | heading
| table | figure | caption | header_footer. `formula` is assigned later by the
semantic step — a native PDF gives no reliable formula geometry.
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import statistics
import urllib.error
import urllib.request

from mpa_pdf_plugin import (engine, glyphs, ocr_seats, recognizer_tokens,
                            tables, textlayout)
from mpa_pdf_plugin.searchable import resolve_tesseract

# Heading heuristics: a block whose dominant font size exceeds the page's body
# size by this factor, or that starts with a section numbering, is a heading.
HEADING_SCALE = 1.15
_NUMBERED_HEADING_RE = re.compile(r"^\s*\d+(\.\d+)*\.?\s+\S")
# Top/bottom slice of the page height that counts as running header/footer.
_MARGIN_FRAC = 0.06
_MAX_HEADER_CHARS = 120

MAX_BLOCKS = 200

# Caption vocabulary. German, and deliberately so: it is the holdings'
# vocabulary, not the code's. Repeated here rather than imported from the host
# for the reason this whole package exists — a plugin runs in a foreign process
# and knows only the protocol. The NUMBER is what links a picture to the
# sentences mentioning it, and it may be hierarchical ("Bild 2.1"), so the
# whole thing is captured.
_CAPTION_LABELS = (r"(?:Abbildung|Abb\.?|Bild|Tabelle|Tab\.?|Diagramm"
                   r"|Fig\.?|Figure)")
CAPTION_RE = re.compile(rf"^\s*({_CAPTION_LABELS})\s*(\d+(?:\.\d+)*)",
                        re.IGNORECASE)

# Characters that betray a broken text layer (encoding damage): replacement
# character, private-use glyphs, stray controls.
_GARBLED_RE = re.compile(r"[�-\x00-\x08\x0b\x0c\x0e-\x1f]")


# --- The routing question ----------------------------------------------------

def garbled_ratio(text: str) -> float:
    """Share of characters that indicate a damaged text layer. 0.0 for empty."""
    if not text:
        return 0.0
    return round(len(_GARBLED_RE.findall(text)) / len(text), 4)


def page_text_health(data: engine.Source, page_no: int) -> tuple[int, float]:
    """(character count, garbled ratio) of a page's native text layer — what
    the router decides on.

    Per PAGE, unlike `pdf.is_scan`, which averages over the file. Both
    questions are real and they are not the same one: whether a FILE needs a
    searchable copy made is a property of the file, and whether THIS page's
    letters can be trusted is a property of the page. A report with a scanned
    annex has a text layer and still has pages that need a model.
    """
    with engine.open(data) as doc:
        if page_no - 1 >= doc.page_count:
            return 0, 0.0
        # As shown: a Symbol glyph read as a private-use code is not damage.
        text = glyphs.page_text(doc.page(page_no - 1))
        return len(text.strip()), garbled_ratio(text)


# --- The shared block builder ------------------------------------------------

def _flatten_markdown_table(md: str) -> str:
    """A table's Markdown (`tables.Table.markdown`) as plain pipe-rows (drop the separator
    line) — readable as page text and searchable without markdown noise."""
    lines = []
    for raw in (md or "").splitlines():
        line = raw.strip()
        if not line or re.fullmatch(r"\|?[\s:|-]+\|?", line):
            continue
        lines.append(line.strip("|").replace("|", " | ").strip())
    return "\n".join(lines)


def _cells_of(table: tables.Table) -> list[list[str]]:
    out = []
    for row in (table.cells or [])[:60]:
        out.append([re.sub(r"\s+", " ", (c or "")).strip()[:200] for c in row])
    return out


def _span_sizes(block: dict) -> list[float]:
    return [s.get("size") or 0.0
            for line in block.get("lines", []) for s in line.get("spans", [])]


def _block_text(block: dict) -> str:
    lines = []
    for line in block.get("lines", []):
        parts = [s.get("text") or "" for s in line.get("spans", [])]
        text = "".join(parts).replace("\x00", "").strip()
        if text:
            lines.append(text)
    return "\n".join(lines)


Box = tuple[float, float, float, float]


def _rect_of(block: dict) -> Box:
    return tuple(block.get("bbox", (0.0, 0.0, 0.0, 0.0)))


def _area(r: Box) -> float:
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def _classify_text_block(text: str, sizes: list[float], body_size: float,
                         rect: Box, page_rect: Box,
                         heading_scale: float) -> str:
    if CAPTION_RE.match(text):
        return "caption"
    margin = (page_rect[3] - page_rect[1]) * _MARGIN_FRAC
    if len(text) <= _MAX_HEADER_CHARS and (
            rect[3] <= page_rect[1] + margin or rect[1] >= page_rect[3] - margin):
        return "header_footer"
    line_count = text.count("\n") + 1
    dominant = max(sizes) if sizes else 0.0
    if line_count <= 3 and len(text) <= 200:
        if body_size and dominant >= heading_scale * body_size:
            return "heading"
        if _NUMBERED_HEADING_RE.match(text) and len(text) <= 120:
            return "heading"
    return "text"


def _heading_level(text: str, sizes: list[float], size_ranks: list[float]) -> int:
    m = re.match(r"^\s*(\d+(?:\.\d+)*)", text)
    if m:
        return min(6, m.group(1).count(".") + 1)
    dominant = max(sizes) if sizes else 0.0
    for i, size in enumerate(size_ranks):
        if abs(dominant - size) < 0.5:
            return min(6, i + 1)
    return len(size_ranks) + 1 if size_ranks else 1


def _covered_by(a: Box, b: Box) -> bool:
    inter = (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]),
             min(a[3], b[3]))
    if inter[2] < inter[0] or inter[3] < inter[1] or _area(a) <= 0:
        return False
    return _area(inter) > 0.7 * _area(a)


def _blocks_from_page(page: engine.Page, source: str, heading_scale: float,
                      table_blocks: list[dict], max_blocks: int,
                      scale: float = 1.0) -> list[dict]:
    """The shared block builder: text/heading/caption/header_footer from the
    text layer, figures from the embedded images, and the `table_blocks`
    found for the page. `scale` maps coordinates back onto the ORIGINAL page
    (used for the OCR'd copy, whose page is sized to the rendered image)."""
    # The PDF's own text layer as its glyphs show it; a recognised copy's
    # words are Tesseract's and are read as they are.
    blocks = textlayout.read(page, recognised=source == "ocr")
    if source == "native":
        glyphs.repair(blocks)
    raw = textlayout.as_dict(blocks, page, sort=True)
    # Tables first — their region swallows the text blocks inside it.
    out = _text_blocks(page, raw, source, heading_scale, table_blocks)
    out.extend(table_blocks)
    out.sort(key=lambda blk: (round(blk["rect"][1]), round(blk["rect"][0])))
    result = []
    for blk in out[:max_blocks]:
        x0, y0, x1, y1 = blk.pop("rect")
        blk["bbox"] = (x0 * scale, y0 * scale, x1 * scale, y1 * scale)
        result.append(blk)
    return result


def _table_blocks(data: engine.Source, page_index: int, source: str) -> list[dict]:
    """A block per table `tables.find` sees on the page, 2×2 and up."""
    table_blocks: list[dict] = []
    for tab in tables.find(data, page_index):
        if (tab.rows or 0) < 2 or (tab.cols or 0) < 2:
            continue
        table_blocks.append({
            "kind": "table", "source": source, "rect": tuple(tab.bbox),
            "text": _flatten_markdown_table(tab.markdown),
            "detail": {"rows": tab.rows, "cols": tab.cols,
                       "cells": _cells_of(tab)},
        })
    return table_blocks


def _text_blocks(page: engine.Page, raw: dict, source: str,
                 heading_scale: float, table_blocks: list[dict]) -> list[dict]:
    """The figure and text blocks of the page's text layer, each classified;
    text a table block already carries is left out."""
    # Body font size: the median span size over the page grounds the heading
    # threshold; the distinct sizes above it (descending) rank heading levels.
    all_sizes = [s for b in raw.get("blocks", []) if b.get("type") == 0
                 for s in _span_sizes(b)]
    body_size = statistics.median(all_sizes) if all_sizes else 0.0
    size_ranks = sorted({round(s, 1) for s in all_sizes
                         if body_size and s >= heading_scale * body_size},
                        reverse=True)

    out: list[dict] = []
    for b in raw.get("blocks", []):
        rect = _rect_of(b)
        if b.get("type") == 1:      # embedded raster image
            out.append({"kind": "figure", "source": source, "rect": rect,
                        "text": "", "detail": None})
            continue
        text = _block_text(b)
        if not text:
            continue
        if any(_covered_by(rect, t["rect"]) for t in table_blocks):
            continue            # cell text — the table block carries it
        sizes = _span_sizes(b)
        kind = _classify_text_block(text, sizes, body_size, rect, page.rect,
                                    heading_scale)
        detail = None
        if kind == "heading":
            detail = {"level": _heading_level(text, sizes, size_ranks)}
        out.append({"kind": kind, "source": source, "rect": rect,
                    "text": text, "detail": detail})
    return out


def extract_native_blocks(data: engine.Source, page_no: int,
                          heading_scale: float = HEADING_SCALE,
                          tables: bool = True,
                          max_blocks: int = MAX_BLOCKS) -> list[dict]:
    """Blocks of one page from the PDF's own text layer, in reading order.
    Empty list when the page has none (a scan) — that is a result, not an
    error; the model path covers those pages."""
    with engine.open(data) as doc:
        if page_no - 1 >= doc.page_count:
            return []
        found = _table_blocks(data, page_no - 1, "native") if tables else []
        return _blocks_from_page(doc.page(page_no - 1), source="native",
                                 heading_scale=heading_scale,
                                 table_blocks=found, max_blocks=max_blocks)


_COLUMN_GAP_RE = re.compile(r"\S(?:\t| {2,})\S")


def looks_tabular(text: str) -> bool:
    """Column heuristic for OCR regions: several lines, most of them with
    column gaps (runs of spaces/tabs between words). Tesseract's layout gives
    no table class, but a region that reads like columns should get the
    Table-Recognition prompt instead of plain OCR."""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if len(lines) < 3:
        return False
    gapped = sum(1 for ln in lines if _COLUMN_GAP_RE.search(ln))
    return gapped / len(lines) >= 0.6


def extract_scan_blocks(data: engine.Source, page_no: int, lang: str, dpi: int,
                        heading_scale: float = HEADING_SCALE,
                        max_blocks: int = MAX_BLOCKS) -> list[dict]:
    """Blocks of a scan (or broken-text) page: render, OCR with Tesseract (its
    layout segmentation is the geometry source), then build blocks from the
    OCR'd copy with coordinates scaled back onto the original page.

    Raises when Tesseract is unavailable — the caller decides on the fallback.
    That the binary is needed at all is something this plugin REPORTS
    (`@plugin.readiness`) and the node NAMES (`requires`), so a host without it
    holds the step back with a reason instead of failing page by page."""
    if resolve_tesseract() is None:
        raise RuntimeError("tesseract not found — no geometry source for the "
                           "scan page (install it or set MPA_TESSERACT_DIR)")
    with engine.open(data) as doc:
        if page_no - 1 >= doc.page_count:
            return []
        page = doc.page(page_no - 1)
        raster = page.render(dpi)
        width = page.width
    # The render seat goes back with the recognition (`engine`, "Render
    # seats"), not with the blocks built from it.
    with raster:
        if ocr_seats.too_small(raster):
            return []
        # In a seat of its own (`ocr_seats`): a crash in Tesseract raises
        # `OcrFailed` here — a RuntimeError, so the caller's fallback for a
        # missing Tesseract takes this page too — instead of ending the plugin.
        ocr_bytes = ocr_seats.recognise(raster, lang)
    with engine.open(ocr_bytes) as ocr_doc:
        ocr_page = ocr_doc.page(0)
        # The OCR copy's page is sized to the rendered image; map its
        # coordinates back onto the original PDF points.
        scale = width / ocr_page.width if ocr_page.width else 1.0
        # No table finder on the OCR layer: it carries words, not the ruling
        # lines the detector needs. Regions that READ like columns are
        # relabelled `table` instead, so the re-read asks for cell
        # structure rather than plain OCR.
        blocks = _blocks_from_page(ocr_page, source="ocr",
                                   heading_scale=heading_scale,
                                   table_blocks=[], max_blocks=max_blocks,
                                   scale=scale)
    for b in blocks:
        if b["kind"] == "text" and looks_tabular(b["text"]):
            b["kind"] = "table"
    return blocks


# --- Tesseract alone ----------------------------------------------------------
#
# `extract_scan_blocks` above is the GEOMETRY of a scan, made to be re-read by a
# model region by region. What follows is the same recognition taken as the
# READING: Tesseract's own words, with no model behind them. A page costs about
# a second of CPU (measured 0.3-1.4 s at 200 dpi on a 16-page DGUV scan,
# 2026-11-03) against a model call per page or per region — which is the whole
# reason it exists: most scanned pages read cleanly, and the ones that do not
# can be told apart (`ocr_weakness`) and sent on.
#
# Two sources for the same words. A scan whose file has its searchable copy
# (`searchable.build`, the reader's) is read from that copy's page — the very
# text layer the reader searches and highlights, so the index and the reader
# say the same thing letter for letter. Without a copy the page is recognised
# here, through the same call at the same resolution in the same language,
# which is what makes the two sources interchangeable.

#: A raster covering at least this share of an OCR'd page is the scan itself —
#: the image the invisible text lies on — and not a figure on it.
BACKGROUND_SHARE = 0.9


def ocr_page_pdf(data: engine.Source, page_no: int, lang: str, dpi: int) -> bytes:
    """One page of the file rendered and recognised: a one-page PDF of the
    page image with an invisible Tesseract text layer — exactly the page
    `searchable.build` puts into the copy. Raises when Tesseract is missing."""
    if resolve_tesseract() is None:
        raise RuntimeError("tesseract not found — the page cannot be recognised"
                           " (install it or set MPA_TESSERACT_DIR)")
    with engine.open(data) as doc:
        raster = doc.page(page_no - 1).render(dpi)
    with raster:
        if ocr_seats.too_small(raster):
            # A sliver has no words, and is exactly the input Tesseract's
            # line scaler cannot take: the page as its image, unread.
            return ocr_seats.image_page(raster)
        # In a seat of its own (`ocr_seats`), so a crash costs this page.
        return ocr_seats.recognise(raster, lang)


def ocr_reading(ocr_page: engine.Page, page_rect: Box,
                heading_scale: float = HEADING_SCALE,
                max_blocks: int = MAX_BLOCKS) -> list[dict]:
    """The blocks of a recognised page (an `engine.Page`), in PDF points of
    the ORIGINAL page, whose rectangle is `page_rect`.

    The builder of `extract_scan_blocks`, with one difference that matters
    when the words are the answer: the scan's own image is not a figure. On a
    recognised page it is the background every word lies on, and as a block
    it would put a page-sized "figure" in front of each page of every scan.
    A copy laid over the original page carries the original's images, and a
    scan may be stored in tiles, strips or layers: where the images together
    cover `BACKGROUND_SHARE` of the page they are the scan, and none of them
    is a figure. Images that cover less (a page recognised for its broken
    text layer) are figures, as on a native page."""
    width = page_rect[2] - page_rect[0]
    scale = width / ocr_page.width if ocr_page.width else 1.0
    blocks = _blocks_from_page(ocr_page, source="ocr",
                               heading_scale=heading_scale, table_blocks=[],
                               max_blocks=max_blocks, scale=scale)
    pictures = [b["bbox"] for b in blocks if b["kind"] == "figure"]
    scanned = (_covered_area(pictures, page_rect)
               >= BACKGROUND_SHARE * (_area(page_rect) or 1.0))
    out = []
    for b in blocks:
        if b["kind"] == "figure" and scanned:
            continue
        if b["kind"] == "text" and looks_tabular(b["text"]):
            b["kind"] = "table"
        out.append(b)
    return out


def _covered_area(boxes: list[Box], within: Box) -> float:
    """How much of `within` the boxes cover together, overlaps counted once
    (a scan in tiles, or in layers over each other)."""
    clipped = [(max(b[0], within[0]), max(b[1], within[1]),
                min(b[2], within[2]), min(b[3], within[3])) for b in boxes]
    clipped = [b for b in clipped if b[2] > b[0] and b[3] > b[1]]
    xs = sorted({x for b in clipped for x in (b[0], b[2])})
    area = 0.0
    for left, right in zip(xs, xs[1:]):
        top = -math.inf
        for y0, y1 in sorted((b[1], b[3]) for b in clipped
                             if b[0] <= left and b[2] >= right):
            area += max(0.0, y1 - max(y0, top)) * (right - left)
            top = max(top, y1)
    return area


def page_rect(data: engine.Source, page_no: int) -> Box | None:
    """The original page's rectangle (the page as shown), or None past the
    last page."""
    with engine.open(data) as doc:
        if not 1 <= page_no <= doc.page_count:
            return None
        return doc.page(page_no - 1).rect


def read_scan_page(data: engine.Source, page_no: int, lang: str, dpi: int,
                   heading_scale: float = HEADING_SCALE,
                   max_blocks: int = MAX_BLOCKS) -> list[dict]:
    """Recognise one page here and read it (`ocr_reading`)."""
    rect = page_rect(data, page_no)
    if rect is None:
        return []
    with engine.open(ocr_page_pdf(data, page_no, lang, dpi)) as ocr_doc:
        return ocr_reading(ocr_doc.page(0), rect, heading_scale, max_blocks)


def read_copy_page(copy: engine.Source, page_no: int, rect: Box,
                   heading_scale: float = HEADING_SCALE,
                   max_blocks: int = MAX_BLOCKS) -> list[dict] | None:
    """Read one page out of the file's searchable copy, or None where the copy
    has no such page."""
    with engine.open(copy) as doc:
        if not 1 <= page_no <= doc.page_count:
            return None
        return ocr_reading(doc.page(page_no - 1), rect, heading_scale,
                           max_blocks)


# Which recognised pages a model should read again. Tesseract fails in two ways
# a reading can show: it finds the words and loses the table they stand in (no
# ruling lines, no cells — only columns that look like columns), or it does not
# find words at all and produces fragments. Both are measured on the words, so
# the same test holds for a page from the copy and a page recognised here.

_TOKEN_RE = re.compile(r"\S+")
_EDGE_PUNCT = "\"'()[]{}<>.,;:!?\u201e\u201c\u201d\u2018\u2019\u00ab\u00bb-\u2013\u2014/*"
_VOWELS = set("aeiouyäöüàáâéèêíìîóòôúùû")
_NUMBER_RE = re.compile(r"^[+-]?\d[\d.,:/%x\u00b0-]*$")
#: A unit: letters with the marks a unit carries (`N/mm²`, `°C`, `µm`).
_UNIT_RE = re.compile(r"^(?=.*[/\u00b2\u00b3\u00b0%\u00b5])[A-Za-z\u00b5\u00b0%/\u00b2\u00b3\u00b7]+$")
#: Fewer words than this and a share says nothing.
MIN_JUDGED_WORDS = 20


def word_share(text: str) -> tuple[int, float]:
    """(tokens, share of them that are plausible words or numbers).

    A plausible word is two or more letters with a vowel among them, after its
    punctuation is stripped; a number is digits with the separators a value
    carries, a unit letters with the marks one carries. What a failed recognition produces — `i1l`, `rn'`, `Iii` — is
    neither. Punctuation standing alone (a dash, a bullet) is not counted
    either way: a list is not a damaged page."""
    tokens = [t for t in _TOKEN_RE.findall(text or "")
              if any(c.isalnum() for c in t)]
    if not tokens:
        return 0, 0.0
    good = 0
    for raw in tokens:
        tok = raw.strip(_EDGE_PUNCT)
        low = tok.lower()
        if _NUMBER_RE.match(tok) or _UNIT_RE.match(tok):
            good += 1
        elif len(tok) >= 2 and low.replace("-", "").isalpha() \
                and any(c in _VOWELS for c in low):
            good += 1
    return len(tokens), round(good / len(tokens), 3)


def ocr_weakness(blocks: list[dict], tables: bool = True,
                 min_word_share: float = 0.6) -> str | None:
    """Why this recognised page should be read again by a model — `table` or
    `garbled` — or None when Tesseract's words can stand."""
    if tables and any(b["kind"] == "table" for b in blocks):
        return "table"
    words, share = word_share(compose_page_text(blocks))
    if words >= MIN_JUDGED_WORDS and share < min_word_share:
        return "garbled"
    return None


def compose_page_text(blocks: list[dict]) -> str:
    """The page text a block set stands for: block texts in reading order,
    blank-line separated. Headers/footers stay in — the running head carries
    the MPA number, which the keyword search must keep finding."""
    return "\n\n".join(b["text"] for b in blocks if b.get("text")).strip()


# --- The full PaddleOCR-VL pipeline ------------------------------------------
#
# The parser service runs the OFFICIAL PaddleOCRVL pipeline: PP-DocLayoutV3
# detects blocks, classifies them and derives the reading order; the VL model
# recognizes each region's content. This is the full-fledged setup the
# Tesseract-geometry route stands in for.
#
# Its address is `MPA_PADDLE_PARSER_URL` — the plugin's own name, like
# `MPA_TESSERACT_DIR`; no host reads it. It was `EngineConfig.layout_parser_url`,
# a field on the host's configuration for a service only one format's step ever
# called.

PARSER_VERSION = "v1.6"

#: Where the parser service listens. Empty means "not configured", and the
#: caller is expected to use the Tesseract-geometry engine instead.
PARSER_URL_ENV = "MPA_PADDLE_PARSER_URL"

# PaddleOCR-VL block labels -> the index's block kinds. Unknown labels land on
# `text` — a mislabeled block is still searchable, a dropped one is not.
_PARSER_LABEL_KINDS = {
    "doc_title": "heading",
    "paragraph_title": "heading",
    "abstract_title": "heading",
    "text": "text",
    "abstract": "text",
    "content": "text",
    "aside_text": "text",
    "footnote": "text",
    "vision_footnote": "text",
    "list": "text",
    "reference": "text",
    "reference_content": "text",
    "algorithm": "text",
    "table": "table",
    "formula": "formula",
    "display_formula": "formula",
    "inline_formula": "formula",
    "formula_number": "text",
    "image": "figure",
    "figure": "figure",
    "chart": "figure",
    "seal": "figure",
    "figure_title": "caption",
    "table_title": "caption",
    "chart_title": "caption",
    "header": "header_footer",
    "footer": "header_footer",
    "header_image": "header_footer",
    "footer_image": "header_footer",
    "page_number": "header_footer",
    "number": "header_footer",
}

_HTML_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.IGNORECASE | re.DOTALL)
_HTML_CELL_RE = re.compile(r"<t[hd][^>]*>(.*?)</t[hd]>",
                           re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def table_cells_from_content(content: str) -> list[list[str]]:
    """Cell grid out of a table block's content — the pipeline emits tables as
    HTML or Markdown depending on the version. Empty list when neither shape
    is recognisable (the flat text still lands in the block)."""
    content = (content or "").strip()
    if not content:
        return []
    if "<tr" in content.lower():
        rows = []
        for row_html in _HTML_ROW_RE.findall(content):
            cells = [re.sub(r"\s+", " ", _HTML_TAG_RE.sub(" ", c)).strip()[:200]
                     for c in _HTML_CELL_RE.findall(row_html)]
            if any(cells):
                rows.append(cells)
        return rows[:60]
    if "|" in content:
        rows = []
        for line in content.splitlines():
            line = line.strip()
            if not line or re.fullmatch(r"\|?[\s:|-]+\|?", line):
                continue
            if "|" not in line:
                continue
            cells = [c.strip()[:200] for c in line.strip("|").split("|")]
            if any(cells):
                rows.append(cells)
        return rows[:60]
    return []


def _table_text(cells: list[list[str]], fallback: str) -> str:
    if not cells:
        return re.sub(r"<[^>]+>", " ", fallback or "").strip()
    return "\n".join(" | ".join(c for c in row) for row in cells)


def parser_blocks_from_response(data: dict, dpi: int,
                                max_blocks: int = MAX_BLOCKS) -> list[dict]:
    """The parser service's answer as index blocks: labels mapped onto the
    block kinds, pixel boxes scaled to PDF points (the caller rendered the
    page at `dpi`, so the scale is exactly 72/dpi), reading order preserved.
    The raw label and, for tables, the cell grid travel in `detail`."""
    scale = 72.0 / float(dpi or 72)
    raw = list(data.get("blocks") or [])
    # The service already orders by reading sequence; sort defensively anyway —
    # the block's position IS the reading order everything downstream relies on.
    raw.sort(key=lambda b: b.get("order", 0)
             if isinstance(b.get("order"), (int, float)) else 0)
    out: list[dict] = []
    for b in raw[:max_blocks]:
        label = str(b.get("label") or "text").strip().lower()
        kind = _PARSER_LABEL_KINDS.get(label, "text")
        try:
            x0, y0, x1, y1 = (float(v) * scale for v in b["bbox"][:4])
        except (KeyError, TypeError, ValueError):
            continue
        content = str(b.get("content") or "")
        detail: dict = {"label": label}
        if kind == "table":
            cells = table_cells_from_content(content)
            if cells:
                detail["cells"] = cells
            text = _table_text(cells, content)
        elif kind == "heading":
            text = re.sub(r"\s+", " ", content).strip()
            m = re.match(r"^\s*(\d+(?:\.\d+)*)", text)
            detail["level"] = (min(6, m.group(1).count(".") + 1) if m
                               else (1 if label == "doc_title" else 2))
        elif kind == "figure":
            text = re.sub(r"\s+", " ", content).strip()[:500]
        else:
            text = content.strip()
        out.append({"kind": kind, "source": "paddle", "text": text,
                    "bbox": (x0, y0, x1, y1), "detail": detail})
    return out


def parse_page_full(png: bytes, dpi: int, timeout: int = 300,
                    url: str | None = None,
                    model: str = "paddleocr-vl") -> list[dict]:
    """One rendered page through the full PaddleOCR-VL pipeline.

    The recognizer's tokens, which the host's model door never sees, are
    charged to the page as `model`'s (`recognizer_tokens.charge`).

    Raises when the parser service is not configured or unreachable — that is
    an environment problem the scheduler should back off from, not an item
    failure. The recognizer service behind it must already be awake.

    Posted with `urllib` rather than a client library: the SDK talks to the
    host the same way, and a plugin that pulls in an HTTP stack for one call
    makes itself harder to vendor than the thing it does.
    """
    base = (url if url is not None
            else os.environ.get(PARSER_URL_ENV, "")).strip().rstrip("/")
    if not base:
        raise RuntimeError(
            f"paddle parser not configured — set {PARSER_URL_ENV} or use the "
            f"tesseract_regions engine")
    body = json.dumps({"image": base64.b64encode(png).decode(),
                       "pipeline_version": PARSER_VERSION}).encode()
    req = urllib.request.Request(
        f"{base}/v1/parse", data=body,
        headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310
            data = json.loads(res.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError(f"paddle parser at {base} unreachable: {exc}") from exc
    recognizer_tokens.charge(data, png, model)
    return parser_blocks_from_response(data, dpi)


# --- The block-level re-read -------------------------------------------------
#
# PaddleOCR-VL answers a Table Recognition prompt in its own cell markup
# (`<fcel>…<nl>`). Two things are wanted out of it: the flat text, which is
# what a search and a grounding context want, and the grid, which is what a
# reader wants. Both are computed here rather than stored twice.

_TABLE_CELL_RE = re.compile(r"<(?:fcel|ecel|lcel|ucel|xcel)>")


def _markup_rows(text: str) -> list[list[str]]:
    rows = []
    for raw in (text or "").split("<nl>"):
        cells = [c.strip() for c in _TABLE_CELL_RE.split(raw)]
        if cells and not cells[0]:
            cells = cells[1:]
        if any(cells):
            rows.append([c[:200] for c in cells])
    return rows


def markup_cells(text: str) -> list[list[str]]:
    """Cell grid out of the recognizer's table markup; empty when the answer
    carries none."""
    if not _TABLE_CELL_RE.search(text or ""):
        return []
    return _markup_rows(text)[:60]


def markup_plain(text: str) -> str:
    """The same answer as plain text — one pipe-separated line per row.

    What is kept is search text and grounding, not render input: a reader gets
    the grid out of `markup_cells`, and keeping the markup in the text as well
    would put angle brackets into every excerpt the model is shown."""
    if not _TABLE_CELL_RE.search(text or ""):
        return text
    return "\n".join(" | ".join(row).rstrip() for row in _markup_rows(text))


#: Which of the three task prompts a block kind gets. A recognizer trained on
#: tasks answers a free-form instruction by echoing it, so the kind has to pick
#: the prompt — and a kind nobody has a task for is read as plain text.
TASK_OF_KIND = {"table": "table", "formula": "formula"}

#: Block kinds not worth a model call. A figure has no letters to read and a
#: running header carries the same line on every page; both already have
#: whatever the geometry source found.
SKIP_REREAD = ("figure", "header_footer")
