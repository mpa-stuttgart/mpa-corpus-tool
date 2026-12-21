"""Tesseract runs in a process of its own: the `tesseract` command line, one
process per call.

Until 2026-12 the plugin recognised through MuPDF, which is linked against
Tesseract: every call ran Tesseract and its image layer (Leptonica) inside the
process that made it. That cost the plugin twice — a second thread in
Leptonica aborted the call (2026-09-08, answered with a lock: one Tesseract at
a time), and a segfault on degenerate line regions took the whole plugin down
every seven minutes on a large archive (2026-12-16, answered with worker
processes). Both answers are now the program's own nature: the command line
is a process, its globals are its own, and a crash ends that process and
nothing else.

So every recognition is one `tesseract - - -l <lang> --dpi <dpi> pdf|txt`,
the page going in as a PNG on stdin and the answer coming out on stdout. At
most `MPA_PDF_OCR_SEATS` (default 4) run at once — a semaphore, the seats —
each with `OMP_THREAD_LIMIT=1`, so four seats are four cores and not four
times every core. A call that takes longer than `MPA_PDF_OCR_TIMEOUT_S` is
killed (`OcrTimedOut`); one that dies on a signal is `OcrCrashed`, which the
step settles as that page's result; any other non-zero exit is `OcrFailed`.

A crash is tried once more before it is believed: a signal can be the
machine's (memory pressure) and not the page's, and a page that brings down
a second fresh process is the page's fault.

The words are Tesseract's (`text_layer`): it is shown the page in grey (as
MuPDF showed it; given the colour page it thresholds each channel on its own
and loses light text on a coloured ground) and writes the text layer alone
(`textonly_pdf=1`): invisible (render mode 3), `GlyphLessFont`, one text
object per word stretched to the word's box, real spaces between words, on a
page of pixels / dpi × 72 points, the rectangle MuPDF's `pdfocr` made. The
searchable copy lays exactly that over the original page (`searchable`).
`recognise` adds a picture of ours under it (`image_page`): the page in
colour, or in grey where it is grey, as a JPEG at `JPEG_QUALITY` — a page
recognised on its own, which maps onto the original by its width. A
sixteen-page scan's copy was 9.3 MB when MuPDF drew every page losslessly
under its words, 2.9 MB with our JPEG, and is 1.0 MB laid over the scan
itself (0.96 MB), with the same words.

Only this module starts Tesseract; every other module asks it (`recognise`,
`sample_texts`). `tests/test_only_ocr_seats_starts_tesseract.py` fails on a
process started anywhere else in the plugin.
"""
from __future__ import annotations

import io
import logging
import os
import re
import shutil
import signal
import subprocess
import threading
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from mpa_pdf_plugin import engine
from mpa_plugin_sdk import charge_cpu, cpu

log = logging.getLogger(__name__)

#: How many recognitions run at once in this plugin, each its own process.
SEATS = max(1, int(os.environ.get("MPA_PDF_OCR_SEATS") or 4))
#: A page that takes longer than this is not going to finish: the process is
#: killed and the call fails. Two hundred dpi of a dense A3 page is seconds.
TIMEOUT_S = float(os.environ.get("MPA_PDF_OCR_TIMEOUT_S") or 300)
#: A page rendered smaller than this on either side has nothing Tesseract can
#: read — and a sliver is exactly the input its line scaler cannot take. It is
#: not sent.
MIN_SIDE_PX = 16
#: The resolution the language sample is recognised at: what PyMuPDF's
#: `get_textpage_ocr` used, which the verdicts of the holdings were taken at.
SAMPLE_DPI = 72
#: The picture of a recognised page (`recognise`), and of a searchable copy's
#: page where the original cannot carry the words: Tesseract's own default for
#: the image of its PDFs. A copy's page drawn again differs from one with the
#: lossless picture MuPDF wrote by under 0.5 % (mean grey difference), at a
#: third of its bytes on a scan.
JPEG_QUALITY = 85
#: How much of Tesseract's complaint an `OcrFailed` carries.
_STDERR_TAIL = 400

_seats = threading.BoundedSemaphore(SEATS)


class OcrFailed(RuntimeError):
    """A recognition did not produce a result. `RuntimeError`, so a caller
    that already falls back when Tesseract is missing falls back here too."""


class OcrCrashed(OcrFailed):
    """Tesseract died on a signal in the middle of the call."""

    def __init__(self, exitcode: int | None):
        self.exitcode = exitcode
        how = (f"signal {-exitcode}" if exitcode is not None and exitcode < 0
               else f"exit code {exitcode}")
        super().__init__(f"Tesseract crashed on this page ({how})")


