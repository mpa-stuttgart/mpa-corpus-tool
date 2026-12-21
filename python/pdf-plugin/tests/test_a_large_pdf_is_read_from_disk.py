"""A PDF of up to 2 GB is read from disk, page by page (2026-12-18).

The plugin reads a report from the path `Step.fetch_path` gives it, so the
file is not a buffer in the pod. Two more things held it whole and are
nailed down here: PDFium keeps every loaded page's resources, a scan's
pictures among them, until the document closes, so a walk over the pages
opens the file again as it goes; and pypdf holds a searchable copy's every
object while it is put together, so that part holds a share of a byte
budget.
"""
from __future__ import annotations

import io
import threading
import time

import pytest
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from mpa_pdf_plugin import engine, pdf, searchable


def _scan(pages: int) -> bytes:
    """A scan whose every page carries a picture of its own."""
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(200, 200))
    for n in range(pages):
        picture = io.BytesIO()
        Image.new("L", (40, 40), color=n * 7 % 256).save(picture, "PNG")
        cv.drawImage(ImageReader(picture), 0, 0, 200, 200)
        cv.showPage()
    cv.save()
    return out.getvalue()


def test_a_walk_over_the_pages_opens_the_file_again(tmp_path, monkeypatch):
    path = tmp_path / "scan.pdf"
    path.write_bytes(_scan(12))
    monkeypatch.setattr(engine, "_WALK_REOPEN_BYTES", 1)   # every page
    opened = []
    real = engine._load
    monkeypatch.setattr(engine, "_load",
                        lambda source: opened.append(1) or real(source))
    assert [p.number for p in pdf.pages(str(path))] == list(range(1, 13))
    assert len(opened) > 10, "the walk let go of what it read"


def test_a_held_page_keeps_its_document(tmp_path, monkeypatch):
    path = tmp_path / "scan.pdf"
    path.write_bytes(_scan(4))
    monkeypatch.setattr(engine, "_WALK_REOPEN_BYTES", 1)
    with engine.open(str(path)) as doc:
        first = doc.page(0)
        widths = [p.width for p in doc.pages()]
        assert first.width == widths[0], "a page asked for is still open"


def test_a_path_and_its_bytes_read_alike(tmp_path):
    data = _scan(3)
    path = tmp_path / "scan.pdf"
    path.write_bytes(data)
    assert pdf.pages(str(path)) == pdf.pages(data)
    assert pdf.render(str(path), 2, 50) == pdf.render(data, 2, 50)


def test_copies_are_put_together_within_a_budget(monkeypatch):
    monkeypatch.setattr(searchable, "OVERLAY_BUDGET", 100)
    monkeypatch.setattr(searchable, "_OVERLAY_WAIT_NOTE_S", 0.05)
    waits: list[int] = []
    order: list[str] = []
    with searchable.overlay_budget(80):
        def second():
            with searchable.overlay_budget(80, on_wait=waits.append):
                order.append("second")
        thread = threading.Thread(target=second)
        thread.start()
        time.sleep(0.2)
        order.append("first done")
    thread.join(timeout=5)
    assert order == ["first done", "second"]
    assert waits, "a wait is said while it lasts"


def test_a_file_over_the_budget_is_put_together_alone(monkeypatch):
    monkeypatch.setattr(searchable, "OVERLAY_BUDGET", 100)
    with searchable.overlay_budget(10_000):
        pass                                   # not refused, not stuck


@pytest.mark.parametrize("pages", [1, 5])
def test_the_walk_reads_every_page_whatever_the_share(tmp_path, pages):
    path = tmp_path / "scan.pdf"
    path.write_bytes(_scan(pages))
    assert len(pdf.pages(str(path))) == pages
