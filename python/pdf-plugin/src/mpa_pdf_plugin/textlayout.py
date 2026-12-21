"""Blocks, lines and spans out of a page's characters.

PDFium (`engine`) hands out the characters of a page in the order of its
content stream, each with a box, an origin, a font and a size — and no
structure. The block builder, the page text and the glyph repair all want the
structure MuPDF used to give (`get_text("dict")`: blocks of lines of spans), so
it is built here, by MuPDF's own rule, over PDFium's characters:

- **A character continues the line** when it sits on the line's baseline
  (less than 0.8 of its size off it) and starts less than 0.8 of its size
  before or after where the previous one ended. A gap of 0.15 to 0.8 is a
  word gap: a space is put there unless one already is. Between two text
  objects a tenth of the size is gap enough (`OBJECT_SPACE_DIST`).
- **A new line in the same block** when it starts further along than that,
  or 0.8 to 1.5 of its size off the baseline — unless such a line starts
  more than half a point right of the line before, from a new text object:
  an indented first line opens a block of its own.
- **A new block** when it is more than 1.5 of its size off the baseline, or
  runs in another direction.

That is `fz_add_stext_char` (MuPDF's structured-text device: `BASE_MAX_DIST`,
`SPACE_DIST`, `SPACE_MAX_DIST`, `PARAGRAPH_DIST`), so a page divides where it
divided before. It is rebuilt from the characters PDFium draws, not from the
text PDFium reads out, for that reason:

- PDFium's **generated** characters are left out. Its line breaks and
  spaces are its own judgement, and the judgement made here is MuPDF's; a
  hyphen PDFium marks as a line end is an ordinary `-`, and the line ends
  after it because the next character starts the next line.
- **Ligature halves.** PDFium answers ﬁ as `f` and `i`, each with the
  whole glyph's box and the same origin. The first keeps the box, the rest
  stand at its end with no width — as MuPDF expanded a ligature. A U+FB00 to
  U+FB06 PDFium did not take apart (no ToUnicode to say what it is) is
  expanded the same way, so `ﬁ` never reaches a stored text.
- **A duplicate** — the same character drawn again within a tenth of its
  size of the first, a producer's fake bold — is read once.
- **Whitespace** is kept as the page has it. PDFium does not answer a tab
  or a thin space at all; the gap they leave is read as a word gap.

Where the rule cannot be MuPDF's, for want of what PDFium does not tell:

- **A text object** is PDFium's, one per show operator (`Tj`, `TJ`), where
  MuPDF's is everything shown between `BT` and `ET` in one graphics state.
  The indent rule above therefore opens more blocks on a page set as one
  `BT` (a word processor's table of contents, a hanging indent). Guessing
  the `BT` from a change of font, or from objects not adjacent in the
  stream, matched MuPDF's blocks on fewer pages than this.
- **A text object of whitespace only** has no character in PDFium's text
  layer. Where a word processor sets a tab as a space of its own and moves
  on to the tab stop, MuPDF read the space and went on in the line; here the
  gap ends the line (`Tabelle 16:` and its title become two lines of one
  block; the words are the same).

A recognised page (`read(recognised=True)`: a searchable copy, a page
recognised here) is Tesseract's words, set a word per text object, and is
read as such: only those words, each line at its height, no indent rule
(`_recognised`). Its paragraphs are what the gaps between its lines make.

Spans are the runs of a line in one font at one size. PDFium names the font
without its subset prefix, and its sizes are the drawn sizes (`engine.Char`).

Coordinates are those of the page as shown (`engine`), also on a rotated
page — where MuPDF measured its text on the unrotated paper. Every box this
builder answers is in the frame of the page image and of every other stored
rectangle.
"""
from __future__ import annotations

import functools
import math
from collections.abc import Iterable

from mpa_pdf_plugin import engine

Box = engine.Box

#: MuPDF's thresholds, as a share of the character's size (see above).
BASE_MAX_DIST = 0.8
SPACE_DIST = 0.15
SPACE_MAX_DIST = 0.8
PARAGRAPH_DIST = 1.5
#: The word gap between two text objects: PDFium does not answer a thin
#: space (U+2009, typeset as an object of its own) at all, and the eighth of
#: an em it leaves is a gap MuPDF read as that space. Within one object a
#: gap this narrow is kerning.
OBJECT_SPACE_DIST = 0.1
#: ... and where a dot leader begins or ends: a word processor sets the
#: space before a leader as an object of its own, and PDFium leaves out a
#: space that the first dot overlaps.
LEADER_SPACE_DIST = 0.05
#: The font Tesseract writes its invisible words in.
RECOGNISED_FONT = "GlyphLessFont"
#: A same-character repeat this close (share of its size) is a duplicate.
DUPLICATE_DIST = 0.1
#: A line indented by more than this (points) from a new object opens a block.
INDENT = 0.5
#: Two directions closer than this (cosine) are the same direction.
SAME_DIRECTION = 0.999

