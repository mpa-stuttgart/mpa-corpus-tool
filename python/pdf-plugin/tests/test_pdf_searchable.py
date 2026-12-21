"""The searchable copy of a scan, and what the plugin decides for itself.

This step used to be the engine's (`ocr.tesseract`). Moving it needed two
things the contract did not have: a way for a node to say what has to be
INSTALLED where it runs (`requires`), and — less obviously — a way to decide
the OCR language without asking the corpus. The engine asked the corpus, from a
step that runs at ingest, when the corpus has nothing to say about the file
yet; so it always fell back to its parameter. Deciding it from the scan is both
possible here and better.

The recognition itself is only exercised where Tesseract is actually installed:
what is under test is the plugin's judgement, not Debian's package list.
"""
from __future__ import annotations

import atexit
import io
import os
import tempfile

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError
from pypdf.generic import NameObject, RectangleObject
from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.pdfgen import canvas

from mpa_pdf_plugin import engine, ocr_seats, pdf, plugin, searchable


def make_pdf(pages: list[str]) -> bytes:
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(595, 842))
    for text in pages:
        if text:
            cv.setFont("Helvetica", 11)
            cv.drawString(72, 122, text)
        cv.showPage()
    cv.save()
    return out.getvalue()


def make_scan(pages: list[str]) -> bytes:
    """A PDF whose pages are IMAGES — no text layer, which is the whole case.
    Drawn from a real PDF rather than from a synthetic bitmap, so what
    Tesseract is asked to read is typeset text."""
    with engine.open(make_pdf(pages)) as doc:
        images = [page.render(150).image() for page in doc.pages()]
    out = io.BytesIO()
    images[0].save(out, "PDF", resolution=150.0, save_all=True,
                   append_images=images[1:])
    return out.getvalue()



def on_disk(data: bytes) -> str:
    """`data` in a file of its own, as `Step.fetch_path` hands it over."""
    handle, path = tempfile.mkstemp(suffix=".pdf")
    with os.fdopen(handle, "wb") as out:
        out.write(data)
    atexit.register(os.unlink, path)
    return path

class Step:
    """What the host hands a handler. `fetch` is the only way a node may reach
    bytes; here it serves them from memory, because what is under test is the
    handler and not the wire."""

    def __init__(self, data: bytes, **params):
        self.data = data
        self.params = params
        self.kind = self.step_key = self.input_type = self.output_type = ""
        self.put: list[tuple] = []

    def fetch(self, item, timeout: int = 60) -> bytes:
        assert item.get("content_url"), "a node must ask for a content_url"
        return self.data

    def fetch_path(self, item, timeout: int = 60) -> str:
        """`fetch` on disk, as the SDK hands a large file over."""
        return on_disk(self.fetch(item, timeout))

    def put_rendition(self, item, kind, data, media_type="", timeout=120):
        if not isinstance(data, bytes):     # a path, read before it goes
            with open(data, "rb") as made:
                data = made.read()
        self.put.append((kind, data, media_type))
        from mpa_plugin_sdk import Rendition
        return Rendition(kind=kind, blob_ref=f"_x/{kind}",
                         media_type=media_type)


ITEM = {"id": 7, "type": "mpa/file", "file_id": 7, "file_version": 1,
        "content_url": "/api/content/7?version=1"}


def run(kind: str, data: bytes, **params):
    handler = plugin._handlers[kind]              # noqa: SLF001 -- its own test
    return handler(Step(data, **params), ITEM)


# --- the judgement ------------------------------------------------------------

#: Long enough to be over the default threshold, which is what a real report is.
REPORT = ("Zugversuch an Probe A nach DIN EN ISO 6892-1, Ergebnis in Tabelle 3 "
          "des Berichts, Werkstoff S355J2 im Anlieferungszustand.")


def test_a_report_with_a_text_layer_is_left_alone():
    """Rasterising a digital PDF throws away its vector text and makes the file
    bigger. `skipped` and not a silent success: a graph that sends every file
    here should be able to see how few of them needed it."""
    out = run("searchable", make_pdf([REPORT]))
    assert out.outcome == "skipped"
    assert out.rendition is None
    assert out.detail["reason"] == "has text layer"


