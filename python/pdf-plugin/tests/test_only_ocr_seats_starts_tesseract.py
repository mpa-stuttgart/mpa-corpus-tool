"""Tesseract is only ever started by `ocr_seats`, as a process of its own.

MuPDF was linked against Tesseract, so a recognition ran inside the process
that asked for it — the plugin's. Twice that cost the plugin: a second thread
in Leptonica aborted the call (2026-09-08), and a segfault on degenerate line
regions took the plugin down every seven minutes (2026-12-16, 114 restarts in
fourteen hours, every slice in flight lost without a word).

Now a recognition is the `tesseract` command line, one process per call, and
`ocr_seats` is the only module that starts it. The first test is the rule —
whoever starts a process (or calls a MuPDF OCR function) anywhere else gets a
red test rather than a plugin that recognises outside the seats. The others
prove what a seat does when its process crashes, hangs or fails, with a fake
`tesseract` nobody needs Tesseract installed for, and what a real one makes.
"""
from __future__ import annotations

import ast
import io
import pathlib
import stat
import sys
import threading
import time

import pytest
from PIL import Image
from reportlab.pdfgen import canvas

from mpa_pdf_plugin import engine, ocr_seats
from mpa_plugin_sdk import cpu

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "mpa_pdf_plugin"
#: What starts a process, and the MuPDF calls that ran Tesseract in-process.
_STARTERS = {"subprocess", "multiprocessing", "pty"}
_OS_STARTERS = ("system", "popen", "fork", "forkpty", "posix_spawn",
                "posix_spawnp")
_MUPDF_OCR = {"pdfocr_tobytes", "pdfocr_save", "get_textpage_ocr"}
HAS_TESSERACT = ocr_seats.resolve_tesseract() is not None


def _starts(path: pathlib.Path) -> list[str]:
    hits = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module.split(".")[0]]
        hits += [f"{path.name}:{node.lineno} import {n}" for n in names
                 if n in _STARTERS]
        if isinstance(node, ast.Attribute) and (
                node.attr in _MUPDF_OCR
                or (isinstance(node.value, ast.Name) and node.value.id == "os"
                    and (node.attr in _OS_STARTERS
                         or node.attr.startswith(("exec", "spawn"))))):
            hits.append(f"{path.name}:{node.lineno} {node.attr}")
    return hits


def test_no_process_is_started_outside_the_seats():
    offenders = [hit for path in sorted(SRC.rglob("*.py"))
                 if path.name != "ocr_seats.py" for hit in _starts(path)]
    assert offenders == [], (
        "only ocr_seats starts Tesseract (and any other process): "
        + ", ".join(offenders))


def test_the_seats_still_start_it():
    """Keeps the rule above honest: a checker over nothing passes."""
    assert any("import subprocess" in hit
               for hit in _starts(SRC / "ocr_seats.py"))


# --- a fake tesseract -----------------------------------------------------------

@pytest.fixture
def fake(tmp_path, monkeypatch):
    """Point the seats at a shell script standing in for `tesseract`; it
    counts its calls in `calls`."""
    calls = tmp_path / "calls"

    def install(body: str) -> pathlib.Path:
        exe = tmp_path / "tesseract"
        exe.write_text(f"#!/bin/sh\necho x >> {calls}\n{body}\n")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        monkeypatch.setattr(ocr_seats, "resolve_tesseract", lambda: str(exe))
        return calls
    return install


def _count(calls: pathlib.Path) -> int:
    return len(calls.read_text().split()) if calls.exists() else 0


def test_a_crash_costs_the_call_and_not_the_plugin(fake):
    """A segfault comes back as `OcrCrashed` with its signal, after one more
    try, and the plugin process is still here to say so."""
    calls = fake("kill -SEGV $$")
    with pytest.raises(ocr_seats.OcrCrashed) as caught:
        ocr_seats.run(b"png", "deu", 200)
    assert caught.value.exitcode == -11
    assert "signal 11" in str(caught.value)
    assert _count(calls) == 2


def test_a_hung_call_is_killed(fake):
    calls = fake("exec sleep 30")
    started = time.monotonic()
    with pytest.raises(ocr_seats.OcrTimedOut):
        ocr_seats.run(b"png", "deu", 200, timeout=1)
    assert time.monotonic() - started < 15
    assert _count(calls) == 1          # a hang is not tried again


def test_a_failure_comes_back_with_what_tesseract_said(fake):
    calls = fake("echo 'Error opening data file deu.traineddata' >&2; exit 1")
    with pytest.raises(ocr_seats.OcrFailed, match="deu.traineddata") as caught:
        ocr_seats.run(b"png", "deu", 200)
    assert not isinstance(caught.value, ocr_seats.OcrCrashed)
    assert _count(calls) == 1


def test_one_thread_per_recognition(fake):
    """Four seats are four cores, not four times every core."""
    fake('cat > /dev/null; echo "$OMP_THREAD_LIMIT $*"')
    said = ocr_seats.run(b"png", "deu", 150, "txt").decode().split()
    assert said == ["1", "-", "-", "-l", "deu", "--dpi", "150", "txt"]


