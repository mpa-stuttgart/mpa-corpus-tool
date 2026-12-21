"""A PowerPoint presentation, divided into slides.

The slide is the unit a presentation has of its own, and the one a person
cites — "Folie 12" — so unlike a Word document there is nothing to decide
here. What there IS to decide is what the text of a slide is, because a slide
is not a page of prose:

  * the shapes in READING order, top to bottom and left to right, rather than
    the order they were drawn in. A title added last is still the title;
  * tables as Markdown, and a chart as the table of the numbers it plots —
    which is what makes a chart findable by its values before a vision model
    has ever looked at it, the same promise the PDF plugin makes for a table
    on a page;
  * the text of SmartArt, which python-pptx does not read and which is
    ordinary in a status presentation (a process diagram is five boxes of
    text);
  * the speaker notes, after a rule. They are often where the actual
    explanation is.

Pictures are found per slide (`pictures_on`), each part once.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

from lxml import etree
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER
from pptx.exc import PackageNotFoundError

from mpa_office_plugin.ooxml import (clean, in_fonts, join_blocks, lets_go,
                                     markdown_table, refusal)

_NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "dgm": "http://schemas.openxmlformats.org/drawingml/2006/diagram",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
}
# Compiled once, and with their own namespaces: python-pptx's elements
# override `xpath()` with a version that knows only its own prefix map.
_RELIDS = etree.XPath(".//dgm:relIds", namespaces=_NS)
_PICS = etree.XPath(".//p:pic", namespaces=_NS)
_IN_FALLBACK = etree.XPath("ancestor::mc:Fallback", namespaces=_NS)
_BLIPS = etree.XPath(".//a:blip", namespaces=_NS)
_PIC_NAME = etree.XPath("./p:nvPicPr/p:cNvPr", namespaces=_NS)
_R_EMBED = f"{{{_NS['r']}}}embed"
_R_DM = f"{{{_NS['r']}}}dm"
_A_T = f"{{{_NS['a']}}}t"
_A_P = f"{{{_NS['a']}}}p"
_A_R = f"{{{_NS['a']}}}r"
_A_FLD = f"{{{_NS['a']}}}fld"
_A_BR = f"{{{_NS['a']}}}br"
_A_RPR = f"{{{_NS['a']}}}rPr"
_A_LATIN = f"{{{_NS['a']}}}latin"
_A_SYM = f"{{{_NS['a']}}}sym"

#: A chart wider than this is cut: a time series of a thousand points is a
#: picture of a trend, not a table anybody reads.
MAX_CHART_POINTS = 60

_TITLES = (PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE,
           PP_PLACEHOLDER.VERTICAL_TITLE)

#: The sentence Office appends to an alt text it wrote itself. What is left
#: in front of it is still the description, and a model's guess about a
#: picture is not the document's caption for it.
_GENERATED_ALT = re.compile(
    r"\s*(?:Automatisch generierte Beschreibung|Description automatically"
    r" generated)\.?\s*$", re.IGNORECASE)


@dataclass
class Picture:
    part: str
    caption: str = ""


@dataclass
class Slide:
    number: int                     # 1-based, as cited
    title: str
    text: str
    hidden: bool = False
    pictures: list[Picture] = field(default_factory=list)

    @property
    def chars(self) -> int:
        return len(self.text)


@lets_go
def parse(data: bytes, notes: bool = True) -> list[Slide]:
    try:
        presentation = Presentation(io.BytesIO(data))
    except (PackageNotFoundError, KeyError, ValueError) as exc:
        raise refusal("a PowerPoint presentation", exc) from exc
    except Exception as exc:  # noqa: BLE001 — a malformed zip says many things
        raise refusal("a PowerPoint presentation", exc) from exc
    slides = []
    for number, slide in enumerate(presentation.slides, start=1):
        title = _title(slide)
        blocks = [f"# {title}"] if title else []
        for shape in _reading_order(slide.shapes):
            if title and _is_title(shape):
                continue
            blocks.append(_shape_text(shape, slide))
        if notes:
            said = _notes(slide)
            if said:
                blocks.append("---\n" + said)
        slides.append(Slide(
            number=number, title=title, text=join_blocks(blocks),
            hidden=slide._element.get("show") == "0",
            pictures=_pictures(slide)))
    return slides


def pictures_on(slides: list[Slide], number: int) -> list[Picture]:
    for slide in slides:
        if slide.number == number:
            return slide.pictures
    return []


# --- reading a slide ----------------------------------------------------------

def _is_title(shape) -> bool:
    if not shape.is_placeholder:
        return False
    try:
        return shape.placeholder_format.type in _TITLES
    except ValueError:
        return False


def _title(slide) -> str:
    for shape in slide.shapes:
        if _is_title(shape) and shape.has_text_frame:
            return clean(_drawn(shape.text_frame._txBody)).replace("\n", " ")
    return ""


def _typeface(props, tag) -> str | None:
    found = props.find(tag) if props is not None else None
    return found.get("typeface") if found is not None else None


def _t_shown(t) -> str:
    """An `a:t` as the fonts of its run print it (`ooxml.in_fonts`): a run
    in Symbol says `s` where the slide shows σ."""
    run = t.getparent()
    props = run.find(_A_RPR) if run is not None else None
    latin = _typeface(props, _A_LATIN)
    return in_fonts(t.text or "", latin, latin, _typeface(props, _A_SYM))


def _drawn(element) -> str:
    """The text of a text body, a paragraph or a table cell, as python-pptx's
    `.text` reads it — paragraphs on lines, a line break as a vertical tab —
    but with every run as its fonts print it."""
    paragraphs = [element] if element.tag == _A_P else element.iter(_A_P)
    lines = []
    for p in paragraphs:
        parts = []
        for child in p:
            if child.tag in (_A_R, _A_FLD):
                t = child.find(_A_T)
                parts.append(_t_shown(t) if t is not None else "")
            elif child.tag == _A_BR:
                parts.append("\v")
        lines.append("".join(parts))
    return "\n".join(lines)


def _position(shape) -> tuple[int, int]:
    try:
        return (int(shape.top or 0), int(shape.left or 0))
    except (TypeError, ValueError, AttributeError):
        return (0, 0)


def _reading_order(shapes):
    """Shapes top to bottom, left to right, groups opened in place.

    Rows are bucketed to a tenth of an inch, so two boxes side by side whose
    top edges differ by a pixel are still read left one first."""
    def key(shape):
        top, left = _position(shape)
        return (top // 91440, left)
    for shape in sorted(shapes, key=key):
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _reading_order(shape.shapes)
        else:
            yield shape


def _shape_text(shape, slide) -> str:
    if getattr(shape, "has_table", False) and shape.has_table:
        return markdown_table([[clean(_drawn(cell._tc)) for cell in row.cells]
                               for row in shape.table.rows])
    if getattr(shape, "has_chart", False) and shape.has_chart:
        return _chart_text(shape.chart)
    if shape.has_text_frame:
        lines = [clean(_drawn(p._p)) for p in shape.text_frame.paragraphs]
        return "\n".join(line for line in lines if line)
    return _smartart_text(shape, slide)


def _chart_text(chart) -> str:
    """A chart as its title and the table of what it plots."""
    title = ""
    try:
        if chart.has_title and chart.chart_title.has_text_frame:
            title = clean(_drawn(chart.chart_title.text_frame._txBody))
    except (AttributeError, KeyError, ValueError):
        title = ""
    tables = []
    try:
        for plot in chart.plots:
            categories = [str(c) for c in plot.categories][:MAX_CHART_POINTS]
            rows = [["", *categories]] if categories else []
            for series in plot.series:
                values = [_number(v) for v in series.values][:MAX_CHART_POINTS]
                rows.append([series.name or "", *values])
            table = markdown_table(rows)
            if table:
                tables.append(table)
    except (AttributeError, KeyError, ValueError, TypeError):
        pass
    return join_blocks([title, *tables])


def _number(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def _smartart_text(shape, slide) -> str:
    """The text of a SmartArt diagram, read out of its data part.

    A diagram is a graphic frame that points at a separate part holding its
    nodes; python-pptx hands back the frame and nothing in it."""
    try:
        ids = _RELIDS(shape.element)
    except (AttributeError, etree.XPathError):
        return ""
    if not ids:
        return ""
    rid = ids[0].get(_R_DM)
    try:
        part = slide.part.related_part(rid)
        tree = etree.fromstring(part.blob)
    except (KeyError, ValueError, etree.XMLSyntaxError):
        return ""
    lines = [clean(_t_shown(t)) for t in tree.iter(_A_T)]
    return "\n".join(line for line in lines if line)


def _notes(slide) -> str:
    if not slide.has_notes_slide:
        return ""
    frame = slide.notes_slide.notes_text_frame
    return clean(_drawn(frame._txBody)) if frame is not None else ""


def _pictures(slide) -> list[Picture]:
    """The pictures on a slide, each part once, with the alt text a person
    wrote for them. Not the fallback copy an `mc:AlternateContent` carries for
    older readers, which is the same picture again."""
    seen: set[str] = set()
    found: list[Picture] = []
    for pic in _PICS(slide._element):
        if _IN_FALLBACK(pic):
            continue
        blips = _BLIPS(pic)
        rid = blips[0].get(_R_EMBED) if blips else None
        if not rid:
            continue
        try:
            part = str(slide.part.related_part(rid).partname).lstrip("/")
        except KeyError:
            continue
        if part in seen:
            continue
        seen.add(part)
        names = _PIC_NAME(pic)
        alt = names[0].get("descr", "") if names else ""
        found.append(Picture(part=part,
                             caption=clean(_GENERATED_ALT.sub("", alt))))
    return found