def test_the_threshold_is_a_parameter_and_it_moves_the_answer():
    """Above it a file carries its own text and is finished; below it, it is a
    scan. The engine asked the same question of a column it had measured at
    import — the engine knowing what a scan is, for a format it may no longer
    open."""
    found = pdf.pages(make_pdf([REPORT]))
    assert searchable.needs_ocr(found, threshold=500)
    assert not searchable.needs_ocr(found, threshold=10)
    assert run("searchable", make_pdf([REPORT]),
               min_avg_chars=10).outcome == "skipped"


def test_the_language_is_read_off_recognised_text():
    assert searchable.detect_lang(
        "Die Prüfung der Probe wurde nach der Norm durchgeführt und das "
        "Ergebnis ist in der Tabelle mit den Werten für den Werkstoff "
        "aufgeführt worden") == "deu"
    assert searchable.detect_lang(
        "The test of the sample was carried out according to the standard and "
        "the results are given in the table with the values for this material "
        "in that report") == "eng"


def test_too_little_text_is_no_verdict_at_all():
    """Twenty words is the floor. Below it the fallback stands, which is the
    step's parameter — the one thing about this the operator can set."""
    assert searchable.detect_lang("Probe A") is None
    assert searchable.detect_lang("") is None


# --- what it needs ------------------------------------------------------------

def test_the_node_says_it_needs_tesseract_and_says_which_form_it_makes():
    entry = next(n for n in plugin.manifest()["analysis"]["nodes"]
                 if n["kind"] == "searchable")
    assert entry["requires"] == "tesseract"
    assert entry["renditions"] == ["searchable"]
    assert entry["input_type"] == "mpa/file"


def test_the_plugin_reports_on_the_binary_it_needs():
    """The other half. Reporting without a node naming it is a red line on a
    status page; naming it without a report is a step nothing can hold back."""
    reported = {c["id"] for c in plugin.ready()["capabilities"]}
    assert "tesseract" in reported
    assert "decode" in reported


# --- the recognition, where the binary is there -------------------------------

@pytest.mark.skipif(searchable.resolve_tesseract() is None,
                    reason="tesseract is not installed here")
def test_a_scan_comes_back_as_a_pdf_with_a_text_layer():
    scan = make_scan(["Zugversuch an Probe A", "Zweite Seite"])
    assert searchable.needs_ocr(pdf.pages(scan))
    out = searchable.build(scan, "deu", dpi=100)
    with engine.open(out) as doc, engine.open(scan) as src:
        assert doc.page_count == 2
        assert "Zugversuch" in doc.page(0).text()      # invisible, but there
        assert doc.page(1).rect == pytest.approx(src.page(1).rect, abs=0.5)
    assert searchable.made_with(out) == (100, "deu")


def test_a_page_tesseract_cannot_read_stays_as_it_was(monkeypatch):
    """The copy is still the whole document; the page reads as no words."""
    def text_layer(raster, lang):
        raise ocr_seats.OcrCrashed(-11)
    monkeypatch.setattr(searchable, "available", lambda: (True, "tesseract"))
    monkeypatch.setattr(ocr_seats, "text_layer", text_layer)
    scan = make_scan(["Zugversuch an Probe A", "Zweite Seite"])
    with pytest.raises(ocr_seats.OcrFailed, match="no page of 2"):
        searchable.build(scan, "deu", dpi=100)

    failures = iter([ocr_seats.OcrTimedOut(300), None])

    def first_fails(raster, lang):
        failure = next(failures)
        if failure is not None:
            raise failure
        return fake_layer(raster, lang)
    monkeypatch.setattr(ocr_seats, "text_layer", first_fails)
    copy = searchable.build(scan, "deu", dpi=100)
    with engine.open(copy) as doc:
        assert doc.page_count == 2
        assert [len(p.images()) for p in doc.pages()] == [1, 1]
        assert _layer_chars(doc.page(0)) == []
        assert "".join(c.text for c in _layer_chars(doc.page(1))) == "MPAOCR"
    assert _image_streams(copy) == _image_streams(scan)


