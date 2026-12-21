"""The ruled tables of a page.

One question, one answer shape: `find(data, page_index)` gives every table
the page's rulings draw, as plain data in the frame of the page as shown
(`engine`). `layout` makes table blocks of them, `graphics` table crops.

How a table is found
--------------------
PyMuPDF's `find_tables` was a port of pdfplumber's table finder with three
additions of its own, and this is pdfplumber (MIT) with those three put back,
so that the tables the corpus was read with stay the tables it is read with:

1. **Edges are PyMuPDF's.** Every vector path of the page becomes the edges
   `make_edges` made of it: an axis-parallel line segment (within the snap
   tolerance) is an edge, a rectangle its four sides, a rectangle no wider
   (or higher) than `EDGE_MIN_LENGTH` one line down its middle, a curve
   nothing; everything clipped to the page. A closed subpath (`h`) has the
   side back to its start, as MuPDF writes it out, and a path filled with a
   pattern is not seen, as MuPDF did not report one. Edges shorter than
   `EDGE_PREFILTER` go before snapping, as PyMuPDF's `filter_edges` dropped
   them. pdfplumber's finder is handed these as explicit lines and does the
   rest exactly as PyMuPDF's copy of it did: snap, join, intersect, cells,
   groups of cells.
2. **A cluster of graphics with text in it is framed.** Path boxes that come
   within the snap tolerance of each other are joined, and a joined box that
   holds a character gets its four sides as edges (`clean_graphics`): a table
   drawn as shaded cells without an outer rule still closes. PyMuPDF asked
   "holds a character" with the y axis mirrored and so missed boxes on most
   of the page; this asks it the right way round (one table in the sample
   gained cells by it).
3. **A table has text and two columns.** A group of cells without a character
   in it, or with fewer than two distinct left or right edges, is no table.

The settings are PyMuPDF's defaults (`DEFAULT_SNAP_TOLERANCE` and the rest in
its `table.py`): snap, join and intersection tolerance 3, minimum edge length
3. Its layout model (`use_layout`) was never installed here and is not
reproduced.

The text of a cell is PDFium's (`engine.Page.chars`), not pdfminer's: it is
the text every other step of the plugin reads, and pdfminer writes `(cid:7)`
for a glyph it cannot map. A cell's line is a line of PDFium's text layer, a
character belongs to the cell its box lies in by more than half (the centre,
for `cells`), and the Markdown is `Table.to_markdown`'s: the top row as the
header (an empty name is `ColN`), a `---` separator, a cell merged into its
neighbour filled from the left and then from above, `<br>` between the lines
of a cell, and bold, italic and monospaced runs as `**`, `_` and backticks.
PyMuPDF looked above the table for a header standing outside it (two tables
of forty in the sample); that is not reproduced: the top row is the header.

Every box is in the frame of the page as shown, the one `engine` answers in:
pdfplumber's coordinates (the media box, turned by pdfminer) are carried there
by one matrix (`_to_shown`), which accounts for `/Rotate`, the crop box and a
media box that does not start at zero. Text in a cell reads in the direction
its letters run (`turns`), found from where each character's neighbour stands
rather than from the text layer's angle, so a table on a turned page, or a
column head set upright, reads as words and not as letters in the order of
the page's y.

What it costs
-------------
pdfplumber is pure Python, and reading a page through pdfminer is most of a
call. A page that cannot hold a ruled table leaves before that: one without a
vector path (where every edge comes from) or without a character (no table
without text). Both are asked of PDFium, which answers in milliseconds.
Measured on 225 pages of reports: half the pages leave there (0.14 s for all
of them), and a page that is read costs about 80 ms, against about 40 ms for
PyMuPDF's `find_tables`. A count of paths is no safe threshold: one path can
draw a whole grid, and a dotted rule is many.

pdfplumber is given the bytes and opens the PDF itself, with pdfminer; it
never calls PDFium here (its `to_image` would, outside `engine.LOCK`, and is
not used), and nothing it builds outlives the call.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

import pdfplumber
from pdfplumber.table import TableFinder

from mpa_pdf_plugin import engine

#: PyMuPDF's `find_tables` defaults (its `table.py`), which pdfplumber shares.
SNAP_TOLERANCE = 3.0
JOIN_TOLERANCE = 3.0
EDGE_MIN_LENGTH = 3.0
INTERSECTION_TOLERANCE = 3.0
#: What its "lines" strategy dropped before snapping and joining
#: (`filter_edges`' default): a chart drawn in thousands of sub-point
#: strokes is not joined into rules.
EDGE_PREFILTER = 1.0

_SETTINGS = {
    "vertical_strategy": "explicit",
    "horizontal_strategy": "explicit",
    "snap_tolerance": SNAP_TOLERANCE,
    "join_tolerance": JOIN_TOLERANCE,
    "edge_min_length": EDGE_MIN_LENGTH,
    "intersection_tolerance": INTERSECTION_TOLERANCE,
}
_WHITESPACE = frozenset(" \t\n\r\x0b\x0c")
#: pdfplumber's `x_tolerance` and `y_tolerance` for reading a cell's text.
_TOLERANCE = 3.0

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Table:
    #: (x0, y0, x1, y1) in PDF points on the page as shown.
    bbox: tuple[float, float, float, float]
    rows: int
    cols: int
    #: The cell texts, row by row; None for a cell merged into its neighbour.
    cells: list[list[str | None]]
    #: The table as a Markdown pipe table, header row first.
    markdown: str


def find(data: engine.Source, page_index: int) -> list[Table]:
    """Every table found on page `page_index` (0-based); [] for a page with
    none, a scan, or one the finder cannot read. Bytes that are not a PDF
    raise `engine.PdfError`."""
    with engine.open(data) as doc:
        if not 0 <= page_index < doc.page_count:
            return []
        page = doc.page(page_index)
        if not page.paths():
            return []                   # no path, no edge
        chars = page.chars()
        size = (page.width, page.height)
    if not any(c.text not in _WHITESPACE for c in chars):
        return []                       # no text, no table
    try:
        grids = _grids(data, page_index, size)
    except Exception:   # noqa: BLE001 — no table is the answer
        return []
    marks = _marks(chars)
    return [_table(cells, marks) for cells in grids]


# -- finding: pdfplumber, with PyMuPDF's edges ---------------------------------

def _grids(data: engine.Source, page_index: int,
           size: tuple[float, float]) -> list[list[Box]]:
    """The cell boxes of every table on the page, shown frame, in the order
    PyMuPDF answered them (top to bottom, then left to right)."""
    with pdfplumber.open(engine.readable(data), pages=[page_index + 1]) as pdf:
        page = pdf.pages[0]
        shown = _to_shown(page)
        paths = [_path(obj, shown) for obj in page.lines + page.rects
                 + page.curves if not _patterned(obj)]
        chars = [shown(c["x0"], c["top"], c["x1"], c["bottom"])
                 for c in page.chars if c["text"] not in _WHITESPACE]
        clip = (0.0, 0.0) + size
        edges = [e for p in paths for e in _path_edges(p, clip)]
        edges += [e for box in _framed(paths, chars) for e in
                  _rect_sides(box, clip)]
        edges = [e for e in edges if e["width" if e["orientation"] == "h"
                                       else "height"] >= EDGE_PREFILTER]
        vertical = [e for e in edges if e["orientation"] == "v"]
        horizontal = [e for e in edges if e["orientation"] == "h"]
        if len(vertical) < 2 or len(horizontal) < 2:
            return []
        finder = TableFinder(page, dict(
            _SETTINGS, explicit_vertical_lines=vertical,
            explicit_horizontal_lines=horizontal))
        return [list(t.cells) for t in finder.tables
                if _is_a_table(t.cells, chars)]


def _to_shown(page):
    """pdfplumber's frame of `page` → the engine's (see `engine`, "Frames").

    pdfplumber measures on the media box, turned by `/Rotate` (pdfminer
    applies it), from its top-left corner, and adds the media box's left edge
    back; the page as shown is the visible box (crop ∩ media), turned, from
    its top-left corner. Both are turned the same way and point y down, so
    one is the other moved; the move is worked out through PDF space."""
    to_pdf = _plumber_to_pdf(page)
    m = page.page_obj.mediabox
    c = page.page_obj.cropbox or m
    visible = (max(min(m[0], m[2]), min(c[0], c[2])),
               max(min(m[1], m[3]), min(c[1], c[3])),
               min(max(m[0], m[2]), max(c[0], c[2])),
               min(max(m[1], m[3]), max(c[1], c[3])))
    to_shown = _pdf_to_shown(visible, page.rotation)

    def shown(x0: float, top: float, x1: float, bottom: float) -> Box:
        ax, ay = to_shown(*to_pdf(x0, top))
        bx, by = to_shown(*to_pdf(x1, bottom))
        return (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
    return shown


def _plumber_to_pdf(page):
    """(x, top) in pdfplumber's frame → PDF user space: pdfminer's page
    matrix for the rotation (`PDFPageInterpreter.process_page`) and
    pdfplumber's flip and shift (`Page.process_object`), undone."""
    mx0, my0, mx1, my1 = (float(v) for v in page.page_obj.mediabox)
    shift_x, shift_top = page.mediabox[0], page.mediabox[1]
    height = page.height
    rotation = page.rotation

    def to_pdf(x: float, top: float) -> tuple[float, float]:
        dx, dy = x - shift_x, height - (top - shift_top)
        if rotation == 90:
            return mx1 - dy, dx + my0
        if rotation == 180:
            return mx1 - dx, my1 - dy
        if rotation == 270:
            return dy + mx0, my1 - dx
        return dx + mx0, dy + my0
    return to_pdf


