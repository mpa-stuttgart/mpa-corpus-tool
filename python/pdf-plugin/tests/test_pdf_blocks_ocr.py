"""A scanned page read by Tesseract alone, and when it should be read again.

`pdf:blocks_vlm` reads every page without a usable text layer through a model.
Most scanned pages do not need one: a typed report recognises cleanly in a
second of CPU. This step is that reading, and its `weak` port is the question
the graph asks next — a table Tesseract cannot give cells for, a photograph it
read as fragments.

Its words come from one of two places, and the two must be one reading: the
file's searchable copy (the reader's text layer) where there is one, or the
same recognition made here. What is under test is that which of them answered
does not change what a page says.
"""
from __future__ import annotations

import atexit
import io
import os
import tempfile

import pytest
from PIL import Image
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas

from mpa_pdf_plugin import engine, layout, ocr_seats, plugin, searchable

HAS_TESSERACT = searchable.resolve_tesseract() is not None
needs_tesseract = pytest.mark.skipif(not HAS_TESSERACT,
                                     reason="tesseract is not installed here")

PROSE = ("Der Zugversuch an der Probe wurde nach der Norm durchgeführt. Die "
         "Ergebnisse stehen in der Tabelle des Berichts und gelten für den "
         "Werkstoff im Anlieferungszustand, geprüft bei Raumtemperatur.")


def make_scan(pages: list[str], dpi: int = 200) -> bytes:
    """Pages that are IMAGES of typeset text — no text layer at all."""
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(595, 842))
    for text in pages:
        lines = simpleSplit(text, "Helvetica", 12, 448) if text else []
        cv.setFont("Helvetica", 12)
        for n, line in enumerate(lines):
            cv.drawString(72, 842 - 84 - n * 14, line)
        cv.showPage()
    cv.save()
    with engine.open(out.getvalue()) as doc:
        images = [page.render(dpi).image() for page in doc.pages()]
    scan = io.BytesIO()
    images[0].save(scan, "PDF", resolution=dpi, save_all=True,
                   append_images=images[1:])
    return scan.getvalue()



def on_disk(data: bytes) -> str:
    """`data` in a file of its own, as `Step.fetch_path` hands it over."""
    handle, path = tempfile.mkstemp(suffix=".pdf")
    with os.fdopen(handle, "wb") as out:
        out.write(data)
    atexit.register(os.unlink, path)
    return path

class Step:
    """The host, as far as this step reaches it: the file, and the copy the
    host may or may not have."""

    def __init__(self, data: bytes, copy: bytes | None = None, **params):
        self.data, self.copy, self.params = data, copy, params
        self.kind = self.step_key = self.input_type = self.output_type = ""
        self.asked: list[str] = []

    def fetch(self, item, timeout: int = 60) -> bytes:
        return self.data

    def fetch_path(self, item, timeout: int = 60) -> str:
        """`fetch` on disk, as the SDK hands a large file over."""
        return on_disk(self.fetch(item, timeout))

    def rendition_path(self, item, kind, timeout: int = 60):
        self.asked.append(kind)
        return None if self.copy is None else on_disk(self.copy)


def page(n: int) -> dict:
    return {"id": 100 + n, "type": "mpa/page", "file_id": 7,
            "locator": {"page_no": n},
            "content_url": "/api/content/7?version=1"}


def run(step: Step, n: int = 1):
    return plugin._handlers["blocks_ocr"](step, page(n))   # noqa: SLF001


# --- the declaration ----------------------------------------------------------

def _entry(kind: str) -> dict:
    return next(n for n in plugin.manifest()["analysis"]["nodes"]
                if n["kind"] == kind)


def test_the_step_is_a_reading_that_needs_tesseract_and_has_a_weak_port():
    entry = _entry("blocks_ocr")
    assert entry["requires"] == "tesseract"
    assert entry["text"] is True
    assert entry["input_type"] == "mpa/page"
    assert {"out", "weak", "empty", "error"} <= set(entry["outputs"])
    # It spends no model, so it is not in the model group.
    assert entry["group"] == "ingest"
    assert not entry.get("model_param")


