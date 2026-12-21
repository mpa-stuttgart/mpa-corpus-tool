"""What an SVG is asked: the words it carries, and a raster of it.

Kept apart from `image.py` for the reason that module is kept apart from the
plugin declaration: this file knows about one format and nothing about the
contract.

An SVG is two things at once, and the plugin treats it as both:

  * **a picture.** resvg draws it (`render`), so the platform's vision steps
    see a raster like any other — they never learn that the source was
    vector. MuPDF drew it until 2026-12-16; the layout rules it drew by (the
    size of a drawing that names none, what a percentage is of, the font)
    were kept, so a drawing is the picture it was (`_declared`);
  * **a text.** Unlike a photograph, a drawing carries its labels as LETTERS:
    the axis titles, the legend, the part numbers on a sketch, a `<title>` and
    a `<desc>` someone wrote for a screen reader. Those are read out of the
    markup (`words`), and they are what the drawing SAYS — not what a model
    thinks it shows. That is the difference that makes them worth a reading of
    their own rather than a line in a prompt.

**Why the words come from the XML and not from a renderer's text extraction.**
A renderer lays text out where it is drawn, which is right for a page and wrong
here: a label on a `<textPath>` comes back as single glyphs scattered along the
curve, and the reading order of a chart's labels is whatever their coordinates
happen to sort to. The markup has the words whole and in the order their author
wrote them.

**Why the root is checked here and not left to the renderer.** A renderer's
SVG door may open more than SVG — MuPDF's opened XHTML, so an HTML error page
saved as `.svg` would have been drawn as a page of text and described as a
drawing. The XML is parsed first and its root must be `<svg>` — which is also
the parse that refuses an entity bomb (expat's amplification limit) before
anything is drawn, and what resvg is handed is this parse, written out again.

**What is not done: fetching.** An `<image href="http://…">` or one naming a
file is removed before the drawing is drawn (`_prepared`) — resvg would read
a path from the plugin's own disk. A drawing in the corpus is what its bytes
are; one that changed with a server somewhere would be a citation nobody can
check, and one that showed a file of the plugin's machine would be a leak.
"""
from __future__ import annotations

import io
import math
import re
import struct
import zlib
from dataclasses import dataclass
from xml.etree import ElementTree

import resvg_py
from PIL import Image

from mpa_image_plugin.image import Unreadable, opaque_png

#: What the file kind is called, and the media type both `.svg` and `.svgz`
#: are declared as — a compressed SVG is the same format, gzipped.
MEDIA_TYPE = "image/svg+xml"

#: The ceiling on an inflated `.svgz`. Nine kilobytes of gzip inflate to a
#: gigabyte of spaces; a real drawing compresses by five to ten times, so this
#: is far above anything honest and far below what takes the service down.
MAX_INFLATED_BYTES = 64 * 1024 * 1024

#: The longest edge a rendering is given when nobody asks for a size. Unlike a
#: raster, a vector has no native resolution worth keeping: a 24-unit icon
#: drawn at 24 pixels is a smudge to a vision model, and drawn at 2048 it is
#: the same icon, sharp. So a drawing is scaled to the requested edge in BOTH
#: directions — the rule against upscaling in `image.render` is about inventing
#: detail, and a vector has the detail.
DEFAULT_MAX_PX = 2048

#: The edge a rendering is capped at when asked for its "own" size
#: (`max_px=0`): a drawing that declares `width="100000"` is a typo or a CAD
#: export in millimetres, and drawing it at that size is a gigabyte of white.
CEILING_PX = 8192

#: How much of a drawing's words become its reading. A map or a wiring diagram
#: can carry tens of thousands of labels; past this the index holds a list, not
#: a text, and the item says it was clipped.
MAX_TEXT_CHARS = 100_000

#: How much of them is handed to a describing model as the drawing's caption.
#: A prompt context, not the reading — the describe step adds its own slice
#: limits on top, and a caption longer than the description it grounds is the
#: wrong way round.
CAPTION_CHARS = 1200

