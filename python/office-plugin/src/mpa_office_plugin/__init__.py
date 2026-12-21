"""Word, PowerPoint and Excel files for the corpus platform — as a plugin, on the
public contract.

The third format family written against the contract, and the first that is
three formats at once. What it contributes is the PDF plugin's shape, applied
to what each format has of its own:

  * a Word document is divided into SECTIONS at its headings — it has no pages
    (see `docx`), so a page number would be an address nobody else can find.
    A `.docm` is read as the `.docx` it is; a `.doc` as the `.docx` the
    `convert` helper makes of it, kept as the file's `docx` rendition
    (`legacy`) — and made for the reader on request where the browser cannot
    draw the `.doc` itself and no run has converted it yet (`_reader_copy`),
  * a presentation into SLIDES, which is what a person cites anyway,
  * a workbook into SHEETS.

A `.ppt` and an `.xls` go the same way as a `.doc`: converted by the same
helper into a `.pptx` and an `.xlsx`, kept as the file's `pptx` and `xlsx`
renditions, and divided like the file they became.

Each part comes with its text, so it is findable and embeddable the moment it
exists, exactly as a page of a PDF with a text layer is. And the pictures a
document or a slide embeds become FIGURES under their part, drawn on demand
and never stored (`visual="drawn"`), so the platform's own vision steps
describe and embed them as they do a crop out of a report — without this
plugin bringing a prompt of its own.

Held to the rules a third party is:

  * it imports `mpa_plugin_sdk`, its readers and Pillow, and neither
    `mpa_corpus` nor `backend` (`tests/test_office_contract_only.py`),
  * it never touches the database. It returns items and the host stores them,
  * it never receives bytes in a request. It fetches them back through the
    host like anyone else,
  * it runs as its own SERVICE — `mpa_office_plugin.service` behind uvicorn,
    `MPA_PLUGINS="office=http://office-plugin:8093"`.

**What is not here: a picture of a whole slide or page.** Drawing an Office
document needs a layout engine — fonts, line breaking, pagination — and the
only one this deployment has is the one in the browser (`js/office-plugin-ui`).
So a slide is read as its text and its pictures, and a vision model sees the
pictures; a diagram drawn out of shapes is read through the text in those
shapes. Every part is honest about this by declaring no `visual`.
"""
from __future__ import annotations

import re
import threading
from collections import OrderedDict
from pathlib import Path

from mpa_plugin_sdk import Capability, Made, Media, Plugin, Result
from mpa_plugin_sdk import helpers
from mpa_plugin_sdk.helpers import HelperRefused

from mpa_office_plugin import docx, legacy, ooxml, pptx, xlsx

HERE = Path(__file__).resolve().parent

#: The version of the nodes' code: what keys every step built on these kinds
#: (`plugin.node(version=)`). Pinned to the plugin version their results were
#: keyed by until 2026-12-21, so no step recomputed when the manifest moved
#: for a reason that is not theirs. Bump it, or give a node its own, when what
#: a node DOES changes.
V_NODES = "2026-12-10.2"

plugin = Plugin(
    id="office",
    # Bump with EVERY change to the manifest: the host refuses a manifest whose
    # content moved under an unchanged version. It keys no step since
    # 2026-12-21.1 — the nodes name `V_NODES` above.
    # 2026-12-10.1: a run in a Symbol or Wingdings font is read as the glyphs
    # it prints, and a glyph inserted by number (`w:sym`) is read at all.
    # 2026-12-10.2: so is a workbook cell or rich-text run in such a font.
    # 2026-12-21.1: no `local` on the file types (the desktop shell is gone),
    # ui_sdk 3.0. No step moved: every node pins the version its code had
    # (`V_NODES`), so the manifest's version keys none of them any more.
    version="2026-12-21.1",
    name={"de": "Office", "en-US": "Office"},
)

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOCM = "application/vnd.ms-word.document.macroEnabled.12"
DOC = "application/msword"
PPTX = legacy.PPTX
PPT = "application/vnd.ms-powerpoint"
XLSX = legacy.XLSX
XLS = "application/vnd.ms-excel"

# --- the parts ----------------------------------------------------------------
#
# Bare ids — the host prefixes the namespace, so these become `office/section`,
# `office/slide` and `office/sheet`. Each hangs directly off the file, which is
# what makes it a passage a search may land on (`search.shared.passage_types`).
# One type per kind of file, because a file is divided once.