# --- the words over the original ----------------------------------------------
#
# The layer here is not Tesseract's: a page of the rendered size with one word
# in Courier, invisible, at a known place — so where it lands on the copy can
# be checked to the point, on every kind of page, without the binary. The
# originals are typeset in Helvetica under the same resource name (`/F1`),
# so a clash of the two would show as the wrong font.

#: Where the layer's word starts, in its own points (origin bottom left).
AT = (40.0, 60.0)


def fake_layer(raster, lang) -> bytes:
    """A text-only page like Tesseract's: pixels / dpi × 72 points, one
    invisible word."""
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(raster.width * 72 / raster.dpi,
                                      raster.height * 72 / raster.dpi))
    text = cv.beginText(*AT)
    text.setFont("Courier", 14)
    text.setTextRenderMode(3)
    text.textOut("MPAOCR")
    cv.drawText(text)
    cv.save()
    return out.getvalue()


def _layer_chars(page) -> list:
    return [c for c in page.chars() if not c.generated and "Courier" in c.font]


def _own_chars(page) -> list:
    return [c for c in page.chars()
            if not c.generated and "Helvetica" in c.font]


def _image_streams(data: bytes) -> list[bytes]:
    """The raw bytes of every image of every page, as stored."""
    found = []
    for page in PdfReader(io.BytesIO(data)).pages:
        xobjects = page["/Resources"].get("/XObject") or {}
        for ref in xobjects.values():
            obj = ref.get_object()
            if obj.get("/Subtype") == "/Image":
                found.append(obj._data)              # noqa: SLF001 -- raw
    return found


def boxed(pages: list[dict]) -> bytes:
    """A typeset page per entry, then its boxes and turn set: `rotate`,
    `media` (the media box, the drawing moved with its origin) and `crop`.
    With `upright` the line is typeset against the turn, so it reads level
    on the page as shown — a scan stored on its side."""
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(595, 842))
    for spec in pages:
        x0, y0 = (spec.get("media") or (0, 0))[:2]
        cv.translate(x0, y0)
        cv.setFont("Helvetica", 18)
        if spec.get("upright"):
            cv.translate(297, 500)
            cv.rotate(spec.get("rotate", 0))
            cv.drawString(-80, 0, "Zugversuch Probe A")
        else:
            cv.drawString(120, 500, "Zugversuch Probe A")
        cv.showPage()
    cv.save()
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(out.getvalue())))
    for page, spec in zip(writer.pages, pages):
        if spec.get("media"):
            page.mediabox = RectangleObject(spec["media"])
            page.cropbox = RectangleObject(spec["media"])
        if spec.get("crop"):
            page.cropbox = RectangleObject(spec["crop"])
        if spec.get("rotate"):
            page.rotation = spec["rotate"]
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


SHAPES = [{}, {"rotate": 90}, {"rotate": 180}, {"rotate": 270},
          {"crop": (60, 300, 540, 760)},
          {"media": (100, 200, 695, 1042)},
          {"media": (-50, -80, 545, 762), "crop": (0, 300, 500, 700),
           "rotate": 90}]


@pytest.fixture
def faked(monkeypatch):
    monkeypatch.setattr(searchable, "available", lambda: (True, "tesseract"))
    monkeypatch.setattr(ocr_seats, "text_layer", fake_layer)