_SVG_NS = "http://www.w3.org/2000/svg"
#: Whose text is not content: code, styling, and the RDF block every editor
#: writes (creator tool, licence URL) — none of it is something the drawing
#: says, and all of it would be in the index as though it were.
_SILENT = {"script", "style", "metadata"}
#: Inkscape writes a multi-line text as one `<text>` with a `<tspan
#: sodipodi:role="line">` per line, and only that attribute says so.
_SODIPODI_ROLE = "{http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd}role"


def _local(tag: object) -> str:
    """`{http://www.w3.org/2000/svg}text` -> `text`; comments and processing
    instructions (whose tag is a function) -> empty."""
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def inflate(data: bytes) -> bytes:
    """The SVG markup, gunzipped if it arrived as `.svgz`.

    Inflated in steps against `MAX_INFLATED_BYTES` rather than with
    `gzip.decompress`, which would happily build the gigabyte first and find
    out afterwards."""
    if not data:
        raise Unreadable("no bytes")
    if data[:2] != b"\x1f\x8b":
        return data
    inflater = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
    try:
        out = inflater.decompress(data, MAX_INFLATED_BYTES + 1)
    except zlib.error as exc:
        raise Unreadable(f"broken gzip: {exc}") from exc
    if len(out) > MAX_INFLATED_BYTES or inflater.unconsumed_tail:
        raise Unreadable("inflates past the ceiling")
    return out


def _root(markup: bytes) -> ElementTree.Element:
    try:
        root = ElementTree.fromstring(markup)
    except ElementTree.ParseError as exc:
        raise Unreadable(f"not XML: {exc}") from exc
    if _local(root.tag) != "svg":
        raise Unreadable(f"root element is <{_local(root.tag)}>, not <svg>")
    return root


@dataclass(frozen=True)
class Words:
    """What a drawing says, in its author's order."""
    #: The drawing's own `<title>` and `<desc>` — its caption, in the one
    #: place SVG has for one. Empty when the author wrote none.
    caption: str
    #: Every line of words in the file: titles, descriptions and drawn text,
    #: in document order, consecutive repeats folded.
    text: str
    #: Whether `text` stopped at `MAX_TEXT_CHARS`.
    clipped: bool


def _collapse(text: str) -> str:
    """SVG's own whitespace rule for a run of text: newlines and tabs are
    spaces, and a run of spaces is one."""
    return re.sub(r"\s+", " ", text).strip()


def _text_lines(element: ElementTree.Element) -> list[str]:
    """The lines of one `<text>` element.

    A `<tspan>` that places itself (`x`, `y`, `dy`) or that Inkscape marked as
    a line starts a new one; everything else — a bold `<tspan>` in the middle
    of a sentence, a `<textPath>` — continues the line it is in. Without that
    rule a two-line label comes back as "Zeile einsZeile zwei"."""
    lines: list[list[str]] = [[]]

    def walk(node: ElementTree.Element, top: bool) -> None:
        if not top and _local(node.tag) == "tspan" and (
                node.get("x") is not None or node.get("y") is not None
                or node.get("dy") is not None
                or node.get(_SODIPODI_ROLE) == "line") and lines[-1]:
            lines.append([])
        if node.text:
            lines[-1].append(node.text)
        for child in node:
            if _local(child.tag) not in _SILENT:
                walk(child, False)
            if child.tail:
                lines[-1].append(child.tail)

    walk(element, True)
    return [line for line in (_collapse("".join(parts)) for parts in lines)
            if line]


def words(data: bytes) -> Words:
    """The words a drawing carries, read out of its markup.

    Titles and descriptions anywhere in the tree are included, not only the
    root's: a chart that labels each bar with a `<title>` for its tooltip has
    put the numbers there and nowhere else."""
    root = _root(inflate(data))
    lines: list[str] = []
    caption: list[str] = []

    def walk(node: ElementTree.Element, depth: int) -> None:
        name = _local(node.tag)
        if name in _SILENT:
            return
        if name in ("title", "desc"):
            line = _collapse("".join(node.itertext()))
            if line:
                lines.append(line)
                if depth == 1:
                    caption.append(line)
            return
        if name == "text":
            lines.extend(_text_lines(node))
            return
        if name == "foreignObject":
            # HTML inside a drawing — rare, and drawn by browsers, so it is
            # something the drawing says.
            line = _collapse(" ".join(node.itertext()))
            if line:
                lines.append(line)
            return
        for child in node:
            walk(child, depth + 1)

    walk(root, 0)
    folded = [line for i, line in enumerate(lines)
              if i == 0 or line != lines[i - 1]]
    text = "\n".join(folded)
    clipped = len(text) > MAX_TEXT_CHARS
    if clipped:
        text = text[:MAX_TEXT_CHARS].rsplit("\n", 1)[0]
    return Words(caption="\n".join(caption), text=text, clipped=clipped)


