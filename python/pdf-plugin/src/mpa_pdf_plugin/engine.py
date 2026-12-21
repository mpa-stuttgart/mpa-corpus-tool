"""Every PDF this plugin reads goes through here: PDFium, through pypdfium2.

pypdfium2 is Apache-2.0 / BSD-3-Clause and so is the PDFium build it bundles
(with permissive third-party parts listed in its wheel). It replaced PyMuPDF
(AGPL-3.0) on 2026-12-16, and this module is the only one of the plugin that
imports it: what it hands out is plain Python data, never a PDFium handle, so
no caller can reach past the lock below.

Frames
------
Every position is in PDF points on **the page as shown**: the visible box
(crop box cut to the media box) with `/Rotate` applied, origin at its top-left
corner, x to the right, y downwards. It is the frame of pdf.js, of a rendered
page image (pixel = point × dpi / 72) and of every stored rectangle.

PyMuPDF's `page.rect` is the same rectangle, and on a page without `/Rotate`
so is every box it hands out. On a rotated page it is not: PyMuPDF measures
text (`get_text`) and images (`get_image_rects`) on the UNROTATED page (crop
box applied, top-left origin, not turned) while `page.rect`, `find_tables` and
`get_pixmap(clip=)` are rotated — hence `rotation_matrix`/`derotation_matrix`
in `graphics.py`. Here every box is turned already; `Page.to_unrotated` and
`Page.from_unrotated` convert to and from PyMuPDF's unrotated frame where an
old rectangle must be compared with a new one.

Threads
-------
PDFium is not thread-safe, not even across documents, and the plugin calls in
from many threads. `LOCK` (one per process, re-entrant) is held around every
PDFium call: opening, loading a page, each method below, closing. It is held
per call, not per `with open(...)` block: a thread that keeps a document open
while it does other work (a model call, an HTTP round) does not hold up the
others, and two threads interleave page by page. What is done without PDFium
is done outside the lock: building the `Char` records (a third of
`chars()`), encoding a PNG (nine tenths of `render_png` at 200 dpi), so eight
threads rendering pages finish about five times sooner than one. pypdfium2's own objects close
themselves through finalizers on whatever thread collects them; everything
opened here is closed explicitly, under the lock, before that can happen.
A library that brings its own PDFium calls (pdfplumber's `to_image`) must not
be used: it would not take this lock.

Render seats
------------
A rendered page is a working set of its own, about 0.3 GiB at the
resolutions the steps use, and it lives from `Page.render` until its caller
lets the `Raster` go — through the wait for an OCR seat and the recognition
behind it. Peak memory was linear in the rasters alive at once (8 → 3.1 GiB,
24 → 8.6, 48 → 13.9; not a leak, `gc.collect()` and `malloc_trim` freed
nothing), and how many are alive was decided by how many slices the Service
happened to route to this pod: 2.7 to 20.4 GiB across eight pods doing the
same work (2026-12-18). More pods raise the fleet's capacity and bound no pod.

So a raster holds a SEAT, one of `MPA_PDF_RENDER_SEATS` (default 8) per
process, taken before the page is drawn and given back when the raster is
(`Raster.release`, or leaving `with page.render(dpi) as raster:`); a raster
nobody released gives its seat back when it is collected, which in CPython is
when its last reference goes. A thread that holds a seat and renders again
does not wait for a second one (it could wait for ever on seats held by
threads waiting the same way): it takes one if one is free, and otherwise
renders unseated.

What it replaced (PyMuPDF, until 2026-12-16)
--------------------------------------------
=====================================  =======================================
PyMuPDF                                here
=====================================  =======================================
`fitz.open(stream=, filetype="pdf")`   `open(data)` (a context manager)
`doc.page_count`, `doc[i]`             `Document.page_count`, `.page(i)`
`doc.metadata`                         `Document.metadata()`
`doc.is_encrypted`, `needs_pass`       `Document.encrypted`; a password → PdfError
`page.rect`                            `Page.rect`, `.width`, `.height`
`page.rotation`, `*_matrix`            `Page.rotation`, `to_/from_unrotated`
`page.get_pixmap(dpi=, clip=)`         `Page.render(dpi, clip)`, `render_png`
`page.get_text()`                      `Page.text()` (see the note there)
`get_text("rawdict")` per char         `Page.chars()`
`page.get_fonts()` (base font names)   `Page.fonts()`
`get_images` + `get_image_rects`       `Page.images()`
`get_drawings` (count, boxes)          `Page.paths()` (a table pre-filter)
`fitz.FileDataError`                   `PdfError` (a RuntimeError, as that was)
=====================================  =======================================

What PDFium reads differently from MuPDF
----------------------------------------
- **Line breaks are characters.** Between two lines PDFium inserts a
  generated `\\r` `\\n` pair, and a generated space where glyphs leave a gap
  without one (`Char.generated`); MuPDF has no such characters, its lines
  are structure. Generated line breaks have no box.
- **A hyphen at a line end** is PDFium's code 0x02 and is followed by NO
  generated line break: `Char.hyphen`, text `-`. The line ends after it all
  the same.
- **Ligatures come apart.** A glyph that ToUnicode maps to U+FB01 (ﬁ) comes
  out as two characters `f`, `i`, each with the whole glyph's box and the
  same origin. MuPDF keeps ﬁ unless told otherwise (`glyphs.TEXT_FLAGS`).
- **Symbol fonts are decoded** where PDFium knows the encoding: the standard
  Symbol font gives σ, ≤, α, not `s` or U+F073. A glyph PDFium cannot decode
  (an embedded symbolic font without ToUnicode) comes as its code, often in
  U+F0xx. `mpa_plugin_sdk.glyphs.from_font` takes all three forms.
- **A soft hyphen** (0xAD in WinAnsi) reads as `-`, as in MuPDF.
- **Font names** come without the subset prefix: PDFium strips `ABCDEF+`
  everywhere (`Char.font` and `Page.fonts()` alike), where MuPDF kept it in
  `get_fonts()`. `mpa_plugin_sdk.glyphs.table_of` takes either spelling.
- **Order** is PDFium's: the content stream's, except that text objects it
  finds on one line are put in the order they stand there, left to right.
  `Char.run` numbers text objects in content-stream order, so sorting by
  `(run, index)` gives the order the page was written in (MuPDF's). No
  blocks; building lines and blocks is the caller's (`textlayout`).
- **Inline images** are images here; `get_image_rects` did not see them.
- **A path's bounds** include its stroke width on every side.
- **Rendering**: PDFium smooths an enlarged image, MuPDF does not, and PDFium
  draws form fields only through its form environment; `Page.render` does
  both as MuPDF did (see there).
"""
from __future__ import annotations