SECTION = "section"
SLIDE = "slide"
SHEET = "sheet"

plugin.content_type(
    SECTION, parent="mpa/file",
    name={"de": "Abschnitt", "en-US": "Section"},
    name_plural={"de": "Abschnitte", "en-US": "Sections"},
    # A position, counted in the order the document reads. Not a heading: two
    # sections may share one (a long chapter continues under its own name),
    # and an address has to say WHICH.
    locator={"section_no": "int"},
    label={"de": "Abschn. {section_no}", "en-US": "sect. {section_no}"},
)

plugin.content_type(
    SLIDE, parent="mpa/file",
    name={"de": "Folie", "en-US": "Slide"},
    name_plural={"de": "Folien", "en-US": "Slides"},
    locator={"slide_no": "int"},
    label={"de": "Folie {slide_no}", "en-US": "slide {slide_no}"},
)

plugin.content_type(
    SHEET, parent="mpa/file",
    name={"de": "Tabellenblatt", "en-US": "Sheet"},
    name_plural={"de": "Tabellenblätter", "en-US": "Sheets"},
    # The number is the address and the name is how a person says it: "Blatt
    # Zugversuche" is a citation somebody can check, "Blatt 3" is one they
    # have to count tabs for. Both, because a sheet can be renamed and a
    # number cannot be read.
    locator={"sheet_no": "int", "sheet": "string"},
    label={"de": "Blatt {sheet}", "en-US": "sheet {sheet}"},
)

# --- the pictures in them -----------------------------------------------------
#
# Two types and not one, because a type has one parent: a picture on a slide
# and a picture in a section of a report hang off different things, and the
# host grounds a description in its PARENT's text. Both are subjects
# (`described`, the default) — a micrograph pasted into a status presentation
# is exactly what the vision steps are for.

SLIDE_FIGURE = "slide_figure"
SECTION_FIGURE = "section_figure"

plugin.content_type(
    SLIDE_FIGURE, parent=SLIDE,
    name={"de": "Abbildung", "en-US": "Figure"},
    name_plural={"de": "Abbildungen", "en-US": "Figures"},
    # The part that holds the bytes, inside the file. It IS the address: the
    # same picture twice on one slide is one figure, and the drawing below
    # needs nothing else to find it.
    locator={"slide_no": "int", "media": "string"},
    label={"de": "Folie {slide_no}", "en-US": "slide {slide_no}"},
    visual="drawn",
)

plugin.content_type(
    SECTION_FIGURE, parent=SECTION,
    name={"de": "Abbildung", "en-US": "Figure"},
    name_plural={"de": "Abbildungen", "en-US": "Figures"},
    locator={"section_no": "int", "media": "string"},
    label={"de": "Abschn. {section_no}", "en-US": "sect. {section_no}"},
    visual="drawn",
)


# --- dividing -----------------------------------------------------------------

def _refused(exc: Exception) -> Result:
    return Result(outcome="error", error=str(exc)[:300])


#: What reading a file can fail with that is the item's own state: unreadable
#: bytes, an old file the converter refused, an old file on a deployment
#: without one.
_REFUSALS = (ooxml.Unreadable, HelperRefused, legacy.NoConverter)


@plugin.node(kind="sections", version=V_NODES, input_type="mpa/file", output_type=SECTION,
             group="ingest", outputs=("out", "empty", "error"),
             reads_source=True, text=True,
             renditions=(legacy.WORD.rendition,),
             name={"de": "Word-Dokument in Abschnitte teilen",
                   "en-US": "Divide Word document into sections"},
             description={
                 "de": "Teilt eine .docx, .docm oder .doc an ihren"
                       " Überschriften und legt je Abschnitt ein Item mit"
                       " seinem Text an — Absätze, Listen, Tabellen als"
                       " Markdown, Textfelder. Eine .doc wird dafür einmal in"
                       " eine .docx umgewandelt und als Rendition `docx`"
                       " behalten. Beispiel: das Kapitel „4.2 Zugversuch“"
                       " eines Prüfberichts wird eine zitierbare Stelle.",
                 "en-US": "Divides a .docx, .docm or .doc at its headings and"
                          " makes one item per section with its text —"
                          " paragraphs, lists, tables as Markdown, text boxes."
                          " A .doc is converted to a .docx once for this and"
                          " kept as the `docx` rendition. Example: chapter"
                          " “4.2 Tensile test” of a report becomes a citable"
                          " place."},
             params={
                 "split_level": {"type": "int", "default": docx.SPLIT_LEVEL,
                                 "affects_output": True},
                 "max_chars": {"type": "int", "default": docx.MAX_CHARS,
                               "affects_output": True},
                 "furniture": {"type": "bool", "default": True,
                               "affects_output": True},
             })