@dataclass(frozen=True)
class Facts:
    """The size a drawing declares, in its own units — read as MuPDF read
    them (see `_declared`): a CSS pixel is a point, a millimetre 72/25.4."""
    width: float
    height: float
    #: Whether the file says how big it is (`width`/`height` or `viewBox`). A
    #: drawing that does not is laid out on a US Letter page (612 × 792), and
    #: its rendering has the drawing in one corner of a lot of white — worth
    #: knowing when a description reads "überwiegend leere Fläche".
    sized: bool


#: The page a drawing is laid out on when it does not say how big it is, and
#: what a percentage is of: MuPDF's, US Letter in points.
DEFAULT_WIDTH, DEFAULT_HEIGHT = 612.0, 792.0
#: Points per unit, as MuPDF converted a length (`em`, `ex` against its fixed
#: 12-point font). A unit outside the list, or one in the wrong case, is no
#: length at all — and a drawing without a width is a zero-sized drawing.
_UNITS = {"": 1.0, "px": 1.0, "pt": 1.0, "pc": 12.0, "mm": 2.83464567,
          "cm": 28.3464567, "in": 72.0, "em": 12.0, "ex": 6.0}
_NUMBER = r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?"
_LENGTH = re.compile(rf"\s*({_NUMBER})(.*)", re.DOTALL)


def _f32(value: float) -> float:
    """`value` as the single-precision float MuPDF computed it in, so that a
    size rounded to two places rounds the way it always did."""
    try:
        return struct.unpack("f", struct.pack("f", value))[0]
    except OverflowError:
        return math.inf


def _length(text: str, percent_of: float) -> float:
    match = _LENGTH.fullmatch(text)
    if not match:
        return 0.0
    value, unit = _f32(float(match.group(1))), match.group(2)
    if unit == "%":
        return _f32(_f32(value * percent_of) * _f32(0.01))
    factor = _UNITS.get(unit)
    return 0.0 if factor is None else _f32(value * _f32(factor))


def _viewbox(text: str | None) -> tuple[float, float] | None:
    """Width and height of a `viewBox`, or None when it has no area."""
    if text is None:
        return None
    numbers = [_f32(float(n)) for n in re.findall(_NUMBER, text)[:4]]
    numbers += [0.0] * (4 - len(numbers))
    width, height = numbers[2], numbers[3]
    return (width, height) if width > 0 and height > 0 else None


def _declared(root: ElementTree.Element) -> tuple[float, float]:
    """How big the drawing is, by the rule MuPDF laid it out by.

    A `viewBox` alone is the size; otherwise `width` and `height`, each in
    points, a percentage of the US Letter page, and whichever is missing the
    page's. Kept to the letter when the renderer changed (2026-12-16): the
    size is in every drawing item `image:drawing` made, and that step kept its
    version. Raises when there is nothing to draw."""
    width_att, height_att = root.get("width"), root.get("height")
    view = root.get("viewBox")
    if width_att is None and height_att is None and view is not None:
        width, height = _viewbox(view) or (0.0, 0.0)
    else:
        width = (DEFAULT_WIDTH if width_att is None
                 else _length(width_att, DEFAULT_WIDTH))
        height = (DEFAULT_HEIGHT if height_att is None
                  else _length(height_att, DEFAULT_HEIGHT))
    if not (0 < width < math.inf and 0 < height < math.inf):
        raise Unreadable("zero-sized drawing")
    return width, height


def facts(data: bytes) -> Facts:
    """How big the drawing says it is, without drawing it."""
    root = _root(inflate(data))
    width, height = _declared(root)
    sized = (root.get("viewBox") is not None
             or (root.get("width") is not None
                 and root.get("height") is not None))
    return Facts(width=round(width, 2), height=round(height, 2), sized=sized)