import builtins
import ctypes
import io
import math
import os
import threading
import weakref
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import BinaryIO, NamedTuple

import pypdfium2 as pdfium
import pypdfium2.raw as raw

#: One lock for every PDFium call in this process (see "Threads" above).
LOCK = threading.RLock()

#: How many rendered pages this process holds at once (see "Render seats").
RENDER_SEATS = max(1, int(os.environ.get("MPA_PDF_RENDER_SEATS") or 8))
_render_seats = threading.BoundedSemaphore(RENDER_SEATS)
_seats_lock = threading.Lock()
#: Seats held, by the thread that took them.
_seats_held: dict[int, int] = {}


class _Seat:
    """One render seat, given back once, whoever gives it back."""
    __slots__ = ("_owner", "_given", "__weakref__")

    def __init__(self, owner: int):
        self._owner = owner
        self._given = False

    def give_back(self) -> None:
        with _seats_lock:
            if self._given:
                return
            self._given = True
            left = _seats_held.get(self._owner, 0) - 1
            if left > 0:
                _seats_held[self._owner] = left
            else:
                _seats_held.pop(self._owner, None)
        _render_seats.release()


def _take_seat() -> _Seat | None:
    """A seat for one raster; None for a thread that holds one already and
    finds none free (see "Render seats")."""
    me = threading.get_ident()
    with _seats_lock:
        nested = _seats_held.get(me, 0) > 0
    if not _render_seats.acquire(blocking=not nested):
        return None
    with _seats_lock:
        _seats_held[me] = _seats_held.get(me, 0) + 1
    return _Seat(me)


def seats_free() -> int:
    """How many render seats no raster holds — for a test and a probe."""
    with _seats_lock:
        return RENDER_SEATS - sum(_seats_held.values())

Box = tuple[float, float, float, float]          # x0, y0, x1, y1
Point = tuple[float, float]
#: A 2-D affine transform (a, b, c, d, e, f): x' = a·x + c·y + e.
Matrix = tuple[float, float, float, float, float, float]
_IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
#: How deep Form XObjects are followed (PyMuPDF's limit is none; a cycle is
#: PDFium's to refuse, a depth beyond this is no figure anyone drew).
_FORM_DEPTH = 16

#: MuPDF's rounding of a pixel rectangle (`fz_round_rect`): a coordinate
#: within this of a whole pixel is that pixel.
_PIXEL_EPSILON = 0.001
#: PDFium's code for a hyphen it found at a line end: 0x02 one character
#: at a time, U+FFFE in its text.
_LINE_END_HYPHEN = 0x02
_HYPHEN_MARK = 0xFFFE
#: Font descriptor flags (PDF 32000-1, 9.8.2).
FIXED_PITCH, SERIF, SYMBOLIC, ITALIC, FORCE_BOLD = 1, 2, 4, 64, 1 << 18
_BOLD_NAMES = ("bold", "black", "heavy", "semibold", "demi")
_ITALIC_NAMES = ("italic", "oblique")
_ERRORS = {
    raw.FPDF_ERR_PASSWORD: "the PDF is encrypted and needs a password",
    raw.FPDF_ERR_SECURITY: "the PDF uses an unsupported security handler",
    raw.FPDF_ERR_FORMAT: "not a PDF, or damaged beyond repair",
    raw.FPDF_ERR_FILE: "the PDF could not be read",
    raw.FPDF_ERR_PAGE: "a page of the PDF could not be read",
}


