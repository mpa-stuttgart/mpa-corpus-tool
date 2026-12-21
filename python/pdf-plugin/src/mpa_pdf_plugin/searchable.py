"""Give a scan an integrated, invisible OCR text layer.

A reader searches and highlights over a PDF's own text layer. About 190 of the
holdings' reports carry one; the ~38 old scans do not — the bytes are images
and nothing in the viewer can find a word in them. This renders each page of
such a scan, has Tesseract recognise it (`ocr_seats.text_layer`, one page
each: the words alone, invisible) and lays those words over the ORIGINAL page
with pypdf. The result is the scan itself — every picture, font and
annotation as it was, drawn pixel for pixel the same, about the same size —
and searchable. Until 2026-12-16 each page was drawn again as a JPEG under
its words, three times the bytes of the scan (0.96 MB → 2.94 MB on a
sixteen-page one; 1.00 MB now); that remains only where pypdf cannot carry
the original.

What comes out is a RENDITION — the same file said again, in a form something
can use — handed to the host with `step.put_rendition(...)` and served by
`GET /api/content/{id}?rendition=searchable`. A file that already has a text
layer is left alone: it is searchable as it is.

**Which language** is decided from the scan itself, and that is the one thing
this does differently from the built-in step it replaces. That step read the
corpus's own text for the document and guessed from it — which could only work
after something else had already read the pages, and at ingest time, where it
ran, there was nothing there. So it fell back to its parameter, always. Here a
sample of pages is recognised with both language packs at once and the verdict
is taken from what comes back; the parameter is what remains when the sample is
too thin to say.

Runtime dependency: **Tesseract** must be installed in this plugin's
environment and its language data reachable (`TESSDATA_PREFIX`). That is a
capability this plugin REPORTS (`@plugin.readiness`) and the `searchable` node
NAMES (`requires="tesseract"`), so the host's scheduler holds the step back
with a reason instead of failing file by file. It used to be a probe in the
engine's scheduler — the host knowing what Tesseract is, for a binary only one
format's step ever needed.

Confidentiality: like every other path here, this stays local. Tesseract is a
process on this machine; no scan image goes anywhere.
"""
from __future__ import annotations

import io
import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator, NamedTuple

from pypdf import PageObject, PdfReader, PdfWriter
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject,
                           FloatObject, NameObject)

from mpa_pdf_plugin import engine, ocr_seats
from mpa_pdf_plugin.ocr_seats import resolve_tesseract
from mpa_pdf_plugin.pdf import OCR_THRESHOLD_CHARS, Page, is_scan

log = logging.getLogger(__name__)

#: Scans need more resolution than a text-layer render.
DPI = 200
#: Fallback language when the sample says nothing.
LANG = "deu"
#: How many pages are read for the language verdict. Enough to be sure, few
#: enough that the sample is a fraction of the run it precedes.
SAMPLE_PAGES = 3


# --- Where Tesseract runs ----------------------------------------------------
#
# Not in this process: every recognition is a `tesseract` process of its own,
# started by `ocr_seats` and nowhere else, so a crash in it costs that page and
# not the plugin. Its docstring has the history (a lock for Leptonica's process
# globals first, then a segfault that took every slice in flight, then the
# command line). Where the binary and its language data are is found there too
# (`resolve_tesseract`, `MPA_TESSERACT_DIR`).


def available() -> tuple[bool, str]:
    """Whether this process could OCR right now, and why not when it could not.
    The shape `@plugin.readiness` wants."""
    exe = resolve_tesseract()
    if exe is None:
        return False, ("tesseract not found (not on the PATH and not under "
                       + ", ".join(ocr_seats.BIN_DIRS)
                       + "); set MPA_TESSERACT_DIR")
    return True, exe


def needs_ocr(found: list[Page], threshold: int = OCR_THRESHOLD_CHARS) -> bool:
    """Does this file need a searchable variant made for it?

    Judged from the BYTES, so the answer holds for a file nothing has recorded
    anything about yet — which is when this step runs."""
    return is_scan(found, threshold)


