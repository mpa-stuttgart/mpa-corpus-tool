"""What a page has on it that is not prose — figures and tables, as geometry.

The same separation as `pdf.py`: this file knows about PDFs and nothing about
the contract. It reads the page through `engine` (PDFium) and its tables
through `tables`, and every rectangle it answers is in the frame of the page
as shown (`engine`, "Frames"): the frame a crop is clipped in and a viewer
draws a highlight in.

**Nothing here renders a crop.** Detection returns rectangles, and the picture
of one is drawn on demand by the media handler, from the report's bytes and the
rectangle. That is a change from what the engine did with these same rules: it
rendered every crop while detecting and put the PNG in the blob store, so a
corpus of two hundred reports carried thirteen thousand derived images that a
fresh deploy did not get and had to re-render anyway — which it could, because
the rectangle and the DPI were enough. If they are enough to reproduce it, they
are enough to *be* it, and then there is no artefact to own, migrate or
garbage-collect. It is the argument `draw_page` already makes for a page.

One filter did need the rendered image: a crop smaller than `min_pixels` was
dropped after rasterising it. A rectangle in PDF points and a DPI give the same
number by multiplication, so the filter survives and the render does not.

A turned page (`/Rotate`) used to be two coordinate systems: PyMuPDF measured
images on the unrotated paper and tables and crops on the page as shown, so a
figure low on a landscape page clipped to a picture of no height and the item
failed on every pass (`test_a_crop_survives_its_rectangle.py`). The engine
answers every box in the shown frame, so figures, tables, captions, crops and
a viewer's highlight are in one space by construction now.

**Inline images count.** PDFium sees an image drawn inline in the content
stream (`BI … ID … EI`) as an image like any other; PyMuPDF's
`get_image_rects` saw only images with an object of their own. The size filters
below keep the small ones out, and a big one is a figure however it was
written down.

A caption is read from PDFium's characters near the rectangle, in blocks built
here for that one question (`_blocks`): lines as the text layer breaks them,
cut at a column gap, and joined into a block while the next line follows close
below. That is the part of a text block builder a caption needs, not a general
one. "Below" is as the caption reads (`tables.turns`, `tables.upright`): on a
page turned by `/Rotate` the words run up or down the page as shown, and the
caption still stands under its figure on the paper; PyMuPDF answered text on
the unturned paper and found it there, and so does this, without a second
frame.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager

from mpa_pdf_plugin import engine
from mpa_pdf_plugin import tables as _tables

# --- Filters (fraction of the page area, and absolute sizes) -----------------
MIN_AREA_FRAC = 0.03    # smaller => decoration/logo/rule, skip
MAX_AREA_FRAC = 0.85    # larger  => full-page scan, covered by the page text
MIN_POINTS = 24         # min width/height in PDF points (~8 mm)
MIN_PIXELS = 64         # min rendered crop size
MIN_TABLE_CELLS = 4     # smaller "tables" are usually layout, not data — skip
MAX_ITEMS_PER_PAGE = 12  # bound the cost per page (figures + tables together)

#: What a crop is drawn at when nobody says. It used to be a contract between
#: the detection and the re-render, because the two had to agree or a cited
#: figure came back as a different image; with nothing stored there is only one
#: side left and this is a default like any other.
CROP_DPI = 150

#: One PDF point at 72 dpi. The conversion the pixel filter needs.
POINTS_PER_INCH = 72.0

# Caption / reference detection. The number is what links a figure to the
# sentences that mention it: a figure captioned "Bild 12" belongs with every
# "Bild 12" / "Abb. 12" in the page text. Finding those sentences is the host's
# — it has the text — so this only carries the number out.
_LABELS = r"(?:Abbildung|Abb\.?|Bild|Tabelle|Tab\.?|Diagramm|Fig\.?|Figure)"
# Number may be hierarchical ("Bild 2.1"): capture the whole thing so the edge
# matches "Bild 2.1" in the text, not the wrong "Bild 2".
CAPTION_RE = re.compile(rf"^\s*({_LABELS})\s*(\d+(?:\.\d+)*)", re.IGNORECASE)

#: How far (points) a caption may stand below or above its figure.
CAPTION_REACH = 90.0
#: A line follows the one above in its block when the gap between them is at
#: most this share of the line's height.
_BLOCK_GAP = 0.5
#: Two characters of one line stand at most this many character heights apart;
#: further, and the second starts a line of its own (a column gap). A caption's
#: number is often set two heights before its title, and two columns stand five
#: or more apart.
_COLUMN_GAP = 3.0

Box = tuple[float, float, float, float]


@contextmanager
def _page(data: engine.Source, page_no: int) -> Iterator[engine.Page]:
    """Page `page_no` (1-based) of these bytes. A page outside the document
    is a `LookupError` that names the range."""
    with engine.open(data) as doc:
        if not 1 <= page_no <= doc.page_count:
            raise LookupError(
                f"page {page_no} is outside this document (1..{doc.page_count})")
        yield doc.page(page_no - 1)


def _raster_rects(page: engine.Page, min_points: float = MIN_POINTS,
                  min_area_frac: float = MIN_AREA_FRAC,
                  max_area_frac: float = MAX_AREA_FRAC) -> list[Box]:
    """Bounding boxes of the raster images placed on a page, size-filtered,
    in the order they are drawn.

    The thresholds are parameters of the executing node; the module constants
    are its defaults."""
    page_area = page.width * page.height
    out: list[Box] = []
    for placed in page.images():
        rect = placed.bbox
        width, height = rect[2] - rect[0], rect[3] - rect[1]
        if width < min_points or height < min_points:
            continue
        if page_area:
            frac = (width * height) / page_area
            if frac < min_area_frac or frac > max_area_frac:
                continue
        if any(_almost_same(rect, s) for s in out):
            continue   # near-duplicate placement of the same region
        out.append(rect)
    return out


def _almost_same(a: Box, b: Box, tol: float = 2.0) -> bool:
    return all(abs(p - q) < tol for p, q in zip(a, b))


def _area(box: Box) -> float:
    return max(box[2] - box[0], 0.0) * max(box[3] - box[1], 0.0)


def _centred_in(box: Box, rect: Box) -> bool:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]


def _overlaps(a: Box, b: Box) -> bool:
    """More than half of the smaller one is shared."""
    inter = (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))
    if inter[0] > inter[2] or inter[1] > inter[3]:
        return False
    return _area(inter) > 0.5 * min(_area(a), _area(b))


# --- captions ------------------------------------------------------------------

#: A line: its box in the frame where it reads upright (`tables.upright`), its
#: text, and the quarter turn that frame is from the page (`tables.turns`).
Line = tuple[Box, str, int]


def _blocks(lines: list[Line]) -> list[Line]:
    """These lines as blocks, each its box, its lines' text and its turn: a
    line joins the block above when it reads the same way, overlaps it across
    and follows close below, and a numbered caption starts a block of its
    own."""
    blocks: list[tuple[list[float], list[str], float, int]] = []
    for box, text, turn in lines:
        height = box[3] - box[1]
        if blocks and blocks[-1][3] == turn and not CAPTION_RE.match(text):
            last, texts, last_height, _ = blocks[-1]
            gap = box[1] - last[3]
            if (-_BLOCK_GAP * height <= gap <= _BLOCK_GAP * last_height
                    and box[0] < last[2] and box[2] > last[0]):
                last[:] = [min(last[0], box[0]), last[1],
                           max(last[2], box[2]), max(last[3], box[3])]
                texts.append(text)
                blocks[-1] = (last, texts, height, turn)
                continue
        blocks.append((list(box), [text], height, turn))
    return [(tuple(box), "\n".join(texts), turn)
            for box, texts, _, turn in blocks]


def _lines(chars: list[engine.Char]) -> list[Line]:
    """Lines as the text layer breaks them (a generated line break, a
    line-end hyphen, a change of direction), cut where two characters stand
    further apart than `_COLUMN_GAP` heights (a column gap); blank ones
    dropped. Measured in the frame where each reads upright, so a caption on
    a turned page is a line like any other."""
    out: list[Line] = []
    line: list[tuple[engine.Char, Box]] = []

    def close() -> None:
        drawn = [box for c, box in line if not c.generated]
        text = "".join(c.text for c, _ in line).strip()
        if drawn and text:
            out.append(((min(b[0] for b in drawn), min(b[1] for b in drawn),
                         max(b[2] for b in drawn), max(b[3] for b in drawn)),
                        text, turn))
        line.clear()

    turn = 0
    for char, char_turn in zip(chars, _tables.turns(chars)):
        if char.bbox is None or (line and char_turn != turn):
            close()
        if char.bbox is None:
            continue
        turn, box = char_turn, _tables.upright(char.bbox, char_turn)
        drawn = [b for c, b in line if not c.generated]
        if (drawn and not char.generated and box[0] - drawn[-1][2]
                > _COLUMN_GAP * (drawn[-1][3] - drawn[-1][1])):
            close()
        line.append((char, box))
        if char.hyphen:
            close()
    close()
    return out


def _caption_and_ref(blocks: list[Line],
                     rect: Box) -> tuple[str | None, str | None]:
    """Caption near a figure/table: the text block just below (figures) or just
    above (tables) the rectangle whose text starts with 'Bild 12' / 'Tabelle 3'
    / … — below and above as the block reads, so on a turned page too.
    Returns (caption_text, ref_no) — either may be None."""
    cand: list[tuple[float, str]] = []
    for (x0, y0, x1, y1), text, turn in blocks:
        bbox = _tables.upright(rect, turn)
        # horizontal overlap with the figure, vertically adjacent (below/above)
        if x1 < bbox[0] or x0 > bbox[2]:
            continue
        gap_below = y0 - bbox[3]
        gap_above = bbox[1] - y1
        if 0 <= gap_below < CAPTION_REACH:
            cand.append((gap_below, text.strip()))
        elif 0 <= gap_above < CAPTION_REACH:
            cand.append((gap_above + 0.5, text.strip()))  # slight bias to below
    for _, text in sorted(cand, key=lambda t: t[0]):
        m = CAPTION_RE.match(text)
        if m:
            one_line = re.sub(r"\s+", " ", text)[:300]
            return one_line, m.group(2)
    # Only a real numbered caption ("Bild 12: …") is trustworthy — an unnumbered
    # adjacent block is usually body text and would only pollute the grounding
    # context and the index. Leave the caption empty; the page text grounds it.
    return None, None


# --- detection ---------------------------------------------------------------------

def page_graphics(data: engine.Source, page_no: int, *,
                  dpi: int = CROP_DPI,
                  min_area_frac: float = MIN_AREA_FRAC,
                  max_area_frac: float = MAX_AREA_FRAC,
                  min_points: float = MIN_POINTS,
                  min_pixels: int = MIN_PIXELS,
                  tables: bool = True,
                  min_table_cells: int = MIN_TABLE_CELLS,
                  max_items: int = MAX_ITEMS_PER_PAGE) -> list[dict]:
    """Figures + tables on one page, in reading order (top to bottom).

    Each entry: `{kind: 'figure'|'table', bbox: (x0,y0,x1,y1),
    caption: str|None, ref_no: str|None, content_md: str|None}`.

    `content_md` is set for tables — the table's Markdown (`tables.find`), so
    the EXACT cell text out of the text layer and not a model's reading of a
    picture of it. That is why a table is findable by its numbers before
    anything has looked at it, and why it goes back as a `label` rather than
    as `text`: nothing supersedes what the maker read directly.

    Tables overlapping a raster figure are dropped — the figure wins."""
    with _page(data, page_no) as page:
        found = _figures_on(page, min_points, min_area_frac, max_area_frac)
        chars = page.chars()
    if tables:
        found += _tables_on(data, page_no, found, min_points, max_area_frac,
                            min_table_cells, (page.width, page.height))
    found.sort(key=lambda it: (round(it["rect"][1]), round(it["rect"][0])))
    return _entries(_lines(chars), found[:max_items], dpi, min_pixels)


def _figures_on(page: engine.Page, min_points: float, min_area_frac: float,
                max_area_frac: float) -> list[dict]:
    """The raster figures of a page, each with its rectangle."""
    return [{"kind": "figure", "rect": rect, "content_md": None}
            for rect in _raster_rects(page, min_points, min_area_frac,
                                      max_area_frac)]


def _tables_on(data: engine.Source, page_no: int, figures: list[dict],
               min_points: float, max_area_frac: float, min_table_cells: int,
               size: tuple[float, float]) -> list[dict]:
    """The data tables of a page that no raster figure already covers, each
    with its rectangle and its cells as Markdown."""
    # Tables need a text layer; a scan yields none, which is fine.
    page_area = size[0] * size[1]
    found: list[dict] = []
    for tab in _tables.find(data, page_no - 1):
        rect = tab.bbox
        width, height = rect[2] - rect[0], rect[3] - rect[1]
        if width < min_points or height < min_points:
            continue
        if page_area and (width * height) / page_area > max_area_frac:
            continue
        if tab.rows < 2 or tab.cols < 2:
            continue   # 1×n / n×1 "tables" are layout, not data
        if tab.rows * tab.cols < min_table_cells:
            continue
        if any(_overlaps(rect, f["rect"])
               for f in figures if f["kind"] == "figure"):
            continue   # a table detected inside an image region
        found.append({"kind": "table", "rect": rect,
                      "content_md": tab.markdown or None})
    return found


def _entries(lines: list[Line], found: list[dict], dpi: int,
             min_pixels: int) -> list[dict]:
    """What `page_graphics` answers for the regions found: each big enough to
    be seen at `dpi`, with its caption and the number it is cited by.

    The caption is looked for in blocks of the lines outside the region: a
    table's own header row stands right under its caption, and joined to it
    the caption would reach into the table and no longer stand above it."""
    scale = max(1, int(dpi)) / POINTS_PER_INCH
    out: list[dict] = []
    for it in found:
        x0, y0, x1, y1 = rect = it["rect"]
        if (x1 - x0) * scale < min_pixels or (y1 - y0) * scale < min_pixels:
            continue
        outside = [line for line in lines
                   if not _centred_in(line[0], _tables.upright(rect, line[2]))]
        caption, ref_no = _caption_and_ref(_blocks(outside), rect)
        out.append({
            "kind": it["kind"],
            "bbox": (x0, y0, x1, y1),
            "caption": caption,
            "ref_no": ref_no,
            "content_md": it["content_md"],
        })
    return out


def has_graphics(data: engine.Source, page_no: int) -> bool:
    """Is there anything on this page a vision model should see?

    Cheap on purpose: a text-only page leaves here and never costs a GPU
    second. A raster figure answers without looking for tables, and a page
    without a vector path leaves `tables.find` before pdfplumber reads it."""
    with _page(data, page_no) as page:
        if _raster_rects(page):
            return True
    return any(tab.rows * tab.cols >= MIN_TABLE_CELLS
               for tab in _tables.find(data, page_no - 1))


# --- drawing -------------------------------------------------------------------------

def crop(data: engine.Source, page_no: int,
         bbox: tuple[float, float, float, float],
         dpi: int = CROP_DPI) -> bytes:
    """One rectangle of one page as a PNG.

    What the media handler answers with. Deterministic in (bytes, page,
    rectangle, dpi), which is the whole reason nothing is stored. The
    rectangle is clamped to the page (`clip_to_page`), and its pixel size is
    the one MuPDF drew it at (`engine.pixel_box`), so a crop cited before the
    engine changed is the same size now."""
    with _page(data, page_no) as page:
        return page.render_png(max(24, min(int(dpi), 600)),
                               clip=clip_to_page(page.rect, bbox))


def clip_to_page(page: Box, bbox: Box) -> Box:
    """The rectangle to draw for `bbox` on a page of extent `page`: corners
    put the right way round, cut to the paper, and the whole page when nothing
    of it is left.

    A box is a measurement and measurements are approximate. It was taken from
    one generation of the bytes and drawn against another, a detector put its
    edge a point past the paper, a rounding turned a thin one inside out — and
    a rectangle that misses the page drew nothing and failed the item with a
    sentence about neither the rectangle nor the page. Failing an item over
    that is the wrong trade twice over: nobody can tell from the message what
    went wrong, and the picture they wanted is one intersection away. Degrading
    shows too much, once, and says so by what it shows."""
    x0, x1 = sorted((bbox[0], bbox[2]))
    y0, y1 = sorted((bbox[1], bbox[3]))
    cut = (max(x0, page[0]), max(y0, page[1]), min(x1, page[2]), min(y1, page[3]))
    if cut[0] >= cut[2] or cut[1] >= cut[3]:
        return page
    return cut