@pytest.mark.parametrize("shape", SHAPES, ids=lambda s: repr(s) or "plain")
def test_the_words_lie_where_the_rendered_page_showed_them(faked, shape):
    """The layer is the page AS SHOWN — cut to its crop box, turned by its
    `/Rotate` — and the page's user space is neither: whatever the boxes and
    the turn, a word of the layer is read back from the copy at the place
    of the rendered page it was recognised on."""
    original = boxed([shape])
    copy = searchable.build(original, "deu", dpi=100)
    with engine.open(original) as src:
        raster = src.page(0).render(100)
        theirs = _own_chars(src.page(0))
    with engine.open(fake_layer(raster, "deu")) as layer:
        wanted = _layer_chars(layer.page(0))
    with engine.open(copy) as doc:
        page = doc.page(0)
        got = _layer_chars(page)
        assert "".join(c.text for c in got) == "MPAOCR"
        # Letter by letter, so also left to right as the layer runs.
        for a, b in zip(got, wanted):
            assert a.bbox == pytest.approx(b.bbox, abs=1.0)
        # The page's own words where they were, in their own font.
        assert [(c.text, c.bbox) for c in _own_chars(page)] == \
            [(c.text, c.bbox) for c in theirs]


def test_the_copy_draws_exactly_as_the_original(faked):
    """The words are invisible, and nothing of the page is touched: every
    pixel the same, every picture the same bytes."""
    scan = make_scan(["Zugversuch an Probe A", "Zweite Seite"])
    for original in (scan, boxed(SHAPES)):
        copy = searchable.build(original, "deu", dpi=100)
        with engine.open(original) as a, engine.open(copy) as b:
            assert a.page_count == b.page_count
            for p, q in zip(a.pages(), b.pages()):
                assert (q.rotation, q.rect) == (p.rotation, p.rect)
                assert q.render(50).samples == p.render(50).samples
        assert _image_streams(copy) == _image_streams(original)
    assert searchable.made_with(copy) == (100, "deu")


def test_a_shared_resource_dictionary_does_not_share_the_words(monkeypatch):
    """A scanner often gives every page one resource dictionary. Each page
    names its own words there, so the dictionary is made the page's own
    first — or every page would draw the last page's layer."""
    monkeypatch.setattr(searchable, "available", lambda: (True, "tesseract"))
    pages = iter(range(1, 10))

    def numbered(raster, lang):
        n = next(pages)
        out = io.BytesIO()
        cv = canvas.Canvas(out, pagesize=(raster.width * 72 / raster.dpi,
                                          raster.height * 72 / raster.dpi))
        text = cv.beginText(*AT)
        text.setFont("Courier", 14)
        text.setTextRenderMode(3)
        text.textOut(f"SEITE{n}")
        cv.drawText(text)
        cv.save()
        return out.getvalue()
    monkeypatch.setattr(ocr_seats, "text_layer", numbered)
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(boxed([{}, {}, {}]))))
    shared = writer._add_object(                          # noqa: SLF001
        writer.pages[0]["/Resources"].get_object())
    for page in writer.pages:
        page[NameObject("/Resources")] = shared
    buffer = io.BytesIO()
    writer.write(buffer)
    with engine.open(searchable.build(buffer.getvalue(), "deu", 100)) as doc:
        assert ["".join(c.text for c in _layer_chars(p)) for p in doc.pages()] \
            == ["SEITE1", "SEITE2", "SEITE3"]


def test_an_original_locked_only_for_its_owner_gives_an_open_copy(faked):
    """PDFium opens a file that is encrypted without a user password, so the
    scan is recognised; the copy is written without the cipher — a copy that
    asks for a password is one the reader cannot search."""
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(595, 842), encrypt=StandardEncryption(
        "", ownerPassword="owner", canCopy=0))
    cv.setFont("Helvetica", 18)
    cv.drawString(120, 500, "Zugversuch Probe A")
    cv.save()
    locked = out.getvalue()
    assert PdfReader(io.BytesIO(locked)).is_encrypted
    copy = searchable.build(locked, "deu", dpi=100)
    assert not PdfReader(io.BytesIO(copy)).is_encrypted
    with engine.open(copy) as doc:
        assert "".join(c.text for c in _layer_chars(doc.page(0))) == "MPAOCR"


