"""What the plugin does with an SVG: reads its words, and draws it.

The drawings are written out here as markup rather than committed as files —
an SVG is text, so the fixture IS the readable diff.
"""
from __future__ import annotations

import base64
import gzip
import io

import pytest
from PIL import Image

from mpa_image_plugin import image, plugin, svg

CHART = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"
     xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd"
     width="400" height="200" viewBox="0 0 400 200">
  <title>Kraft-Weg-Diagramm Probe 3</title>
  <desc>Zugversuch nach DIN EN ISO 6892-1</desc>
  <metadata><rdf>Inkscape 1.3, CC-BY</rdf></metadata>
  <style>.axis { font: 10px sans-serif; }</style>
  <script>alert("not content")</script>
  <defs><path id="curve" d="M10 150 C 100 20, 300 20, 390 150"/></defs>
  <rect x="0" y="0" width="200" height="200" fill="#c00"/>
  <text x="10" y="190" class="axis">Weg in mm</text>
  <text x="10" y="20"><tspan x="10" y="20">Kraft</tspan><tspan x="10" y="32">in kN</tspan></text>
  <text x="60" y="60">Streckgrenze <tspan font-weight="bold">R<tspan dx="1">p0,2</tspan></tspan> erreicht</text>
  <text><textPath xlink:href="#curve">Verlauf der Messung</textPath></text>
  <text><tspan sodipodi:role="line">Zeile eins</tspan><tspan sodipodi:role="line">Zeile zwei</tspan></text>
  <g><title>Höchstkraft 41,3 kN</title><circle cx="200" cy="40" r="3"/></g>
  <text x="300" y="190">Größe ä ö ü ß</text>
  <text x="300" y="190">Größe ä ö ü ß</text>
</svg>""".encode()

ICON = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        b'<circle cx="12" cy="12" r="10" fill="none" stroke="black"/></svg>')


class FakeStep:
    def __init__(self, data: bytes, **params):
        self._data = data
        self.params = params

    def fetch(self, item, timeout: int = 60) -> bytes:
        return self._data


def take(data: bytes):
    return plugin._handlers["drawing"](FakeStep(data),
                                       {"id": 1, "type": "mpa/file"})


def draw(data: bytes, **params):
    entry = plugin._media["drawing"]
    return entry["handler"](FakeStep(data, **params),
                            {"id": 1, "type": "image/drawing", "locator": {}})


# --- the text form -------------------------------------------------------------

def test_a_drawing_says_what_its_labels_say():
    """Every label, whole and in the author's order — the axis titles, the
    legend, a tooltip `<title>` that is the only place a value is written."""
    lines = svg.words(CHART).text.split("\n")
    assert lines == [
        "Kraft-Weg-Diagramm Probe 3",
        "Zugversuch nach DIN EN ISO 6892-1",
        "Weg in mm",
        "Kraft",
        "in kN",
        "Streckgrenze Rp0,2 erreicht",
        "Verlauf der Messung",
        "Zeile eins",
        "Zeile zwei",
        "Höchstkraft 41,3 kN",
        "Größe ä ö ü ß",
    ]


def test_code_styling_and_editor_metadata_are_not_words():
    """A script, a stylesheet and the RDF block every editor writes are in the
    file and are not something the drawing says — in the index they would be
    found as though they were."""
    text = svg.words(CHART).text
    assert "alert" not in text
    assert "sans-serif" not in text
    assert "Inkscape" not in text


def test_the_caption_is_the_drawings_own_title_and_description():
    """Only the root's: a `<title>` on one dot of the chart is a label, not
    what the whole drawing is."""
    assert svg.words(CHART).caption == (
        "Kraft-Weg-Diagramm Probe 3\nZugversuch nach DIN EN ISO 6892-1")


def test_a_drawing_becomes_one_item_with_its_words_as_text():
    """The step that makes the SVG an item hands its words over as a reading —
    which is what the platform publishes, indexes and embeds — and its caption
    as the grounding a describing model gets."""
    result = take(CHART)
    assert result.outcome == "out"
    [made] = result.items
    assert made.locator == {}
    assert made.text.startswith("Kraft-Weg-Diagramm Probe 3\n")
    assert "Höchstkraft 41,3 kN" in made.text
    assert made.meta["kind"] == "drawing"
    assert made.meta["caption"].startswith("Kraft-Weg-Diagramm Probe 3")
    assert (made.meta["width"], made.meta["height"]) == (400, 200)
    assert made.meta["sized"] is True
    assert made.meta["words"] == len(made.text.split())


def test_a_drawing_without_words_is_a_drawing_and_not_an_error():
    """Most icons have no text. Empty is the honest reading, and there is no
    caption to invent."""
    result = take(ICON)
    assert result.outcome == "out"
    [made] = result.items
    assert made.text == ""
    assert "caption" not in made.meta


def test_without_a_title_the_first_labels_are_the_caption():
    """A chart nobody gave a title still has an axis that says what it is."""
    data = (b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
            b'<text>Temperatur in Grad Celsius</text></svg>')
    [made] = take(data).items
    assert made.meta["caption"] == "Temperatur in Grad Celsius"


def test_a_huge_list_of_labels_is_clipped_and_says_so(monkeypatch):
    monkeypatch.setattr(svg, "MAX_TEXT_CHARS", 40)
    labels = b"".join(b"<text>Bauteil %d</text>" % i for i in range(20))
    data = b'<svg xmlns="http://www.w3.org/2000/svg">' + labels + b"</svg>"
    said = svg.words(data)
    assert said.clipped
    assert len(said.text) <= 40
    assert said.text.endswith(tuple("0123456789"))     # cut at a line
    [made] = take(data).items
    assert made.meta["text_clipped"] is True


# --- what is refused ------------------------------------------------------------

@pytest.mark.parametrize("data", [
    b"",
    b"<html><body>404 Not Found</body></html>",
    b"not xml at all",
    b'<svg xmlns="http://www.w3.org/2000/svg"><unclosed></svg>',
], ids=["empty", "html", "garbage", "broken"])
def test_bytes_that_are_not_an_svg_settle_on_the_error_port(data):
    """A renderer may draw an HTML page saved as `.svg` (MuPDF did), and the
    platform would describe it as a drawing. The root is checked first, and a refusal fails
    the one item with a reason rather than raising."""
    result = take(data)
    assert result.outcome == "error"
    assert result.detail["reason"]


def test_an_entity_bomb_is_refused_before_anything_is_drawn():
    """Ten levels of ten — a billion `lol`s from a few hundred bytes. The XML
    parser's amplification limit refuses it; nothing reaches the renderer."""
    entities = "".join(
        f'<!ENTITY l{i} "{("&l%d;" % (i - 1)) * 10}">' if i else
        '<!ENTITY l0 "lol">' for i in range(10))
    bomb = (f'<?xml version="1.0"?><!DOCTYPE svg [{entities}]>'
            f'<svg xmlns="http://www.w3.org/2000/svg"><text>&l9;</text></svg>'
            ).encode()
    assert take(bomb).outcome == "error"


