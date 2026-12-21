"""What Pillow is asked about a raster, and nothing else.

Kept apart from the plugin declaration for the reason `mpa_pdf_plugin.pdf` is:
this file knows about images and nothing about the contract, `__init__.py`
knows about the contract and nothing about images. If either needed the host it
would be visible here immediately.

Pillow decodes PNG, JPEG, TIFF, BMP, GIF, PNM and PSD, which is the whole
raster stack this plugin needs, and LittleCMS (`ImageCms`, bundled with it)
converts an embedded colour profile to sRGB. It does not decode HEIC or camera
RAW — those are not claimed in the manifest, because a file type a plugin
claims and cannot open is a file that gets an icon, a viewer and no content at
all.

**Why the facts read the way MuPDF read them.** This plugin decoded through
PyMuPDF until 2026-12-16, and `image:extract` writes the facts into every
picture item it makes. The step kept its version when the library changed, so
an item made now must say what an item made before said: the colour space of a
raster with an embedded profile is MuPDF's name for it
(`iccbased(rgb,srgb iec61966-2.1)`), and a GIF or a BMP has an alpha channel
whether or not a pixel is transparent, because MuPDF's decoders always gave
those two one. `_colour` is that reading, checked against the old decoder on
the sample set the change was measured with.
"""
from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageCms, UnidentifiedImageError

#: The longest edge a rendering is scaled down to when nobody says otherwise.
#: A vision model sees a few hundred pixels; handing it a 40-megapixel
#: photograph costs minutes of transfer to be resampled away at the far end.
#: Scaling UP never happens — an upscaled micrograph looks sharper and says
#: nothing more, and it would make a small crop's rendering claim a detail it
#: does not have.
DEFAULT_MAX_PX = 2048

#: What a rendering comes back as. PNG because it is lossless and because the
#: rest of the platform's pictures are PNG (page rasters, figure crops), so a
#: model sees one encoding across the corpus rather than two.
MEDIA_TYPE = "image/png"

#: The most pixels this plugin decodes in one piece.
#:
#: Pillow's own guard (`Image.MAX_IMAGE_PIXELS`) warns at 89 megapixels and
#: refuses at twice that, which would turn a 200-megapixel scan that
#: `image:extract` deliberately admits (its `max_megapixels` defaults to 400)
#: into an unreadable file. So the guard is this plugin's, explicit, and
#: checked against the header before a pixel is decoded: half a gigapixel is
#: above what the extract step lets through by default, and at three bytes a
#: pixel it is about 1.5 GB — what the plugin's pod (2 GiB) can decode once.
#: A JPEG is decoded at a reduced scale when the rendering is smaller
#: (`Image.draft`), so a photograph is measured at the size it is decoded at.
#: The guard is a process global; this process is the plugin's own.
MAX_PIXELS = 500_000_000
Image.MAX_IMAGE_PIXELS = None
# Every decoder Pillow has, registered now: `Image.open(formats=)` looks a
# format up among the registered ones, and TIFF and PSD are not until asked.
Image.init()

#: The formats this plugin decodes — the ones MuPDF decoded for it, by
#: Pillow's names (PPM is the whole PNM family, JPEG2000 the JPX MuPDF
#: recognised by its signature whatever the file was called). A list rather
#: than everything Pillow can open: EPS would start Ghostscript, and a WebP
#: saved as `.png` was refused before and is refused now. A JPEG with a second picture after the first (a camera's
#: preview) opens through `JPEG` and calls itself `MPO`.
FORMATS = ("PNG", "JPEG", "TIFF", "BMP", "GIF", "PPM", "PSD", "JPEG2000")

#: Formats MuPDF always decoded with an alpha channel, transparent or not.
_ALWAYS_ALPHA = {"BMP", "GIF"}

#: MuPDF's names for the colour of the pixels, by Pillow's modes.
_GREY = {"1", "L", "LA", "La", "I", "I;16", "I;16B", "I;16L", "I;16N", "F"}
_KIND = {"RGB": "rgb", "RGBA": "rgb", "RGBa": "rgb", "RGBX": "rgb",
         "YCbCr": "rgb", "P": "rgb", "PA": "rgb", "CMYK": "cmyk",
         "LAB": "lab", "HSV": "rgb"}