def _pdf_to_shown(visible: Box, rotation: int):
    """PDF user space → the page as shown (the engine's `_shown_matrix`)."""
    x0, y0, x1, y1 = visible

    def to_shown(x: float, y: float) -> tuple[float, float]:
        if rotation == 90:
            return y - y0, x - x0
        if rotation == 180:
            return x1 - x, y - y0
        if rotation == 270:
            return y1 - y, x1 - x
        return x - x0, y1 - y
    return to_shown


def _path(obj: dict, shown) -> dict:
    """A pdfplumber line, rect or curve as PyMuPDF's `get_drawings` saw a
    path: its box, and its pieces — a rectangle as one, a line segment as
    one, a curve segment as nothing."""
    box = shown(obj["x0"], obj["top"], obj["x1"], obj["bottom"])
    if obj["object_type"] == "rect":
        return {"rect": box, "pieces": [("re", box)]}
    points = [shown(x, y, x, y)[:2] for x, y in obj.get("pts") or []]
    if obj["object_type"] == "line":
        return {"rect": box, "pieces": [("l", points[0], points[-1])]}
    return {"rect": box, "pieces": _curve_pieces(obj, shown)}


def _patterned(obj: dict) -> bool:
    """Filled with a pattern and not stroked: MuPDF draws a pattern through
    a clip, and `get_drawings` never saw such a path."""
    color = obj.get("non_stroking_color")
    named = isinstance(color, str) or (isinstance(color, (tuple, list))
                                       and any(isinstance(c, str) for c in color))
    return bool(obj.get("fill")) and not obj.get("stroke") and named