# --- OCR language ------------------------------------------------------------
#
# German and English word lists: corpus vocabulary, not code, which is why they
# are the one German thing in this file.
_DE_WORDS = frozenset(
    "der die und das ist nicht mit für von den dem ein eine werden wurde auch bei "
    "sich aus zur zum als nach über oder sind wird bis unter durch prüfung probe "
    "werkstoff bericht ergebnis nach gemäß".split())
_EN_WORDS = frozenset(
    "the and of to is in that for was with are this on by from which test sample "
    "material results report according were been their have not but all such "
    "specimen".split())


def detect_lang(text: str) -> str | None:
    """Coarse deu/eng verdict from recognised text. None when there is too
    little of it to be worth believing."""
    words = re.findall(r"[a-zäöüß]+", text.lower())
    if len(words) < 20:
        return None
    de = sum(1 for w in words if w in _DE_WORDS)
    en = sum(1 for w in words if w in _EN_WORDS)
    if any(c in text for c in "äöüß"):
        de += 3   # umlauts/ß are a strong German signal
    if de == 0 and en == 0:
        return None
    return "deu" if de >= en else "eng"


def sample_lang(data: engine.Source, fallback: str = LANG,
                sample: int = SAMPLE_PAGES) -> str:
    """Which language pack to run the whole document with.

    A few pages are recognised with `deu+eng` — Tesseract takes both at once —
    and the verdict is read off what comes back. Both packs on the whole
    document would be the lazier answer and a slightly worse one: a recogniser
    told to expect two languages hedges on every word, and these are scans of
    typewritten reports where the hedge shows.
    """
    if resolve_tesseract() is None:
        return fallback
    try:
        seen = ocr_seats.sample_texts(data, sample, "deu+eng")
    except ocr_seats.OcrFailed:      # a sample is not the work
        seen = []
    return detect_lang(" ".join(seen)) or fallback


#: Bytes of originals this process puts copies together of at once, in MiB
#: (`MPA_PDF_OVERLAY_MB`). pypdf holds a copy's every object, the scan's
#: pictures among them, until it is written: about the original's size, 2.1 GB
#: for a 2 GB scan. Recognising the pages before needs none of it, so only the
#: putting together waits. A file larger than the budget is put together alone.
OVERLAY_BUDGET = max(1, int(os.environ.get("MPA_PDF_OVERLAY_MB") or 4096)) * 1024 * 1024

#: How often a copy waiting for the budget says so, in seconds: the host's
#: deadline is for silence, and a thread waiting here computes nothing.
_OVERLAY_WAIT_NOTE_S = 15

_overlay_room = threading.Condition()
_overlaying = 0                 # bytes of originals being put together


@contextmanager
def overlay_budget(nbytes: int,
                   on_wait: Callable[[int], None] | None = None) -> Iterator[None]:
    """Hold `nbytes` of `OVERLAY_BUDGET` for the duration; `on_wait` hears
    how many seconds a wait has lasted, every `_OVERLAY_WAIT_NOTE_S`."""
    global _overlaying
    want = min(max(1, nbytes), OVERLAY_BUDGET)
    began = noted = time.monotonic()
    with _overlay_room:
        while _overlaying + want > OVERLAY_BUDGET:
            _overlay_room.wait(_OVERLAY_WAIT_NOTE_S)
            now = time.monotonic()
            if on_wait is not None and now - noted >= _OVERLAY_WAIT_NOTE_S:
                noted = now
                on_wait(int(now - began))
        _overlaying += want
    try:
        yield
    finally:
        with _overlay_room:
            _overlaying -= want
            _overlay_room.notify_all()


