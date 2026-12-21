"""A Word document, divided into sections.

**Why sections and not pages.** A `.docx` has no pages. Pagination is what
Word does when it lays the text out for a printer — it depends on fonts, the
printer driver, the window, and two people with the same file disagree about
where page 7 starts. A citation into a page number nobody else can find is
worse than one that names none, so the part a Word document is divided into is
the one thing the FILE says about its own structure: its headings.

A section is everything from one heading to the next of the same or a higher
rank (`split_level`, 2 by default: chapters and their subchapters). One that
runs on past `max_chars` is cut at the next paragraph boundary and continues in
a section of its own under the same heading — a chapter of thirty pages is one
heading and no useful passage. Text before the first heading (a title page, a
distribution list) is a section too.

**What is read.** Paragraphs, list items, tables as Markdown, text boxes, and
the text of content controls. Deleted text in tracked changes is not read; the
inserted text is. A table of contents is skipped: it repeats every heading of
the document once more, on the first page, as a single passage that matches
every query about anything.

The running head and footer are read once and appended to the first section:
a report number in the header of every page is the one thing a keyword search
must keep finding, and it is the same line on every page.

**Pictures** are recorded per block, so a step working on one section can find
the figures in it without dividing the document again (`pictures_in`).

**A macro-enabled document** (`.docm`) is the same package with a different
name on its main part and a `vbaProject.bin` beside it. It is read exactly
like a `.docx`; the macros are bytes nobody here opens, let alone runs. A
Word 97–2003 file (`.doc`) reaches this module only as the `.docx` the
converter made of it (`mpa_office_plugin.legacy`).
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

from docx.opc.constants import CONTENT_TYPE as CT
from docx.opc.exceptions import PackageNotFoundError
from docx.opc.part import PartFactory
from docx.oxml.ns import qn
from docx.package import Package
from docx.parts.document import DocumentPart
from docx.text.paragraph import Paragraph

from mpa_office_plugin.ooxml import (clean, in_fonts, join_blocks, lets_go,
                                     markdown_table, refusal, symbol_char)

SPLIT_LEVEL = 2
MAX_CHARS = 3000

#: The main part of a macro-enabled document. python-docx knows only the plain
#: one, so this one is given the same part class — what is in it is the same
#: WordprocessingML.
DOCM_MAIN = "application/vnd.ms-word.document.macroEnabled.main+xml"
PartFactory.part_type_for.setdefault(DOCM_MAIN, DocumentPart)
_MAIN_PARTS = (CT.WML_DOCUMENT_MAIN, DOCM_MAIN)

_W_P = qn("w:p")
_W_TBL = qn("w:tbl")
_W_SDT = qn("w:sdt")
_W_SDT_CONTENT = qn("w:sdtContent")
_W_SDT_PR = qn("w:sdtPr")
_W_T = qn("w:t")
_W_SYM = qn("w:sym")
_W_RPR = qn("w:rPr")
_W_RFONTS = qn("w:rFonts")
_W_ASCII = qn("w:ascii")
_W_HANSI = qn("w:hAnsi")
_W_FONT = qn("w:font")
_W_CHAR = qn("w:char")
_W_TAB = qn("w:tab")
_W_BR = qn("w:br")
_W_CR = qn("w:cr")
_W_DEL = qn("w:del")
_W_MOVE_FROM = qn("w:moveFrom")
_W_TR = qn("w:tr")
_W_TC = qn("w:tc")
_W_PPR = qn("w:pPr")
_W_NUMPR = qn("w:numPr")
_W_OUTLINE = qn("w:outlineLvl")
_W_VAL = qn("w:val")
_W_DOCPART = qn("w:docPartGallery")
_W_DOCPART_OBJ = qn("w:docPartObj")
_A_BLIP = qn("a:blip")
_R_EMBED = qn("r:embed")
_R_ID = qn("r:id")
_MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
_V_IMAGEDATA = "{urn:schemas-microsoft-com:vml}imagedata"
_WP_DOCPR = qn("wp:docPr")

#: Style names that mark a heading. Word writes the built-in ones in English
#: whatever the interface language ("heading 1"), python-docx capitalises them,
#: and a document from another tool may name them in German.
_HEADING = re.compile(r"^(?:heading|überschrift)\s*(\d)$", re.IGNORECASE)
_TITLE = re.compile(r"^(?:title|titel)$", re.IGNORECASE)
_CAPTION_STYLE = re.compile(r"^(?:caption|beschriftung)$", re.IGNORECASE)
#: A caption written by hand rather than with the caption style — common in
#: reports that were converted from something else.
_CAPTION_TEXT = re.compile(
    r"^(?:abbildung|abb\.|bild|figure|fig\.|grafik|diagramm|foto)\s*\d",
    re.IGNORECASE)
#: The sentence Office appends to an alt text it wrote itself. What is left in
#: front of it is still a description, and a model's guess about a picture is
#: not the document's caption for it.
_GENERATED_ALT = re.compile(
    r"\s*(?:Automatisch generierte Beschreibung|Description automatically"
    r" generated)\.?\s*$", re.IGNORECASE)


@dataclass
class Picture:
    """A picture in the body, by the part that holds its bytes."""
    part: str
    caption: str = ""
    alt: str = ""


@dataclass
class Block:
    """One element of the body in reading order: a paragraph or a table."""
    kind: str                     # "heading" | "paragraph" | "table" | "caption"
    text: str
    level: int = 0                # for a heading
    pictures: list[Picture] = field(default_factory=list)


@dataclass
class Section:
    number: int                   # 1-based, as cited
    heading: str
    level: int
    text: str
    first_block: int
    end_block: int                # exclusive

    @property
    def chars(self) -> int:
        return len(self.text)


@dataclass
class Parsed:
    blocks: list[Block]
    furniture: str                # header and footer, once


@lets_go
def parse(data: bytes) -> Parsed:
    """The body of a Word document as blocks, in reading order."""
    try:
        document = _open(data)
    except (PackageNotFoundError, KeyError, ValueError) as exc:
        raise refusal("a Word document", exc) from exc
    except Exception as exc:  # noqa: BLE001 — a malformed zip says many things
        raise refusal("a Word document", exc) from exc
    body = document.element.body
    related = document.part.related_parts
    blocks: list[Block] = []
    for element in _body_elements(body):
        if element.tag == _W_P:
            blocks.append(_paragraph_block(element, document, related))
        elif element.tag == _W_TBL:
            blocks.append(Block(kind="table", text=_table_text(element),
                                pictures=_pictures(element, related)))
    _attach_captions(blocks)
    return Parsed(blocks=blocks, furniture=_furniture(document))


def _open(data: bytes):
    """The document of a `.docx` or a `.docm` — `docx.Document`, minus the
    check that refuses every main part but the plain one."""
    part = Package.open(io.BytesIO(data)).main_document_part
    if part.content_type not in _MAIN_PARTS:
        raise ValueError(f"not a Word document, its main part is"
                         f" {part.content_type!r}")
    return part.document


def sections(parsed: Parsed, split_level: int = SPLIT_LEVEL,
             max_chars: int = MAX_CHARS, furniture: bool = True,
             ) -> list[Section]:
    """The document divided at its headings.

    A heading of rank `split_level` or higher closes the section before it —
    unless that section holds nothing but headings so far, so "1 Einleitung"
    followed at once by "1.1 Anlass" is one section and not an empty one. A
    section past `max_chars` closes at the next paragraph, never inside a
    table, and the next one repeats its heading so that a passage out of the
    middle of a long chapter still says which chapter it is."""
    split_level = max(1, int(split_level or SPLIT_LEVEL))
    max_chars = max(200, int(max_chars or MAX_CHARS))
    made: list[Section] = []
    current: list[str] = []
    size = 0
    has_body = has_pictures = False
    heading, level, start = "", 0, 0

    def add(text: str) -> None:
        nonlocal size
        current.append(text)
        size += len(text) + 2

    def close(end: int) -> None:
        nonlocal current, size, has_body, has_pictures
        text = join_blocks(current)
        # A run of pictures with no word around them is still a place in the
        # document: it is where those figures are, and they need a part to
        # hang off.
        if text or has_pictures:
            made.append(Section(number=len(made) + 1, heading=heading,
                                level=level, text=text, first_block=start,
                                end_block=end))
        current, size, has_body, has_pictures = [], 0, False, False

    for index, block in enumerate(parsed.blocks):
        if block.kind == "heading" and block.level <= split_level:
            if has_body:
                close(index)
                start = index
            if not current:
                heading, level, start = block.text, block.level, index
            add(_heading_line(block))
            has_pictures = has_pictures or bool(block.pictures)
            continue
        if has_body and size >= max_chars and block.kind != "table":
            close(index)
            start = index
            if heading:
                add(_heading_line(Block("heading", heading,
                                        level=max(level, 1))))
        if block.kind == "heading":
            add(_heading_line(block))
        elif block.text:
            add(block.text)
            has_body = True
        if block.pictures:
            has_body = has_pictures = True
    close(len(parsed.blocks))

    if furniture and parsed.furniture and made:
        first = made[0]
        first.text = join_blocks([first.text, parsed.furniture])
    return made


def pictures_in(parsed: Parsed, first_block: int, end_block: int) -> list[Picture]:
    """The pictures between two block positions, each part once.

    Once, because a logo pasted twice into the same section is one picture to
    describe, and two items at the same address would be one citation twice."""
    seen: set[str] = set()
    found: list[Picture] = []
    for block in parsed.blocks[first_block:end_block]:
        for picture in block.pictures:
            if picture.part not in seen:
                seen.add(picture.part)
                found.append(picture)
    return found


# --- reading the body ---------------------------------------------------------

def _body_elements(body):
    """Paragraphs and tables of the body, with content controls opened up.

    A content control (`w:sdt`) wraps ordinary paragraphs — a form field, a
    cover page, a bibliography — and its text is the document's like any
    other. The one exception is the table of contents, which Word keeps in a
    content control of its own gallery."""
    for element in body:
        if element.tag == _W_SDT:
            if _is_toc(element):
                continue
            content = element.find(_W_SDT_CONTENT)
            if content is not None:
                yield from _body_elements(content)
        elif element.tag in (_W_P, _W_TBL):
            yield element


def _is_toc(sdt) -> bool:
    props = sdt.find(_W_SDT_PR)
    if props is None:
        return False
    obj = props.find(_W_DOCPART_OBJ)
    gallery = obj.find(_W_DOCPART) if obj is not None else None
    value = gallery.get(_W_VAL) if gallery is not None else ""
    return "table of contents" in (value or "").lower()


def _runs_text(element) -> str:
    """Every visible letter under an element, in document order.

    Walked by hand rather than through python-docx's `text`, which reads only
    the paragraph's own runs: a text box is a paragraph INSIDE a run, and its
    letters are missing from `paragraph.text`. Two subtrees are skipped — the
    fallback copy of a drawing that newer Word writes for older readers (it
    would read every text box twice), and text a tracked change deleted or
    moved away.

    A run in a Symbol or Wingdings font is read as the glyphs it prints, and a
    glyph inserted by number (`w:sym`) is read at all (`ooxml.in_fonts`)."""
    out: list[str] = []

    def walk(node, nested: bool) -> None:
        tag = node.tag
        if tag in (_MC_FALLBACK, _W_DEL, _W_MOVE_FROM):
            return
        if tag == _W_T:
            out.append(_shown(node))
        elif tag == _W_SYM:
            out.append(symbol_char(node.get(_W_FONT), node.get(_W_CHAR)))
        elif tag == _W_TAB:
            out.append("\t")
        elif tag in (_W_BR, _W_CR):
            out.append("\n")
        for child in node:
            walk(child, True)
        if tag == _W_P and nested:
            out.append("\n")

    walk(element, False)
    return clean("".join(out))


def _shown(t) -> str:
    """A `w:t` as the fonts of its run print it."""
    text = t.text or ""
    run = t.getparent()
    props = run.find(_W_RPR) if run is not None else None
    fonts = props.find(_W_RFONTS) if props is not None else None
    if fonts is None:
        return text
    low = fonts.get(_W_ASCII)
    return in_fonts(text, low, fonts.get(_W_HANSI) or low)


def _paragraph_block(p, document, related) -> Block:
    paragraph = Paragraph(p, document._body)
    text = _runs_text(p)
    pictures = _pictures(p, related)
    style = _style_name(paragraph)
    level = _heading_level(p, paragraph, style)
    if level and text:
        return Block(kind="heading", text=text.replace("\n", " "), level=level,
                     pictures=pictures)
    if text and (_CAPTION_STYLE.match(style) or _CAPTION_TEXT.match(text)):
        return Block(kind="caption", text=text, pictures=pictures)
    if text and _is_list_item(p, style):
        text = "- " + text.replace("\n", "\n  ")
    return Block(kind="paragraph", text=text, pictures=pictures)


def _style_name(paragraph: Paragraph) -> str:
    try:
        style = paragraph.style
    except (KeyError, ValueError):
        return ""
    return (style.name or "") if style is not None else ""


def _heading_level(p, paragraph: Paragraph, style: str) -> int:
    """The rank of a heading, 0 for a paragraph that is not one.

    By style first — the built-in heading styles and the title — and by the
    styles a custom one is based on, because "MPA Überschrift 1" based on
    "heading 1" is the normal way a house style is built. Then by an outline
    level set directly on the paragraph or its style, which is what a document
    converted from another tool usually has instead."""
    try:
        current = paragraph.style
    except (KeyError, ValueError):
        current = None
    for _ in range(4):
        if current is None:
            break
        name = current.name or ""
        found = _HEADING.match(name)
        if found:
            return max(1, int(found.group(1)))
        if _TITLE.match(name):
            return 1
        current = current.base_style
    for props in (p.find(_W_PPR), _style_props(paragraph)):
        if props is None:
            continue
        outline = props.find(_W_OUTLINE)
        if outline is not None:
            try:
                value = int(outline.get(_W_VAL))
            except (TypeError, ValueError):
                continue
            # 9 is "body text" in Word's outline numbering, not a heading.
            if 0 <= value < 9:
                return value + 1
    return 0


def _style_props(paragraph: Paragraph):
    try:
        style = paragraph.style
    except (KeyError, ValueError):
        return None
    if style is None:
        return None
    return style.element.find(_W_PPR)


def _is_list_item(p, style: str) -> bool:
    props = p.find(_W_PPR)
    if props is not None and props.find(_W_NUMPR) is not None:
        return True
    return style.lower().startswith(("list", "liste", "aufzählung"))


def _table_text(tbl) -> str:
    """A table as Markdown. Merged cells repeat their text into every column
    they span — python-docx's view, and the right one for a reader who scans a
    row: the value is in that column."""
    rows: list[list[str]] = []
    for tr in tbl.iter(_W_TR):
        if tr.getparent() is not tbl:
            continue          # a nested table's rows belong to its cell
        rows.append([_runs_text(tc).replace("\n", " ")
                     for tc in tr.findall(_W_TC)])
    return markdown_table(rows)


def _pictures(element, related) -> list[Picture]:
    """The pictures an element shows, by part name. DrawingML (`a:blip`) for
    anything Word wrote this century, VML (`v:imagedata`) for the rest —
    except the VML copy inside a drawing's fallback, which is the same
    picture again.

    The alt text a person wrote (`wp:docPr/@descr`) comes along as the
    caption until a real one is found: it stands in front of the picture in
    the same drawing, so the walk meets it first."""
    found: list[Picture] = []
    alt = ""

    def walk(node) -> None:
        nonlocal alt
        if node.tag == _MC_FALLBACK:
            return
        if node.tag == _WP_DOCPR:
            alt = clean(_GENERATED_ALT.sub("", node.get("descr") or ""))
        rid = None
        if node.tag == _A_BLIP:
            rid = node.get(_R_EMBED)
        elif node.tag == _V_IMAGEDATA:
            rid = node.get(_R_ID)
        if rid and rid in related:
            found.append(Picture(part=str(related[rid].partname).lstrip("/"),
                                 alt=alt))
            alt = ""
        for child in node:
            walk(child)

    walk(element)
    return found


def _attach_captions(blocks: list[Block]) -> None:
    """A caption belongs to the nearest picture before it — within two blocks,
    which is where Word puts one — or else to the first picture right after
    it (a table's caption sits above it). A caption that finds no picture
    stays an ordinary line of text."""
    for index, block in enumerate(blocks):
        if block.kind != "caption":
            continue
        block.kind = "paragraph"
        candidates = blocks[max(0, index - 2):index + 1][::-1] \
            + blocks[index + 1:index + 2]
        for other in candidates:
            free = [p for p in other.pictures if not p.caption]
            if free:
                free[0].caption = block.text
                break


def _furniture(document) -> str:
    """The running heads and footers, each distinct line once.

    All six of them per section — first page, even pages and the rest — since
    a report's number is often only on the first page's. One that is linked to
    the previous section has no text of its own."""
    seen: list[str] = []
    for section in document.sections:
        for name in ("first_page_header", "header", "even_page_header",
                     "first_page_footer", "footer", "even_page_footer"):
            try:
                part = getattr(section, name)
                if part.is_linked_to_previous:
                    continue
                element = part._element
            except (AttributeError, KeyError, ValueError):
                continue
            for p in element.iter(_W_P):
                line = _runs_text(p).replace("\n", " ").strip()
                if line and line not in seen:
                    seen.append(line)
    return "\n".join(seen)


def _heading_line(block: Block) -> str:
    return f"{'#' * max(1, min(block.level, 6))} {block.text}"