#: Modes of more than eight bits a channel, or of one bit, all of them grey.
_WIDE_GREY = {"1", "I", "I;16", "I;16B", "I;16L", "I;16N", "F"}
#: What every rendering is converted to when its pixels carry a profile.
_SRGB = ImageCms.createProfile("sRGB")
#: What an ICC profile's colour space is called in MuPDF's name for it.
_ICC_KIND = {"RGB": "rgb", "GRAY": "gray", "CMYK": "cmyk", "LAB": "lab"}


class Unreadable(ValueError):
    """Bytes this plugin cannot decode.

    Its own class so the handler can tell "not an image we support" from "the
    host could not be reached": the first is a settled item on the `error`
    port, the second is a step that should be retried."""


@dataclass(frozen=True)
class Facts:
    """What is knowable about a raster without interpreting it.

    Deliberately small, and deliberately not "metadata": these four are read
    off the decoded pixels, so they are true of the bytes the corpus holds
    rather than of what a camera once wrote into a header. EXIF is not read at
    all — see `__init__.py` for why that is a decision and not an omission."""
    width: int
    height: int
    #: `rgb`, `gray` or `cmyk` — what the pixels are, in MuPDF's terms; with
    #: an embedded profile, MuPDF's name for the profile (see the module).
    colorspace: str
    alpha: bool

    @property
    def megapixels(self) -> float:
        return round(self.width * self.height / 1_000_000, 2)


def _open(data: bytes) -> Image.Image:
    """The first picture in the bytes, its header read and nothing decoded.

    A JPEG that stops before its end marker gets one: libjpeg then fills
    what is missing with grey, which is what MuPDF did with a copy that broke
    off — Pillow would refuse the whole picture instead."""
    if not data:
        raise Unreadable("no bytes")
    if data[:2] == b"\xff\xd8" and not data.endswith(b"\xff\xd9"):
        data += b"\xff\xd9"
    try:
        return Image.open(io.BytesIO(data), formats=FORMATS)
    except UnidentifiedImageError as exc:
        raise Unreadable("unknown image file format") from exc
    except (OSError, ValueError, SyntaxError) as exc:
        raise Unreadable(str(exc)[:200] or "not an image") from exc


def _decoded(img: Image.Image,
             target: tuple[int, int] | None = None) -> Image.Image:
    """The pixels, decoded — at a reduced scale for a JPEG drawn smaller."""
    if target and img.format in ("JPEG", "MPO"):
        img.draft(img.mode, target)
    width, height = img.size
    if width * height > MAX_PIXELS:
        raise Unreadable(f"too large to decode: {width}x{height}")
    try:
        img.load()
    except (OSError, ValueError, SyntaxError, MemoryError) as exc:
        raise Unreadable(str(exc)[:200] or "cannot be decoded") from exc
    return img


def _profile(img: Image.Image) -> ImageCms.ImageCmsProfile | None:
    """The embedded colour profile, if it describes these pixels."""
    raw = img.info.get("icc_profile")
    if not raw:
        return None
    try:
        profile = ImageCms.ImageCmsProfile(io.BytesIO(raw))
    except (OSError, ValueError, TypeError):
        return None
    kind = _ICC_KIND.get(profile.profile.xcolor_space.strip().upper())
    return profile if kind and kind == _kind(img) else None


def _kind(img: Image.Image) -> str:
    return "gray" if img.mode in _GREY else _KIND.get(img.mode, "rgb")


def _colour(img: Image.Image) -> tuple[str, bool]:
    """`(colorspace, alpha)` as MuPDF reported them (see the module)."""
    if img.format in _ALWAYS_ALPHA:
        return "rgb", True
    kind = _kind(img)
    profile = _profile(img)
    if profile is not None:
        name = profile.profile.profile_description or ""
        kind = f"iccbased({kind},{name})".lower()
    alpha = ("A" in img.mode or "a" in img.mode
             or img.info.get("transparency") is not None)
    return kind, alpha