def _curve_pieces(obj: dict, shown) -> list[tuple]:
    """The straight segments of a curve's path, the one that closes it
    (`h`) included, as MuPDF reported a closed path."""
    pieces: list[tuple] = []
    start = here = None
    for command, *points in obj.get("path") or []:
        points = [shown(x, y, x, y)[:2] for x, y in points]
        if command == "m":
            start = here = points[0]
        elif command == "l" and here is not None:
            pieces.append(("l", here, points[0]))
            here = points[0]
        elif command in ("c", "v", "y") and points:
            here = points[-1]
        elif command == "h" and here is not None:
            pieces.append(("l", here, start))
            here = start
    return pieces


def _path_edges(path: dict, clip: Box) -> list[dict]:
    """PyMuPDF's `make_edges` for one path."""
    out: list[dict] = []
    for piece in path["pieces"]:
        if piece[0] == "l":
            out += _line(piece[1], piece[2], clip)
            continue
        x0, y0, x1, y1 = piece[1]
        w, h = x1 - x0, y1 - y0
        if w <= EDGE_MIN_LENGTH and w < h:         # a filled rule, upright
            mid = (x0 + x1) / 2
            out += _line((mid, y0), (mid, y1), clip)
        elif h <= EDGE_MIN_LENGTH and h < w:       # a filled rule, across
            mid = (y0 + y1) / 2
            out += _line((x0, mid), (x1, mid), clip)
        else:
            out += _rect_sides(piece[1], clip)
    return out


