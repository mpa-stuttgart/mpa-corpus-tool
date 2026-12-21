"""What the plugin does to real bytes.

Rasters are made here rather than committed: a test fixture that is a binary
blob is a fixture nobody can read the diff of, and Pillow can draw and write
everything these tests need.
"""
from __future__ import annotations

import io

import pytest
from PIL import Image, ImageCms, ImageDraw

from mpa_image_plugin import V_DRAWING, V_EXTRACT, image, plugin, svg

RED = (204, 26, 26)


def picture(width: int, height: int, *, alpha: bool = False,
            mode: str = "RGB") -> Image.Image:
    """White (or transparent), with the left half red."""
    img = Image.new("RGBA" if alpha else "RGB", (width, height),
                    (0, 0, 0, 0) if alpha else (255, 255, 255))
    ImageDraw.Draw(img).rectangle([0, 0, width // 2 - 1, height - 1],
                                  fill=RED)
    return img if mode == "RGB" or alpha else img.convert(mode)


def encode(img: Image.Image, fmt: str = "PNG", **options) -> bytes:
    out = io.BytesIO()
    img.save(out, fmt, **options)
    return out.getvalue()


def raster(width: int, height: int, *, alpha: bool = False) -> bytes:
    return encode(picture(width, height, alpha=alpha))


class FakeStep:
    """A step that already has the bytes — the host fetches them in real life
    and the handler's own logic is what is under test here."""

    def __init__(self, data: bytes, **params):
        self._data = data
        self.params = params

    def fetch(self, item, timeout: int = 60) -> bytes:
        return self._data


def run(kind: str, data: bytes, **params):
    """One node handler, called the way the SDK calls it."""
    handler = plugin._handlers[kind]
    return handler(FakeStep(data, **params), {"id": 1, "type": "mpa/file"})


def draw(data: bytes, **params):
    """The media handler, called the way the SDK calls it — through the
    registry `Plugin.render` reads, so a handler registered under the wrong
    content type fails here rather than at the first viewer."""
    entry = plugin._media["picture"]
    return entry["handler"](FakeStep(data, **params),
                            {"id": 1, "type": "image/picture", "locator": {}})


# --- reading ------------------------------------------------------------------

def test_an_image_file_becomes_exactly_one_picture():
    """One file, one picture. Not a page, not a crop — the item IS the file,
    which is why its locator is empty and its parent is `mpa/file`."""
    result = run("extract", raster(400, 300))
    assert result.outcome == "out"
    assert len(result.items) == 1
    made = result.items[0]
    assert made.locator == {}
    # No text: a picture has none until something has looked at it, and the
    # filename dressed as content would be a path in the search index.
    assert made.text == ""
    assert made.meta["kind"] == "image"
    assert (made.meta["width"], made.meta["height"]) == (400, 300)


def test_bytes_that_are_not_an_image_settle_on_the_error_port():
    """A `.png` that is HTML from a failed download is a real thing to meet in
    a mirrored share. It fails ONE item, with a reason, rather than raising —
    a raise here would be read as the plugin being down and would back the
    scheduler off the whole slice."""
    result = run("extract", b"<html>404</html>")
    assert result.outcome == "error"
    assert result.detail["reason"]


def test_an_absurd_raster_is_refused_with_its_size_visible():
    """A scanner left at 4800 dpi. Refused at the door rather than decoded once
    per slice by every vision step downstream, and the numbers travel so the
    runs page shows a ceiling rather than a silent skip."""
    result = run("extract", raster(3000, 2000), max_megapixels=1.0)
    assert result.outcome == "error"
    assert result.detail["reason"] == "too large"
    assert result.detail["megapixels"] == pytest.approx(6.0, abs=0.05)
    assert result.detail["limit"] == 1.0


def test_the_ceiling_can_be_turned_off():
    """Zero means no ceiling — a deployment that really does hold gigapixel
    mosaics says so in the node, and the change lands in the fingerprint."""
    assert run("extract", raster(3000, 2000), max_megapixels=0).outcome == "out"


# --- drawing ------------------------------------------------------------------

def test_a_drawing_is_capped_on_its_longest_edge():
    """Exactly the cap, not the nearest power of two below it: a model that
    could have had 2048 pixels should not be given 781."""
    drawn = draw(raster(3000, 1000), max_px=512)
    assert image.facts(drawn.data).width == 512
    assert drawn.media_type == "image/png"


def test_a_small_raster_is_not_blown_up():
    """Upscaling makes a picture look like it carries detail it does not."""
    drawn = draw(raster(120, 90), max_px=2048)
    assert (image.facts(drawn.data).width,
            image.facts(drawn.data).height) == (120, 90)


def test_a_cmyk_scan_arrives_as_rgb():
    """A vision endpoint handed CMYK either refuses it or inverts it, and an
    inverted micrograph is a confident wrong answer rather than an error."""
    cmyk = encode(picture(200, 200, mode="CMYK"), "JPEG", quality=95)
    assert image.facts(cmyk).colorspace == "cmyk"
    drawn = Image.open(io.BytesIO(draw(cmyk).data))
    assert drawn.mode == "RGB"
    red, green, blue = drawn.getpixel((20, 100))
    assert red > 150 and green < 90 and blue < 90, (red, green, blue)
    assert drawn.getpixel((180, 100)) >= (240, 240, 240)


def test_a_colour_profile_is_applied_and_named_as_it_always_was():
    """The facts of a raster with an embedded profile name it the way they did
    when MuPDF read them — the extract step kept its version, so an item made
    now says what one made before said. The rendering is in sRGB, without a
    profile of its own."""
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    tagged = encode(picture(64, 32), icc_profile=srgb)
    assert image.facts(tagged).colorspace == "iccbased(rgb,srgb built-in)"
    drawn = Image.open(io.BytesIO(draw(tagged).data))
    assert "icc_profile" not in drawn.info
    assert drawn.getpixel((5, 5)) == pytest.approx(RED, abs=2)


def test_transparency_is_flattened_onto_white_not_dropped():
    """Dropping the channel leaves what was underneath it, which is black — a
    diagram with a transparent background would arrive as white lines on
    black. The corner pixel is the check: it is outside the drawn rectangle."""
    drawn = draw(raster(100, 100, alpha=True))
    facts = image.facts(drawn.data)
    assert not facts.alpha
    assert Image.open(io.BytesIO(drawn.data)).getpixel((99, 5)) == (255, 255, 255)


def test_a_palette_with_a_transparent_colour_is_flattened_too():
    pal = picture(40, 20).convert("P")
    white = pal.getpixel((39, 0))
    data = encode(pal, transparency=white)
    assert image.facts(data) == image.Facts(40, 20, "rgb", True)
    assert Image.open(io.BytesIO(image.render(data))).getpixel((39, 0)) == (
        255, 255, 255)


def test_sixteen_bits_keep_their_high_byte():
    """`convert("L")` clips a 16-bit grey at 255, which would draw a
    radiograph as white; the high byte is what MuPDF kept."""
    deep = Image.new("I;16", (4, 1))
    deep.putdata([0, 256, 32768, 65535])
    drawn = Image.open(io.BytesIO(image.render(encode(deep))))
    assert image.facts(encode(deep)).colorspace == "gray"
    assert [drawn.getpixel((x, 0)) for x in range(4)] == [0, 1, 128, 255]


def test_a_gif_and_a_bmp_have_alpha_as_mupdf_said():
    """MuPDF's decoders gave every GIF and BMP an alpha channel, and the
    extract step's facts say so still — a fact about the decoder, kept so the
    step did not have to move."""
    for fmt in ("GIF", "BMP"):
        facts = image.facts(encode(picture(8, 4), fmt))
        assert (facts.colorspace, facts.alpha) == ("rgb", True), fmt


def test_the_first_page_and_the_first_frame_are_the_picture():
    first, second = picture(30, 20), Image.new("RGB", (10, 10), (0, 0, 255))
    tiff = encode(first, "TIFF", save_all=True, append_images=[second])
    gif = encode(first, "GIF", save_all=True, append_images=[second])
    for data in (tiff, gif):
        assert (image.facts(data).width, image.facts(data).height) == (30, 20)
        drawn = Image.open(io.BytesIO(image.render(data)))
        assert drawn.getpixel((2, 2))[0] > 150


def test_a_jpeg_cut_off_is_drawn_and_a_png_cut_off_is_refused():
    """A copy that broke off: libjpeg fills the rest of a JPEG with grey, as
    MuPDF did, so the picture is there; a PNG cut short has no such reading
    and is refused at the door rather than drawn by nobody later."""
    jpeg = encode(picture(400, 300), "JPEG", quality=90)
    cut = jpeg[:len(jpeg) // 2]
    assert image.facts(cut).width == 400
    assert Image.open(io.BytesIO(image.render(cut))).size == (400, 300)
    png = raster(400, 300)
    with pytest.raises(image.Unreadable):
        image.facts(png[:len(png) // 2])


def test_a_format_the_plugin_does_not_decode_is_refused():
    """EPS would start Ghostscript; WebP was never decoded. Both are refused
    whatever the file is called, with a reason that is the same every time."""
    eps = b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 10 10\n"
    for data in (eps, encode(picture(8, 8), "WEBP")):
        result = run("extract", data)
        assert result.outcome == "error"
        assert result.detail["reason"] == "unknown image file format"


def test_past_the_ceiling_a_raster_is_not_decoded(monkeypatch):
    """`MAX_PIXELS` is read off the header: a raster past it is measured but
    never decoded, and drawing it is refused rather than tried."""
    monkeypatch.setattr(image, "MAX_PIXELS", 100)
    data = raster(20, 10)
    assert image.facts(data).megapixels == 0.0
    with pytest.raises(image.Unreadable, match="too large"):
        image.render(data, max_px=0)


# --- what it says about itself ------------------------------------------------

def test_the_type_declares_that_it_has_a_picture():
    """The one declaration the whole stage turns on: without it the platform's
    vision steps would not offer themselves for these items, and the failure
    would be silence rather than an error."""
    types = plugin.manifest()["presentation"]["content_types"]
    picture = next(t for t in types if t["id"] == "picture")
    assert picture["visual"] == "drawn"
    assert picture["parent"] == "mpa/file"
    # Off the file, with no locator: there is no page here and none is
    # invented. `search.shared.passage_types()` picks the type up for exactly
    # this reason.
    assert picture["locator"] == {}


#: One tiny, valid file per format this plugin claims.
#:
#: Hand-built for TIFF, GIF and BMP rather than written by Pillow, the decoder
#: under test: a fixture the decoder wrote itself proves less about a file
#: someone else wrote. They are as small as the formats allow: a 1x1 GIF, a
#: 2x2 BMP, an 8x4 uncompressed baseline TIFF.
def _samples() -> dict[str, bytes]:
    import base64
    import struct

    png = raster(8, 4)
    jpeg = encode(picture(8, 4), "JPEG")
    gif = base64.b64decode("R0lGODdhAQABAIABAP8AAAAAACwAAAAAAQABAAACAkQBADs=")
    bmp_px = (b"\xff\x00\x00\x00\x00\xff\x00\x00"
              b"\x00\xff\x00\x00\x00\x00\xff\x00")
    bmp = (b"BM" + struct.pack("<IHHI", 14 + 40 + len(bmp_px), 0, 0, 14 + 40)
           + struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 24, 0, len(bmp_px),
                         2835, 2835, 0, 0)
           + bmp_px)
    return {"image/png": png, "image/jpeg": jpeg, "image/gif": gif,
            "image/bmp": bmp, "image/tiff": _tiff(8, 4)}


def _tiff(width: int, height: int) -> bytes:
    """An uncompressed baseline RGB TIFF, little-endian. Eight tags is the
    minimum a reader needs; anything less is a file a decoder may refuse for
    reasons that have nothing to do with this plugin."""
    import struct

    pixels = bytes([200, 40, 40] * (width * height))
    entries = [(256, 3, width), (257, 3, height), (258, 3, 8), (259, 3, 1),
               (262, 3, 2), (273, 4, 0), (277, 3, 3), (279, 4, len(pixels))]
    offset = 8 + 2 + 12 * len(entries) + 4
    ifd = struct.pack("<H", len(entries))
    for tag, typ, value in entries:
        value = offset if tag == 273 else value
        ifd += struct.pack("<HHI", tag, typ, 1)
        ifd += (struct.pack("<H2x", value) if typ == 3
                else struct.pack("<I", value))
    ifd += struct.pack("<I", 0)
    return struct.pack("<2sHI", b"II", 42, 8) + ifd + pixels


def test_every_claimed_file_type_is_one_it_can_actually_open():
    """A format a plugin claims and cannot decode gets an icon, a viewer and no
    content — which reads as a broken corpus rather than an unsupported format.
    So every claim is exercised on real bytes, not asserted in a comment."""
    claimed = {f["content_type"]
               for f in plugin.manifest()["presentation"]["file_types"]}
    samples = _samples()
    assert claimed == set(samples) | {svg.MEDIA_TYPE}
    for content_type, data in sorted(samples.items()):
        facts = image.facts(data)
        assert facts.width and facts.height, content_type
        # And the whole way through, not just the decode: a format that reads
        # but will not re-encode is a viewer showing nothing.
        assert image.render(data, max_px=64), content_type
    # The vector one goes through its own door, and comes out a raster.
    assert image.facts(svg.render(svg.PROBE, max_px=64)).width == 64


def test_a_format_it_does_not_claim_is_simply_not_claimed():
    """HEIC is the one people ask for. It needs a licensed decoder, so it is
    not claimed, and a `.heic` in the tree stays a file with a generic icon
    rather than a picture with an empty frame. (SVG was the other until
    2026-10-12; it is a drawing now — `test_image_drawings.py`.)"""
    claimed = {f["content_type"]
               for f in plugin.manifest()["presentation"]["file_types"]}
    assert "image/heic" not in claimed


def test_each_node_names_the_version_it_is_keyed_by():
    """Pinned to the plugin version both ran under until 2026-12-16, so moving
    the plugin's version (it moves with every manifest change) moved no key.
    A node whose output changes gets a version of its own (see `__init__`),
    and this test is updated in the same commit, on purpose."""
    nodes = {n["kind"]: n for n in plugin.manifest()["analysis"]["nodes"]}
    assert nodes["extract"]["version"] == V_EXTRACT == "2026-10-12.1"
    assert nodes["drawing"]["version"] == V_DRAWING == "2026-10-12.1"