#: The fonts a drawing's text is set in. Liberation is metric-compatible with
#: Times, Arial and Courier, the fonts MuPDF set an SVG's text in, so a label
#: takes the room it took before; an unnamed or unknown family is the serif,
#: as it was, at MuPDF's 12 points. A glyph Liberation lacks comes from any
#: other installed font (DejaVu in the image). `dpi=72` makes a millimetre
#: inside the drawing the 72/25.4 user units it was.
_RESVG = {"font_family": "Liberation Serif", "serif_family": "Liberation Serif",
          "sans_serif_family": "Liberation Sans",
          "monospace_family": "Liberation Mono", "font_size": 12.0,
          "dpi": 72.0}
_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"


def _edge(length: float, scale: float) -> int:
    """Pixels along one edge, rounded up as MuPDF rounded a page's box."""
    return max(1, math.ceil(_f32(_f32(length) * _f32(scale)) - 0.001))


def _own(href: str) -> bool:
    """Whether a reference stays inside the drawing's own bytes: a fragment,
    or a raster spelled out as a `data:` URI. An SVG in a `data:` URI is not:
    it is parsed with the same options and could name a file of its own."""
    href = href.strip().lower()
    return href.startswith("#") or (href.startswith("data:")
                                    and not href.startswith("data:image/svg"))


def _prepared(root: ElementTree.Element, size: tuple[float, float],
              target: tuple[int, int]) -> str:
    """The markup resvg draws: laid out the way MuPDF laid it out, at the
    target size, and with every reference outside its own bytes removed.

    resvg reads an `<image href>` or `<feImage href>` that names a path from
    the plugin's own disk — absolute, or relative to the working directory —
    and no option of its binding turns that off. So the references go before
    it sees the markup, which also takes out the `http:` ones it would have
    ignored anyway."""
    for node in root.iter():
        for attr in ("href", _XLINK_HREF):
            href = node.get(attr)
            if href is not None and not _own(href):
                del node.attrib[attr]
    if _viewbox(root.get("viewBox")) is None:
        root.set("viewBox", f"0 0 {size[0]!r} {size[1]!r}")
    root.set("width", str(target[0]))
    root.set("height", str(target[1]))
    return ElementTree.tostring(root, encoding="unicode")


def render(data: bytes, max_px: int = DEFAULT_MAX_PX) -> bytes:
    """The drawing as an opaque RGB PNG, `max_px` on its longest edge.

    Drawn by resvg. Opaque on white for the reason `image.render` flattens
    alpha: a drawing with no background rect — which is nearly every SVG —
    would otherwise arrive as black lines on black. `max_px=0` means the
    drawing's own size, capped at `CEILING_PX`."""
    root = _root(inflate(data))
    width, height = _declared(root)
    longest = max(width, height)
    scale = min(max_px if max_px > 0 else longest, CEILING_PX) / longest
    target = (_edge(width, scale), _edge(height, scale))
    try:
        drawn = resvg_py.svg_to_bytes(
            svg_string=_prepared(root, (width, height), target), **_RESVG)
        with Image.open(io.BytesIO(bytes(drawn)), formats=("PNG",)) as png:
            png.load()
            return opaque_png(png)
    except Exception as exc:      # noqa: BLE001 -- any draw failure is one answer
        raise Unreadable(str(exc)[:200] or "cannot be drawn") from exc


#: The smallest drawing worth asking about, for the readiness check: an
#: install whose resvg binding does not load draws nothing here, and every
#: `.svg` in the tree would fail one item at a time.
PROBE = (b'<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2">'
         b'<rect width="1" height="1"/></svg>')


def decodable() -> str:
    """Empty when this build can draw an SVG, the reason when it cannot."""
    try:
        render(PROBE, max_px=2)
        return ""
    except Exception as exc:      # noqa: BLE001
        return str(exc)[:200] or "cannot be drawn by this build"


__all__ = ["CAPTION_CHARS", "MEDIA_TYPE", "Facts", "Words", "decodable",
           "facts", "inflate", "render", "words"]