def divide_sections(step, item):
    """One Word document in, its sections out.

    `split_level` is the deepest heading that starts a section of its own;
    `max_chars` is where a section that runs on is cut, at a paragraph;
    `furniture` puts the running head and footer once into the first section,
    because that is where a report's number is.

    A `.doc` is divided as its converted copy, and this is the step that
    records that copy: the figures and the viewer find it as the file's
    `docx` rendition."""
    p = step.params
    try:
        data, rendition = legacy.package(step, item, legacy.WORD)
        parsed = ooxml.parsed(item.get("content_url") or "", "docx",
                              lambda: data, docx.parse, step)
    except _REFUSALS as exc:
        return _refused(exc)
    found = docx.sections(parsed, int(p.get("split_level") or docx.SPLIT_LEVEL),
                          int(p.get("max_chars") or docx.MAX_CHARS),
                          furniture=bool(p.get("furniture", True)))
    if not found:
        return Result(outcome="empty", rendition=rendition,
                      detail={"blocks": len(parsed.blocks),
                              "reason": "no text and no pictures"})
    made = [Made(text=s.text, label=s.heading or None,
                 locator={"section_no": s.number},
                 meta={"heading": s.heading, "level": s.level,
                       "blocks": [s.first_block, s.end_block],
                       "chars": s.chars})
            for s in found]
    return Result(outcome="out", items=made, rendition=rendition,
                  detail={"sections": len(made), "blocks": len(parsed.blocks),
                          "chars": sum(s.chars for s in found),
                          **({"converted": True} if rendition else {})})


@plugin.node(kind="slides", version=V_NODES, input_type="mpa/file", output_type=SLIDE,
             group="ingest", outputs=("out", "empty", "error"),
             reads_source=True, text=True,
             renditions=(legacy.POWERPOINT.rendition,),
             name={"de": "Präsentation in Folien teilen",
                   "en-US": "Divide presentation into slides"},
             description={
                 "de": "Legt je Folie einer .pptx oder .ppt ein Item an: Titel,"
                       " Text in Lesereihenfolge, Tabellen, die Zahlen hinter"
                       " Diagrammen, SmartArt und Sprechernotizen. Eine .ppt"
                       " wird dafür einmal in eine .pptx umgewandelt und als"
                       " Rendition `pptx` behalten. Beispiel: ein Diagramm der"
                       " Zugfestigkeit ist über seine Werte auffindbar.",
                 "en-US": "Makes one item per slide of a .pptx or .ppt: title,"
                          " text in reading order, tables, the numbers behind"
                          " charts, SmartArt and speaker notes. A .ppt is"
                          " converted to a .pptx once for this and kept as the"
                          " `pptx` rendition. Example: a chart of tensile"
                          " strengths is findable by its values."},
             params={"notes": {"type": "bool", "default": True,
                               "affects_output": True}})
def divide_slides(step, item):
    """One presentation in, its slides out — every slide, with text or not.

    A slide that holds only a photograph is still a place in the deck: it is
    where that figure is, and the figure needs a part to hang off. So a deck
    leaves by `empty` only when it has no slides at all.

    A `.ppt` is divided as its converted copy, and this is the step that
    records that copy as the file's `pptx` rendition."""
    try:
        found, _, rendition = _slides(step, item,
                                      notes=bool(step.params.get("notes", True)))
    except _REFUSALS as exc:
        return _refused(exc)
    if not found:
        return Result(outcome="empty", rendition=rendition,
                      detail={"slides": 0})
    made = [Made(text=s.text, label=s.title or None,
                 locator={"slide_no": s.number},
                 meta={"title": s.title, "chars": s.chars,
                       "pictures": len(s.pictures),
                       **({"hidden": True} if s.hidden else {})})
            for s in found]
    return Result(outcome="out", items=made, rendition=rendition,
                  detail={"slides": len(made),
                          "with_text": sum(1 for s in found if s.text),
                          "pictures": sum(len(s.pictures) for s in found),
                          **({"converted": True} if rendition else {})})


