"""A crop is drawn where its figure is, on a turned page too.

Two halves of one failure, seen on 2026-08-26 on two crops of one report:
`vision.describe` charged them with "HTTP Error 500: Internal Server Error" on
every scheduler pass, for ever, and the model and the plugin were both fine.

**A turned page has two coordinate systems and MuPDF hands out both.**
`get_image_rects` measures on the unrotated paper, `find_tables` answers in the
rotated page you see, and `get_pixmap(clip=…)` clips in the latter. So a figure
in the lower half of a landscape page — y past the short side — clipped to a
zero-height picture, and writing that PNG raises `FzErrorArgument: code=4:
Invalid bandwriter header dimensions/setup`. Detection turns the raster boxes
now, which puts figures, tables, crops and a viewer's highlight in one space.

**And a rectangle that misses the paper anyway still draws something.** The
sibling door, `render_region` for a block re-read, had that rule from the day it
was written: a box is a measurement, measurements are approximate, and an empty
crop must not fail an item over a rounding error. It is one rule for both
(`graphics.clip_to_page`, which took it over from `pdf.clip_rect`), because two
doors drawing the same paper had no business disagreeing about it. That is what carries the crops already stored
with an unturned rectangle: too much picture, once, instead of an item that
fails for ever.

Neither half is visible from outside without the other: the sentence MuPDF
raised names neither the rectangle nor the page, and it is not a `LookupError`,
so `POST /media` answered a bare 500 and the host wrote the status line against
the item.

Since the plugin reads PDFs through PDFium (`engine`) there is one frame for
everything, the page as shown; the rotation dance is gone, and these tests stay
to say that a turned page still crops, still finds its caption, and still
degrades a lost rectangle to the page (`graphics.clip_to_page`).
"""
from __future__ import annotations

import io

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from mpa_pdf_plugin import engine, graphics

A4 = (595.0, 842.0)


def _report(rotate: int = 0, figure=(60, 200, 500, 600),
            inline: bool = False) -> bytes:
    """One A4 page with a raster figure on it and a numbered caption under it.

    `figure` is in the top-left frame of the upright page. `rotate` sets
    /Rotate, which is what a landscape page in a scanned report is: the same
    content, a page the reader sees turned. `inline` writes the picture into
    the content stream (`BI … EI`) instead of an image object."""
    x0, y0, x1, y1 = figure
    picture = Image.new("RGB", (300, 200), (200, 30, 30))
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    if inline:
        c.drawInlineImage(picture, x0, A4[1] - y1, x1 - x0, y1 - y0)
    else:
        c.drawImage(ImageReader(picture), x0, A4[1] - y1, x1 - x0, y1 - y0)
    c.setFont("Helvetica", 11)
    c.drawString(x0, A4[1] - (y1 + 20), "Abbildung 2: Zugversuch")
    c.showPage()
    c.save()
    page = PdfReader(io.BytesIO(buf.getvalue())).pages[0]
    if rotate:
        page.rotate(rotate)
    writer = PdfWriter()
    writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _whole(data: bytes) -> bytes:
    with engine.open(data) as doc:
        return doc.page(0).render_png(graphics.CROP_DPI)


@pytest.fixture()
def report() -> bytes:
    return _report()


def _size(png: bytes) -> tuple[int, int]:
    return Image.open(io.BytesIO(png)).size


# --- the rectangles that used to raise ---------------------------------------

@pytest.mark.parametrize("bbox,why", [
    ((700, 900, 900, 1100), "wholly off the page"),
    ((300, 100, 200, 300), "corners the wrong way round"),
    ((100, 100, 100, 300), "no width"),
    ((100, 100, 100, 100), "no area"),
])
def test_a_rectangle_the_rasteriser_refuses_still_yields_a_picture(
        report, bbox, why):
    png = graphics.crop(report, 1, bbox)
    width, height = _size(png)
    assert width > 1 and height > 1, why


def test_the_page_is_what_a_lost_rectangle_degrades_to(report):
    """Too much, once, and it says so by what it shows — as against a failed
    item, which says nothing and repeats."""
    assert _size(graphics.crop(report, 1, (700, 900, 900, 1100))) == \
        _size(_whole(report))


def test_corners_the_wrong_way_round_are_the_rectangle_they_meant(report):
    """Normalised, not degraded: (300,100)-(200,300) is a real rectangle
    written backwards, and drawing the whole page for it would throw away a
    crop that is right there."""
    assert _size(graphics.crop(report, 1, (300, 100, 200, 300))) == \
        _size(graphics.crop(report, 1, (200, 100, 300, 300)))