class PdfError(RuntimeError):
    """A PDF that cannot be read: damaged, not a PDF, or locked by a password.

    A RuntimeError because PyMuPDF's `FileDataError` was one, and callers
    catch that."""


class Char(NamedTuple):
    """One character of a page's text layer, in the frame of the page as shown.

    `bbox` is the loose box: the advance width across, the font's ascent to
    descent up and down (MuPDF's char `bbox`; PDFium's `FPDFText_GetCharBox`,
    the glyph's ink, is not read: it costs a seventh of the time and nothing
    here needs it). It and `origin` are None for a generated line break. `origin` is the
    start of the glyph on its baseline; `angle` the direction of the baseline
    as seen on the page, degrees counter-clockwise, 0 = left to right.
    `size` is the size the glyph is drawn at, every transform applied
    (MuPDF's span `size`), not the bare `Tf` operand; where PDFium answers
    no more than 1 for it (it does for some fonts drawn at a real size), the
    height of the loose box across the baseline.
    `run` numbers the text object that drew the character (-1: generated):
    one font, one size, one direction, so a span never crosses a run.
    `flags` are the font descriptor's (`FIXED_PITCH`, `SERIF`, `SYMBOLIC`,
    `ITALIC`, `FORCE_BOLD`); `weight` is the font's, 0 where it names none —
    and PDFium makes one up where the font descriptor has none (700 and more
    for roman cuts), so `bold` does not read it.
    A tuple, because a page has thousands and a tuple is made fastest."""
    index: int
    text: str
    bbox: Box | None
    origin: Point | None
    font: str
    size: float
    flags: int
    weight: int
    angle: float
    run: int
    generated: bool
    hyphen: bool

    @property
    def bold(self) -> bool:
        """By the ForceBold flag or the font's name; not by `weight`."""
        return bool(self.flags & FORCE_BOLD) or _named(self.font, _BOLD_NAMES)

    @property
    def italic(self) -> bool:
        return bool(self.flags & ITALIC) or _named(self.font, _ITALIC_NAMES)

    @property
    def symbolic(self) -> bool:
        return bool(self.flags & SYMBOLIC)

    @property
    def monospaced(self) -> bool:
        return bool(self.flags & FIXED_PITCH)

    @property
    def serif(self) -> bool:
        return bool(self.flags & SERIF)


@dataclass(frozen=True, slots=True)
class Placement:
    """A raster image as placed on the page: where (`bbox`, the image's
    corners, shown frame) and how many pixels it has. `index` counts the
    image objects of the page in drawing order, those inside Form XObjects
    included; the same image placed twice is two placements."""
    index: int
    bbox: Box
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class PathBox:
    """A vector path object's bounds (shown frame), widened by its stroke
    width on every side, as PDFium measures it."""
    bbox: Box
    filled: bool
    stroked: bool


@dataclass(frozen=True, slots=True, weakref_slot=True)
class Raster:
    """A rendered page or region: rows of `RGB` or `RGBA` bytes, no padding.

    One from `Page.render` holds a render seat until it is released, left as
    a context manager or collected (see "Render seats")."""
    width: int
    height: int
    mode: str
    samples: bytes
    dpi: float
    seat: _Seat | None = field(default=None, compare=False, repr=False)

    def __enter__(self) -> Raster:
        return self

    def __exit__(self, *_exc) -> None:
        self.release()

    def release(self) -> None:
        """Give the render seat back. The pixels stay readable; a caller
        that still needs them after this is unbounded again."""
        if self.seat is not None:
            self.seat.give_back()

    def image(self):
        """The pixels as a Pillow image (a copy)."""
        from PIL import Image
        return Image.frombytes(self.mode, (self.width, self.height),
                               self.samples)

    def png(self) -> bytes:
        """The pixels as a PNG that carries its resolution."""
        out = io.BytesIO()
        self.image().save(out, "PNG", dpi=(self.dpi, self.dpi))
        return out.getvalue()


def _named(font: str, words: tuple[str, ...]) -> bool:
    name = font.split("+", 1)[-1].lower()
    return any(word in name for word in words)


def _error(what: str) -> PdfError:
    reason = _ERRORS.get(raw.FPDF_GetLastError()) or "the PDF is damaged"
    return PdfError(f"{what}: {reason}")


# -- frames -------------------------------------------------------------------