@plugin.node(kind="sheets", version=V_NODES, input_type="mpa/file", output_type=SHEET,
             group="ingest", outputs=("out", "empty", "error"),
             reads_source=True, text=True,
             renditions=(legacy.EXCEL.rendition,),
             name={"de": "Arbeitsmappe in Blätter teilen",
                   "en-US": "Divide workbook into sheets"},
             description={
                 "de": "Legt je Tabellenblatt einer .xlsx oder .xls ein Item"
                       " an, mit den Zellwerten zeilenweise als Text (die"
                       " zuletzt berechneten Werte, keine Formeln). Eine .xls"
                       " wird dafür einmal in eine .xlsx umgewandelt und als"
                       " Rendition `xlsx` behalten. Beispiel: das Blatt"
                       " „Zugversuche“ einer Messreihe ist über seine"
                       " Probennummern auffindbar.",
                 "en-US": "Makes one item per sheet of an .xlsx or .xls, with"
                          " the cell values row by row as text (the last"
                          " computed values, not the formulas). An .xls is"
                          " converted to an .xlsx once for this and kept as"
                          " the `xlsx` rendition. Example: the sheet “Tensile"
                          " tests” of a series is findable by its specimen"
                          " numbers."},
             params={
                 "max_rows": {"type": "int", "default": xlsx.MAX_ROWS,
                              "affects_output": True},
                 "max_chars": {"type": "int", "default": xlsx.MAX_CHARS,
                               "affects_output": True},
             })
def divide_sheets(step, item):
    """One workbook in, its sheets out — the ones with anything in them.

    An empty sheet is not a place anything can be found in, and unlike an
    empty slide nothing hangs off it. An `.xls` is divided as its converted
    copy, recorded as the file's `xlsx` rendition."""
    p = step.params
    try:
        data, rendition = legacy.package(step, item, legacy.EXCEL)
        with ooxml.parse_budget(len(data), step):
            found = xlsx.parse(data,
                               int(p.get("max_rows") or xlsx.MAX_ROWS),
                               int(p.get("max_chars") or xlsx.MAX_CHARS))
    except _REFUSALS as exc:
        return _refused(exc)
    used = [s for s in found if s.text]
    if not used:
        return Result(outcome="empty", rendition=rendition,
                      detail={"sheets": len(found)})
    made = [Made(text=s.text, label=s.name,
                 locator={"sheet_no": s.number, "sheet": s.name},
                 meta={"rows": s.rows, "chars": s.chars,
                       **({"truncated": True} if s.truncated else {}),
                       **({"hidden": True} if s.hidden else {})})
            for s in used]
    return Result(outcome="out", items=made, rendition=rendition,
                  detail={"sheets": len(found), "with_cells": len(used),
                          "truncated": sum(1 for s in used if s.truncated),
                          **({"converted": True} if rendition else {})})


# --- the pictures -------------------------------------------------------------

#: A number in a caption, for the grounding of a description: "Abbildung 3"
#: lets the host find the sentences that mention figure 3 in the text around it.
_REF_NO = re.compile(r"\b(?:abbildung|abb\.|bild|figure|fig\.|grafik|diagramm"
                     r"|foto|tabelle|table)\s*(\d+)", re.IGNORECASE)

FIGURE_PARAMS = {
    "min_px": {"type": "int", "default": 100, "affects_output": True},
}


def _figures(step, item, pictures, address: dict,
             data: bytes | None = None) -> Result:
    """The drawable pictures among `pictures`, as figures at `address`.

    A picture is offered only when it can be drawn and is big enough to be one
    — a bullet glyph or a 16-pixel icon pasted as an image is not a figure,
    and a vector format nobody here rasterises would be a vision step failing
    one item at a time. `data` is the package the pictures are members of,
    when that is not the file itself (an old file's converted copy)."""
    data = step.fetch(item) if data is None else data
    floor = int(step.params.get("min_px") or 0)
    made, skipped = [], 0
    for picture in pictures:
        try:
            facts = ooxml.picture_facts(ooxml.member(data, picture.part))
        except (LookupError, ooxml.Unreadable):
            facts = None
        if facts is None or min(facts.width, facts.height) < floor:
            skipped += 1
            continue
        caption = picture.caption or getattr(picture, "alt", "")
        ref = _REF_NO.search(caption or "")
        made.append(Made(
            label=caption or None,
            locator={**address, "media": picture.part},
            meta={"kind": "figure", "caption": caption,
                  **({"ref_no": ref.group(1)} if ref else {}),
                  "width": facts.width, "height": facts.height,
                  "format": facts.format}))
    if not made:
        return Result(outcome="empty", detail={"found": 0, "skipped": skipped})
    return Result(outcome="out", items=made,
                  detail={"found": len(made), "skipped": skipped})