def _rect_sides(box: Box, clip: Box) -> list[dict]:
    x0, y0, x1, y1 = box
    return (_line((x0, y0), (x0, y1), clip) + _line((x0, y1), (x1, y1), clip)
            + _line((x1, y1), (x1, y0), clip) + _line((x1, y0), (x0, y0), clip))


def _line(p1: tuple[float, float], p2: tuple[float, float],
          clip: Box) -> list[dict]:
    """PyMuPDF's `make_line`: an axis-parallel segment (within the snap
    tolerance) cut to the page, as a pdfplumber line object; [] otherwise."""
    if (abs(p1[0] - p2[0]) > SNAP_TOLERANCE
            and abs(p1[1] - p2[1]) > SNAP_TOLERANCE):
        return []
    x0, x1 = sorted((p1[0], p2[0]))
    y0, y1 = sorted((p1[1], p2[1]))
    if x0 > clip[2] or x1 < clip[0] or y0 > clip[3] or y1 < clip[1]:
        return []
    x0, x1 = max(x0, clip[0]), min(x1, clip[2])
    y0, y1 = max(y0, clip[1]), min(y1, clip[3])
    if x1 - x0 == y1 - y0 == 0:
        return []
    return [{"object_type": "line", "x0": x0, "x1": x1, "top": y0,
             "bottom": y1, "doctop": y0, "width": x1 - x0,
             "height": y1 - y0,
             "orientation": "h" if y0 == y1 else "v"}]


def _framed(paths: list[dict], chars: list[Box]) -> list[Box]:
    """PyMuPDF's `clean_graphics`: path boxes joined while they come within
    the snap tolerance of each other; the joined boxes that hold a whole
    character."""
    boxes = sorted({p["rect"] for p in paths}, key=lambda r: (r[3], r[0]))
    out: list[Box] = []
    while boxes:
        joined = list(boxes[0])
        grown = True
        while grown:
            grown = False
            for i in range(len(boxes) - 1, 0, -1):
                if _neighbours(joined, boxes[i]):
                    joined = [min(joined[0], boxes[i][0]),
                              min(joined[1], boxes[i][1]),
                              max(joined[2], boxes[i][2]),
                              max(joined[3], boxes[i][3])]
                    del boxes[i]
                    grown = True
        if any(joined[0] <= c[0] and c[2] <= joined[2] and joined[1] <= c[1]
               and c[3] <= joined[3] for c in chars):
            out.append(tuple(joined))
        del boxes[0]
    return out


def _neighbours(a, b, tol: float = SNAP_TOLERANCE) -> bool:
    """PyMuPDF's `are_neighbors`: a corner coordinate of one box within the
    other's, widened by the tolerance, either way round."""
    def near(r1, r2) -> bool:
        return ((r2[0] - tol <= r1[0] <= r2[2] + tol
                 or r2[0] - tol <= r1[2] <= r2[2] + tol)
                and (r2[1] - tol <= r1[1] <= r2[3] + tol
                     or r2[1] - tol <= r1[3] <= r2[3] + tol))
    return near(a, b) or near(b, a)