def _apply(m: Matrix, x: float, y: float) -> Point:
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def _concat(inner: Matrix, outer: Matrix) -> Matrix:
    """`inner` first, then `outer`."""
    a, b, c, d, e, f = inner
    return (a * outer[0] + b * outer[2], a * outer[1] + b * outer[3],
            c * outer[0] + d * outer[2], c * outer[1] + d * outer[3],
            e * outer[0] + f * outer[2] + outer[4],
            e * outer[1] + f * outer[3] + outer[5])


def _meets(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _box_of(points: list[Point]) -> Box:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _shown_matrix(visible: Box, rotation: int) -> Matrix:
    """PDF user space (y up) → the page as shown (see "Frames")."""
    x0, y0, x1, y1 = visible
    return {0: (1.0, 0.0, 0.0, -1.0, -x0, y1),
            90: (0.0, 1.0, 1.0, 0.0, -y0, -x0),
            180: (-1.0, 0.0, 0.0, 1.0, x1, -y0),
            270: (0.0, -1.0, -1.0, 0.0, y1, x1)}[rotation]


def _turn_point(x: float, y: float, rotation: int, w: float, h: float,
                back: bool) -> Point:
    """Unrotated → shown (or back), `w`×`h` being the UNROTATED size."""
    if rotation == 90:
        return (y, h - x) if back else (h - y, x)
    if rotation == 180:
        return (w - x, h - y)
    if rotation == 270:
        return (w - y, x) if back else (y, w - x)
    return (x, y)


def _float32(value: float) -> float:
    return ctypes.c_float(value).value


def pixel_box(rect: Box, zoom: float) -> tuple[int, int, int, int]:
    """The whole pixels a rectangle (points) covers at `zoom`, rounded as
    MuPDF rounds them (`fz_round_rect` on float32), so that a render here has
    the pixel size `get_pixmap(dpi=, clip=)` had: crops stored and OCR pages
    measured against that size stay where they are."""
    x0, y0, x1, y1 = (_float32(_float32(v) * _float32(zoom)) for v in rect)
    return (math.floor(x0 + _PIXEL_EPSILON), math.floor(y0 + _PIXEL_EPSILON),
            math.ceil(x1 - _PIXEL_EPSILON), math.ceil(y1 - _PIXEL_EPSILON))


# -- opening ----------------------------------------------------------------

#: A PDF to open: its bytes, or the path of a file holding it. A path is how a
#: large report is read — `Step.fetch_path` puts it on disk and PDFium reads
#: what it needs from there, so a 2 GB scan is not a 2 GB buffer in the pod.
Source = bytes | str | os.PathLike


def readable(source: Source):
    """`source` as pdfplumber opens it: the path itself (read lazily), or
    the bytes as a stream."""
    return os.fspath(source) if isinstance(source, (str, os.PathLike)) \
        else io.BytesIO(source)


@contextmanager
def stream(source: Source) -> Iterator[BinaryIO]:
    """`source` as pypdf reads it, open for as long as the block runs: the
    file itself, or the bytes as a stream. Not the path: pypdf reads a path
    whole into memory first, and a 2 GB scan would be held twice."""
    if isinstance(source, (str, os.PathLike)):
        with builtins.open(source, "rb") as handle:
            yield handle
    else:
        yield io.BytesIO(source)


@contextmanager
def open(data: Source) -> Iterator[Document]:  # noqa: A001 -- engine.open
    """A PDF, open for as long as the block runs. Raises `PdfError` when the
    bytes are not a readable PDF or need a password."""
    doc = Document(_load(data), data)
    try:
        yield doc
    finally:
        doc.close()


def _load(data: Source) -> pdfium.PdfDocument:
    is_path = isinstance(data, (str, os.PathLike))
    if (os.path.getsize(data) == 0) if is_path else not data:
        raise PdfError("cannot open the PDF: the file is empty")
    with LOCK:
        try:
            doc = pdfium.PdfDocument(os.fspath(data) if is_path else bytes(data))
        except pdfium.PdfiumError:
            raise _error("cannot open the PDF") from None
        try:
            # Before the first page is loaded, or its fields are not drawn.
            doc.init_forms()
        except pdfium.PdfiumError:
            pass                        # drawn without its fields, then
        return doc


#: How much of the file a walk over the pages reads (pages times the average
#: page's share of the file) before it opens the file again (`_reopen`).
_WALK_REOPEN_BYTES = 64 * 1024 * 1024


class Document:
    """An open PDF. Use it only inside its `open` block."""

    def __init__(self, doc: pdfium.PdfDocument, source: Source | None = None):
        self._doc = doc
        self._source = source
        self._pages: dict[int, Page] = {}
        with LOCK:
            self.page_count: int = len(doc)
            #: Encrypted, but readable without a password (an owner password).
            self.encrypted: bool = raw.FPDF_GetSecurityHandlerRevision(doc) != -1
        size = (os.path.getsize(source) if isinstance(source, (str, os.PathLike))
                else len(source) if source is not None else 0)
        #: What one page is of the file, on average: how much a walk has read.
        self._share = size / max(1, self.page_count)

    def page(self, index: int) -> Page:
        """Page `index`, 0-based (a citation's `page_no` is `index + 1`)."""
        if not 0 <= index < self.page_count:
            raise IndexError(f"page index {index} is outside this document "
                             f"(0..{self.page_count - 1})")
        if index not in self._pages:
            with LOCK:
                try:
                    handle = self._doc[index]
                except pdfium.PdfiumError:
                    raise _error(f"cannot read page {index + 1}") from None
                self._pages[index] = Page(handle, index)
        return self._pages[index]

    def pages(self) -> Iterator[Page]:
        """Every page in order, each open until the walk moves past it.

        A loaded page keeps what it has read, a scan's pictures among them,
        until it is closed: kept to the end of the document, a walk over a
        2 GB scan held 2 GB (2026-12-18). A page asked for with `page` before
        the walk reached it stays as it was asked for."""
        read = 0.0
        for index in range(self.page_count):
            held = index in self._pages
            page = self.page(index)
            try:
                yield page
            finally:
                if not held:
                    with LOCK:
                        self._pages.pop(index, None)
                        page.close()
            read += self._share
            if read >= _WALK_REOPEN_BYTES and self._reopen():
                read = 0.0

    def _reopen(self) -> bool:
        """Open the file again, so PDFium lets go of what the pages read so
        far: it keeps every loaded page's resources, a scan's pictures among
        them, for as long as the document is open, closed page or not (a walk
        over a 2 GB scan of 500 pages held 1.9 GB; 0.3 ms to open it again).
        Not while a page is held, which belongs to the open document."""
        if self._source is None:
            return False
        with LOCK:
            if self._pages:
                return False
            fresh = _load(self._source)
            self._doc.close()
            self._doc = fresh
        return True

    def metadata(self) -> dict[str, str]:
        """The document information dictionary, with PyMuPDF's keys (`title`,
        `author`, `subject`, `keywords`, `creator`, `producer`,
        `creationDate`, `modDate`); a missing entry is ``""``."""
        with LOCK:
            found = self._doc.get_metadata_dict(skip_empty=False)
        names = {"CreationDate": "creationDate", "ModDate": "modDate"}
        keys = ("Title", "Author", "Subject", "Keywords", "Creator",
                "Producer", "CreationDate", "ModDate")
        return {names.get(k, k.lower()): found.get(k) or "" for k in keys}

    def close(self) -> None:
        with LOCK:
            for page in self._pages.values():
                page.close()
            self._pages.clear()
            self._doc.close()


class Page:
    """One page of an open `Document`. Its answers are plain data."""

    def __init__(self, page: pdfium.PdfPage, index: int):
        self._page = page
        self._text: pdfium.PdfTextPage | None = None
        self.index = index
        self.number = index + 1
        visible = page.get_bbox()            # crop box ∩ media box, y up
        self.rotation: int = page.get_rotation() % 360
        self._unrotated = (visible[2] - visible[0], visible[3] - visible[1])
        self._shown = _shown_matrix(visible, self.rotation)
        turned = self.rotation in (90, 270)
        self.width, self.height = (self._unrotated[::-1] if turned
                                   else self._unrotated)

    @property
    def rect(self) -> Box:
        """The page as shown: (0, 0, width, height), PyMuPDF's `page.rect`."""
        return (0.0, 0.0, self.width, self.height)

    def close(self) -> None:
        with LOCK:
            if self._text is not None:
                self._text.close()
                self._text = None
            self._page.close()

    # -- frames ---------------------------------------------------------------

    def _shown_box(self, l: float, b: float, r: float, t: float,
                   outer: Matrix = _IDENTITY) -> Box:
        m = _concat(outer, self._shown)
        return _box_of([_apply(m, x, y) for x in (l, r) for y in (b, t)])

    def to_unrotated(self, box: Box) -> Box:
        """A box on the page as shown → PyMuPDF's unrotated frame (the frame
        of its text and image boxes on a page with `/Rotate`)."""
        return self._turn(box, back=True)

    def from_unrotated(self, box: Box) -> Box:
        """A box in PyMuPDF's unrotated frame → the page as shown."""
        return self._turn(box, back=False)

    def _turn(self, box: Box, back: bool) -> Box:
        w, h = self._unrotated
        return _box_of([_turn_point(box[0], box[1], self.rotation, w, h, back),
                        _turn_point(box[2], box[3], self.rotation, w, h, back)])

    # -- pixels ---------------------------------------------------------------

    def render(self, dpi: float, clip: Box | None = None,
               alpha: bool = False) -> Raster:
        """The page, or `clip` of it, at `dpi`: white behind, or transparent
        with `alpha`. `clip` is cut to the page; the pixel size is MuPDF's
        (`pixel_box`). Annotations and form fields are drawn; a `clip` that
        misses the page is a ValueError.

        Images are smoothed only where one is drawn smaller than it is, as
        MuPDF does: PDFium smooths an enlarged image too, which turns the
        grain of a low-resolution scan into a PNG four times the size of
        MuPDF's (and further from its pixels: mean difference 5 of 255
        smoothed, 1 not)."""
        zoom = float(dpi) / 72.0
        x0, y0, x1, y1 = clip or self.rect
        cut = (max(x0, 0.0), max(y0, 0.0),
               min(x1, self.width), min(y1, self.height))
        if cut[2] <= cut[0] or cut[3] <= cut[1]:
            raise ValueError(f"clip {clip} misses page {self.number} "
                             f"({self.width:g} x {self.height:g} pt)")
        px0, py0, px1, py1 = pixel_box(cut, zoom)
        width, height = max(1, px1 - px0), max(1, py1 - py0)
        # The seat before the lock: a thread waiting for a seat must not hold
        # up the PDFium calls of the threads that hold one.
        seat = _take_seat()
        try:
            with LOCK:
                flags = raw.FPDF_ANNOT | raw.FPDF_REVERSE_BYTE_ORDER
                if not self._shrinks_an_image(zoom):
                    flags |= raw.FPDF_RENDER_NO_SMOOTHIMAGE
                samples = self._draw(zoom, (px0, py0), (width, height), alpha,
                                     flags)
        except BaseException:
            if seat is not None:
                seat.give_back()
            raise
        raster = Raster(width, height, "RGBA" if alpha else "RGB", samples,
                        float(dpi), seat)
        if seat is not None:
            weakref.finalize(raster, seat.give_back)
        return raster

    def _shrinks_an_image(self, zoom: float) -> bool:
        """Is an image drawn with fewer pixels than it has? By area, so that
        an image turned on its side is judged like one that is not."""
        return any(p.width * p.height
                   > ((p.bbox[2] - p.bbox[0]) * zoom + 1)
                   * ((p.bbox[3] - p.bbox[1]) * zoom + 1)
                   for p in self.images())

    def _draw(self, zoom: float, at: tuple[int, int], size: tuple[int, int],
              alpha: bool, flags: int) -> bytes:
        width, height = size
        depth = 4 if alpha else 3
        stride = width * depth
        buffer = (ctypes.c_ubyte * (stride * height))()
        kind = raw.FPDFBitmap_BGRA if alpha else raw.FPDFBitmap_BGR
        bitmap = raw.FPDFBitmap_CreateEx(width, height, kind, buffer, stride)
        if not bitmap:
            raise MemoryError(f"no bitmap of {width} x {height} pixels")
        try:
            raw.FPDFBitmap_FillRect(bitmap, 0, 0, width, height,
                                    0x00000000 if alpha else 0xFFFFFFFF)
            matrix = raw.FS_MATRIX(zoom, 0, 0, zoom, -at[0], -at[1])
            window = raw.FS_RECTF(0, 0, width, height)
            raw.FPDF_RenderPageBitmapWithMatrix(bitmap, self._page, matrix,
                                                window, flags)
            self._draw_fields(bitmap, zoom, at, flags)
        finally:
            raw.FPDFBitmap_Destroy(bitmap)
        return bytes(buffer)

    def _draw_fields(self, bitmap, zoom: float, at: tuple[int, int],
                     flags: int) -> None:
        """The form fields, over the page. PDFium draws them only here, and
        only onto a whole page of whole pixels: the page's own size at `zoom`,
        rounded, puts them within half a pixel of where the page put the
        rest."""
        form = self._page.formenv
        if form:
            raw.FPDF_FFLDraw(form, bitmap, self._page, -at[0], -at[1],
                             round(self.width * zoom), round(self.height * zoom),
                             0, flags)

    def render_png(self, dpi: float, clip: Box | None = None) -> bytes:
        """`render(dpi, clip)` as an RGB PNG (PyMuPDF's
        `get_pixmap(dpi=, clip=).tobytes("png")`)."""
        with self.render(dpi, clip) as raster:
            return raster.png()

    # -- text -----------------------------------------------------------------

    def _textpage(self) -> pdfium.PdfTextPage:
        if self._text is None:
            self._text = self._page.get_textpage()
        return self._text

    def text(self) -> str:
        """PDFium's own reading of the page (`get_text_range`), with `\\n`
        for its line breaks and a line-end hyphen as `-` and a break.

        For the text a step stores, build it from `chars()` instead, the way
        the blocks are built, so that the text of a page has one shape
        everywhere; this is for a count or a probe."""
        with LOCK:
            found = self._textpage().get_text_range()
        return found.replace("\r\n", "\n").replace("￾", "-\n")

    def chars(self, clip: bool = True) -> list[Char]:
        """Every character of the text layer, in its order (see "What PDFium
        reads differently" above), with box, font and size.

        With `clip`, a character whose box lies wholly off the page is left
        out, as MuPDF left it out (`TEXT_MEDIABOX_CLIP`): PDFium keeps the
        end of a line that runs past the paper."""
        with LOCK:
            order = {ctypes.cast(obj, ctypes.c_void_p).value: n
                     for n, (obj, _) in enumerate(
                         _objects(self._page, {raw.FPDF_PAGEOBJ_TEXT}))}
            rows, runs = _char_rows(self._textpage(), order)
        a, b, c, d, e, f = self._shown
        w, h = self.width, self.height

        def box(l: float, bo: float, r: float, t: float) -> Box:
            x0, y0 = a * l + c * bo + e, b * l + d * bo + f
            x1, y1 = a * r + c * t + e, b * r + d * t + f
            return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

        out = []
        for index, code, generated, loose, x, y, run in rows:
            font = runs[run]
            if generated and code in (0x0D, 0x0A):
                out.append(Char(index, chr(code), None, None, font[0], 0.0,
                                font[2], font[3], 0.0, -1, True, False))
                continue
            near = box(*loose) if loose else None
            if clip and near and not (near[0] < w and near[2] > 0
                                      and near[1] < h and near[3] > 0):
                continue
            angle = (font[4] - self.rotation) % 360
            size = font[1] if font[1] > 1.0 or not near else _across(near, angle)
            out.append(Char(index, "-" if code == _HYPHEN_MARK else chr(code or 0xFFFD),
                            near, (a * x + c * y + e, b * x + d * y + f), font[0],
                            size, font[2], font[3], angle,
                            -1 if generated else run, generated,
                            code == _HYPHEN_MARK))
        return out

    def fonts(self) -> list[str]:
        """The base font names (without a subset prefix: PDFium drops it) of
        the page's text objects, Form XObjects included, sorted — what `get_fonts()` was
        asked for. A font in the resources that draws nothing is not here."""
        found: set[str] = set()
        with LOCK:
            for obj, _ in _objects(self._page, {raw.FPDF_PAGEOBJ_TEXT}):
                found.add(_base_font(raw.FPDFTextObj_GetFont(obj)))
        return sorted(found - {""})

    # -- objects --------------------------------------------------------------

    def images(self) -> list[Placement]:
        """Every raster image placed on the page, Form XObjects included."""
        out: list[Placement] = []
        with LOCK:
            for obj, outer in _objects(self._page, {raw.FPDF_PAGEOBJ_IMAGE}):
                bounds = _bounds(obj)
                if bounds is None:
                    continue
                w, h = ctypes.c_uint(), ctypes.c_uint()
                if not raw.FPDFImageObj_GetImagePixelSize(obj, w, h):
                    w.value = h.value = 0
                out.append(Placement(len(out), self._shown_box(*bounds, outer),
                                     w.value, h.value))
        return out

    def paths(self) -> list[PathBox]:
        """Every vector path object, Form XObjects included: a page with few
        of them has no ruled table, and a table finder need not look."""
        out: list[PathBox] = []
        with LOCK:
            for obj, outer in _objects(self._page, {raw.FPDF_PAGEOBJ_PATH}):
                bounds = _bounds(obj)
                if bounds is None:
                    continue
                fill, stroke = ctypes.c_int(), ctypes.c_int()
                if not raw.FPDFPath_GetDrawMode(obj, fill, stroke):
                    fill.value = stroke.value = 0
                out.append(PathBox(self._shown_box(*bounds, outer),
                                   bool(fill.value), bool(stroke.value)))
        return out


# -- PDFium, under the lock ---------------------------------------------------

def _char_rows(tp: pdfium.PdfTextPage, order: dict[int, int]
               ) -> tuple[list[tuple], dict[int, tuple]]:
    """The raw facts of every character, read under the lock: rows of (index,
    code, generated, loose box, origin x, y, run), the box as (left, bottom,
    right, top) in PDF space, and per run its font facts. A run is numbered
    by its text object's place in the content stream (`order`, Form XObjects
    depth first), so that sorting by run restores the order the page was
    written in: PDFium sorts the objects it finds on one line by where they
    stand."""
    count = raw.FPDFText_CountChars(tp)
    codes = _codes(tp, count)
    loose = raw.FS_RECTF()
    x, y = ctypes.c_double(), ctypes.c_double()
    keys: dict[int | None, int] = {}
    runs: dict[int, tuple] = {}
    rows = []
    for i in range(count):
        key = _text_object_address(tp.raw, i)
        if key not in keys:
            keys[key] = order.get(key, len(order) + len(keys))
            runs[keys[key]] = _font_facts(tp, i, key)
        has_loose = raw.FPDFText_GetLooseCharBox(tp, i, loose)
        raw.FPDFText_GetCharOrigin(tp, i, x, y)
        rows.append((
            i, codes[i], raw.FPDFText_IsGenerated(tp, i) == 1,
            (loose.left, loose.bottom, loose.right, loose.top) if has_loose else None,
            x.value, y.value, keys[key]))
    return rows, runs


def _codes(tp: pdfium.PdfTextPage, count: int) -> list[int]:
    """Every character's code point, in one call where the page has none
    beyond the BMP (one UTF-16 unit per character), else one by one. A
    line-end hyphen is `_HYPHEN_MARK` either way."""
    units = (ctypes.c_ushort * (count + 1))()
    written = raw.FPDFText_GetText(tp, 0, count, units) if count else 1
    if written == count + 1 and not any(0xD800 <= u < 0xE000 for u in units):
        return list(units[:count])
    codes = [raw.FPDFText_GetUnicode(tp, i) for i in range(count)]
    return [_HYPHEN_MARK if c == _LINE_END_HYPHEN else c for c in codes]


#: `FPDFText_GetTextObject` answering an address, not a pointer object: the
#: text object is only told apart from the next, and turning pypdfium2's
#: pointer into a number (`ctypes.cast`) was half the time of `chars()`.
_text_object_address = ctypes.CFUNCTYPE(
    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int)(
        ctypes.cast(raw.FPDFText_GetTextObject, ctypes.c_void_p).value)


def _font_facts(tp, i: int, obj) -> tuple:
    """(font name, size, descriptor flags, weight, baseline angle in
    degrees counter-clockwise, PDF space) of the text object character `i`
    belongs to: one font, one size and one matrix per object, so read once
    per object.

    Both come from the character's matrix (text matrix, horizontal scaling
    and every enclosing transform). The angle is that of its x axis, the
    baseline: `FPDFText_GetCharAngle` answers `atan2(c, a)`, which is the
    baseline turned the wrong way round, and the slant of an obliqued
    italic (a shear) where the baseline is level. The size is the one the
    glyphs are drawn at, MuPDF's (`fz_matrix_expansion` of the text
    rendering matrix): the `Tf` size PDFium answers times the matrix's
    expansion — a producer that sets `1 Tf` and scales the text matrix by 9
    draws 9 pt text."""
    name = ctypes.create_string_buffer(256)
    flags = ctypes.c_int()
    raw.FPDFText_GetFontInfo(tp, i, name, len(name), flags)
    m = raw.FS_MATRIX()
    if not (obj and raw.FPDFText_GetMatrix(tp, i, m)):
        m.a, m.b, m.c, m.d = 1.0, 0.0, 0.0, 1.0
    expansion = math.sqrt(abs(m.a * m.d - m.b * m.c)) or 1.0
    return (name.value.decode("utf-8", "replace"),
            round(raw.FPDFText_GetFontSize(tp, i) * expansion, 4), flags.value,
            max(raw.FPDFText_GetFontWeight(tp, i), 0),
            math.degrees(math.atan2(m.b, m.a)) % 360.0)


def _across(box: Box, angle: float) -> float:
    """How tall a box is across a baseline at `angle`: the size of a glyph
    whose font PDFium gives no size, read off its loose box (ascent to
    descent)."""
    rad = math.radians(angle)
    return round(abs(math.cos(rad)) * (box[3] - box[1])
                 + abs(math.sin(rad)) * (box[2] - box[0]), 4) or 1.0


def _base_font(font) -> str:
    if not font:
        return ""
    size = raw.FPDFFont_GetBaseFontName(font, None, 0)
    if not size:
        return ""
    name = ctypes.create_string_buffer(size)
    raw.FPDFFont_GetBaseFontName(font, name, size)
    return name.value.decode("utf-8", "replace")


def _bounds(obj) -> tuple[float, float, float, float] | None:
    l, b, r, t = (ctypes.c_float() for _ in range(4))
    if not raw.FPDFPageObj_GetBounds(obj, l, b, r, t):
        return None
    return (l.value, b.value, r.value, t.value)


def _matrix(obj) -> Matrix:
    m = raw.FS_MATRIX()
    if not raw.FPDFPageObj_GetMatrix(obj, m):
        return _IDENTITY
    return (m.a, m.b, m.c, m.d, m.e, m.f)


def _objects(page: pdfium.PdfPage, kinds: set[int], form=None,
             outer: Matrix = _IDENTITY, level: int = 0
             ) -> Iterator[tuple[object, Matrix]]:
    """The page objects of `kinds` in drawing order, descending into Form
    XObjects, each with the matrix from its container's space to the page's:
    PDFium measures an object inside a form in the form's space."""
    count = (raw.FPDFFormObj_CountObjects(form) if form
             else raw.FPDFPage_CountObjects(page))
    for i in range(max(count, 0)):
        obj = (raw.FPDFFormObj_GetObject(form, i) if form
               else raw.FPDFPage_GetObject(page, i))
        kind = raw.FPDFPageObj_GetType(obj)
        if kind in kinds:
            yield obj, outer
        if kind == raw.FPDF_PAGEOBJ_FORM and level < _FORM_DEPTH:
            yield from _objects(page, kinds, obj,
                                _concat(_matrix(obj), outer), level + 1)