#: The letters of a ligature PDFium could not take apart.
LIGATURES = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl",
             "ﬅ": "st", "ﬆ": "st"}


class Glyph:
    """One character as the builder places it. `text` is what a reader gets
    (the glyph repair may change it; `None` is a character it took into its
    neighbour); `synthetic` marks a space the builder put into a word gap."""
    __slots__ = ("text", "bbox", "origin", "font", "size", "flags", "run",
                 "dir", "synthetic")

    def __init__(self, text: str, bbox: Box, origin: engine.Point, font: str,
                 size: float, flags: int, run: int,
                 direction: tuple[float, float], synthetic: bool = False):
        self.text, self.bbox, self.origin = text, bbox, origin
        self.font, self.size, self.flags = font, size, flags
        self.run, self.dir, self.synthetic = run, direction, synthetic


class Line:
    __slots__ = ("dir", "glyphs")

    def __init__(self, direction: tuple[float, float]):
        self.dir = direction
        self.glyphs: list[Glyph] = []

    @property
    def bbox(self) -> Box:
        return _union(g.bbox for g in self.glyphs)

    @property
    def text(self) -> str:
        return "".join(g.text for g in self.glyphs if g.text)


Block = list[Line]


# -- geometry -------------------------------------------------------------------

def _union(boxes: Iterable[Box]) -> Box:
    x0 = y0 = math.inf
    x1 = y1 = -math.inf
    for b in boxes:
        x0, y0 = min(x0, b[0]), min(y0, b[1])
        x1, y1 = max(x1, b[2]), max(y1, b[3])
    return (x0, y0, x1, y1) if x0 <= x1 else (0.0, 0.0, 0.0, 0.0)


@functools.lru_cache(maxsize=256)
def _direction(angle: float) -> tuple[float, float]:
    """The baseline's unit vector on the page as shown (y downwards) for an
    angle counted counter-clockwise."""
    rad = math.radians(angle)
    return (round(math.cos(rad), 6) + 0.0, round(-math.sin(rad), 6) + 0.0)


def _end(box: Box, origin: engine.Point,
         d: tuple[float, float]) -> engine.Point:
    """Where a glyph ends along its baseline: its origin moved by its advance,
    read off the side of its box the baseline runs to."""
    if abs(d[0]) >= abs(d[1]):
        advance = (box[2] - origin[0]) if d[0] > 0 else (origin[0] - box[0])
        advance /= abs(d[0])
    else:
        advance = (box[3] - origin[1]) if d[1] > 0 else (origin[1] - box[1])
        advance /= abs(d[1])
    advance = max(advance, 0.0)
    return (origin[0] + d[0] * advance, origin[1] + d[1] * advance)


def _at(point: engine.Point, box: Box, d: tuple[float, float]) -> Box:
    """`box` narrowed to no width at `point` along the baseline."""
    if abs(d[0]) >= abs(d[1]):
        return (point[0], box[1], point[0], box[3])
    return (box[0], point[1], box[2], point[1])


# -- characters → glyphs ----------------------------------------------------------

def glyphs(chars: Iterable[engine.Char]) -> list[Glyph]:
    """The characters the page draws, as the builder reads them: PDFium's
    generated ones left out, ligatures expanded, duplicates dropped."""
    out: list[Glyph] = []
    last: engine.Char | None = None
    for c in chars:
        if c.generated or c.bbox is None or c.origin is None:
            continue
        d = _direction(c.angle)
        if last is not None and _same_glyph(c, last):
            out.append(_trailing(c.text, c, d))     # a ligature's next letter
        elif c.text in LIGATURES:
            letters = LIGATURES[c.text]
            out.append(_glyph(letters[0], c, d))
            out.extend(_trailing(ch, c, d) for ch in letters[1:])
        elif last is not None and _duplicate(c, last):
            continue
        else:
            out.append(_glyph(c.text, c, d))
        last = c
    return out


def _glyph(text: str, c: engine.Char, d) -> Glyph:
    return Glyph(text, c.bbox, c.origin, c.font, _size(c), c.flags, c.run, d)


def _trailing(text: str, c: engine.Char, d) -> Glyph:
    """A ligature's second or third letter: at the end of the glyph, with no
    width — where MuPDF put it, so no accent is ever merged into it."""
    end = _end(c.bbox, c.origin, d)
    return Glyph(text, _at(end, c.bbox, d), end, c.font, _size(c), c.flags,
                 c.run, d)