def test_every_node_names_the_version_its_results_are_keyed_by():
    """The plugin's version moves with every change to the manifest; a node's
    moves only with its own code. A node without one would be keyed by the
    plugin's again, and re-computed with every neighbour that changed."""
    for entry in plugin.manifest()["analysis"]["nodes"]:
        assert entry.get("version"), entry["kind"]


def test_every_node_moved_when_pymupdf_left():
    """Each node names the version of its own code. On 2026-12-16 every one
    of them came to read the PDF through PDFium, pdfplumber and the Tesseract
    command line instead of PyMuPDF; their answers stayed close but not
    identical, so none kept the version it ran under before."""
    kinds = {"extract", "route", "gate", "figures", "transcribe", "searchable",
             "layout_route", "blocks", "blocks_ocr", "blocks_vlm"}
    for kind in kinds:
        assert _entry(kind)["version"] == "2026-12-16.1", kind


# --- weak ---------------------------------------------------------------------

def test_words_and_numbers_count_and_fragments_do_not():
    words, share = layout.word_share("Zugfestigkeit 520 N/mm² bei 20,5 °C")
    assert words == 6 and share >= 0.8
    _, share = layout.word_share("u. %% v r Rn, ‚tn j.. Bi ei ge Be wi Ss")
    assert share < 0.6
    # Punctuation standing alone is neither: a list is not a damaged page.
    assert layout.word_share("– • –")[0] == 0


def test_a_table_is_weak_because_tesseract_has_no_cells_for_it():
    blocks = [{"kind": "table", "text": "a  b\nc  d\ne  f"},
              {"kind": "text", "text": PROSE}]
    assert layout.ocr_weakness(blocks) == "table"
    assert layout.ocr_weakness(blocks, tables=False) is None


def test_fragments_are_weak_and_a_few_words_are_not_judged():
    noise = " ".join(["u.", "%%", "r", "Rn,", "j..", "ei", "Ss", "wi"] * 4)
    assert layout.ocr_weakness([{"kind": "text", "text": noise}]) == "garbled"
    # Under twenty words a share says nothing — a caption page is not damaged.
    assert layout.ocr_weakness([{"kind": "text", "text": "u. %% r"}]) is None


# --- the copy -----------------------------------------------------------------

@needs_tesseract
def test_the_copy_says_how_it_was_recognised():
    copy = searchable.build(make_scan([PROSE]), "deu", dpi=150)
    assert searchable.made_with(copy) == (150, "deu")
    assert searchable.made_with(make_scan([PROSE])) is None


@needs_tesseract
def test_a_scanned_page_is_read_and_its_text_is_a_reading():
    out = run(Step(make_scan([PROSE])))
    assert out.outcome == "out"
    assert "Zugversuch" in out.text
    assert out.detail["source"] == "page"
    assert out.locator == {"page_no": 1}
    assert out.items and all(m.locator["page_no"] == 1 for m in out.items)


@needs_tesseract
def test_the_scan_itself_is_not_a_figure_on_its_page():
    out = run(Step(make_scan([PROSE])))
    assert "figure" not in {m.locator["kind"] for m in out.items}


def overlaid(pictures: list[tuple[float, float, float, float]]) -> bytes:
    """A copy laid over the original page: the original's pictures where
    they stand (x, y from the top, width, height) and invisible words."""
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(595, 842))
    grey = ImageReader(Image.new("L", (40, 40), 200))
    for x, y, w, h in pictures:
        cv.drawImage(grey, x, 842 - y - h, w, h)
    text = cv.beginText(72, 842 - 100)
    text.setTextRenderMode(3)
    text.setFont("Helvetica", 12)
    text.textLine(PROSE[:60])
    cv.drawText(text)
    cv.showPage()
    cv.save()
    return out.getvalue()


