"""What the PDF engine is asked for a page, and nothing else.

Kept apart from the plugin declaration so the two can be read separately: this
file knows about PDFs and nothing about the contract, `__init__.py` knows about
the contract and nothing about PDFs. That separation is also the honest test of
whether PDF support fits behind the contract at all — if this file needed the
host, it would be visible immediately.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from mpa_pdf_plugin import engine, glyphs, graphics, textlayout

#: Below this many characters per page on average, a PDF is a scan: it has no
#: text layer worth reading and the text has to come from somewhere else.
#: 50 is the value the built-in ingest has been running with over the real
#: holdings (38 old scans found by it), and it is repeated rather than imported
#: because this package may not reach into the host — which is the same reason
#: it is a step PARAMETER: a deployment that disagrees changes the node, not
#: this file, and the change lands in the fingerprint.
OCR_THRESHOLD_CHARS = 50


@dataclass(frozen=True)
class Page:
    number: int          # 1-based, as in every viewer and every citation
    text: str

    @property
    def chars(self) -> int:
        return len(self.text)


def pages(data: engine.Source, shown: bool = False) -> list[Page]:
    """Every page's text layer, in order.

    `shown` reads each page as its glyphs show it (`glyphs.page_text`: an
    accent over its letter, a Symbol glyph as the character it prints) — the
    text a page is stored with. Without it, the text layer as the engine
    decodes it, which is all a question about how MUCH text a file has needs,
    and what the routing steps were keyed with. Both are built the same way
    (`textlayout`): one line per line, in the order of the text layer.

    NUL bytes are stripped: SQLite tolerates them and Postgres refuses them
    outright in a TEXT column, so a single 0x00 in one report would fail an
    insert on one backend and not the other."""
    with engine.open(data) as doc:
        out = []
        for page in doc.pages():
            blocks = textlayout.read(page)
            if shown:
                glyphs.repair(blocks)
            out.append(Page(number=page.number,
                            text=textlayout.text(blocks)
                            .replace("\x00", "").strip()))
        return out


#: What a page is rendered at when nobody says. 110 is legible on a normal
#: screen for a whole A4 page and small enough that a reader can page through a
#: report without waiting; a viewer that wants to zoom asks for more.
DEFAULT_DPI = 110
#: Above this the answer stops being a page image and starts being a way to
#: spend the host's memory from a query string.
MAX_DPI = 400


@contextmanager
def open_page(data: engine.Source, page_no: int) -> Iterator[engine.Page]:
    """One page of these bytes (an `engine.Page`), 1-based, open for as long
    as the block runs. A page outside the document is a `LookupError` that
    names the range."""
    with engine.open(data) as doc:
        if not 1 <= page_no <= doc.page_count:
            raise LookupError(
                f"page {page_no} is outside this document (1..{doc.page_count})")
        yield doc.page(page_no - 1)


def render(data: engine.Source, page_no: int, dpi: int = DEFAULT_DPI) -> bytes:
    """One page as a PNG. 1-based, like the locator and like every citation."""
    dpi = max(24, min(int(dpi or DEFAULT_DPI), MAX_DPI))
    with open_page(data, page_no) as page:
        return page.render_png(dpi)


def is_scan(found: list[Page], threshold: int = OCR_THRESHOLD_CHARS) -> bool:
    """Averaged over the whole document, not decided per page: a report with a
    scanned annex is still a report with a text layer, and routing it page by
    page would send half of it down an OCR branch that would then have nothing
    to attach its result to."""
    if not found:
        return True
    return sum(page.chars for page in found) / len(found) < threshold


def render_region(data: engine.Source, page_no: int,
                  bbox: tuple[float, float, float, float],
                  dpi: int = DEFAULT_DPI) -> bytes:
    """One rectangle of one page as a PNG, in PDF points.

    What a block-level re-read needs: a recognizer is shown the region, not
    the page, because a whole page at the resolution a table needs is a bigger
    picture than a model should have to look through. The rectangle is clamped
    as a crop's is (`graphics.clip_to_page`): two doors drawing the same paper
    have no business disagreeing about it.
    """
    dpi = max(24, min(int(dpi or DEFAULT_DPI), MAX_DPI))
    with open_page(data, page_no) as page:
        return page.render_png(dpi, graphics.clip_to_page(page.rect, bbox))


def page_box(data: engine.Source, page_no: int) -> tuple[float, float, float, float]:
    """One page's rectangle in PDF points — the box a whole-page block gets.
    A page past the end is an IndexError."""
    with engine.open(data) as doc:
        return doc.page(page_no - 1).rect