def _size(c: engine.Char) -> float:
    return c.size if c.size > 0 else 1.0


def _same_glyph(c: engine.Char, last: engine.Char) -> bool:
    """Two characters of one text object at one origin with one box: halves
    of a ligature PDFium took apart."""
    return c.run == last.run and c.bbox == last.bbox and c.origin == last.origin


def _duplicate(c: engine.Char, last: engine.Char) -> bool:
    """The character just read, drawn again where it stands (fake bold)."""
    return (c.text == last.text and not c.text.isspace()
            and math.dist(c.origin, last.origin) < DUPLICATE_DIST * _size(c))


# -- glyphs → blocks of lines ---------------------------------------------------

class _Flow:
    """MuPDF's pen: where the last glyph ended, where the line began."""

    def __init__(self, indent: bool = True) -> None:
        self.indent = indent
        self.blocks: list[Block] = []
        self.line: Line | None = None
        self.pen: engine.Point = (0.0, 0.0)
        self.start: engine.Point = (0.0, 0.0)
        self.last = " "
        self.run = -2

    def add(self, g: Glyph, following: str = "") -> None:
        d = g.dir
        new_block, new_line, space = self._decide(g, d, following)
        if new_block:
            self.blocks.append([])
        if new_block or new_line:
            self.line = Line(d)
            self.blocks[-1].append(self.line)
            self.start = g.origin
        elif space:
            self.line.glyphs.append(_space(self.pen, g, d))
        self.line.glyphs.append(g)
        self.pen = _end(g.bbox, g.origin, d)
        self.last = g.text or self.last
        self.run = g.run

    def _decide(self, g: Glyph, d, following: str) -> tuple[bool, bool, bool]:
        """(new block, new line, word gap) for the next glyph."""
        if self.line is None or (d[0] * self.line.dir[0]
                                 + d[1] * self.line.dir[1]) < SAME_DIRECTION:
            return True, True, False
        dx, dy = g.origin[0] - self.pen[0], g.origin[1] - self.pen[1]
        spacing = (d[0] * dx + d[1] * dy) / g.size
        base = abs(-d[1] * dx + d[0] * dy) / g.size
        if base < BASE_MAX_DIST:
            gap = (SPACE_DIST if g.run == self.run
                   else LEADER_SPACE_DIST if _leader(self.last, g.text, following)
                   else OBJECT_SPACE_DIST)
            if abs(spacing) < gap or -SPACE_MAX_DIST < spacing < 0:
                return False, False, False
            if 0 < spacing < SPACE_MAX_DIST:
                # Where a whitespace glyph PDFium leaves out stood, after
                # any character: MuPDF read the glyph itself.
                return False, False, (_may_add_space(self.last)
                                      or (g.run != self.run
                                          and not self.last.isspace()))
            return False, True, False
        if base <= PARAGRAPH_DIST:
            indented = (self.indent and g.run != self.run
                        and g.origin[0] - self.start[0] > INDENT)
            return indented, True, False
        return True, True, False


def _leader(last: str, text: str, following: str) -> bool:
    """Does a dot leader begin (`Einführung|..`) or end (`..|12`) here?"""
    if last.endswith("."):
        return text != "."
    return text == "." and following == "."


def _may_add_space(last: str) -> bool:
    """MuPDF's rule: not after a space, and only after a character of a script
    that separates its words by spaces (Latin through Arabic, punctuation)."""
    code = ord(last[-1])
    return last != " " and (code < 0x700 or 0x2000 <= code <= 0x20CF)


def _space(pen: engine.Point, g: Glyph, d) -> Glyph:
    """The space a word gap reads as: from where the last glyph ended to
    where this one starts, as tall as this one."""
    if abs(d[0]) >= abs(d[1]):
        x0, x1 = sorted((pen[0], g.origin[0]))
        box = (x0, g.bbox[1], x1, g.bbox[3])
    else:
        y0, y1 = sorted((pen[1], g.origin[1]))
        box = (g.bbox[0], y0, g.bbox[2], y1)
    return Glyph(" ", box, pen, g.font, g.size, g.flags, g.run, d,
                 synthetic=True)


def read(page: engine.Page, recognised: bool = False) -> list[Block]:
    """The page's text as blocks of lines, in the order of its text layer.

    `recognised`: the page carries Tesseract's invisible words (a searchable
    copy, a page recognised here), read as such (`_recognised`)."""
    flow = _Flow(indent=not recognised)
    chars = [c for c in page.chars() if not c.generated]
    if recognised:
        chars = _recognised(chars)
    # In the order the page was written in, as MuPDF read it (`engine`:
    # PDFium sorts the objects of one line by where they stand).
    found = glyphs(sorted(chars, key=lambda c: (c.run, c.index)))
    for index, g in enumerate(found):
        flow.add(g, found[index + 1].text if index + 1 < len(found) else "")
    return flow.blocks