@plugin.node(kind="slide_figures", version=V_NODES, input_type=SLIDE, output_type=SLIDE_FIGURE,
             group="detect", outputs=("out", "empty", "error"),
             reads_source=True, params=FIGURE_PARAMS,
             name={"de": "Bilder der Folie",
                   "en-US": "Pictures on the slide"},
             description={
                 "de": "Ohne Modell: macht jedes eingebettete Bild einer Folie"
                       " zu einer Abbildung, mit dem Alternativtext als"
                       " Beschriftung. Beispiel: ein Schliffbild auf Folie 7"
                       " wird beschreibbar.",
                 "en-US": "No model: makes every picture embedded in a slide a"
                          " figure, with its alt text as the caption. Example:"
                          " a micrograph on slide 7 becomes describable."})
def slide_figures(step, item):
    number = int((item.get("locator") or {}).get("slide_no") or 0)
    try:
        found, data, _ = _slides(step, item)
    except _REFUSALS as exc:
        return _refused(exc)
    return _figures(step, item, pptx.pictures_on(found, number),
                    {"slide_no": number}, data=data)


@plugin.node(kind="section_figures", version=V_NODES, input_type=SECTION,
             output_type=SECTION_FIGURE, group="detect",
             outputs=("out", "empty", "error"), reads_source=True,
             params=FIGURE_PARAMS,
             name={"de": "Bilder des Abschnitts",
                   "en-US": "Pictures in the section"},
             description={
                 "de": "Ohne Modell: macht jedes eingebettete Bild eines"
                       " Abschnitts zu einer Abbildung, mit seiner"
                       " Bildunterschrift. Beispiel: „Abbildung 3:"
                       " Bruchfläche Probe 2“ wird über die Unterschrift"
                       " auffindbar, bevor ein Modell das Bild gesehen hat.",
                 "en-US": "No model: makes every picture embedded in a section"
                          " a figure, with its caption. Example: “Figure 3:"
                          " fracture surface, specimen 2” is findable by its"
                          " caption before a model has seen the picture."})
def section_figures(step, item):
    """The pictures of one section, found where the divider put its bounds.

    The divider recorded which blocks of the body the section spans
    (`meta.blocks`), so this does not divide the document again — and cannot
    disagree with how it was divided, whatever parameters that took."""
    locator = item.get("locator") or {}
    bounds = (item.get("meta") or {}).get("blocks") or []
    if len(bounds) != 2:
        return Result(outcome="error",
                      error="the section carries no block bounds — divide the"
                            " document again")
    try:
        data, _ = legacy.package(step, item, legacy.WORD)
        parsed = ooxml.parsed(item.get("content_url") or "", "docx",
                              lambda: data, docx.parse, step)
    except _REFUSALS as exc:
        return _refused(exc)
    return _figures(step, item,
                    docx.pictures_in(parsed, int(bounds[0]), int(bounds[1])),
                    {"section_no": int(locator.get("section_no") or 0)},
                    data=data)


def _slides(step, item, notes: bool = True):
    """The slides of the file this item belongs to, parsed once per file and
    generation for every step that asks — with the package they were read
    from and the rendition that package is, for a `.ppt`. The figure step
    does not care about notes and shares the divider's parse whichever way
    that was set."""
    data, rendition = legacy.package(step, item, legacy.POWERPOINT)
    found = ooxml.parsed(item.get("content_url") or "",
                         "pptx" if notes else "pptx-without-notes",
                         lambda: data,
                         lambda raw: pptx.parse(raw, notes=notes), step)
    return found, data, rendition


# --- drawing ------------------------------------------------------------------