def test_no_more_recognitions_run_at_once_than_there_are_seats(monkeypatch):
    monkeypatch.setattr(ocr_seats, "resolve_tesseract", lambda: "tesseract")
    monkeypatch.setattr(ocr_seats, "_seats", threading.BoundedSemaphore(2))
    running, most, lock = [0], [0], threading.Lock()

    def call(*_args):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.05)
        with lock:
            running[0] -= 1
        return b""
    monkeypatch.setattr(ocr_seats, "_call", call)
    threads = [threading.Thread(target=ocr_seats.run, args=(b"", "deu", 200))
               for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert most[0] == 2


def test_a_sliver_is_not_sent():
    sliver = engine.Raster(200, 2, "RGB", b"\xff" * 1200, 72.0)
    assert ocr_seats.too_small(sliver)
    with engine.open(ocr_seats.image_page(sliver)) as doc:
        assert doc.page_count == 1
        assert doc.page(0).rect == pytest.approx((0, 0, 200, 2))
        assert doc.page(0).chars() == []


# --- the real one -----------------------------------------------------------------

def _page_with(words: str) -> engine.Raster:
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(300, 120))
    cv.setFont("Helvetica", 18)
    cv.drawString(20, 60, words)
    cv.save()
    with engine.open(out.getvalue()) as doc:
        return doc.page(0).render(200)


@pytest.mark.skipif(not HAS_TESSERACT, reason="no tesseract")
def test_a_recognised_page_is_the_picture_with_its_words_over_it():
    """Sized pixels / dpi × 72 points, as MuPDF's `pdfocr` sized it; the
    words readable through the engine, where the picture shows them, and
    invisible — the page draws as its picture alone."""
    raster = _page_with("Zugfestigkeit 450 MPa")
    made = ocr_seats.recognise(raster, "deu")
    with engine.open(made) as doc:
        page = doc.page(0)
        assert page.rect == pytest.approx(
            (0, 0, raster.width * 72 / 200, raster.height * 72 / 200), abs=0.01)
        assert "Zugfestigkeit 450 MPa" in page.text()
        word = [c for c in page.chars() if not c.generated][:13]
        assert "".join(c.text for c in word) == "Zugfestigkeit"
        x0, y0 = word[0].bbox[:2]
        x1, y1 = word[-1].bbox[2:]
        assert 15 < x0 < 25 and 40 < y0 < 60 and 120 < x1 < 160 and y1 < 70
        assert [p.bbox for p in page.images()] == [pytest.approx(page.rect)]
        drawn = page.render(72)
    with engine.open(ocr_seats.image_page(raster)) as doc:
        assert doc.page(0).render(72).samples == drawn.samples


@pytest.mark.skipif(not HAS_TESSERACT, reason="no tesseract")
def test_a_grey_page_is_kept_grey_and_a_colour_page_in_colour():
    grey = _page_with("Probe")
    tinted = Image.frombytes("RGB", (grey.width, grey.height), grey.samples)
    tinted.paste((200, 30, 30), (0, 0, 40, 40))
    colour = engine.Raster(grey.width, grey.height, "RGB", tinted.tobytes(), 200)
    for raster, mode in ((grey, "L"), (colour, "RGB")):
        made = ocr_seats.recognise(raster, "deu")
        assert Image.open(io.BytesIO(_jpeg_of(made))).mode == mode


def _jpeg_of(pdf: bytes) -> bytes:
    start = pdf.index(b"\xff\xd8\xff")
    return pdf[start:pdf.index(b"\xff\xd9", start) + 2]


@pytest.mark.skipif(not HAS_TESSERACT, reason="no tesseract")
def test_the_language_sample_reads_the_first_pages():
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(595, 842))
    for n in range(4):
        cv.setFont("Helvetica", 28)
        cv.drawString(60, 700, f"Seite {n + 1} des Berichts")
        cv.showPage()
    cv.save()
    seen = ocr_seats.sample_texts(out.getvalue(), 3, "deu+eng")
    assert len(seen) == 3
    assert "Seite 2" in seen[1]
    assert ocr_seats.sample_texts(b"not a pdf", 3, "deu") == []


# --- what a recognition cost --------------------------------------------------------
#
# Tesseract's work is not on the clock of the thread that waits for it, so the
# seat reads the CPU of each process it reaps and charges it to the item the
# call serves (`mpa_plugin_sdk.charge_cpu`) — a crashed or killed attempt too.

_SPIN = (f'"{sys.executable}" -c "import time\n'
         'end = time.process_time() + 0.15\n'
         'while time.process_time() < end: pass"')


def test_both_attempts_of_a_crash_are_charged(fake):
    fake(f"{_SPIN}\nkill -SEGV $$")
    with cpu.metered() as spent:
        with pytest.raises(ocr_seats.OcrCrashed):
            ocr_seats.run(b"png", "deu", 200)
    assert spent.cpu_ms >= 250


def test_a_killed_call_is_charged(fake):
    fake(f'exec "{sys.executable}" -c "while True: pass"')
    with cpu.metered() as spent:
        with pytest.raises(ocr_seats.OcrTimedOut):
            ocr_seats.run(b"png", "deu", 200, timeout=0.5)
    assert spent.cpu_ms >= 300


@pytest.mark.skipif(not HAS_TESSERACT, reason="no tesseract")
def test_a_recognition_is_charged_to_its_item():
    raster = _page_with("Zugfestigkeit 450 MPa")
    with cpu.metered() as spent:
        ocr_seats.text_layer(raster, "deu")
    with cpu.metered() as waited:
        time.sleep(0.01)
    assert spent.cpu_ms > 0 and waited.cpu_ms < spent.cpu_ms