def _is_a_table(cells: list[Box], chars: list[Box]) -> bool:
    """PyMuPDF's addition to `cells_to_tables`: two columns, and text."""
    if len({c[0] for c in cells}) < 2 or len({c[2] for c in cells}) < 2:
        return False
    x0, y0, x1, y1 = _union(cells)
    return any(c[0] < x1 and c[2] > x0 and c[1] < y1 and c[3] > y0
               for c in chars)


def _union(boxes) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


# -- reading: PDFium's text in pdfplumber's cells -------------------------------

def _table(cells: list[Box], marks: list[_Mark]) -> Table:
    """A group of cells as a `Table`: rows as PyMuPDF's `Table.rows` made
    them (cells grouped by their top edge, a column per distinct left edge,
    None where a merged cell leaves a gap)."""
    xs = sorted({c[0] for c in cells})
    rows: list[list[Box | None]] = []
    for top in sorted({c[1] for c in cells}):
        at = {c[0]: c for c in cells if c[1] == top}
        rows.append([at.get(x) for x in xs])
    plain = [[None if c is None else _plain_text(marks, c) for c in row]
             for row in rows]
    styled = [[None if c is None else _styled_text(marks, c) for c in row]
              for row in rows[1:]]
    return Table(bbox=_union(cells), rows=len(rows), cols=len(xs),
                 cells=plain, markdown=_markdown(plain[0], styled))


def _markdown(header: list[str | None], body: list[list[str | None]]) -> str:
    """PyMuPDF's `Table.to_markdown()` over a table whose top row is its
    header."""
    names = [(name or f"Col{i + 1}").replace("\n", "<br>")
             for i, name in enumerate(header)]
    body = [list(row) for row in body]
    for row in body:                          # merged cells: from the left …
        for i in range(len(row) - 1):
            if row[i + 1] is None:
                row[i + 1] = row[i]
    for i in range(len(names)):               # … then from above
        for j in range(len(body) - 1):
            if body[j + 1][i] is None:
                body[j + 1][i] = body[j][i]
    out = "|" + "".join(f"{name}|" for name in names) + "\n"
    out += "|" + "|".join("---" for _ in names) + "|\n"
    for row in body:
        out += "|" + "".join(f"{cell or ''}|" for cell in row) + "\n"
    return out + "\n"


class _Mark(NamedTuple):
    """A character placed in its own direction of reading: `turn` is its
    baseline's quarter turn (0 left to right, 1 upwards, 2 upside down,
    3 downwards), `start`/`end` its extent along the baseline, `line` where
    its baseline lies across it, `across` its box's extent that way, `order`
    its place in the text layer."""
    char: engine.Char
    turn: int
    start: float
    end: float
    line: float
    across: float
    order: int


def _marks(chars: list[engine.Char]) -> list[_Mark]:
    """Every character with a box, placed in the direction it reads (see
    `turns`)."""
    out: list[_Mark] = []
    for order, (char, turn) in enumerate(zip(chars, turns(chars))):
        if char.bbox is None:
            continue
        x0, y0, x1, y1 = char.bbox
        ox, oy = char.origin
        start, end, line = ((x0, x1, oy), (-y1, -y0, ox), (-x1, -x0, -oy),
                            (y0, y1, -ox))[turn]
        across = y1 - y0 if turn % 2 == 0 else x1 - x0
        out.append(_Mark(char, turn, start, end, line, across, order))
    return out


