"""What the two nodes do, against real PDFs.

Real ones, made with the same library that reads them: a PDF fixture built by
hand would test the fixture. What is checked here is the behaviour the built-in
steps have, because this plugin has to be able to REPLACE them — the pages a
report has, their 1-based numbering, and the judgement about a text layer that
decides whether a report goes down an OCR branch.
"""
from __future__ import annotations

import atexit
import io
import os
import tempfile

import pytest
from reportlab.pdfgen import canvas

from mpa_pdf_plugin import plugin
from mpa_pdf_plugin import pdf


def make_pdf(pages: list[str]) -> bytes:
    """A4 pages, each with one line of 11 pt Helvetica 720 pt from the top."""
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(595, 842))
    for text in pages:
        if text:
            cv.setFont("Helvetica", 11)
            cv.drawString(72, 842 - 720, text)
        cv.showPage()
    cv.save()
    return out.getvalue()



def on_disk(data: bytes) -> str:
    """`data` in a file of its own, as `Step.fetch_path` hands it over."""
    handle, path = tempfile.mkstemp(suffix=".pdf")
    with os.fdopen(handle, "wb") as out:
        out.write(data)
    atexit.register(os.unlink, path)
    return path

class Step:
    """What the host hands a handler. `fetch` is the only thing a node may use
    to reach bytes; here it hands over a PDF from memory instead of going back
    through the host, because what is under test is the handler, not the wire
    (`python/app/tests/test_pdf_plugin.py` tests the wire)."""

    def __init__(self, data: bytes, **params):
        self.data = data
        self.params = params
        self.kind = self.step_key = self.input_type = self.output_type = ""

    def fetch(self, item, timeout: int = 60) -> bytes:
        assert item.get("content_url"), "a node must ask for a content_url"
        return self.data

    def fetch_path(self, item, timeout: int = 60) -> str:
        """`fetch` on disk, as the SDK hands a large file over."""
        return on_disk(self.fetch(item, timeout))


ITEM = {"id": 7, "type": "mpa/file", "file_id": 7, "file_version": 1,
        "content_url": "/api/content/7?version=1"}


def run(kind: str, data: bytes, **params):
    handler = plugin._handlers[kind]              # noqa: SLF001 -- its own test
    return handler(Step(data, **params), ITEM)


# --- extract ------------------------------------------------------------------

def test_every_page_becomes_an_item_numbered_as_the_viewer_numbers_them():
    result = run("extract", make_pdf(["Zugversuch an Probe A",
                                      "Kerbschlagarbeit 42 J",
                                      "Anhang"]))

    assert result.outcome == "out"
    assert [made.locator["page_no"] for made in result.items] == [1, 2, 3]
    # 1-based, like every citation the MPA has ever been given. Off by one here
    # is a citation that points at the wrong page, silently, forever.
    assert "Probe A" in result.items[0].text
    assert result.detail == {"pages": 3, "with_text": 3}


def test_a_page_without_text_is_skipped_but_still_counted():
    """A scan's pages are all empty until something else has read them. The
    count is what says so — an item list of two out of forty is a fact worth
    having on the step's result."""
    result = run("extract", make_pdf(["Nur diese Seite hat Text", "", ""]))

    assert [made.locator["page_no"] for made in result.items] == [1]
    assert result.detail == {"pages": 3, "with_text": 1}


def test_a_pdf_with_no_text_at_all_leaves_through_a_port_with_its_pages():
    """`empty` is a port so a graph can route those onwards — and the pages
    still exist as items: `pdf:transcribe` is the step that READS a scan, and
    it can only read pages that are there. Returning no items here left every
    scan with zero pages and the whole transcription branch idle."""
    result = run("extract", make_pdf(["", "", ""]))

    assert result.outcome == "empty"
    assert [made.locator["page_no"] for made in result.items] == [1, 2, 3]
    assert all(made.text == "" for made in result.items)
    assert result.detail["reason"] == "no text layer"


def test_the_ordinal_is_the_page_number_so_the_file_text_reads_in_order():
    """`file_text` concatenates by ordinal. A wrong ordinal does not lose a
    page — it shuffles a report, which is worse, because it still reads like
    prose to a model."""
    result = run("extract", make_pdf(["eins", "zwei", "drei"]))

    assert [made.ordinal for made in result.items] == [1, 2, 3]


def test_a_file_that_is_not_a_pdf_fails_that_item_and_says_so():
    with pytest.raises(Exception):
        run("extract", b"nicht einmal ansatzweise ein PDF")


# --- route --------------------------------------------------------------------

def test_a_report_with_a_text_layer_goes_down_the_text_branch():
    result = run("route", make_pdf(["Zugversuch " * 40, "Kerbschlag " * 40]))
    assert result.outcome == "text"


def test_a_scan_goes_down_the_scan_branch():
    result = run("route", make_pdf(["", "", ""]))
    assert result.outcome == "scan"


def test_the_judgement_is_about_the_whole_report_not_one_page():
    """A report with a scanned annex is still a report with a text layer.
    Routing it page by page would send half of it down an OCR branch, where it
    would have nothing to attach its result to."""
    mostly_text = make_pdf(["Zugversuch " * 60, "Kerbschlag " * 60,
                            "Werkstoff " * 60, ""])

    assert run("route", mostly_text).outcome == "text"


def test_the_threshold_is_a_parameter_and_it_moves_the_answer():
    """It is a step parameter rather than a constant of this package because a
    deployment that disagrees should change the NODE — and have the change land
    in the fingerprint, so what was derived under the old judgement is
    re-derived rather than silently kept."""
    thin = make_pdf(["kurz", "kurz", "kurz"])

    assert run("route", thin, min_avg_chars=1).outcome == "text"
    assert run("route", thin, min_avg_chars=500).outcome == "scan"


def test_the_default_threshold_is_the_one_the_corpus_was_read_with():
    assert pdf.OCR_THRESHOLD_CHARS == 50