def test_a_gzip_bomb_is_refused_at_the_ceiling(monkeypatch):
    monkeypatch.setattr(svg, "MAX_INFLATED_BYTES", 1024)
    bomb = gzip.compress(b'<svg xmlns="http://www.w3.org/2000/svg">'
                         + b" " * 100_000 + b"</svg>")
    with pytest.raises(image.Unreadable):
        svg.inflate(bomb)


def test_an_svgz_is_the_same_drawing():
    assert svg.words(gzip.compress(CHART)) == svg.words(CHART)
    assert take(gzip.compress(CHART)).outcome == "out"


# --- the picture form ------------------------------------------------------------

def test_a_drawing_is_rendered_to_the_requested_edge():
    """Exactly the requested edge, keeping the aspect ratio."""
    drawn = draw(CHART, max_px=512)
    assert drawn.media_type == "image/png"
    facts = image.facts(drawn.data)
    assert (facts.width, facts.height) == (512, 256)


def test_a_small_vector_is_drawn_large():
    """A 24-unit icon at 24 pixels is a smudge to a vision model. A vector has
    the detail, so — unlike a raster — it is drawn up to the size asked for."""
    facts = image.facts(draw(ICON, max_px=1024).data)
    assert (facts.width, facts.height) == (1024, 1024)


def test_a_drawing_without_a_background_arrives_on_white():
    """Nearly every SVG has a transparent background; dropped onto black it
    would be black lines on black. Opaque, RGB, white where nothing is drawn —
    and the drawn red rectangle is still red."""
    drawn = draw(CHART, max_px=400)
    facts = image.facts(drawn.data)
    assert facts.colorspace == "rgb" and not facts.alpha
    pix = Image.open(io.BytesIO(drawn.data))
    assert pix.getpixel((390, 100)) == (255, 255, 255)
    assert pix.getpixel((100, 100)) == (204, 0, 0)


def test_a_drawing_asked_for_at_its_own_size_is_capped(monkeypatch):
    """`max_px=0` is the drawing's declared size — and a CAD export that
    declares a hundred thousand units is not drawn as a gigabyte of white."""
    assert image.facts(svg.render(CHART, max_px=0)).width == 400
    monkeypatch.setattr(svg, "CEILING_PX", 300)
    huge = (b'<svg xmlns="http://www.w3.org/2000/svg" width="100000"'
            b' height="50000"><rect width="10" height="10"/></svg>')
    facts = image.facts(svg.render(huge, max_px=0))
    assert (facts.width, facts.height) == (300, 150)