def turns(chars: list[engine.Char]) -> list[int]:
    """Which way each character reads, from where its neighbour in the text
    layer stands: read off the page, so that it holds whatever angle
    convention the text layer uses.

    A neighbour drawn by the same text object answers first. A character
    alone in its text object (a bullet, a line-end hyphen) reads as the
    character before it does, or else the one after it: the geometry of a
    neighbour in another object is the line above for a bullet and the line
    below for a hyphen. Only where no neighbour has a direction of its own is
    the geometry of another object's character asked, the one before first.
    A character alone reads left to right; a generated one as the one before
    it."""
    drawn = [i for i, c in enumerate(chars)
             if c.bbox is not None and not c.generated]
    own: dict[int, int | None] = {}
    for k, i in enumerate(drawn):
        here = chars[i]
        pairs = [(chars[j], here) for j in drawn[max(k - 1, 0):k]]
        pairs += [(here, chars[j]) for j in drawn[k + 1:k + 2]]
        own[i] = next((t for a, b in pairs if a.run == b.run
                       and (t := _turn_between(a, b)) is not None), None)
    turns = [0] * len(chars)
    for k, i in enumerate(drawn):
        near = drawn[max(k - 1, 0):k] + drawn[k + 1:k + 2]
        turns[i] = next((t for t in [own[i]] + [own[j] for j in near]
                         if t is not None), None)
        if turns[i] is None:
            pairs = [(chars[j], chars[i]) for j in drawn[max(k - 1, 0):k]]
            pairs += [(chars[i], chars[j]) for j in drawn[k + 1:k + 2]]
            turns[i] = next((t for a, b in pairs
                             if (t := _turn_between(a, b)) is not None), 0)
    for i, char in enumerate(chars):
        if char.generated and i:
            turns[i] = turns[i - 1]
    return turns


def upright(box: Box, turn: int) -> Box:
    """`box` in the frame where text of this turn (`turns`) reads left to
    right with its lines running down: the page turned back by that many
    quarters. Only distances and order mean anything there, not the origin."""
    x0, y0, x1, y1 = box
    return ((x0, y0, x1, y1), (-y1, x0, -y0, x1), (-x1, -y1, -x0, -y0),
            (y0, -x1, y1, -x0))[turn]


def _turn_between(a: engine.Char, b: engine.Char) -> int | None:
    """The quarter turn from `a`'s origin to `b`'s, when `b` stands next to
    `a` on its line (no further than three of `a`'s boxes) and not on top of
    it."""
    dx, dy = b.origin[0] - a.origin[0], b.origin[1] - a.origin[1]
    reach = 3 * max(a.bbox[2] - a.bbox[0], a.bbox[3] - a.bbox[1], 1.0)
    if max(abs(dx), abs(dy)) > reach or max(abs(dx), abs(dy)) < 0.1:
        return None
    if abs(dx) >= abs(dy):
        return 0 if dx > 0 else 2
    return 1 if dy < 0 else 3


def _cell_lines(marks: list[_Mark], cell: Box,
                by_area: bool) -> list[list[_Mark]]:
    """The lines of one cell: its characters (more than half their box in
    it with `by_area`, else their centre), per direction, in lines by their
    baseline (a baseline within half a character's height of the one before
    is the same line: a subscript, a bullet from another font), each line in
    reading order, blank ends cut, blank lines gone."""
    within = _overlaps_half if by_area else _centre_in
    inside = [m for m in marks if within(m.char.bbox, cell)]
    out: list[list[_Mark]] = []
    for turn in dict.fromkeys(m.turn for m in inside):
        group: list[list[_Mark]] = []
        for mark in sorted((m for m in inside if m.turn == turn),
                           key=lambda m: m.line):
            last = group[-1][-1] if group else None
            if last and (mark.line - last.line
                         <= max(mark.across, last.across) / 2):
                group[-1].append(mark)
            else:
                group.append([mark])
        out += [sorted(line, key=lambda m: (m.start, m.order))
                for line in group]
    return [line for line in map(_trimmed, out) if line]


def _trimmed(line: list[_Mark]) -> list[_Mark]:
    first = next((i for i, m in enumerate(line)
                  if m.char.text not in _WHITESPACE), len(line))
    last = max((i for i, m in enumerate(line)
                if m.char.text not in _WHITESPACE), default=-1)
    return line[first:last + 1]