def build(data: engine.Source, lang: str = LANG, dpi: int = DPI,
          on_page: Callable[[int, int], None] | None = None,
          into: str | None = None,
          on_wait: Callable[[int], None] | None = None) -> bytes | str:
    """The scan itself with an invisible Tesseract text layer laid over each
    page: same pages, same pictures, same bytes underneath, now searchable.
    Raises if Tesseract is unavailable.

    `on_page` is called after each page, with how many are done and how many
    there are. This is the longest single thing anything in this plugin does —
    one item, one file, two hundred pages through Tesseract one after another — so
    it is also the one place where the host's silence budget would otherwise
    run out on work that is going perfectly well. A page is the honest unit to
    report: it is what the loop below actually finishes.

    Where pypdf cannot carry the original (damaged past what it repairs, a
    cipher it does not have), the copy is drawn again instead (`_redrawn`):
    each page as a picture under its words, as every copy was made until
    2026-12-16.

    `data` may be the path of the scan, and `into` a path to write the copy
    to — then the copy is answered as that path and goes from disk to the
    host (`Step.put_rendition` takes a path). While pypdf puts it together it
    holds about the original's size; that part holds a share of
    `OVERLAY_BUDGET`, and `on_wait` hears about a wait for it."""
    ok, why = available()
    if not ok:
        raise RuntimeError(why)
    layers = _recognised(data, lang, dpi, on_page)
    # How the copy was made, in the copy. A page step reads its scan's words
    # out of this file when it has one (`pdf:blocks_ocr`), and may only do so
    # when the copy was recognised the way it would recognise the page itself
    # — or the same page would read differently depending on which step
    # happened to run first.
    mark = made_mark(dpi, lang)
    size = (os.path.getsize(data) if isinstance(data, (str, os.PathLike))
            else len(data))
    with overlay_budget(size, on_wait):
        try:
            return _overlaid(data, layers, mark, into)
        except Exception as exc:  # noqa: BLE001 -- whatever pypdf cannot do
            log.warning("searchable copy: the words cannot be laid over the "
                        "original (%s: %s); its pages are drawn again under "
                        "them", type(exc).__name__, exc)
            return _redrawn(data, layers, dpi, mark, into)


class Layer(NamedTuple):
    """What Tesseract made of one page: its text layer (`ocr_seats.text_layer`),
    or None for a page it could not read, and how wide the page is as shown,
    in points — the measure the layer is stretched to."""
    words: bytes | None
    width: float


def _recognised(data: engine.Source, lang: str, dpi: int,
                on_page: Callable[[int, int], None] | None) -> list[Layer]:
    """Every page rendered and recognised, in order. All of them unread is a
    failure; some of them is a copy with pages that read as no words."""
    layers: list[Layer] = []
    with engine.open(data) as src:
        total = src.page_count
        for done, page in enumerate(src.pages(), start=1):
            with page.render(dpi) as raster:
                layers.append(_layer(raster, page.width, lang, done, total))
            if on_page is not None:
                on_page(done, total)
    if layers and all(layer.words is None for layer in layers):
        raise ocr_seats.OcrFailed(f"no page of {total} could be recognised")
    return layers


def _layer(raster: engine.Raster, width: float, lang: str, done: int,
           total: int) -> Layer:
    """One page's words. A page Tesseract cannot read — too small to send, or
    it crashed on it twice — stays as it is, without words: the copy is still
    the whole document, and the page reads as no words, which is what
    `pdf:blocks_ocr` then says of it."""
    try:
        if ocr_seats.too_small(raster):
            raise ocr_seats.OcrFailed("page too small to recognise")
        return Layer(ocr_seats.text_layer(raster, lang), width)
    except ocr_seats.OcrFailed as exc:
        log.warning("searchable copy: page %d of %d left unread: %s",
                    done, total, exc)
        return Layer(None, width)


# --- The words over the original ----------------------------------------------
#
# The copy is the original file, cloned object for object (pictures, fonts,
# annotations, outline untouched), with one Form XObject added to each page
# that was read: Tesseract's text layer, under a `/Matrix` that lays it onto
# the page. The page's own content is not parsed or rewritten — it is wrapped
# in `q`/`Q` by two small streams of its content array, so a transformation
# it leaves behind cannot move the words, and the form brings its own
# resources, so its font cannot clash with a font of the page.
#
# Text already on the page (a stamp, a typed header on a scan `needs_ocr`
# judged one) stays where it is; the recognised words lie over it. They are
# told apart by their font: every recognised word is in `GlyphLessFont`.

#: The name the text layer is drawn under, numbered past any the page has.
FORM_NAME = "MpaOcr"


def _overlaid(data: engine.Source, layers: list[Layer], mark: str,
              into: str | None = None) -> bytes | str:
    """The original with each read page's words laid over it."""
    with engine.stream(data) as source:
        reader = PdfReader(source)
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("encrypted with a password")
        out = PdfWriter(clone_from=reader)
        if len(out.pages) != len(layers):
            raise ValueError(f"pypdf reads {len(out.pages)} pages, "
                             f"PDFium {len(layers)}")
        for page, layer in zip(out.pages, layers):
            if layer.words is not None:
                _lay_over(out, page, layer)
        out.add_metadata({"/Keywords": mark})
        made = _written(out, into)
    _same_pages(data, made)
    return made