#: Rendered-PNG cache, for the reason the PDF plugin has one: a results page
#: shows thirty thumbnails at once, and each is a fetch of the whole file. The
#: key carries the file's generation through its content address. Bounded by
#: bytes, not entries: a picture is drawn at up to 4,000 px, and sixty-four of
#: those is not a number of entries anybody chose. Under a lock: the browser's
#: drawings arrive on several threads at once.
_MEDIA_CACHE_BYTES = 64 * 1024 * 1024
_media_cache: "OrderedDict[tuple, bytes]" = OrderedDict()
_media_lock = threading.Lock()


def _draw(step, item, binary: legacy.Binary) -> Media:
    """An embedded picture, normalised, drawn on demand.

    Nothing is stored: the picture is a member of the file, and its address is
    in the locator. The host asks with `max_px` for a model and the browser
    with whatever it is about to show."""
    loc = item.get("locator") or {}
    part = str(loc.get("media") or "")
    if not part:
        raise LookupError("the item names no picture part")
    try:
        max_px = int(step.params.get("max_px") or ooxml.DEFAULT_MAX_PX)
    except (TypeError, ValueError):
        max_px = ooxml.DEFAULT_MAX_PX
    key = (item.get("content_url"), part, max_px)
    with _media_lock:
        hit = _media_cache.get(key)
        if hit is not None:
            _media_cache.move_to_end(key)
    if hit is None:
        # A picture of an old file is a member of its converted copy, which
        # the host keeps; the converter is not asked again for a thumbnail.
        package, _ = legacy.package(step, item, binary)
        hit = ooxml.render_png(ooxml.member(package, part), max_px)
        _media_keep(key, hit)
    return Media(data=hit, media_type="image/png")


def _media_keep(key: tuple, png: bytes) -> None:
    """Remember a drawing, the oldest going first past the byte budget; one
    larger than the whole budget is not kept."""
    if len(png) > _MEDIA_CACHE_BYTES:
        return
    with _media_lock:
        _media_cache[key] = png
        _media_cache.move_to_end(key)
        while sum(len(v) for v in _media_cache.values()) > _MEDIA_CACHE_BYTES:
            _media_cache.popitem(last=False)


plugin.media(content_type=SLIDE_FIGURE, media_type="image/png")(
    lambda step, item: _draw(step, item, legacy.POWERPOINT))
plugin.media(content_type=SECTION_FIGURE, media_type="image/png")(
    lambda step, item: _draw(step, item, legacy.WORD))


def _reader_copy(binary: legacy.Binary):
    """An old file as its OOXML package, for the reader, before any run has
    read it.

    The browser draws most Office 97–2003 files itself; what its reader
    refuses is converted here, by the same helper the dividing step asks.
    Nothing is recorded — that is the dividing step's — but the conversion
    stays in this process (`Step.derived`) and that step finds it there. A
    `.doc` that is really a `.docx` under the old name comes back as
    itself."""
    def make(step, item) -> Media:
        try:
            data, _ = legacy.package(step, item, binary)
        except ooxml.Unreadable as exc:
            raise HelperRefused(str(exc)) from exc
        return Media(data=data, media_type=binary.media_type)
    return make


for _binary, _old in ((legacy.WORD, DOC), (legacy.POWERPOINT, PPT),
                      (legacy.EXCEL, XLS)):
    plugin.rendition(kind=_binary.rendition, media_type=_binary.media_type,
                     of=(_old,))(_reader_copy(_binary))


# --- the viewer ---------------------------------------------------------------
#
# BUILT, from `js/office-plugin-ui`, into the directory below — the same
# arrangement as the PDF reader: the module, its stylesheet, and its assets
# (the three parsers are WebAssembly, and each format's renderer is a chunk of
# its own so a workbook does not load the presentation engine). Without a build
# this is a plugin without a browser module, which the contract allows.
UI_MODULE = HERE / "ui" / "module.js"
UI_STYLES = HERE / "ui" / "styles.css"
UI_ASSETS = HERE / "ui" / "ui"

#: The UI contract this viewer declares — pinned, for the reason spelled out
#: at `mpa_pdf_plugin.UI_SDK_PIN`: the string is in the manifest, and the
#: manifest's version is in the fingerprint of every step this plugin
#: contributes. 3.0 since `host.desktop` went (2026-12-21); the viewer has an
#: old file its browser reader refuses converted on request
#: (`contentUrl({rendition, make})`, 2.4).
UI_SDK_PIN = "3.0"