def facts(data: bytes) -> Facts:
    """Size and colour of a raster, without rendering it anywhere.

    Decoded, not only read off the header: a PNG cut off halfway has a perfect
    header, and taking it in would make an item no step can draw. Past
    `MAX_PIXELS` the header is all there is — the extract step refuses such a
    raster by its size anyway, unless the ceiling was switched off."""
    img = _open(data)
    with img:
        width, height = img.size
        colour, alpha = _colour(img)
        if width * height <= MAX_PIXELS:
            # A JPEG at an eighth of its size: every byte is still read, and
            # a broken one still fails, at a sixty-fourth of the memory.
            _decoded(img, (1, 1))
    return Facts(width=width, height=height, colorspace=colour, alpha=alpha)


def render(data: bytes, max_px: int = DEFAULT_MAX_PX) -> bytes:
    """The raster as a PNG, no longer than `max_px` on its longest edge.

    Four normalisations, and each of them is something a model would otherwise
    read wrong:

      * **CMYK becomes RGB**, through the embedded profile where there is one
        (LittleCMS, as MuPDF did). A vision endpoint handed CMYK either refuses
        it or inverts it, and an inverted micrograph is a confident wrong
        answer rather than an error. Without a profile the conversion is
        Pillow's arithmetic one, where MuPDF assumed a press profile: the
        colours of such a scan are flatter than they were, and still the right
        way round.
      * **An embedded colour profile is applied**, to sRGB — what the model and
        the browser assume when there is none.
      * **Alpha is flattened onto white, not dropped.** Dropping the channel
        leaves whatever was underneath it, which is black — a diagram with a
        transparent background would arrive as white lines on black.
      * **An oversized raster is scaled DOWN** (Lanczos), never up. Upscaling
        makes a small crop look like it carries detail it does not.

    A grey raster stays grey: one channel says everything three would. Only
    the first picture of a multi-page TIFF or an animated GIF is drawn — the
    one the extract step measured.
    """
    img = _open(data)
    with img:
        width, height = img.size
        if not width or not height:
            raise Unreadable("zero-sized raster")
        scale = min(1.0, max_px / max(width, height)) if max_px else 1.0
        target = (max(1, round(width * scale)), max(1, round(height * scale)))
        profile = _profile(img)
        flat = _flattened(_decoded(img, target if scale < 1.0 else None))
        if flat.size != target:
            flat = flat.resize(target, Image.Resampling.LANCZOS,
                               reducing_gap=3.0)
        return _png(_in_srgb(flat, profile))


def _flattened(img: Image.Image) -> Image.Image:
    """Eight bits a channel, transparency on white, grey kept grey."""
    if img.mode.startswith("I;16"):
        # The high byte, as MuPDF took it; `convert("L")` would clip at 255.
        img = img.convert("I").point(lambda v: v * (1 / 256))
    if img.mode in _WIDE_GREY:
        img = img.convert("L")
    transparent = img.info.get("transparency") is not None
    if img.mode in ("P", "PA"):
        img = img.convert("RGBA" if transparent or img.mode == "PA" else "RGB")
    elif transparent and img.mode in ("L", "RGB"):
        img = img.convert("RGBA")
    if img.mode in ("La", "RGBa"):
        img = img.convert("LA" if img.mode == "La" else "RGBA")
    if img.mode not in ("LA", "RGBA"):
        return img
    backdrop = Image.new(img.mode[:-1], img.size,
                         255 if img.mode == "LA" else (255, 255, 255))
    backdrop.paste(img, mask=img.getchannel("A"))
    return backdrop


def opaque_png(img: Image.Image) -> bytes:
    """A decoded picture as an opaque PNG, transparency on white — what the
    SVG door hands back too (`svg.render`)."""
    return _png(_flattened(img))


