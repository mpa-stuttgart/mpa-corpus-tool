"""The PDF engine (`mpa_pdf_plugin.engine`): PDFium, measured in the frame of
the page as shown, and in the unrotated frame PyMuPDF measured in, where crops
and OCR pages stored before 2026-12-16 are."""
from __future__ import annotations

import io
import os
import random
import threading

import pytest
import reportlab
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from mpa_pdf_plugin import engine

A4 = (595.28, 841.89)
VERA = os.path.join(os.path.dirname(reportlab.__file__), "fonts", "Vera.ttf")
pdfmetrics.registerFont(TTFont("Vera", VERA))
LINE = "Zugversuch nach DIN EN ISO 6892-1"
WORDS = ("Zugversuch nach DIN EN ISO 6892-1 Probe Härte Gefüge Prüfbericht "
         "Streckgrenze Bruchdehnung Kerbschlagbiegeversuch").split()


def _pdf(draw, size=A4, rotate=0, crop=None, **options) -> bytes:
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=size, **options)
    if rotate:
        cv.setPageRotation(rotate)
    if crop:
        cv.setCropBox(crop)
    draw(cv)
    cv.showPage()
    cv.save()
    return out.getvalue()


def _picture(w=60, h=40) -> ImageReader:
    return ImageReader(Image.new("RGB", (w, h), (20, 120, 200)))


def _mixed(cv) -> None:
    """Six fonts, a picture, a frame with a rule. Kept below y=580 so that a
    page reportlab turns (it swaps the media box) still shows all of it."""
    y = 560
    for font, size in [("Helvetica", 12), ("Times-Roman", 10), ("Courier", 9),
                       ("Helvetica-Bold", 14), ("Times-Italic", 11),
                       ("Vera", 12)]:
        cv.setFont(font, size)
        cv.drawString(60, y, f"{y} {LINE}")
        y -= 30
    cv.drawImage(_picture(), 400, 150, width=180, height=120)
    cv.rect(60, 100, 200, 150)
    cv.line(60, 175, 260, 175)


def _reading(cv) -> None:
    cv.setFont("Helvetica", 12)
    cv.drawString(72, 700, "Spannung ")
    cv.setFont("Symbol", 12)
    cv.drawString(130, 700, "σ≤α")
    cv.setFont("Vera", 12)
    cv.drawString(72, 670, "ﬁnden")
    cv.setFont("Helvetica", 12)
    cv.drawString(72, 640, "Zug-")
    cv.drawString(72, 626, "versuch")
    cv.setFont("Times-BoldItalic", 12)
    cv.drawString(72, 600, "fett kursiv")


def _forms(cv) -> None:
    """A picture drawn through a Form XObject, scaled and moved, and one
    placed directly."""
    cv.beginForm("logo")
    cv.drawImage(_picture(40, 30), 10, 20, width=80, height=60)
    cv.endForm()
    cv.saveState()
    cv.translate(200, 300)
    cv.scale(2, 2)
    cv.doForm("logo")
    cv.restoreState()
    cv.drawImage(_picture(40, 30), 50, 700, width=100, height=50)


def _dense(cv) -> None:
    random.seed(7)
    cv.setFont("Times-Roman", 8)
    for i in range(85):
        cv.drawString(40, 810 - i * 9.3,
                      " ".join(random.choice(WORDS) for _ in range(12)))