def _lay_over(out: PdfWriter, page: PageObject, layer: Layer) -> None:
    """One page's text layer drawn as a form over the page's own content."""
    words = PdfReader(io.BytesIO(layer.words)).pages[0]
    wide, tall = (float(v) for v in words.mediabox.upper_right)
    # The layer is the rendered page, whole pixels: up to one wider than the
    # page. Stretched to the page's width — as `layout.read_scan_page` scales
    # a page it recognises itself, so both read a word at the same place.
    scale = layer.width / wide
    form = DecodedStreamObject()
    form.set_data(words.get_contents().get_data())
    form = form.flate_encode()
    form.update({
        NameObject("/Type"): NameObject("/XObject"),
        NameObject("/Subtype"): NameObject("/Form"),
        NameObject("/BBox"): _numbers((0, 0, wide, tall)),
        NameObject("/Matrix"): _numbers(onto_page(
            _visible(page), page.rotation % 360, scale, tall * scale)),
        NameObject("/Resources"): words["/Resources"].clone(out),
    })
    name = _draw_form(out, page, out._add_object(form))  # noqa: SLF001
    contents = _content_refs(page)
    page[NameObject("/Contents")] = ArrayObject([
        out._add_object(_stream(b"q\n")),                   # noqa: SLF001
        *contents,
        out._add_object(_stream(f"\nQ q {name} Do Q\n".encode())),  # noqa: SLF001
    ])


def onto_page(visible: tuple[float, float, float, float], rotation: int,
              scale: float, tall: float) -> tuple[float, ...]:
    """The matrix that lays a text layer onto a page's user space.

    The layer is the page as SHOWN (rendered: crop box cut to the media box,
    `/Rotate` applied), in points of the rendered pixels with its origin at
    the bottom left; `scale` turns its points into the page's (the page's
    width over the layer's: just under 1, the render rounds up to whole
    pixels), `tall` is its height in the page's points. The page's user space is neither cut nor turned: `visible`
    is the box in it (x0, y0, x1, y1, y up) and `rotation` how the viewer
    turns it, clockwise. A point (u, v) of the layer is (u·s, tall − v·s)
    on the page as shown, top-left origin, and that is turned back by the
    inverse of the turn the viewer makes (`engine._shown_matrix`)."""
    x0, y0, x1, y1 = visible
    s = scale
    return {0: (s, 0.0, 0.0, s, x0, y1 - tall),
            90: (0.0, s, -s, 0.0, x0 + tall, y0),
            180: (-s, 0.0, 0.0, -s, x1, y0 + tall),
            270: (0.0, -s, s, 0.0, x1 - tall, y1)}[rotation]


def _visible(page: PageObject) -> tuple[float, float, float, float]:
    """The crop box cut to the media box, in user space, y up — what PDFium
    renders (`engine.Page`)."""
    def box(rect) -> tuple[float, float, float, float]:
        a, b, c, d = (float(v) for v in rect)
        return min(a, c), min(b, d), max(a, c), max(b, d)
    media, crop = box(page.mediabox), box(page.cropbox)
    return (max(media[0], crop[0]), max(media[1], crop[1]),
            min(media[2], crop[2]), min(media[3], crop[3]))


def _draw_form(out: PdfWriter, page: PageObject, form) -> str:
    """Name the form in the page's resources, which become the page's own: a
    resource dictionary shared with other pages (a scanner's habit) must not
    learn this page's words."""
    shared = page.get("/Resources")
    own = DictionaryObject(shared.get_object() if shared is not None else {})
    xobjects = DictionaryObject(own.get("/XObject", DictionaryObject())
                                .get_object())
    name, n = f"/{FORM_NAME}", 0
    while name in xobjects:
        n += 1
        name = f"/{FORM_NAME}{n}"
    xobjects[NameObject(name)] = form
    own[NameObject("/XObject")] = xobjects
    page[NameObject("/Resources")] = own
    return name