def test_a_scan_in_strips_is_not_a_figure_either():
    """The copy carries the original's images, and a scan stored as strips
    is still the scan: together they cover the page, so none is a figure."""
    strips = [(0, n * 210.5, 595, 210.5) for n in range(4)]
    with engine.open(overlaid(strips)) as doc:
        blocks = layout.ocr_reading(doc.page(0), (0, 0, 595, 842))
    assert {b["kind"] for b in blocks} == {"text"}
    assert "Zugversuch" in blocks[0]["text"]


def test_a_picture_on_a_recognised_page_is_still_a_figure():
    with engine.open(overlaid([(72, 300, 200, 150)])) as doc:
        blocks = layout.ocr_reading(doc.page(0), (0, 0, 595, 842))
    assert [b["kind"] for b in blocks] == ["text", "figure"]


@needs_tesseract
def test_a_stamp_the_original_carries_is_not_read_twice():
    """Over the original page the copy reads only Tesseract's invisible
    words: a stamp in the page's own text layer is in them already."""
    from pypdf import PdfReader, PdfWriter
    scan = make_scan([PROSE])
    with engine.open(scan) as doc:
        raster = doc.page(0).render(150)
    out = io.BytesIO()
    raster.image().save(out, "PNG", dpi=(150, 150))
    words = ocr_seats.run(out.getvalue(), "deu", 150, "pdf", text_only=True)
    stamp = io.BytesIO()
    cv = canvas.Canvas(stamp, pagesize=(595, 842))
    cv.setFont("Helvetica", 12)
    cv.drawString(400, 800, "GEPRUEFT")
    cv.showPage()
    cv.save()
    copy = PdfWriter(clone_from=PdfReader(io.BytesIO(stamp.getvalue())))
    copy.pages[0].merge_page(PdfReader(io.BytesIO(words)).pages[0])
    merged = io.BytesIO()
    copy.write(merged)
    with engine.open(merged.getvalue()) as doc:
        text = " ".join(b["text"] for b in
                        layout.ocr_reading(doc.page(0), (0, 0, 595, 842)))
    assert "Zugversuch" in text
    assert "GEPRUEFT" not in text


def test_covered_area_counts_an_overlap_once():
    page = (0.0, 0.0, 100.0, 100.0)
    halves = [(0, 0, 100, 60), (0, 40, 100, 100), (-10, -10, 20, 20)]
    assert layout._covered_area(halves, page) == pytest.approx(10000)
    assert layout._covered_area([(0, 0, 50, 50)], page) == pytest.approx(2500)


@needs_tesseract
def test_the_copy_and_the_page_read_the_same_words():
    """The one property the two sources are allowed to share a step for."""
    scan = make_scan([PROSE, "Zweite Seite des Berichts mit dem Ergebnis."])
    lang = searchable.sample_lang(scan)
    copy = searchable.build(scan, lang, dpi=searchable.DPI)
    for n in (1, 2):
        from_copy = run(Step(scan, copy=copy), n)
        here = run(Step(scan), n)
        assert from_copy.detail["source"] == "searchable"
        assert here.detail["source"] == "page"
        assert from_copy.text == here.text
        assert [m.locator for m in from_copy.items] == \
            [m.locator for m in here.items]


@needs_tesseract
def test_a_copy_recognised_otherwise_is_not_read():
    """A copy at another resolution would make the page's words depend on
    which step ran first; a copy that does not say how it was made cannot be
    trusted to have been made the same way."""
    scan = make_scan([PROSE])
    other = searchable.build(scan, "deu", dpi=120)
    assert run(Step(scan, copy=other)).detail["source"] == "page"
    unmarked = make_scan([PROSE])
    assert run(Step(scan, copy=unmarked)).detail["source"] == "page"


@needs_tesseract
def test_a_blank_page_leaves_by_empty():
    out = run(Step(make_scan([""])))
    assert out.outcome == "empty"
    assert not out.items