def _plain_text(marks: list[_Mark], cell: Box) -> str:
    """A cell's text as `Table.extract()` read it (pdfplumber's
    `extract_text`): the characters whose centre is in the cell, words parted
    by a space or a gap of more than 3 pt, lines by a line break."""
    out = []
    for line in _cell_lines(marks, cell, by_area=False):
        words, last = [""], None
        for mark in line:
            if mark.char.text in _WHITESPACE:
                words.append("")
                continue
            if last is not None and mark.start - last.end > _TOLERANCE:
                words.append("")
            words[-1] += mark.char.text
            last = mark
        out.append(" ".join(w for w in words if w))
    return "\n".join(out)


def _styled_text(marks: list[_Mark], cell: Box) -> str:
    """A cell's text as `to_markdown` wrote it (`extract_cells`): the
    characters more than half in the cell, `<br>` between its lines, styled
    runs marked, a gap of more than 3 pt a space."""
    out = []
    for line in _cell_lines(marks, cell, by_area=True):
        tokens: list[tuple[str, engine.Char, bool | None]] = []
        for before, mark in zip([None] + line, line):
            if (before is not None and mark.start - before.end > _TOLERANCE
                    and _WHITESPACE.isdisjoint(before.char.text
                                               + mark.char.text)):
                tokens.append((" ", mark.char, None))
            tokens.append((mark.char.text, mark.char, mark.char.generated))
        out.append(_styled(tokens))
    return "<br>".join(out)


def _centre_in(box: Box, cell: Box) -> bool:
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return cell[0] <= cx < cell[2] and cell[1] <= cy < cell[3]


def _overlaps_half(box: Box, cell: Box) -> bool:
    """More than half the box in the cell; a box without area (a generated
    space) by its centre."""
    area = (box[2] - box[0]) * (box[3] - box[1])
    if area <= 0:
        return _centre_in(box, cell)
    w = min(box[2], cell[2]) - max(box[0], cell[0])
    h = min(box[3], cell[3]) - max(box[1], cell[1])
    return w > 0 and h > 0 and w * h > 0.5 * area


def _styled(tokens: list[tuple[str, engine.Char, bool | None]]) -> str:
    """A cell's line with PyMuPDF's Markdown marks: a run of one font, size
    and style is a span; bold `**`, italic `_`, monospaced a backtick; a span
    that continues the style of the one before it extends it."""
    text = ""
    for span, style in _spans(tokens):
        suffix = "".join(reversed(style))
        if len(span) > 2:
            span = span.rstrip()
        if suffix and text.endswith(suffix):
            text = text[:-len(suffix)] + span + suffix
        elif not span.strip():
            text += " "
        else:
            text += "".join(style) + span + suffix
    return text


def _spans(tokens: list[tuple[str, engine.Char, bool | None]]
           ) -> list[tuple[str, tuple[str, ...]]]:
    """Runs of one font, size and style; a token that `inherits` (a
    generated character) belongs to the run it stands in, one that inherits
    None (a space put in for a gap) is a run of its own, so that the next run
    does not lose it to a trimmed end."""
    out: list[list] = []
    key = None
    for text, char, inherits in tokens:
        if inherits is None:
            key = ("gap",)
            out.append([text, (), key])
            continue
        if not inherits or key is None:
            style = tuple(mark for mark, on in (
                ("**", _bold(char)), ("_", char.italic),
                ("`", char.monospaced)) if on)
            key = (char.font, char.size, style)
        if out and out[-1][2] == key:
            out[-1][0] += text
        else:
            out.append([text, key[2], key])
    return [(text, style) for text, style, _ in out]


def _bold(char: engine.Char) -> bool:
    """Bold by the font's name or its ForceBold flag. Not by PDFium's font
    weight, which gives a roman cut 700 and more where a font descriptor
    has no weight of its own."""
    return bool(char.flags & engine.FORCE_BOLD) or any(
        word in char.font.lower()
        for word in ("bold", "black", "heavy", "semibold", "demi"))


__all__ = ["Table", "find"]