if UI_MODULE.is_file() and UI_STYLES.is_file():
    plugin.ui(module=UI_MODULE, styles=UI_STYLES,
              assets=UI_ASSETS if UI_ASSETS.is_dir() else None,
              ui_sdk=UI_SDK_PIN)


# --- readiness ----------------------------------------------------------------

def _probes() -> dict[str, bytes]:
    """The smallest file of each kind, written by the same libraries that read
    them — so "can this process read a workbook" is answered by reading one."""
    import io

    from docx import Document
    from openpyxl import Workbook
    from pptx import Presentation

    out = {}
    buffer = io.BytesIO()
    Document().save(buffer)
    out["docx"] = buffer.getvalue()
    buffer = io.BytesIO()
    Presentation().save(buffer)
    out["pptx"] = buffer.getvalue()
    buffer = io.BytesIO()
    Workbook().save(buffer)
    out["xlsx"] = buffer.getvalue()
    return out


@plugin.readiness
def _ready():
    """Whether each of the three readers opens a file of its kind.

    Per format, because losing one reader to a broken wheel and losing all of
    them are different days."""
    try:
        probes = _probes()
    except Exception as exc:  # noqa: BLE001 — a reader that will not even write
        why = str(exc)[:200]
        return [Capability(id=k, ok=False, detail=why)
                for k in ("docx", "pptx", "xlsx")]
    readers = {"docx": docx.parse, "pptx": pptx.parse, "xlsx": xlsx.parse}
    found = []
    for kind, read in readers.items():
        try:
            read(probes[kind])
            found.append(Capability(id=kind, ok=True))
        except Exception as exc:  # noqa: BLE001
            found.append(Capability(id=kind, ok=False, detail=str(exc)[:200]))
    # An old file is read through the converter, so whether one can be read
    # here is whether that helper answers.
    ok, why = helpers.ready(legacy.HELPER)
    found.extend(Capability(id=k, ok=ok, detail=why) for k in ("doc", "ppt", "xls"))
    return found


# --- the file types -----------------------------------------------------------
#
# Icons in the host's own family: lucide's page with its fold, and inside it one
# large mark that says which kind — lines of prose, a slide, a grid. Drawn at 16
# pixels in a tree row, where a letter would be a smudge.

_PAGE = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"'
         ' fill="none" stroke="currentColor" stroke-width="2"'
         ' stroke-linecap="round" stroke-linejoin="round">'
         '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1'
         ' 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"/>'
         '<path d="M14 2v5a1 1 0 0 0 1 1h5"/>')

for _media_type, _extensions, _part, _de, _en, _mark in (
        (DOCX, [".docx"], SECTION, "Word-Dokument", "Word document",
         '<path d="M8 12h8"/><path d="M8 15h8"/><path d="M8 18h5"/>'),
        (DOCM, [".docm"], SECTION, "Word-Dokument mit Makros",
         "Macro-enabled Word document",
         '<path d="M8 12h8"/><path d="M8 15h8"/><path d="M8 18h5"/>'),
        (DOC, [".doc"], SECTION, "Word-Dokument (97–2003)",
         "Word 97–2003 document",
         '<path d="M8 12h8"/><path d="M8 15h8"/><path d="M8 18h5"/>'),
        (PPTX, [".pptx"], SLIDE, "PowerPoint-Präsentation",
         "PowerPoint presentation",
         '<rect width="8" height="6" x="8" y="12" rx="1"/>'),
        (PPT, [".ppt"], SLIDE, "PowerPoint-Präsentation (97–2003)",
         "PowerPoint 97–2003 presentation",
         '<rect width="8" height="6" x="8" y="12" rx="1"/>'),
        (XLSX, [".xlsx"], SHEET, "Excel-Arbeitsmappe", "Excel workbook",
         '<path d="M8 13h2"/><path d="M14 13h2"/><path d="M8 17h2"/>'
         '<path d="M14 17h2"/>'),
        (XLS, [".xls"], SHEET, "Excel-Arbeitsmappe (97–2003)",
         "Excel 97–2003 workbook",
         '<path d="M8 13h2"/><path d="M14 13h2"/><path d="M8 17h2"/>'
         '<path d="M14 17h2"/>'),
):
    plugin.file_type(media_type=_media_type, extensions=_extensions,
                     subdivides=_part, name={"de": _de, "en-US": _en},
                     icon=_PAGE + _mark + "</svg>")

__all__ = ["plugin"]