def _content_refs(page: PageObject) -> list:
    """The page's content streams as references, as they are (none for an
    empty page)."""
    contents = page.raw_get("/Contents") if "/Contents" in page else None
    if contents is None:
        return []
    resolved = contents.get_object()
    if isinstance(resolved, ArrayObject):
        return list(resolved)
    return [contents]


def _stream(data: bytes) -> DecodedStreamObject:
    stream = DecodedStreamObject()
    stream.set_data(data)
    return stream


def _numbers(values) -> ArrayObject:
    return ArrayObject(FloatObject(round(v, 6)) for v in values)


def _same_pages(original: engine.Source, copy: engine.Source) -> None:
    """The copy opens where the original did, with the same pages: what pypdf
    wrote is checked by the engine that reads it."""
    with engine.open(original) as a, engine.open(copy) as b:
        if a.page_count != b.page_count:
            raise ValueError(f"the copy has {b.page_count} pages, "
                             f"the original {a.page_count}")
        for p, q in zip(a.pages(), b.pages()):
            if (p.rotation, round(p.width, 2), round(p.height, 2)) != \
                    (q.rotation, round(q.width, 2), round(q.height, 2)):
                raise ValueError(f"page {p.number} changed its shape")


def _written(out: PdfWriter, into: str | None = None) -> bytes | str:
    """The copy's bytes, or the path `into` it was written to."""
    # Every page brings its own copy of Tesseract's invisible font.
    out.compress_identical_objects(remove_duplicates=True,
                                   remove_unreferenced=True)
    if into is not None:
        with open(into, "wb") as handle:
            out.write(handle)
        return into
    buffer = io.BytesIO()
    out.write(buffer)
    return buffer.getvalue()


# --- The pages drawn again ----------------------------------------------------

def _redrawn(data: engine.Source, layers: list[Layer], dpi: int, mark: str,
             into: str | None = None) -> bytes | str:
    """The copy as it was made before the words were laid over the original:
    each page rendered again into a picture (`ocr_seats.image_page`), its
    words over it, the pages put together anew. Three times the bytes of the
    scan and its pictures at `JPEG_QUALITY`, but a copy where the original
    cannot carry one."""
    out = PdfWriter()
    with engine.open(data) as src:
        for page, layer in zip(src.pages(), layers):
            with page.render(dpi) as raster:
                picture = ocr_seats.image_page(raster)
            made = (picture if layer.words is None
                    else ocr_seats.under(picture, layer.words))
            out.append(PdfReader(io.BytesIO(made)))
    out.add_metadata({"/Keywords": mark})
    return _written(out, into)


#: The `keywords` entry of a copy this module made: `mpa-searchable dpi=200
#: lang=deu ocr=tesseract-cli`. In the PDF's own metadata because the copy
#: travels as bytes and nothing else about how it was made travels with it.
MARK = "mpa-searchable"
#: How the words were recognised. A copy without it was made by MuPDF's
#: linked-in Tesseract, from the colour page, with other settings: its words
#: are not the words this plugin would recognise on the page now.
OCR = "tesseract-cli"


def made_mark(dpi: int, lang: str) -> str:
    return f"{MARK} dpi={int(dpi)} lang={lang} ocr={OCR}"


def made_with(data: engine.Source) -> tuple[int, str] | None:
    """(dpi, lang) a searchable copy was recognised with, or None for a file
    that does not say so the way this module says it now — a copy made before
    it said, one made by the MuPDF path before the command line (no `ocr`), or
    any other PDF."""
    try:
        with engine.open(data) as doc:
            words = (doc.metadata().get("keywords") or "").split()
    except engine.PdfError:      # not a PDF is not a copy
        return None
    if not words or words[0] != MARK:
        return None
    facts = dict(w.split("=", 1) for w in words[1:] if "=" in w)
    if facts.get("ocr") != OCR:
        return None
    try:
        return int(facts["dpi"]), str(facts["lang"])
    except (KeyError, ValueError):
        return None


__all__ = ["DPI", "FORM_NAME", "LANG", "Layer", "MARK", "OCR", "OVERLAY_BUDGET",
           "available", "overlay_budget",
           "build", "detect_lang", "made_mark", "made_with", "needs_ocr",
           "onto_page",
           "resolve_tesseract", "sample_lang"]
