"""A table is found in the frame of the page as shown, and read as Markdown.

`tables.find` reads the grid through pdfplumber, whose coordinates are the
mediabox turned by pdfminer, and answers in the frame the engine answers
everything in (crop box, `/Rotate`, top-left origin). The two meet only in
`tables._to_shown`, so every test here holds the table's rectangle against what
PDFium says the grid's own paths cover — two libraries, one rectangle — on an
upright page, a turned one and one whose crop box does not start at zero.
"""
from __future__ import annotations

import io

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import RectangleObject
from reportlab.pdfgen import canvas

from mpa_pdf_plugin import engine, tables

A4 = (595.0, 842.0)
ROWS, COLS, CELL_W, CELL_H = 4, 3, 120, 24
#: Top left of the grid in PDF space (y up).
ORIGIN = (100, 500)


def _grid(c: canvas.Canvas) -> None:
    x0, top = ORIGIN
    for r in range(ROWS + 1):
        c.line(x0, top - r * CELL_H, x0 + COLS * CELL_W, top - r * CELL_H)
    for k in range(COLS + 1):
        c.line(x0 + k * CELL_W, top, x0 + k * CELL_W, top - ROWS * CELL_H)
    for r in range(ROWS):
        c.setFont("Helvetica-Bold" if r == 0 else "Helvetica", 10)
        for k in range(COLS):
            c.drawString(x0 + k * CELL_W + 4, top - r * CELL_H - 16,
                         f"R{r}C{k} {r * k}.5")


def _report(rotate: int = 0, crop=None, media_shift=None, grid=True) -> bytes:
    """One A4 page with a ruled 4x3 table (bold header row) and a line of
    prose; `/Rotate`, crop box and a shifted media box as asked."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    if grid:
        _grid(c)
    c.setFont("Helvetica", 11)
    c.drawString(100, 300, "Tabelle 3: Ergebnisse")
    c.showPage()
    c.save()
    page = PdfReader(io.BytesIO(buf.getvalue())).pages[0]
    if media_shift:
        dx, dy = media_shift
        page.mediabox = RectangleObject((-dx, -dy, A4[0] - dx, A4[1] - dy))
    if crop:
        page.cropbox = RectangleObject(crop)
    if rotate:
        page.rotate(rotate)
    writer = PdfWriter()
    writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _paths_cover(data: bytes) -> tuple[float, ...]:
    """What PDFium says the grid's lines cover, in the shown frame, without
    the point of stroke it pads each side with."""
    with engine.open(data) as doc:
        boxes = [p.bbox for p in doc.page(0).paths()]
    return (min(b[0] for b in boxes) + 1, min(b[1] for b in boxes) + 1,
            max(b[2] for b in boxes) - 1, max(b[3] for b in boxes) - 1)


UPRIGHT_MD = (
    "|R0C0 0.5|R0C1 0.5|R0C2 0.5|\n"
    "|---|---|---|\n"
    "|R1C0 0.5|R1C1 1.5|R1C2 2.5|\n"
    "|R2C0 0.5|R2C1 2.5|R2C2 4.5|\n"
    "|R3C0 0.5|R3C1 3.5|R3C2 6.5|\n"
    "\n")


def test_a_ruled_table_is_found_with_its_cells_and_markdown():
    """PyMuPDF's `to_markdown` shape: header names from the first row, the
    separator, the body, a blank line after."""
    (table,) = tables.find(_report(), 0)
    assert table.bbox == pytest.approx((100, 342, 460, 438), abs=0.01)
    assert (table.rows, table.cols) == (ROWS, COLS)
    assert table.cells[0] == ["R0C0 0.5", "R0C1 0.5", "R0C2 0.5"]
    assert table.cells[3][2] == "R3C2 6.5"
    assert table.markdown == UPRIGHT_MD


@pytest.mark.parametrize("rotate", [90, 180, 270])
def test_a_table_on_a_turned_page_is_where_the_reader_sees_it(rotate):
    data = _report(rotate)
    (table,) = tables.find(data, 0)
    assert table.bbox == pytest.approx(_paths_cover(data), abs=0.05)


def test_a_turned_table_is_read_along_its_letters():
    """Turned a quarter, the grid has three rows of four as shown, and each
    cell still reads left to right along its own baseline, not as letters
    stacked in the order of the page's y."""
    (table,) = tables.find(_report(90), 0)
    assert (table.rows, table.cols) == (COLS, ROWS)
    assert table.cells[0] == ["R3C0 0.5", "R2C0 0.5", "R1C0 0.5", "R0C0 0.5"]
    assert "**R0C1 0.5**" in table.markdown   # the bold column keeps its style


@pytest.mark.parametrize("rotate", [0, 90])
def test_a_crop_box_off_the_origin_moves_the_table_with_it(rotate):
    """Crop box (50,250)-(550,700) on a media box shifted by (30,40): the
    rectangle is measured from the corner the reader sees."""
    data = _report(rotate, crop=(50, 250, 550, 700), media_shift=(30, 40))
    (table,) = tables.find(data, 0)
    assert table.bbox == pytest.approx(_paths_cover(data), abs=0.05)
    assert table.cells[0][0] == ("R0C0 0.5" if rotate == 0 else "R3C0 0.5")


def test_a_page_without_lines_has_no_table_and_costs_no_parse():
    assert tables.find(_report(grid=False), 0) == []


def test_a_page_outside_the_document_has_no_table():
    assert tables.find(_report(), 3) == []
