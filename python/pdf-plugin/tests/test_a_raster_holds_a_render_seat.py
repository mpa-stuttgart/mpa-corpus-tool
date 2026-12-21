"""A rendered page holds a render seat until it is let go (2026-12-18).

Peak memory of the plugin was linear in the rasters alive at once, and how
many were alive was decided by how many slices the Service routed to the pod:
2.7 to 20.4 GiB across eight pods doing the same work. More pods bound no pod;
`MPA_PDF_RENDER_SEATS` does (`engine`, "Render seats").
"""
from __future__ import annotations

import gc
import io
import threading
import time

import pytest
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from mpa_pdf_plugin import engine, ocr_seats


def _pdf(pages: int = 3) -> bytes:
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=A4)
    for no in range(pages):
        cv.drawString(72, 720, f"Seite {no + 1}")
        cv.showPage()
    cv.save()
    return out.getvalue()


@pytest.fixture
def two_seats(monkeypatch):
    monkeypatch.setattr(engine, "RENDER_SEATS", 2)
    monkeypatch.setattr(engine, "_render_seats", threading.BoundedSemaphore(2))
    monkeypatch.setattr(engine, "_seats_held", {})
    yield
    gc.collect()


def test_a_raster_holds_its_seat_until_released(two_seats):
    with engine.open(_pdf()) as doc:
        first = doc.page(0).render(24)
        assert engine.seats_free() == 1
        with doc.page(1).render(24) as second:
            assert engine.seats_free() == 0
            assert second.samples
        assert engine.seats_free() == 1
        first.release()
        first.release()             # once is once
    assert engine.seats_free() == 2


def test_a_raster_nobody_released_gives_its_seat_back_when_it_goes(two_seats):
    with engine.open(_pdf()) as doc:
        raster = doc.page(0).render(24)
        assert engine.seats_free() == 1
        del raster
    assert engine.seats_free() == 2


def test_a_third_render_waits_for_a_seat(two_seats):
    """Across threads the seats bound how many rasters are alive."""
    data = _pdf()
    with engine.open(data) as doc:
        held = [doc.page(0).render(24), doc.page(1).render(24)]
    done = threading.Event()

    def third():
        with engine.open(data) as doc, doc.page(2).render(24):
            done.set()

    worker = threading.Thread(target=third)
    worker.start()
    time.sleep(0.2)
    assert not done.is_set()
    held.pop().release()
    worker.join(5)
    assert done.is_set()
    held.pop().release()
    assert engine.seats_free() == 2


def test_a_thread_holding_a_seat_does_not_wait_on_itself(two_seats):
    """A thread rendering again while it holds a seat takes a free one or
    none — it never waits for seats held by threads that wait like it."""
    with engine.open(_pdf()) as doc:
        rasters = [doc.page(i).render(24) for i in range(3)]
        assert engine.seats_free() == 0
        assert rasters[2].seat is None
        for raster in rasters:
            raster.release()
    assert engine.seats_free() == 2


def test_a_png_gives_its_seat_back_at_once(two_seats):
    with engine.open(_pdf()) as doc:
        assert doc.page(0).render_png(24).startswith(b"\x89PNG")
    assert engine.seats_free() == 2


def test_a_sample_holds_one_page_at_a_time(two_seats, monkeypatch):
    seen = []
    monkeypatch.setattr(ocr_seats, "run", lambda *_a, **_k: (
        seen.append(engine.seats_free()) or b"text"))
    assert ocr_seats.sample_texts(_pdf(3), 3, "deu") == ["text"] * 3
    assert seen == [1, 1, 1]
    assert engine.seats_free() == 2