def test_where_the_original_cannot_carry_the_words_the_pages_are_drawn(
        faked, monkeypatch, caplog):
    """pypdf may not take a file PDFium renders (a damaged one). Then the
    copy is made the way it was before: every page drawn again under its
    words, at the recognised size."""
    def refuses(*args, **kwargs):
        raise PdfReadError("startxref not found")
    monkeypatch.setattr(searchable, "_overlaid", refuses)
    scan = make_scan(["Zugversuch an Probe A", "Zweite Seite"])
    copy = searchable.build(scan, "deu", dpi=100)
    assert "drawn again" in caplog.text
    with engine.open(copy) as doc:
        assert doc.page_count == 2
        assert "".join(c.text for c in _layer_chars(doc.page(1))) == "MPAOCR"
    assert _image_streams(copy) != _image_streams(scan)
    assert searchable.made_with(copy) == (100, "deu")


def test_the_matrix_turns_the_shown_page_back():
    """The four turns, at a box away from the origin: the layer's corners
    (bottom left and top right as Tesseract writes them) land on the corners
    of the visible box that the viewer shows at those places."""
    visible = (10.0, 20.0, 110.0, 220.0)             # 100 wide, 200 tall

    def lay(rotation, u, v):
        a, b, c, d, e, f = searchable.onto_page(
            visible, rotation, 1.0, 100.0 if rotation in (90, 270) else 200.0)
        return (a * u + c * v + e, b * u + d * v + f)
    # Shown bottom left / top right, in user space, per turn.
    assert lay(0, 0, 0) == (10, 20) and lay(0, 100, 200) == (110, 220)
    assert lay(90, 0, 0) == (110, 20) and lay(90, 200, 100) == (10, 220)
    assert lay(180, 0, 0) == (110, 220) and lay(180, 100, 200) == (10, 20)
    assert lay(270, 0, 0) == (10, 220) and lay(270, 200, 100) == (110, 20)


@pytest.mark.skipif(searchable.resolve_tesseract() is None,
                    reason="tesseract is not installed here")
@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_tesseract_s_words_lie_over_the_page_s_own(rotate):
    """With the real recogniser on a typeset page stored on its side: the
    recognised word is read back from the copy over the typeset one, and the
    typeset text stays beside it."""
    original = boxed([{"rotate": rotate, "crop": (40, 300, 560, 800),
                       "upright": True}])
    copy = searchable.build(original, "deu", dpi=150)
    with engine.open(copy) as doc:
        page = doc.page(0)
        ours = [c for c in page.chars()
                if not c.generated and c.font == "GlyphLessFont"]
        theirs = _own_chars(page)
    assert "Zugversuch" in "".join(c.text for c in ours)

    def span(chars, word):
        text = "".join(c.text for c in chars)
        hit = chars[text.index(word):text.index(word) + len(word)]
        return (min(c.bbox[0] for c in hit), min(c.bbox[1] for c in hit),
                max(c.bbox[2] for c in hit), max(c.bbox[3] for c in hit))
    assert span(ours, "Zugversuch") == pytest.approx(
        span(theirs, "Zugversuch"), abs=6.0)


def _marked(keywords: str) -> bytes:
    out = PdfWriter()
    out.add_blank_page(100, 100)
    out.add_metadata({"/Keywords": keywords})
    buffer = io.BytesIO()
    out.write(buffer)
    return buffer.getvalue()


def test_a_copy_made_before_the_command_line_is_not_taken_for_one():
    """MuPDF's linked-in Tesseract recognised the colour page with settings
    of its own: a copy it made says `dpi` and `lang` and nothing about the
    recogniser, and is not one this plugin would make of the page now."""
    assert searchable.made_with(_marked("mpa-searchable dpi=200 lang=deu")) \
        is None
    assert searchable.made_with(_marked(searchable.made_mark(200, "deu"))) \
        == (200, "deu")
    assert searchable.made_mark(200, "deu") == \
        "mpa-searchable dpi=200 lang=deu ocr=tesseract-cli"
    assert searchable.made_with(_marked("something else")) is None
    assert searchable.made_with(b"not a pdf") is None