# --- and the ones that always worked, unchanged -------------------------------

def test_a_rectangle_on_the_page_is_drawn_as_it_was(report):
    """150 dpi over 440x400 points: the crop is the rectangle and nothing is
    clamped away."""
    width, height = _size(graphics.crop(report, 1, (60, 200, 500, 600)))
    scale = graphics.CROP_DPI / 72.0
    assert abs(width - 440 * scale) <= 2
    assert abs(height - 400 * scale) <= 2


def test_a_rectangle_hanging_off_the_edge_keeps_the_part_that_is_on_it(report):
    """Clamped, not degraded — the overhang is the approximation, the part on
    the paper is the picture."""
    width, height = _size(graphics.crop(report, 1, (400, 700, 900, 1200)))
    scale = graphics.CROP_DPI / 72.0
    assert abs(width - (A4[0] - 400) * scale) <= 2
    assert abs(height - (A4[1] - 700) * scale) <= 2


def test_a_page_outside_the_document_is_still_a_lookup_error(report):
    """The one failure that IS about the request, and the host's 404. Clamping
    a rectangle must not swallow a page number nobody has."""
    with pytest.raises(LookupError):
        graphics.crop(report, 9, (60, 200, 500, 600))


# --- the page that is turned --------------------------------------------------

#: Low enough that y runs past the short side of a turned A4 (595 pt) — where
#: a figure on a landscape page sits, and where the crop used to fail.
LOW = (140, 600, 440, 800)


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_a_figure_low_on_a_turned_page_is_drawn(rotate):
    """The reported failure. At 90 and 270 the stored rectangle used to clip to
    nothing, and the sentence MuPDF raised never left the container."""
    data = _report(rotate, figure=LOW)
    found = graphics.page_graphics(data, 1)
    assert found, "the figure is detected whichever way the page is turned"
    width, height = _size(graphics.crop(data, 1, found[0]["bbox"]))
    assert width > 1 and height > 1


@pytest.mark.parametrize("rotate", [90, 270])
def test_the_crop_of_a_turned_page_is_the_figure_and_not_the_page(rotate):
    """Not "it draws something" — it draws the RIGHT something. The clamp would
    have degraded to the whole page and nothing downstream could tell."""
    data = _report(rotate, figure=LOW)
    found = graphics.page_graphics(data, 1)
    crop = _size(graphics.crop(data, 1, found[0]["bbox"]))
    whole = _size(_whole(data))
    assert crop != whole
    # 300x200 points of picture, drawn at CROP_DPI, in either orientation.
    scale = graphics.CROP_DPI / 72.0
    assert sorted(crop) == pytest.approx(
        sorted((300 * scale, 200 * scale)), abs=3)


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_the_caption_is_still_found_on_a_turned_page(rotate):
    """The other side of the same coin: the text blocks a caption is looked up
    in used to be measured on the UNROTATED paper, and the rectangle was turned
    back for that one comparison. Both are in the shown frame now, and a
    turned page must still not trade a failing crop for a nameless one."""
    found = graphics.page_graphics(_report(rotate, figure=LOW), 1)
    assert found[0]["caption"] == "Abbildung 2: Zugversuch"
    assert found[0]["ref_no"] == "2"


def test_an_inline_picture_is_a_figure_too():
    """PDFium sees a picture written into the content stream like any other;
    big enough, it is a figure, and it crops to its own size."""
    data = _report(inline=True, figure=LOW)
    found = graphics.page_graphics(data, 1)
    assert [f["kind"] for f in found] == ["figure"]
    assert found[0]["bbox"] == pytest.approx(LOW, abs=0.5)
    assert graphics.has_graphics(data, 1)


@pytest.mark.parametrize("rotate", [0, 90])
def test_the_crop_is_the_size_its_pixel_box_says(rotate):
    """A crop is as many pixels as `engine.pixel_box` covers at the crop's
    resolution — the rounding PyMuPDF drew by until 2026-12-16, so a crop
    cited before the engine changed comes back at the same pixel size."""
    data = _report(rotate, figure=LOW)
    bbox = graphics.page_graphics(data, 1)[0]["bbox"]
    x0, y0, x1, y1 = engine.pixel_box(bbox, graphics.CROP_DPI / 72)
    assert _size(graphics.crop(data, 1, bbox)) == (x1 - x0, y1 - y0)