def _png(img: Image.Image) -> bytes:
    """PNG without an embedded profile: what is left is sRGB, which is what a
    reader assumes of a picture that names none.

    zlib level 3: a 1920 × 1440 photograph takes a quarter of a second and
    4.9 MB, where Pillow's default 6 takes half a second for 5.2 MB."""
    img.info.pop("icc_profile", None)
    out = io.BytesIO()
    img.save(out, format="PNG", compress_level=3)
    return out.getvalue()


def _in_srgb(img: Image.Image, profile: ImageCms.ImageCmsProfile | None
             ) -> Image.Image:
    """The pixels in sRGB: through their profile where they carry one."""
    if profile is not None and img.mode in ("L", "RGB", "CMYK"):
        try:
            return ImageCms.profileToProfile(
                img, profile, _SRGB, outputMode="RGB",
                renderingIntent=ImageCms.Intent.PERCEPTUAL)
        except ImageCms.PyCMSError:
            pass
    if img.mode in ("L", "RGB"):
        return img
    return img.convert("RGB")


#: The smallest valid file of each kind this plugin claims, for the readiness
#: check below. A 1x1 pixel is enough: what is being tested is whether the
#: installed Pillow was BUILT with the codec, not whether it scales well.
_PROBES: dict[str, bytes] = {
    # PNG: 1x1, 8-bit RGB, one IDAT.
    "image/png": bytes.fromhex(
        "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753"
        "de0000000c4944415408d763f8cfc00000030101003e2f9fbe0000000049454e"
        "44ae426082"),
    # JPEG: 1x1, baseline, grey.
    "image/jpeg": bytes.fromhex(
        "ffd8ffe000104a46494600010101006000600000ffdb00430002010101010102"
        "0101010202020202040302020202050404030406050606060506060607090806"
        "0709070606080b08090a0a0a0a0a06080b0c0b0a0c090a0a0affc2000b080001"
        "000101011100ffc40014000100000000000000000000000000000000ffda0008"
        "0101000000017fffc40014100100000000000000000000000000000000ffda00"
        "080101000105027fffc40014100100000000000000000000000000000000ffda"
        "0008010100063f027fffc40014100100000000000000000000000000000000ff"
        "da0008010100013f217fffda00080101000000107fffc4001410010000000000"
        "0000000000000000000000ffda0008010100013f107fffd9"),
    # BMP: 1x1, 24-bit, one white pixel.
    "image/bmp": bytes.fromhex(
        "424d3a0000000000000036000000280000000100000001000000010018000000"
        "000004000000c30e0000c30e00000000000000000000ffffff00"),
    # GIF87a: 1x1, global colour table, one LZW block.
    "image/gif": bytes.fromhex(
        "47494638376101000100800000000000ffffff2c00000000010001000002024c"
        "01003b"),
    # TIFF: little-endian, 1x1, 8-bit gray, uncompressed.
    "image/tiff": bytes.fromhex(
        "49492a0008000000090000010300010000000100000001010300010000000100"
        "0000020103000100000008000000030103000100000001000000060103000100"
        "00000100000011010400010000007a0000001501030001000000010000001601"
        "040001000000010000001701040001000000010000000000000080"),
}


def decodable() -> dict[str, str]:
    """Which of the claimed kinds this build can actually open.

    `{media_type: ""}` for one that works, `{media_type: "why not"}` for one
    that does not. A codec is a property of the BUILD, not of the package
    version — a Pillow built from source without libtiff, a platform whose
    wheel lacks it. A file type the manifest claims and the process cannot
    open is the worst shape available: the file gets an icon, a viewer and a
    place in the tree, and every step over it fails one item at a time, which
    reads as a bad file rather than a missing codec.

    Tested by decoding and drawing, not by asking. There is no honest way to
    ask.
    """
    out: dict[str, str] = {}
    for media, probe in _PROBES.items():
        try:
            facts(probe)
            render(probe)
            out[media] = ""
        except Exception as exc:      # noqa: BLE001
            out[media] = str(exc)[:200] or "cannot be decoded by this build"
    return out