def test_an_external_image_is_not_fetched(tmp_path, monkeypatch):
    """A drawing is what its bytes are. An `<image>` pointing at a server or
    at the plugin's own disk is not drawn — resvg would read a path, absolute
    or relative to the working directory, so the reference is removed before
    it sees the markup — and the rest is still drawn."""
    red = tmp_path / "red.png"
    Image.new("RGB", (10, 10), (255, 0, 0)).save(red)
    monkeypatch.chdir(tmp_path)
    data = ('<svg xmlns="http://www.w3.org/2000/svg"'
            ' xmlns:xlink="http://www.w3.org/1999/xlink" width="20" height="20">'
            f'<image href="{red}" width="10" height="10"/>'
            f'<image xlink:href="{red}" x="10" width="10" height="10"/>'
            '<image href="red.png" y="10" width="10" height="10"/>'
            f'<filter id="f"><feImage href="{red}"/></filter>'
            '<rect x="10" y="10" width="10" height="10" fill="#000"/>'
            '<image href="http://example.invalid/x.png" width="10" height="10"/>'
            '</svg>').encode()
    pix = Image.open(io.BytesIO(svg.render(data, max_px=20)))
    assert pix.getpixel((15, 15)) == (0, 0, 0)
    for corner in ((5, 5), (15, 5), (5, 15)):
        assert pix.getpixel(corner) == (255, 255, 255), corner


def test_a_raster_spelled_out_in_the_drawing_is_drawn():
    """A `data:` URI is part of the drawing's own bytes, so it is drawn."""
    out = io.BytesIO()
    Image.new("RGB", (4, 4), (0, 0, 255)).save(out, "PNG")
    uri = "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()
    data = (f'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8">'
            f'<image href="{uri}" width="8" height="8"/></svg>').encode()
    pix = Image.open(io.BytesIO(svg.render(data, max_px=8)))
    assert pix.getpixel((4, 4)) == (0, 0, 255)


def test_a_drawing_that_names_no_size_is_laid_out_as_it_always_was():
    """MuPDF laid an unsized drawing out on a US Letter page in points and
    read a length in points; `image:drawing` kept its version, so the size it
    reports — and the page a rendering shows — are still those."""
    body = '<rect width="5" height="5"/>'
    cases = {
        "": (612.0, 792.0, False),
        ' width="200"': (200.0, 792.0, False),
        ' viewBox="0 0 200 100"': (200.0, 100.0, True),
        ' width="100%" height="50%" viewBox="0 0 200 100"': (612.0, 396.0, True),
        ' width="210mm" height="1in"': (595.28, 72.0, True),
        ' width="12pt" height="2pc"': (12.0, 24.0, True),
    }
    for attrs, expected in cases.items():
        data = (f'<svg xmlns="http://www.w3.org/2000/svg"{attrs}>{body}'
                '</svg>').encode()
        facts = svg.facts(data)
        assert (facts.width, facts.height, facts.sized) == expected, attrs
    drawn = image.facts(svg.render(
        f'<svg xmlns="http://www.w3.org/2000/svg">{body}</svg>'.encode(),
        max_px=0))
    assert (drawn.width, drawn.height) == (612, 792)


@pytest.mark.parametrize("size", ["0", "-5", "auto", "200 ", "10PX"])
def test_a_size_that_is_no_length_is_a_zero_sized_drawing(size):
    data = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}"'
            f' height="10"/>').encode()
    assert take(data).detail["reason"] == "zero-sized drawing"


# --- what it says about itself ----------------------------------------------------

def test_the_drawing_type_has_a_picture_and_hangs_off_the_file():
    types = plugin.manifest()["presentation"]["content_types"]
    drawing = next(t for t in types if t["id"] == "drawing")
    assert drawing["visual"] == "drawn"
    assert drawing["parent"] == "mpa/file"
    assert drawing["locator"] == {}


def test_svg_is_claimed_and_divides_into_drawings():
    [claim] = [f for f in plugin.manifest()["presentation"]["file_types"]
               if f["content_type"] == "image/svg+xml"]
    assert claim["extensions"] == [".svg", ".svgz"]
    assert claim["subdivides"] == "drawing"


def test_the_drawing_step_declares_the_text_it_returns():
    """Undeclared text is refused by the host, and a producer that did not say
    it reads is never in the running for publication."""
    nodes = plugin.manifest()["analysis"]["nodes"]
    drawing = next(n for n in nodes if n["kind"] == "drawing")
    assert drawing["text"] is True
    assert drawing["output_type"] == "drawing"
    extract = next(n for n in nodes if n["kind"] == "extract")
    assert not extract.get("text"), "a photograph still has no words"


def test_readiness_reports_whether_svg_can_be_drawn():
    ids = {c.id: c.ok for c in plugin._readiness()}
    assert ids["svg"] is True