class OcrTimedOut(OcrFailed):
    def __init__(self, seconds: float):
        super().__init__(f"Tesseract did not finish within {seconds:.0f} s")


# --- Locating Tesseract ------------------------------------------------------
#
# Container: the system package in /usr/bin, on the PATH. Dev pod: no root, so
# Tesseract lives in the home directory (conda-forge, ~/opt/tesseract/bin) and
# is only on the PATH of interactive shells. So known directories are searched
# too, `MPA_TESSERACT_DIR` first — the plugin's own name, no host reads it.
BIN_DIRS = ("~/opt/tesseract/bin", "/usr/local/bin", "/usr/bin")


def _tessdata_dir(exe: str) -> str | None:
    """Language-data directory for a Tesseract binary: first the sibling
    directory of a conda/self-built installation, otherwise whatever Tesseract
    reports itself (Debian puts it in /usr/share/tesseract-ocr/<ver>/tessdata)."""
    sibling = Path(exe).resolve().parent.parent / "share" / "tessdata"
    if sibling.is_dir():
        return str(sibling)
    try:
        cp = subprocess.run([exe, "--list-langs"], capture_output=True,
                            text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    # Tesseract writes the header to stderr, older versions to stdout.
    m = re.search(r'List of available languages in "(.+?)"', cp.stderr + cp.stdout)
    return m.group(1) if m else None


def resolve_tesseract() -> str | None:
    """Path to the Tesseract binary, or None when none can be found. Sets
    TESSDATA_PREFIX of the process on the way when it is unset, so every call
    below finds the language data. Calling it repeatedly is harmless."""
    exe = shutil.which("tesseract")
    if exe is None:
        env_dir = os.environ.get("MPA_TESSERACT_DIR", "").strip()
        for d in ([env_dir] if env_dir else []) + list(BIN_DIRS):
            cand = Path(d).expanduser() / "tesseract"
            if cand.is_file() and os.access(cand, os.X_OK):
                exe = str(cand)
                break
    if exe and not os.environ.get("TESSDATA_PREFIX"):
        tessdata = _tessdata_dir(exe)
        if tessdata:
            os.environ["TESSDATA_PREFIX"] = tessdata
    return exe


# --- One call ------------------------------------------------------------------

def _environment() -> dict[str, str]:
    """The plugin's environment, with one thread per recognition: Tesseract's
    OpenMP would otherwise take every core for each of the seats."""
    return dict(os.environ, OMP_THREAD_LIMIT="1")


def _call(exe: str, image: bytes, args: list[str], timeout: float) -> bytes:
    """One Tesseract process: `image` in on stdin, its answer out on stdout.

    Reaped with its resource usage (`cpu.finish`), and the CPU it took —
    killed, crashed or done — is charged to the item this call serves
    (`charge_cpu`): Tesseract's work is not on the clock of the thread that
    waits for it."""
    try:
        process = subprocess.Popen(
            [exe, "-", "-", *args], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_environment())
    except OSError as exc:
        raise OcrFailed(f"Tesseract could not be started: {exc}") from None
    done = cpu.finish(process, image, timeout,
                      lambda pid: os.kill(pid, signal.SIGKILL))
    charge_cpu(done.cpu_ms)
    if done.timed_out:
        raise OcrTimedOut(timeout)
    if done.returncode < 0:
        raise OcrCrashed(done.returncode)
    said = done.stderr.decode("utf-8", "replace").strip()[-_STDERR_TAIL:]
    if done.returncode != 0:
        raise OcrFailed(f"Tesseract exited with code {done.returncode}: {said}")
    if args[-1] == "pdf" and not done.stdout.startswith(b"%PDF"):
        raise OcrFailed(f"Tesseract wrote no PDF: {said}")
    return done.stdout


def run(image: bytes, lang: str, dpi: int, output: str = "pdf",
        text_only: bool = False, timeout: float | None = None) -> bytes:
    """Recognise `image` (PNG, or anything Leptonica reads) once a seat is
    free, into `output` (`pdf`, or `txt`); a PDF `text_only` has the words and
    not the image. A crash is tried once more; a second crash, a timeout or a
    failure comes back as `OcrFailed`."""
    exe = resolve_tesseract()
    if exe is None:
        raise OcrFailed("tesseract not found (install it or set "
                        "MPA_TESSERACT_DIR)")
    limit = TIMEOUT_S if timeout is None else timeout
    args = ["-l", lang, "--dpi", str(dpi),
            *(["-c", "textonly_pdf=1"] if text_only else []), output]
    with _seats:
        try:
            return _call(exe, image, args, limit)
        except OcrCrashed as first:
            log.warning("Tesseract died (%s); trying the call once more", first)
            return _call(exe, image, args, limit)


# --- What the plugin asks ------------------------------------------------------

def _raster(pix) -> engine.Raster:
    """An `engine.Raster` as it is, or a PyMuPDF pixmap as one (duck-typed:
    no import of PyMuPDF here) while a module still renders through it."""
    if isinstance(pix, engine.Raster):
        return pix
    mode = {1: "L", 3: "RGB", 4: "RGBA"}[pix.n]
    return engine.Raster(pix.width, pix.height, mode, bytes(pix.samples),
                         float(pix.xres or 72))


def _gray_png(raster: engine.Raster) -> bytes:
    """What Tesseract is shown: the page in grey, as MuPDF showed it. Given
    the colour page, Tesseract thresholds each channel on its own and loses
    light text on a coloured ground (a cover's title) that grey keeps."""
    out = io.BytesIO()
    raster.image().convert("L").save(out, "PNG", dpi=(raster.dpi, raster.dpi))
    return out.getvalue()


def _picture(raster: engine.Raster):
    """The page as the copy shows it: in colour, or in grey where it is grey
    (a third of the bytes, the same pixels)."""
    image = raster.image().convert("RGB")
    red, green, blue = image.split()
    if red.tobytes() == green.tobytes() == blue.tobytes():
        return red
    return image


def too_small(pix) -> bool:
    """Whether a rendered page (an `engine.Raster`) is too small to recognise
    at all."""
    return min(pix.width, pix.height) < MIN_SIDE_PX


def text_layer(pix, lang: str) -> bytes:
    """The words of the rendered page (an `engine.Raster`) and nothing else:
    a one-page PDF sized pixels / dpi × 72 points, origin at the bottom left,
    every word invisible (render mode 3) in `GlyphLessFont`, recognised from
    the grey page. What a searchable copy lays over the original page."""
    raster = _raster(pix)
    return run(_gray_png(raster), lang, int(round(raster.dpi)), "pdf",
               text_only=True)


def recognise(pix, lang: str) -> bytes:
    """A one-page PDF of the rendered page (an `engine.Raster`) with an
    invisible Tesseract text layer over it, sized pixels / dpi × 72 points.

    Tesseract writes the text layer alone (`text_layer`); the picture under
    it is `image_page`'s, so the page keeps its colour and its size is ours to
    choose (`JPEG_QUALITY`)."""
    raster = _raster(pix)
    return under(image_page(raster), text_layer(raster, lang))


def under(picture: bytes, words: bytes) -> bytes:
    """A one-page picture PDF (`image_page`) with a text layer of the same
    size (`text_layer`) laid over it."""
    out = PdfWriter(clone_from=PdfReader(io.BytesIO(picture)))
    page = out.pages[0]
    page.merge_page(PdfReader(io.BytesIO(words)).pages[0])
    page.compress_content_streams()
    buffer = io.BytesIO()
    out.write(buffer)
    return buffer.getvalue()


def sample_texts(data: engine.Source, pages: int, lang: str,
                 dpi: int = SAMPLE_DPI) -> list[str]:
    """The recognised text of the first `pages` pages of a PDF. A page that
    fails, or a PDF that does not open, is left out — this is a sample, not
    the work."""
    seen: list[str] = []
    try:
        with engine.open(data) as doc:
            # One page at a time: a raster holds a render seat until it is
            # let go (`engine`, "Render seats"), and a sample of many pages
            # rendered first held as many seats as it had pages.
            for i in range(min(max(1, pages), doc.page_count)):
                with doc.page(i).render(dpi) as raster:
                    if too_small(raster):
                        continue
                    try:
                        seen.append(run(_gray_png(raster), lang, dpi, "txt")
                                    .decode("utf-8", "replace"))
                    except OcrFailed:
                        continue
    except (engine.PdfError, ValueError):
        return []
    return seen


def image_page(pix) -> bytes:
    """A one-page PDF of the image and nothing else, sized pixels / dpi × 72
    points: the picture under a recognised page, and all there is of a page
    Tesseract could not read — there, and unsearchable."""
    raster = _raster(pix)
    out = io.BytesIO()
    _picture(raster).save(out, "PDF", resolution=raster.dpi,
                          quality=JPEG_QUALITY)
    return out.getvalue()


__all__ = ["BIN_DIRS", "JPEG_QUALITY", "MIN_SIDE_PX", "OcrCrashed",
           "OcrFailed", "OcrTimedOut", "SAMPLE_DPI", "SEATS", "TIMEOUT_S",
           "image_page", "recognise", "resolve_tesseract", "run",
           "sample_texts", "text_layer", "too_small", "under"]