def _recognised(chars: list[engine.Char]) -> list[engine.Char]:
    """Tesseract's words, as a recognised page has them.

    - **Only the recognised words**, in `RECOGNISED_FONT`, where there are
      any: a copy laid over the original page also carries what little text
      the page had of its own (a stamp), which Tesseract read too.
    - **A line's size is its height.** Tesseract writes one text object per
      word, a whole size per line and a horizontal scaling per word that
      fits the word to its box; the drawn size (`engine.Char`) would differ
      from word to word with that scaling. The box is the baseline up to the
      size, so its height is the line's size, the same for every word.

    The indent rule is not applied (`read`): every word is a text object of
    its own, and a line that starts further right — a centred paragraph, a
    ragged margin — is not a new paragraph for that."""
    own = [c for c in chars if c.font == RECOGNISED_FONT]
    out = []
    for c in own or chars:
        if c.bbox is not None:
            d = _direction(c.angle)
            height = (abs(d[1]) * (c.bbox[2] - c.bbox[0])
                      + abs(d[0]) * (c.bbox[3] - c.bbox[1]))
            c = c._replace(size=round(height, 1) or c.size)
        out.append(c)
    return out


# -- the shapes callers read ------------------------------------------------------

def spans(line: Line) -> list[list[Glyph]]:
    """A line's glyphs in runs of one font at one size (what is left of them
    after the glyph repair)."""
    out: list[list[Glyph]] = []
    for g in line.glyphs:
        if not g.text:
            continue
        if out and (out[-1][-1].font, out[-1][-1].size) == (g.font, g.size):
            out[-1].append(g)
        else:
            out.append([g])
    return out


def line_text(line: Line) -> str:
    """A line as a page text has it: its glyphs, then one line break (a font
    that draws a line break as a glyph gets no second one)."""
    text = line.text
    return text if text.endswith("\n") else text + "\n"


def text(blocks: list[Block]) -> str:
    """The page text: every line, in order, each ending in a line break — the
    shape of MuPDF's `get_text()`."""
    return "".join(line_text(line) for block in blocks for line in block)


def block_tuples(blocks: list[Block]) -> list[tuple]:
    """`(x0, y0, x1, y1, text, block_no, 0)` per text block — the shape of
    MuPDF's `get_text("blocks")`."""
    out = []
    for number, block in enumerate(blocks):
        lines = [line for line in block if line.text]
        if lines:
            out.append((*_union(line.bbox for line in lines),
                        "".join(line_text(line) for line in lines), number, 0))
    return out


def as_dict(blocks: list[Block], page: engine.Page, images: bool = True,
            sort: bool = False) -> dict:
    """The shape of MuPDF's `get_text("dict")`: `blocks` of type 0 (text:
    `lines` of `spans` with `text`, `font`, `size`, `bbox`, `origin`) and of
    type 1 (a raster image placed on the page: `bbox`, `width`, `height`).
    Images follow the text; with `sort`, all are ordered by their lower edge,
    then their left one, as MuPDF sorted."""
    found = [_block_dict(block) for block in blocks]
    found = [b for b in found if b["lines"]]
    if images:
        found.extend(_image_dicts(page))
    if sort:
        found.sort(key=lambda b: (b["bbox"][3], b["bbox"][0]))
    for number, block in enumerate(found):
        block["number"] = number
    return {"width": page.width, "height": page.height, "blocks": found}


def _block_dict(block: Block) -> dict:
    lines = []
    for line in block:
        runs = spans(line)
        if runs:
            lines.append({"bbox": _union(g.bbox for run in runs for g in run),
                          "dir": line.dir, "wmode": 0,
                          "spans": [_span_dict(run) for run in runs]})
    return {"type": 0, "bbox": _union(line["bbox"] for line in lines),
            "lines": lines}


def _span_dict(run: list[Glyph]) -> dict:
    first = run[0]
    return {"text": "".join(g.text for g in run), "font": first.font,
            "size": first.size, "bbox": _union(g.bbox for g in run),
            "origin": first.origin}


def _image_dicts(page: engine.Page) -> list[dict]:
    """The images placed on the page, those wholly off it left out."""
    out = []
    for image in page.images():
        x0, y0, x1, y1 = image.bbox
        if x0 < page.width and x1 > 0 and y0 < page.height and y1 > 0:
            out.append({"type": 1, "bbox": image.bbox, "width": image.width,
                        "height": image.height})
    return out