def _hand_written_form() -> bytes:
    """A form with its own /Matrix, which reportlab does not write: the image
    lands at (5, 7) in the form, the form at 2× from (100, 200)."""
    def stream(head: bytes, body: bytes) -> bytes:
        return (b"<< " + head + b" /Length %d >>\nstream\n" % len(body)
                + body + b"\nendstream")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 500]"
        b" /Resources << /XObject << /F1 5 0 R >> >> /Contents 4 0 R >>",
        stream(b"", b"q 2 0 0 2 100 200 cm /F1 Do Q"),
        stream(b"/Type /XObject /Subtype /Form /BBox [0 0 100 100]"
               b" /Matrix [1 0 0 1 5 7] /Resources << /XObject << /Im1 6 0 R >> >>",
               b"q 40 0 0 30 0 0 cm /Im1 Do Q"),
        stream(b"/Type /XObject /Subtype /Image /Width 4 /Height 3"
               b" /ColorSpace /DeviceRGB /BitsPerComponent 8", bytes(36)),
    ]
    out, offsets = bytearray(b"%PDF-1.7\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, xref))
    return bytes(out)


def _near(a, b, tol=0.01) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


# -- frames -------------------------------------------------------------------

def test_a_page_is_measured_as_it_is_shown():
    with engine.open(_pdf(_mixed)) as doc:
        assert doc.page_count == 1
        assert _near(doc.page(0).rect, (0, 0, *A4))
    # reportlab turns the media box with the page: the paper is landscape,
    # the page as shown portrait again.
    with engine.open(_pdf(_mixed, rotate=90)) as doc:
        page = doc.page(0)
        assert page.rotation == 90 and _near(page.rect, (0, 0, *A4))
    with engine.open(_pdf(_mixed, crop=(40, 60, 500, 780))) as doc:
        assert _near(doc.page(0).rect, (0, 0, 460, 720))


def test_a_character_sits_where_it_was_drawn():
    with engine.open(_pdf(_reading)) as doc:
        chars = doc.page(0).chars()
    first = chars[0]
    assert first.text == "S" and first.font == "Helvetica" and first.size == 12
    assert _near(first.origin, (72, A4[1] - 700))
    assert first.bbox[0] == pytest.approx(72, abs=0.01)
    assert first.bbox[1] < A4[1] - 700 < first.bbox[3]      # baseline inside
    assert first.angle == 0 and not first.generated


def test_a_crop_box_moves_the_origin_and_a_rotation_turns_the_page():
    def one(cv):
        cv.setFont("Helvetica", 12)
        cv.drawString(100, 300, "X")
    with engine.open(_pdf(one, crop=(40, 60, 500, 580))) as doc:
        assert _near(doc.page(0).chars()[0].origin, (60, 280))
    with engine.open(_pdf(one, rotate=90)) as doc:
        page = doc.page(0)
        x = page.chars()[0]
        # Unrotated (PyMuPDF's text frame): 100 from the left, 300 up a
        # paper A4[0] high; turned clockwise, that is A4[0] - 300 across.
        assert _near(page.to_unrotated((*x.origin, *x.origin))[:2],
                     (100, A4[0] - 300))
        assert _near(x.origin, (300, 100))
        assert x.angle == 270                # reads top to bottom
        box = (10.0, 20.0, 50.0, 80.0)
        assert _near(page.from_unrotated(page.to_unrotated(box)), box)


# -- text -----------------------------------------------------------------------

def test_what_pdfium_reads_is_as_documented():
    with engine.open(_pdf(_reading)) as doc:
        page = doc.page(0)
        chars = page.chars()
        text = page.text()
    shown = "".join(c.text for c in chars)
    assert "σ≤α" in shown                    # the Symbol font, decoded
    assert "finden" in shown                 # ﬁ comes apart …
    f, i = [c for c in chars if c.font == "BitstreamVeraSans-Roman"][:2]
    assert (f.text, i.text) == ("f", "i") and f.bbox == i.bbox   # … one box
    hyphen = next(c for c in chars if c.hyphen)
    assert hyphen.text == "-"
    after = chars[hyphen.index + 1]
    assert after.text == "v" and not after.generated   # no break after it
    breaks = [c for c in chars if c.text in "\r\n"]
    assert breaks and all(c.generated and c.bbox is None for c in breaks)
    assert "Zug-\nversuch" in text and "\r" not in text


def test_a_font_says_bold_and_italic():
    with engine.open(_pdf(_reading)) as doc:
        chars = doc.page(0).chars()
    styled = next(c for c in chars if c.font == "Times-BoldItalic")
    plain = next(c for c in chars if c.font == "Helvetica")
    assert styled.bold and styled.italic and not plain.bold
    assert next(c for c in chars if c.font == "Symbol").symbolic


def test_a_baseline_reads_counter_clockwise_as_shown():
    """Text set upwards is 90°, downwards 270°, on the page as shown: a
    page turned clockwise turns its text with it."""
    def turned(cv):
        cv.setFont("Helvetica", 12)
        for angle, at in ((90, (100, 300)), (-90, (200, 300))):
            cv.saveState()
            cv.translate(*at)
            cv.rotate(angle)
            cv.drawString(0, 0, "Hoch" if angle > 0 else "Runter")
            cv.restoreState()
    for rotate, up, down in ((0, 90, 270), (90, 0, 180), (180, 270, 90),
                             (270, 180, 0)):
        with engine.open(_pdf(turned, rotate=rotate)) as doc:
            angles = {c.text: c.angle for c in doc.page(0).chars()
                      if c.text in "HR"}
        assert angles == {"H": up, "R": down}, rotate


def test_a_weight_pdfium_made_up_is_not_bold(monkeypatch):
    """PDFium gives a roman cut a weight of 700 and more where the font
    descriptor names none; bold is the flag or the name."""
    monkeypatch.setattr(engine.raw, "FPDFText_GetFontWeight",
                        lambda tp, i: 748)
    with engine.open(_pdf(_reading)) as doc:
        chars = doc.page(0).chars()
    assert next(c for c in chars if c.font == "Helvetica").weight == 748
    assert not next(c for c in chars if c.font == "Helvetica").bold
    assert next(c for c in chars if c.font == "Times-BoldItalic").bold


def test_a_size_pdfium_does_not_know_is_read_off_the_box(monkeypatch):
    monkeypatch.setattr(engine.raw, "FPDFText_GetFontSize", lambda tp, i: 1.0)
    with engine.open(_pdf(_reading)) as doc:
        first = doc.page(0).chars()[0]
    assert first.text == "S"
    assert first.size == pytest.approx(first.bbox[3] - first.bbox[1], abs=1e-3)
    assert 10 < first.size < 16             # drawn at 12


def test_a_run_is_one_text_object():
    with engine.open(_pdf(_reading)) as doc:
        chars = [c for c in doc.page(0).chars() if not c.generated]
    runs: dict[int, set[tuple]] = {}
    for c in chars:
        runs.setdefault(c.run, set()).add((c.font, c.size))
    assert len(runs) >= 5 and all(len(v) == 1 for v in runs.values())


def test_text_past_the_paper_is_left_out_unless_asked_for():
    def long(cv):
        cv.setFont("Helvetica", 12)
        cv.drawString(500, 400, "abcdefghijklmnopqrstuvwxyz")
    with engine.open(_pdf(long)) as doc:
        page = doc.page(0)
        clipped, everything = page.chars(), page.chars(clip=False)
    assert len(clipped) < len(everything)
    assert all(c.bbox[0] < page.width for c in clipped)


def test_fonts_are_named_without_their_subset_prefix():
    with engine.open(_pdf(_reading)) as doc:
        fonts = doc.page(0).fonts()
    assert fonts == sorted(["Helvetica", "Symbol", "BitstreamVeraSans-Roman",
                            "Times-BoldItalic"])


# -- objects --------------------------------------------------------------------

def test_an_image_in_a_form_is_found_where_it_is_drawn():
    with engine.open(_pdf(_forms)) as doc:
        found = doc.page(0).images()
    h = A4[1]
    assert [(p.width, p.height) for p in found] == [(40, 30), (40, 30)]
    assert _near(found[0].bbox, (220, h - 460, 380, h - 340))
    assert _near(found[1].bbox, (50, h - 750, 150, h - 700))
    with engine.open(_hand_written_form()) as doc:
        (only,) = doc.page(0).images()
    # (0..40, 0..30) + (5, 7), times 2, plus (100, 200); 500 high.
    assert _near(only.bbox, (110, 500 - 274, 190, 500 - 214))


def test_paths_are_counted_with_their_bounds():
    with engine.open(_pdf(_mixed)) as doc:
        paths = doc.page(0).paths()
    assert len(paths) == 2 and all(p.stroked for p in paths)
    frame = max(paths, key=lambda p: p.bbox[2] - p.bbox[0] + p.bbox[3] - p.bbox[1])
    # PDFium widens the bounds by the stroke width (1 pt here) on each side.
    assert _near(frame.bbox, (59, A4[1] - 251, 261, A4[1] - 99), tol=0.01)


# -- pixels ---------------------------------------------------------------------

def test_a_pixel_box_is_rounded_as_mupdf_rounds_it():
    zoom = 200 / 72
    assert engine.pixel_box((0, 0, 72, 72), zoom) == (0, 0, 200, 200)
    # Within a thousandth of a pixel of the edge is that edge …
    edge = 100 / zoom
    assert engine.pixel_box((edge + 1e-5, 0, edge * 2 - 1e-5, 1), zoom)[::2] == (100, 200)
    # … beyond it is the next pixel out.
    assert engine.pixel_box((edge + 0.01, 0, edge * 2 + 0.01, 1), zoom)[::2] == (100, 201)


def test_a_render_shows_the_page_where_it_is():
    def block(cv):
        cv.rect(100, A4[1] - 300, 200, 100, stroke=0, fill=1)   # (100,200)-(300,300)
    with engine.open(_pdf(block)) as doc:
        page = doc.page(0)
        whole = page.render(72)
        part = page.render(144, clip=(90, 190, 310, 310))
        png = page.render_png(100, clip=(-50, -50, 120, 220))
    assert (whole.width, whole.height, whole.mode) == (596, 842, "RGB")
    pixel = whole.image().getpixel
    assert pixel((200, 250)) == (0, 0, 0) and pixel((50, 50)) == (255, 255, 255)
    assert (part.width, part.height) == (440, 240)
    assert part.image().getpixel((220, 120)) == (0, 0, 0)
    assert part.image().getpixel((5, 5)) == (255, 255, 255)
    image = Image.open(io.BytesIO(png))
    assert image.size == (167, 306)                 # cut to the paper first
    assert round(image.info["dpi"][0]) == 100


def test_a_render_with_alpha_is_transparent_behind():
    with engine.open(_pdf(_mixed)) as doc:
        raster = doc.page(0).render(30, alpha=True)
    assert raster.mode == "RGBA"
    assert raster.image().getpixel((1, 1))[3] == 0


def test_a_clip_that_misses_the_page_is_refused():
    with engine.open(_pdf(_mixed)) as doc, pytest.raises(ValueError):
        doc.page(0).render(72, clip=(700, 900, 800, 1000))


# -- documents ------------------------------------------------------------------

def test_the_keywords_are_read():
    def stamped(cv):
        cv.setKeywords("mpa-searchable dpi=200 lang=deu")
        cv.setTitle("Prüfbericht")
    with engine.open(_pdf(stamped)) as doc:
        meta = doc.metadata()
    assert meta["keywords"] == "mpa-searchable dpi=200 lang=deu"
    assert meta["title"] == "Prüfbericht"
    assert set(meta) >= {"author", "subject", "creator", "producer",
                         "creationDate", "modDate"}


@pytest.mark.parametrize("data", [b"", b"not a pdf at all", b"%PDF-1.7\n%%EOF"])
def test_what_is_no_pdf_is_a_pdf_error(data):
    with pytest.raises(engine.PdfError), engine.open(data):
        pass
    assert issubclass(engine.PdfError, RuntimeError)


def test_a_password_is_a_pdf_error_and_an_owner_lock_is_not():
    from reportlab.lib.pdfencrypt import StandardEncryption
    locked = _pdf(_mixed, encrypt=StandardEncryption("user", "owner"))
    with pytest.raises(engine.PdfError, match="password"), engine.open(locked):
        pass
    owned = _pdf(_mixed, encrypt=StandardEncryption("", "owner"))
    with engine.open(owned) as doc:
        assert doc.encrypted and "Zugversuch" in doc.page(0).text()


def test_a_truncated_pdf_is_read_or_refused_but_never_crashes():
    data = _pdf(_dense)
    for cut in (len(data) // 3, len(data) // 2, len(data) - 40):
        try:
            with engine.open(data[:cut]) as doc:
                for page in doc.pages():
                    page.chars()
                    page.render(20)
        except engine.PdfError:
            pass


def test_a_page_past_the_end_is_an_index_error():
    with engine.open(_pdf(_mixed)) as doc, pytest.raises(IndexError):
        doc.page(1)


def test_many_threads_read_many_documents_at_once():
    """PDFium is not thread-safe: without the lock this crashes the process
    or garbles a page; with it every thread reads what one thread reads."""
    datas = [_pdf(_dense), _pdf(_mixed), _pdf(_forms)]

    def reading(data):
        with engine.open(data) as doc:
            page = doc.page(0)
            return ("".join(c.text for c in page.chars()),
                    page.render(50).samples, len(page.images()))

    expected = [reading(d) for d in datas]
    failures: list[str] = []
    shared = engine.open(datas[0])
    doc = shared.__enter__()

    def work(n: int) -> None:
        for k in range(6):
            i = (n + k) % len(datas)
            if reading(datas[i]) != expected[i]:
                failures.append(f"thread {n}, document {i}")
            if "".join(c.text for c in doc.page(0).chars()) != expected[0][0]:
                failures.append(f"thread {n}, shared document")

    threads = [threading.Thread(target=work, args=(n,)) for n in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    shared.__exit__(None, None, None)
    assert failures == []


# -- in every frame -------------------------------------------------------------
# Until 2026-12-16 these were held to what PyMuPDF answered on the same pages;
# they are held to where reportlab drew now, in the unrotated frame PyMuPDF
# measured in (crops and OCR pages stored before then are in it).

LAYOUTS = {"plain": {}, "rotate 90": {"rotate": 90}, "rotate 180": {"rotate": 180},
           "rotate 270": {"rotate": 270}, "crop box": {"crop": (40, 60, 500, 780)},
           "crop box, rotate 90": {"rotate": 90, "crop": (40, 60, 500, 780)}}
#: The lines of `_mixed`: baseline and size.
MIXED_LINES = [(560, 12), (530, 10), (500, 9), (470, 14), (440, 11), (410, 12)]


def _drawn_corner(layout: dict) -> tuple[float, float]:
    """(left, top) of the unrotated frame in reportlab's coordinates: the crop
    box's corner, cut to the paper, which reportlab turns with the page."""
    paper = A4[0] if layout.get("rotate", 0) in (90, 270) else A4[1]
    x0, _, _, y1 = layout.get("crop", (0, 0, 0, paper))
    return x0, min(y1, paper)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_chars_sit_where_they_were_drawn_in_every_frame(layout):
    """Every visible character of `_mixed` is read, and each line starts at
    the point it was drawn at, in its font's size."""
    left, top = _drawn_corner(LAYOUTS[layout])
    with engine.open(_pdf(_mixed, **LAYOUTS[layout])) as doc:
        page = doc.page(0)
        ours = [c for c in page.chars() if not c.generated
                and not c.text.isspace()]
        origins = [(page.to_unrotated((*c.origin, *c.origin))[:2], c.size)
                   for c in ours]
    drawn = "".join(f"{y} {LINE}" for y, _ in MIXED_LINES)
    assert len(ours) == len(drawn.replace(" ", ""))
    for y, size in MIXED_LINES:
        assert any(_near(at, (60 - left, top - y), tol=0.3) and got == size
                   for at, got in origins), (layout, y)


def test_a_dense_page_has_every_character_it_was_drawn_with():
    random.seed(7)
    drawn = "".join(" ".join(random.choice(WORDS) for _ in range(12))
                    for _ in range(85))
    with engine.open(_pdf(_dense)) as doc:
        ours = [c.text for c in doc.page(0).chars() if not c.text.isspace()]
    assert sorted(ours) == sorted(drawn.replace(" ", ""))


@pytest.mark.parametrize("layout", LAYOUTS)
def test_the_picture_covers_its_rectangle_in_every_frame(layout):
    left, top = _drawn_corner(LAYOUTS[layout])
    with engine.open(_pdf(_mixed, **LAYOUTS[layout])) as doc:
        page = doc.page(0)
        (only,) = [page.to_unrotated(p.bbox) for p in page.images()]
    assert _near(only, (400 - left, top - 270, 580 - left, top - 150))


@pytest.mark.parametrize("layout", LAYOUTS)
def test_a_render_is_its_pixel_box_and_shows_the_picture(layout):
    """Every dpi and clip (cut to the page first) renders to the pixel size
    `pixel_box` says, and the picture is drawn where the page says it is."""
    data = _pdf(_mixed, **LAYOUTS[layout])
    rng = random.Random(3)
    with engine.open(data) as doc:
        page = doc.page(0)
        (picture,) = page.images()
        for dpi in (72, 96, 110, 150, 200, 300):
            x0, y0 = rng.uniform(-20, page.width - 10), rng.uniform(-20, page.height - 10)
            for clip in (None, (x0, y0, x0 + rng.uniform(5, 300),
                                y0 + rng.uniform(5, 300))):
                x0_, y0_, x1_, y1_ = clip or page.rect
                cut = (max(x0_, 0), max(y0_, 0), min(x1_, page.width),
                       min(y1_, page.height))
                px = engine.pixel_box(cut, dpi / 72)
                ours = page.render(dpi, clip)
                assert (ours.width, ours.height) == (px[2] - px[0], px[3] - px[1]), (dpi, clip)
        whole = page.render(72).image()
    bx0, by0, bx1, by1 = picture.bbox
    assert whole.getpixel((int((bx0 + bx1) / 2), int((by0 + by1) / 2))) == \
        pytest.approx((20, 120, 200), abs=3)


def test_a_form_field_is_drawn():
    def field(cv):
        cv.acroForm.textfield(name="pruefer", value="Prüfer Mustermann", x=100,
                              y=600, width=300, height=40, fontSize=20)
    data = _pdf(field)
    with engine.open(data) as doc:
        ours = doc.page(0).render(100, (90, 180, 420, 260)).samples
    assert sum(1 for v in ours[::3] if v < 128) > 1000
