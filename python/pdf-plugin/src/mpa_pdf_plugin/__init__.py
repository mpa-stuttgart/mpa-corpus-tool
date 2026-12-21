"""PDF support for the corpus platform — as a plugin, on the public contract.

This exists to answer one question honestly: **can the contract carry the
platform's own hardest file type?** If it cannot, the contract is wrong, and
finding that out here costs a refactor instead of an apology to three external
plugin authors.

So this package is held to the same rules a third party is:

  * it imports `mpa_plugin_sdk` and permissive PDF libraries (PDFium through
    `pypdfium2`, in `engine` alone; `pdfplumber`, `pypdf`, Pillow), and
    neither `mpa_corpus` nor `backend`. `tests/test_contract_only.py` is the
    proof, and it reads the imports rather than the prose, because a comment
    claiming a boundary is not a boundary,
  * it never touches the database. It returns items and the host stores them,
  * it never receives bytes in a request. It asks for `content_url` like
    anyone else, and the host decides what that URL may mean,
  * its items land in `items`, where every other plugin's do. There was a
    narrow table the engine grew up with, `pages`, and this plugin never had a
    way to write it — the host filled it through `items.make` on the plugin's
    behalf until the table went (2026-08-24).

It runs as its own SERVICE, like any other plugin — `mpa_pdf_plugin.service`
behind uvicorn, `MPA_PLUGINS="pdf=http://pdf-plugin:8091"`. There is no
shortcut for being first-party: the round trip per report is what a third
party pays, so it is what this pays, and a fault on that path reaches us before
it reaches them. The development instance runs it in its own pane for the same
reason (`scripts/dev.sh`).

`layout.*` came off that list on 2026-08-25 and is `layout_route`, `blocks`
and `blocks_vlm` below, with `pdf/block` for what they produce. They were the
last steps that opened a PDF and read its geometry, so they were also the last
reason `pymupdf` was a dependency of the core package. What made the move
possible was that a block turned out to need no machinery of its own: it is an
item with `indexable=False` under the page, which is a shape the contract has
had since crops became items.

`docgraph.link` did NOT move, and the reason is worth keeping. It touches a
PDF only to draw the page it shows a model — and since `mpa/page` says it can
be drawn (`visual="drawn"`), the host can get that picture by asking whoever
owns the type, which is this plugin's `@media` handler. So it stops being a
step about PDFs and becomes an ordinary vision step over a part type. A
format-agnostic step belongs in the engine.

`ocr.tesseract` came off that list on 2026-08-24 and is `searchable` below.
Moving it needed the other half of `@readiness` to exist: a plugin could REPORT
that a binary was missing and nothing could act on the report, so a node had no
way to say what it needs. `Plugin.node(requires=…)` is that half — the same
declare-then-do rule as `text` and `model_param`, and with the same teeth,
since the scheduler reads it before the step is ever dispatched.

`graphics.*` was on that list until 2026-08-24 and is here now: `gate` and
`figures` produce `pdf/figure`, and `draw_figure` draws one. Two things had to
be added to the contract to make the port honest rather than special — `Made`
could not carry a `label` (so a table's exact cell text had to go in as `text`,
where the first description overwrote it), and a content type could not say it
was drawable WITHOUT being a subject. Finding those two is what a first-party
plugin held to the public contract is for.
"""
from __future__ import annotations

import os
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path

from mpa_plugin_sdk import Capability, Made, Media, Plugin, Result

from mpa_pdf_plugin import engine, graphics, layout, ocr_seats, pdf, searchable, transcribe

HERE = Path(__file__).resolve().parent

plugin = Plugin(
    id="pdf",
    # Bump with EVERY change to the manifest: the host refuses a manifest whose
    # content moved under an unchanged version. It no longer keys any step —
    # each node names the version of its own code below, and that is what its
    # results are keyed by. 2026-11-03.1: `blocks_ocr` is new, `searchable`
    # marks its copy, and the nodes name their versions. 2026-11-30.1: the
    # page prompt's default is neutral and carries `{holdings}`. 2026-12-10.1:
    # four nodes read the text layer as its glyphs show it (`V_EXTRACT`).
    # 2026-12-16.1: every node, read without PyMuPDF. 2026-12-21.1: no
    # `local` on the file type (the desktop shell is gone), ui_sdk 3.0.
    version="2026-12-21.1",
    name={"de": "PDF", "en-US": "PDF"},
)

# The version of each node's code — what its results are keyed by
# (`Plugin.node(version=)`). Bump the one whose OUTPUT changes, and only that
# one: a step below it is computed again, its neighbours are not.
#
# 2026-10-21.1 is the plugin version every node ran under when the version
# became the node's (2026-11-03), so pinning to it kept every key there was.
# The page prompt of `pdf:transcribe` changed in it; nothing else did.
#
# 2026-11-30: its default changed again (neutral, with `{holdings}`), and the
# node's version did NOT move. The default is a parameter, and a node relying
# on it is re-keyed by its parameters already; a node that pinned the old text
# (`tools/pin_prompt_defaults.py`) computes what it computed, and a version
# bump would have made the pinning worthless for exactly this step. The
# plugin's own version moved, because its manifest did.
#
# 2026-12-10.1: a page's text is read as its glyphs show it (`glyphs`): an
# accent over a letter is that letter's (`K¨uhl` → `Kühl`), a Symbol or
# Wingdings glyph is the character it prints (U+F073 → σ), a ligature is its
# letters. Every step whose words come from the text layer moved: the pages
# (`extract`), the blocks and the page text composed from them (`blocks`), the
# captions of the figures (`figures`), and the router that reads the private-
# use codes as damage (`layout_route`). The steps that only count characters
# (`route`, `searchable`, `transcribe`'s dpi) still read the layer as encoded
# and did not move.
#: 2026-12-16.1, every step: no PyMuPDF. A PDF is read through PDFium
#: (`engine`), its text and blocks through `textlayout`, its tables through
#: pdfplumber (`tables`), its scans through the Tesseract command line
#: (`ocr_seats`), and the searchable copy is the original with the words laid
#: over it. What each step answers stays close to what it answered (measured
#: page by page with `tools/pdf_equivalence.py`), but not identical, so every
#: step and everything below it computes again.
V_EXTRACT = "2026-12-16.1"
V_ROUTE = "2026-12-16.1"
V_GATE = "2026-12-16.1"
V_FIGURES = "2026-12-16.1"
V_TRANSCRIBE = "2026-12-16.1"
V_SEARCHABLE = "2026-12-16.1"
V_LAYOUT_ROUTE = "2026-12-16.1"
V_BLOCKS = "2026-12-16.1"
V_BLOCKS_OCR = "2026-12-16.1"
V_BLOCKS_VLM = "2026-12-16.1"

#: The type a report is divided into.
#:
#: `mpa/page` and not `pdf/page`, and it is the one type reference in this file
#: written out in full. A page is a shape of a PDF and belongs here — but the
#: NAME is in citations the MPA has been given, and a name a citation carries
#: cannot be changed. So the engine marks the type as one it does not produce
#: (`content.ContentType.contributed`), and this plugin produces it. The rows
#: moved into `items` on 2026-08-24, where every other kind of part is; what is
#: left of the exception is the namespace.
#:
#: The type is therefore declared by the host, not here — its locator
#: (`page_no`, 1-based as in the viewer) and its label ("S. 7") are the
#: engine's, and re-declaring them would be two answers to one question.
PAGE = "mpa/page"


@plugin.node(kind="extract", version=V_EXTRACT,
             input_type="mpa/file", output_type=PAGE,
             group="ingest", outputs=("out", "empty", "error"),
             name={"de": "Bericht in Seiten teilen",
                   "en-US": "Divide report into pages"},
             description={
                 "de": "Öffnet die PDF und legt je Seite ein Item an, mit dem"
                       " Text, den die Textebene hergibt. Beispiel: ein"
                       " 40-seitiger Bericht wird zu 40 zitierbaren Stellen.",
                 "en-US": "Opens the PDF and makes one item per page, with"
                          " whatever the text layer gives. Example: a 40-page"
                          " report becomes 40 citable places."},
             params={"skip_empty": {"type": "bool", "default": True,
                                    "affects_output": True}},
             reads_source=True, text=True)
def extract(step, item):
    """One PDF in, its pages out.

    A page with no text is not an error and not a page worth projecting: a
    scan's pages are all empty until something else has read them. `empty` is a
    port rather than a failure so a graph can route those onwards — which is
    what the built-in `layout.route` does today, and what makes this step
    usable as the front of an OCR branch."""
    found = pdf.pages(step.fetch_path(item), shown=True)
    skip_empty = bool(step.params.get("skip_empty", True))
    made = [
        Made(text=page.text, ordinal=page.number,
             locator={"page_no": page.number},
             meta={"chars": page.chars})
        for page in found
        if page.text or not skip_empty
    ]
    if not made and found:
        # A scan: no page carries text, so the filter above kept nothing. The
        # pages must still exist as items — `pdf:transcribe` is the step that
        # reads a scan, and it can only read pages that are there. Only in the
        # all-empty case, so a mixed report's page set stays exactly as it was
        # (skip_empty still drops its blank pages) and adoption stays clean.
        # `empty` remains the routing signal for the OCR branch.
        made = [
            Made(text="", ordinal=page.number,
                 locator={"page_no": page.number},
                 meta={"chars": 0})
            for page in found
        ]
        return Result(outcome="empty", items=made,
                      detail={"pages": len(found), "reason": "no text layer"})
    if not made:
        return Result(outcome="empty",
                      detail={"pages": len(found), "reason": "no text layer"})
    return Result(outcome="out", items=made,
                  detail={"pages": len(found), "with_text": len(made)})


@plugin.node(kind="route", version=V_ROUTE,
             input_type="mpa/file", group="flow",
             outputs=("text", "scan", "error"),
             name={"de": "Textebene oder Scan?",
                   "en-US": "Text layer or scan?"},
             description={
                 "de": "Entscheidet je Bericht, ob seine Textebene lesenswert"
                       " ist — der Anfang eines OCR-Zweigs. Beispiel: ein"
                       " Altbestandsscan verlässt den Knoten über `scan`.",
                 "en-US": "Decides per report whether its text layer is worth"
                          " reading — the front of an OCR branch. Example: an"
                          " old scan leaves by `scan`."},
             params={"min_avg_chars": {"type": "int",
                                       "default": pdf.OCR_THRESHOLD_CHARS,
                                       "affects_output": True}},
             reads_source=True)
def route(step, item):
    """Does this report have a text layer worth reading?

    A file-unit decision on purpose. Deciding per page would send the scanned
    annex of an otherwise digital report down an OCR branch, where it would
    have nothing to attach its result to — the failure the built-in
    `layout.route` learned the same way."""
    found = pdf.pages(step.fetch_path(item))
    threshold = int(step.params.get("min_avg_chars") or pdf.OCR_THRESHOLD_CHARS)
    scan = pdf.is_scan(found, threshold)
    average = (sum(p.chars for p in found) / len(found)) if found else 0
    return Result(outcome="scan" if scan else "text",
                  detail={"pages": len(found), "avg_chars": round(average, 1)})


#: What is ON a page that is not prose — a figure or a table.
#:
#: `pdf/figure` and not `mpa/figure`: unlike the page, this name was never in a
#: citation the MPA was handed, so there was nothing to keep. The engine's own
#: `mpa/figure` was renamed into this one.
#:
#: Declared here, unlike PAGE, because it is ours from the name down.
FIGURE = "figure"

plugin.content_type(
    # Under the PAGE, not under the file. A file is subdivided ONCE — that is
    # the pages — and a second type hanging off the file would be the same
    # report said twice. Crops are opinions about a page and several sets of
    # them stand side by side, which is exactly the difference the host derives
    # `step_column` from.
    FIGURE, parent=PAGE,
    name={"de": "Abbildung", "en-US": "Figure"},
    # PDF points on the page the crop was taken from. The page number is in
    # here as well as in the parent's locator, because a citation reads one
    # locator and a reader that has to walk up to the page to learn which page
    # it is on is a reader that has to know this type has a parent.
    locator={"page_no": "int", "x0": "float", "y0": "float",
             "x1": "float", "y1": "float"},
    label={"de": "S. {page_no}", "en-US": "p. {page_no}"},
    # Drawn on demand and NOT stored. The engine kept a crop as a blob beside
    # the report and could re-cut it from the PDF when the blob was missing —
    # which is the admission that the blob was never the truth. There was a
    # fourth way of having a picture for exactly this arrangement (`crop`); it
    # is gone with the last type that used it.
    visual="drawn",
)


@plugin.node(kind="gate", version=V_GATE,
             input_type=PAGE, group="detect",
             outputs=("has_graphics", "text_only", "error"),
             name={"de": "Hat die Seite Grafik?",
                   "en-US": "Does the page have graphics?"},
             description={
                 "de": "Weiche: eine Seite ohne Abbildung und ohne Tabelle"
                       " verlässt sie über `text_only`. Vor der Erkennung"
                       " lohnt sie sich nicht mehr — die fragt dasselbe.",
                 "en-US": "A switch: a page with no figure and no table leaves"
                          " by `text_only`. Not worth putting in front of the"
                          " detection, which asks the same question."},
             reads_source=True)
def gate(step, item):
    """Is there anything on this page a vision model should see?

    A port and not a filter: a page with nothing on it leaves by `text_only`
    and a graph decides what that means. Cheap enough to run over every page of
    every report, which is the point — the step after it is not."""
    page_no = int((item.get("locator") or {}).get("page_no") or 1)
    has = graphics.has_graphics(step.fetch_path(item), page_no)
    return Result(outcome="has_graphics" if has else "text_only")


@plugin.node(kind="figures", version=V_FIGURES,
             input_type=PAGE, output_type=FIGURE,
             group="detect", outputs=("out", "empty", "error"),
             name={"de": "Abbildungen und Tabellen erkennen",
                   "en-US": "Detect figures and tables"},
             description={
                 "de": "Geometrie, kein Modell: findet die Rechtecke und nimmt"
                       " die Bildunterschrift und den exakten Zellentext mit."
                       " Beispiel: eine Kennwert-Tabelle ist über ihre Zahlen"
                       " auffindbar, bevor sie jemand beschrieben hat.",
                 "en-US": "Geometry, no model: finds the rectangles and takes"
                          " the caption and the exact cell text with them."
                          " Example: a table of values is findable by its"
                          " numbers before anything has described it."},
             params={
                 "min_area_frac": {"type": "float", "default": 0.03,
                                   "affects_output": True},
                 "max_area_frac": {"type": "float", "default": 0.85,
                                   "affects_output": True},
                 "min_points": {"type": "int", "default": 24,
                                "affects_output": True},
                 "min_pixels": {"type": "int", "default": 64,
                                "affects_output": True},
                 "tables": {"type": "bool", "default": True,
                            "affects_output": True},
                 "min_table_cells": {"type": "int", "default": 4,
                                     "affects_output": True},
                 "max_items": {"type": "int", "default": 12,
                               "affects_output": True},
                 "dpi": {"type": "int", "default": graphics.CROP_DPI,
                         "affects_output": True},
             },
             reads_source=True)
def figures(step, item):
    """The figures and tables of one page, as items.

    Deterministic — geometry, not a model — which is why a change of the page's
    text does not invalidate it.

    What comes back as `label` is what the DETECTION knows and no model
    supersedes: the caption under a figure, and the exact cell text of a table
    read out of the text layer. It goes in as `label` and not as `text` for
    that reason: `text` is a reading a later step may outbid, and a table's own
    numbers are not anyone's reading. It is what makes a table findable by its
    values before a vision step has ever looked at it.

    A page with nothing on it leaves by `empty` rather than by `out` with no
    items, so a graph can route those pages onwards — which is what the `gate`
    node above was for. In front of THIS step a gate no longer pays: it opens
    the same document and asks it the same question, and since nothing is
    rendered while detecting, there is no longer a cost for it to save."""
    page_no = int((item.get("locator") or {}).get("page_no") or 1)
    p = step.params
    found = graphics.page_graphics(
        step.fetch_path(item), page_no, dpi=int(p.get("dpi") or graphics.CROP_DPI),
        min_area_frac=float(p.get("min_area_frac", graphics.MIN_AREA_FRAC)),
        max_area_frac=float(p.get("max_area_frac", graphics.MAX_AREA_FRAC)),
        min_points=float(p.get("min_points", graphics.MIN_POINTS)),
        min_pixels=int(p.get("min_pixels", graphics.MIN_PIXELS)),
        tables=bool(p.get("tables", True)),
        min_table_cells=int(p.get("min_table_cells",
                                  graphics.MIN_TABLE_CELLS)),
        max_items=int(p.get("max_items", graphics.MAX_ITEMS_PER_PAGE)))
    made = []
    for index, it in enumerate(found):
        x0, y0, x1, y1 = it["bbox"]
        made.append(Made(
            ordinal=index,
            locator={"page_no": page_no, "x0": x0, "y0": y0,
                     "x1": x1, "y1": y1},
            label=_label(it),
            meta={"kind": it["kind"], "caption": it["caption"],
                  "ref_no": it["ref_no"], "content_md": it["content_md"]}))
    if not made:
        return Result(outcome="empty", detail={"found": 0})
    return Result(outcome="out", items=made, detail={"found": len(made)})


def _label(found: dict) -> str | None:
    """Caption and cell text, as one searchable string.

    Both or either; a figure usually has only the first and a table usually
    has both. None when there is neither, so an item with nothing known about
    it does not enter the index as an empty passage."""
    parts = [found.get("caption") or "", found.get("content_md") or ""]
    text = "\n\n".join(p for p in parts if p.strip())
    return text or None


@plugin.node(kind="transcribe", version=V_TRANSCRIBE,
             input_type=PAGE, group="model",
             outputs=("out", "error"), reads_source=True,
             model_param="model", text=True,
             name={"de": "Seite transkribieren (VLM)",
                   "en-US": "Transcribe page (VLM)"},
             description={
                 "de": "Ein Vision-Modell liest jede Seite als Bild und gibt"
                       " sie als Markdown zurück (inkl. Tabellen und"
                       " Formelzeichen). Teuer — eine GPU-Runde je Seite."
                       " Beispiel: gescannte Kennwert-Tabelle → Markdown im"
                       " Index.",
                 "en-US": "A vision model reads each page as an image and"
                          " returns it as Markdown (tables and formula symbols"
                          " included). Expensive — one GPU round per page."
                          " Example: a scanned table of values → Markdown in"
                          " the index."},
             params={
                 "model": {"type": "vision_model",
                           "default": "qwen3.6:35b-a3b",
                           "affects_output": True},
                 "prompt": {"type": "prompt",
                            "default": transcribe.PAGE_PROMPT,
                            "affects_output": True},
                 "dpi_text": {"type": "int", "default": transcribe.DPI_TEXT,
                              "affects_output": True},
                 "dpi_scan": {"type": "int", "default": transcribe.DPI_SCAN,
                              "affects_output": True},
                 "num_ctx": {"type": "int", "default": 16384},
                 "max_tokens": {"type": "int", "default": 4000},
             })
def transcribe_page(step, item):
    """One page, read as a picture.

    The step that makes a scan readable at all. It draws the page and hands it
    to a vision model, which returns the page as Markdown — which is why it
    declares `text=True`: what comes back is a READING of the page, one of
    possibly several, and `store.text` decides which one the corpus
    publishes.

    **The model is the host's**, reached through `step.chat`. A plugin holding
    an endpoint of its own would be outside the one brake the deployment has
    for handing the GPU to the chat, and outside the promise that a page image
    of a confidential corpus does not leave the house. Declaring `model_param`
    is what lets the brake hold this step before it is ever dispatched.

    **Which DPI is decided here**, from the file, and not handed down. A file
    whose pages carry no text of their own is a scan and is drawn higher; the
    threshold is this plugin's (`pdf.OCR_THRESHOLD_CHARS`), the same one
    `route` uses. The engine used to decide it from a column it measured at
    import — which meant the engine knowing what a scan is, for a format it
    could not open any more."""
    data = step.fetch_path(item)
    page_no = int((item.get("locator") or {}).get("page_no") or 1)
    p = step.params
    dpi = int(p.get("dpi_scan") if pdf.is_scan(pdf.pages(data))
              else p.get("dpi_text"))
    answer = step.chat(
        str(p.get("prompt") or transcribe.fallback_prompt()),
        images=[pdf.render(data, page_no, dpi)],
        num_ctx=int(p.get("num_ctx") or 16384),
        num_predict=int(p.get("max_tokens") or 4000))
    if not answer.ok:
        return Result(outcome="error", error=answer.error)
    text = transcribe.strip_fence(answer.text.strip())
    if not text:
        # An arrived-but-empty answer is a different failure from a call that
        # did not arrive, and it is the one worth showing: the page went to a
        # model and the model had nothing to say about it.
        return Result(outcome="error", error="the model answered nothing",
                      detail={"dpi": dpi})
    return Result(outcome="out", text=text,
                  locator={"page_no": page_no},
                  detail={"dpi": dpi, "chars": len(text),
                          "duration_s": answer.duration_s})


@plugin.node(kind="searchable", version=V_SEARCHABLE,
             input_type="mpa/file", group="ingest",
             outputs=("out", "skipped", "error"), reads_source=True,
             renditions=("searchable",), requires="tesseract",
             name={"de": "Durchsuchbare Fassung (OCR)",
                   "en-US": "Searchable copy (OCR)"},
             description={
                 "de": "Legt über jede Seite eines Scans eine unsichtbare"
                       " Tesseract-Textebene und gibt die Datei als Rendition"
                       " `searchable` zurück. Beispiel: im Altbestandsscan"
                       " lassen sich Fundstellen wieder gelb markieren.",
                 "en-US": "Lays an invisible Tesseract text layer over every"
                          " page of a scan and hands the file back as the"
                          " `searchable` rendition. Example: hits in an old"
                          " scan can be highlighted again."},
             params={
                 "lang": {"type": "string", "default": searchable.LANG,
                          "affects_output": True},
                 "dpi": {"type": "int", "default": searchable.DPI,
                         "affects_output": True},
                 "min_avg_chars": {"type": "int",
                                   "default": pdf.OCR_THRESHOLD_CHARS,
                                   "affects_output": True},
             })
def make_searchable(step, item):
    """The scan again, with a text layer nobody can see and everybody can search.

    A RENDITION and not a part: the same file, said differently. It goes to the
    host with `put_rendition` — the bytes never travel in a run payload, and
    what comes back is a key the host wrote into its own blob store, under its
    own retention. The row is written when the host applies this result, in the
    same transaction as everything else the step said.

    A report that brings its own text layer leaves by `skipped`. That is a port
    and not a silent success because the difference is worth drawing: rendering
    a digital PDF into images would throw away its vector text and enlarge it,
    and a graph that sends every file here should be able to see how few of
    them needed it. The engine's version of this step answered the same
    question in the SCHEDULER, as a clause naming a column
    (`files.native_chars`) — which is a condition a plugin cannot express and
    which is, drawn properly, an edge.
    """
    data = step.fetch_path(item)
    found = pdf.pages(data)
    threshold = int(step.params.get("min_avg_chars") or pdf.OCR_THRESHOLD_CHARS)
    if not searchable.needs_ocr(found, threshold):
        return Result(outcome="skipped",
                      detail={"pages": len(found), "reason": "has text layer"})
    lang = searchable.sample_lang(
        data, str(step.params.get("lang") or searchable.LANG))
    dpi = int(step.params.get("dpi") or searchable.DPI)
    # The copy is about the original's size, so it is written beside the
    # original on disk and streamed to the host from there, never held whole.
    handle, made = tempfile.mkstemp(suffix=".pdf", dir=os.path.dirname(data))
    os.close(handle)
    try:
        searchable.build(
            data, lang, dpi, into=made,
            on_page=lambda done, total: step.progress("ocr", done=done,
                                                      total=total),
            on_wait=lambda waited: step.progress(
                "waiting for the overlay budget", waited_s=waited))
        size = os.path.getsize(made)
        rendition = step.put_rendition(item, "searchable", made,
                                       media_type="application/pdf")
    finally:
        os.unlink(made)
    return Result(outcome="out", rendition=rendition,
                  detail={"pages": len(found), "lang": lang, "dpi": dpi,
                          "bytes": size})


#: The physical structure UNDER the page — one text block, heading, table,
#: caption or embedded figure, with its rectangle and its place in the reading
#: order.
#:
#: `indexable=False`, and that is the whole point of the type. A block is not a
#: place a search result may land: the page is this file's passage level, and
#: offering blocks as hits would answer one question with the same sentence
#: twice — once as the page and once as the paragraph inside it. What blocks
#: are for is everything downstream that needs to know WHERE on the page
#: something is, and to be able to say so.
#:
#: `citable=False` follows from it. A citation the MPA is handed names a report
#: and a page; a rectangle inside a page is a detail of how the answer was
#: found, not an address anyone was given.
BLOCK = "block"

plugin.content_type(
    BLOCK, parent=PAGE,
    name={"de": "Layoutblock", "en-US": "Layout block"},
    # PDF points on the page, plus what the block IS. `kind` is in the locator
    # and not only in `meta` because it is part of the address in the sense
    # that matters here: two blocks at almost the same place, one a table and
    # one its caption, are told apart by it.
    locator={"page_no": "int", "x0": "float", "y0": "float",
             "x1": "float", "y1": "float", "kind": "string"},
    label={"de": "S. {page_no}", "en-US": "p. {page_no}"},
    indexable=False, citable=False,
    # No picture. A block CAN be drawn — `pdf.render_region` does exactly that
    # for the re-read below — but `visual` says the corpus may have a picture
    # of one, and that would put every paragraph of every report in front of
    # the platform's vision steps. Declaring a picture is a claim about what a
    # thing is for, not about what can be produced.
)


@plugin.node(kind="layout_route", version=V_LAYOUT_ROUTE,
             input_type=PAGE, group="flow",
             outputs=("native", "vlm", "error"), reads_source=True,
             name={"de": "Textebene der Seite brauchbar?",
                   "en-US": "Is the page's text layer usable?"},
             description={
                 "de": "Weiche je Seite: hat die Seite genug eigene Zeichen"
                       " und sind sie unbeschädigt, verlässt sie den Knoten"
                       " über `native`, sonst über `vlm`. Beispiel: eine"
                       " eingescannte Anlage in einem sonst digitalen Bericht.",
                 "en-US": "A per-page switch: enough characters of its own and"
                          " undamaged, and the page leaves by `native`,"
                          " otherwise by `vlm`. Example: a scanned annex in an"
                          " otherwise digital report."},
             params={
                 "min_chars": {"type": "int", "default": 32,
                               "affects_output": True},
                 "max_garbled": {"type": "float", "default": 0.15,
                                 "affects_output": True},
             })
def layout_route(step, item):
    """Is this page's own text layer good enough to be the block source?

    Per PAGE, and that is what makes it a different question from `route`
    above. `route` asks whether a FILE needs a searchable copy made, which is
    a property of the file — a report with a scanned annex still has a text
    layer, and OCR'ing the whole thing would throw the vector text away. This
    asks whether THIS page's letters can be trusted, which is a property of
    the page: the annex needs a model even though its report does not.

    Two measurements, not one. A page can fail by having no characters (a
    scan) or by having damaged ones (a broken encoding, where the text layer
    is present and is mojibake). The second is the one that used to be found
    the hard way — by a search that returned nothing for a report everybody
    could read on screen."""
    page_no = int((item.get("locator") or {}).get("page_no") or 1)
    chars, garbled = layout.page_text_health(step.fetch_path(item), page_no)
    ok = (chars >= int(step.params.get("min_chars") or 0)
          and garbled <= float(step.params.get("max_garbled") or 0.0))
    return Result(outcome="native" if ok else "vlm",
                  detail={"chars": chars, "garbled": garbled})


def _made_blocks(blocks: list[dict], page_no: int) -> list[Made]:
    """Block dicts as items.

    The verbatim text goes in as `label` and never as `text`. `text` is a
    READING of an item that a later step may outbid, and a block's letters are
    not anyone's reading — they are what the geometry source found, exactly,
    down to a table cell's digits. Sent as `text` the first model to say
    anything about the block would replace them, which is how a table stops
    being findable by its own numbers.

    `parent_id` is deliberately not set: the host derives the parent from the
    topology, because a producer that could name its own parent could hang its
    items off another file's page."""
    made = []
    for index, b in enumerate(blocks):
        x0, y0, x1, y1 = b["bbox"]
        made.append(Made(
            label=b.get("text") or "",
            ordinal=index,
            locator={"page_no": page_no, "x0": round(float(x0), 2),
                     "y0": round(float(y0), 2), "x1": round(float(x1), 2),
                     "y1": round(float(y1), 2), "kind": b["kind"]},
            meta={k: v for k, v in (("source", b.get("source")),
                                    ("detail", b.get("detail")))
                  if v is not None},
        ))
    return made


@plugin.node(kind="blocks", version=V_BLOCKS,
             input_type=PAGE, output_type=BLOCK,
             group="ingest", outputs=("out", "empty", "error"),
             reads_source=True, text=True,
             name={"de": "Layout aus der Textebene",
                   "en-US": "Layout from the text layer"},
             description={
                 "de": "Ohne Modell: zerlegt die Seite über ihre eigene"
                       " Textebene in Blöcke mit Koordinaten — Absätze,"
                       " Überschriften, Tabellen mit exaktem Zellentext,"
                       " Bildunterschriften. Beispiel: eine Kennwerttabelle"
                       " behält ihre Zeilen und Spalten.",
                 "en-US": "No model: splits the page into blocks with"
                          " coordinates using its own text layer — paragraphs,"
                          " headings, tables with exact cell text, captions."
                          " Example: a table of values keeps its rows and"
                          " columns."},
             params={
                 "heading_scale": {"type": "float",
                                   "default": layout.HEADING_SCALE,
                                   "affects_output": True},
                 "tables": {"type": "bool", "default": True,
                            "affects_output": True},
                 "max_blocks": {"type": "int", "default": layout.MAX_BLOCKS,
                                "affects_output": True},
             })
def blocks(step, item):
    """The page's own structure, deterministically.

    Two things come back and they are two different claims. The BLOCKS are
    items under the page and carry what was found verbatim. The page TEXT
    composed from them is a reading of the page — a candidate, which is why
    this node declares `text=True` — and `store.text` decides whether it or a
    transcription is what the corpus publishes. Composed from the blocks
    rather than taken from `get_text()` because the block order IS the reading
    order, and a table read as a run of stray numbers is worse than a table
    read as rows.

    Headers and footers stay in that text. The running head of an MPA report
    carries its number, and a keyword search has to keep finding it.

    A page with no text layer comes back `empty` rather than with no items:
    that is a routable answer, and the model path is what routes to."""
    page_no = int((item.get("locator") or {}).get("page_no") or 1)
    p = step.params
    found = layout.extract_native_blocks(
        step.fetch_path(item), page_no,
        heading_scale=float(p.get("heading_scale") or layout.HEADING_SCALE),
        tables=bool(p.get("tables", True)),
        max_blocks=int(p.get("max_blocks") or layout.MAX_BLOCKS))
    if not found:
        return Result(outcome="empty", detail={"reason": "no text layer"})
    return Result(outcome="out", items=_made_blocks(found, page_no),
                  text=layout.compose_page_text(found),
                  locator={"page_no": page_no},
                  detail={"blocks": len(found),
                          "kinds": sorted({b["kind"] for b in found})})


#: Which language each file's pages are recognised in, by content address.
#: The verdict is taken the way the searchable copy takes it
#: (`searchable.sample_lang`: a few pages with both packs), because a page read
#: here and the same page read out of the copy must come out the same. Three
#: recognitions per FILE, so it is remembered: the pages of a scan arrive one
#: item at a time.
_LANG_MAX = 256
_langs: "OrderedDict[tuple[str, str], str]" = OrderedDict()
_lang_lock = threading.Lock()


def _lang_of(item: dict, data: engine.Source, fallback: str) -> str:
    key = (str(item.get("content_url") or ""), fallback)
    with _lang_lock:
        hit = _langs.get(key)
        if hit is None:
            hit = searchable.sample_lang(data, fallback)
            _langs[key] = hit
            while len(_langs) > _LANG_MAX:
                _langs.popitem(last=False)
        else:
            _langs.move_to_end(key)
        return hit


@plugin.node(kind="blocks_ocr", version=V_BLOCKS_OCR,
             input_type=PAGE, output_type=BLOCK,
             group="ingest", outputs=("out", "weak", "empty", "error"),
             reads_source=True, text=True, requires="tesseract",
             name={"de": "Layout mit Tesseract (OCR)",
                   "en-US": "Layout with Tesseract (OCR)"},
             description={
                 "de": "Für Seiten ohne brauchbare Textebene, ohne Modell:"
                       " Tesseract erkennt die Seite, gelesen aus der"
                       " durchsuchbaren Fassung, wo es sie schon gibt. Eine"
                       " Seite, deren Lesung schwach ist (Tabelle, Bruchstücke),"
                       " verlässt den Knoten über `weak`, mit ihrem Text."
                       " Beispiel: ein getippter Altbericht wird in einer"
                       " Sekunde je Seite lesbar.",
                 "en-US": "For pages with no usable text layer, without a"
                          " model: Tesseract recognises the page, read out of"
                          " the searchable copy where there already is one. A"
                          " page whose reading is weak (a table, fragments)"
                          " leaves by `weak`, with its text. Example: a typed"
                          " old report becomes readable at a second a page."},
             params={
                 "lang": {"type": "string", "default": searchable.LANG,
                          "affects_output": True},
                 "dpi": {"type": "int", "default": searchable.DPI,
                         "affects_output": True},
                 "heading_scale": {"type": "float",
                                   "default": layout.HEADING_SCALE,
                                   "affects_output": True},
                 "max_blocks": {"type": "int", "default": layout.MAX_BLOCKS,
                                "affects_output": True},
                 # What counts as weak decides only which port a page leaves
                 # by, never its words.
                 "weak_on_tables": {"type": "bool", "default": True,
                                    "affects_output": True},
                 "min_word_share": {"type": "float", "default": 0.6,
                                    "affects_output": True},
             })
def blocks_ocr(step, item):
    """A page Tesseract reads, and says whether a model should read it again.

    The cheap reading of a scan: no model, about a second of CPU a page. It is
    a READING (`text=True`) on every port, the weak one included, because
    what happens to a weak page is the graph's to say. Wired to a model step
    that serves fewer aspects, a weak page keeps Tesseract's words where the
    model does not run and gets the model's where it does — which of the two
    a merge publishes is the rank of the edges into it.

    **Where the words come from.** A scan that has its searchable copy is read
    out of that copy's page: the same recognition the reader searches and
    highlights over, made once for the file. A scan without one — or with a
    copy recognised at another resolution, or made before a copy said how it
    was made — is recognised here, through the same call at the same
    resolution in a language chosen the same way. The two sources are one
    reading, so which ran first does not decide what a page says; what the
    copy saves is the second recognition, and what it guarantees is that a
    sentence the index quotes is a sentence the reader can find.

    **Weak** (`layout.ocr_weakness`) is measured on the words: a region that
    reads like columns is a table Tesseract cannot give cells for, and a page
    whose tokens are mostly fragments is a page it did not read — typically a
    photograph or a stamp read as text. What it does not see is a misreading
    that looks like a word; that would need Tesseract's own confidence, which
    the recognition call this shares with the copy does not hand out.
    """
    page_no = int((item.get("locator") or {}).get("page_no") or 1)
    p = step.params
    dpi = int(p.get("dpi") or searchable.DPI)
    heading_scale = float(p.get("heading_scale") or layout.HEADING_SCALE)
    max_blocks = int(p.get("max_blocks") or layout.MAX_BLOCKS)
    data = step.fetch_path(item)
    rect = layout.page_rect(data, page_no)
    if rect is None:
        return Result(outcome="empty", detail={"reason": "no such page"})

    found, source, lang = None, "page", None
    copy = step.rendition_path(item, "searchable")
    made = searchable.made_with(copy) if copy is not None else None
    if made is not None and made[0] == dpi:
        found = layout.read_copy_page(copy, page_no, rect,
                                      heading_scale, max_blocks)
        source, lang = "searchable", made[1]
    if found is None:
        lang = _lang_of(item, data, str(p.get("lang") or searchable.LANG))
        try:
            found = layout.read_scan_page(data, page_no, lang, dpi,
                                          heading_scale, max_blocks)
        except ocr_seats.OcrCrashed as exc:
            # Tesseract brought its seat down on this page, twice: it read
            # nothing here, which is what `empty` says — and where a graph
            # sends a page with no words (a model) is where this one belongs.
            # Not `error`: retrying it would only crash another seat.
            return Result(outcome="empty",
                          detail={"source": "page", "lang": lang, "dpi": dpi,
                                  "reason": "recognition crashed",
                                  "error": str(exc)})
        source = "page"

    detail = {"source": source, "lang": lang, "dpi": dpi}
    text = layout.compose_page_text(found or [])
    if not text:
        # Nothing recognised: a blank page, or one that is all picture. A port
        # of its own, so a graph can send it to a model or let it be.
        return Result(outcome="empty", detail=detail)
    words, share = layout.word_share(text)
    weak = layout.ocr_weakness(
        found, tables=bool(p.get("weak_on_tables", True)),
        min_word_share=float(p.get("min_word_share") or 0.0))
    detail.update(blocks=len(found), words=words, word_share=share,
                  kinds=sorted({b["kind"] for b in found}))
    if weak:
        detail["weak"] = weak
    return Result(outcome="weak" if weak else "out",
                  items=_made_blocks(found, page_no), text=text,
                  locator={"page_no": page_no}, detail=detail)


@plugin.node(kind="blocks_vlm", version=V_BLOCKS_VLM,
             input_type=PAGE, output_type=BLOCK,
             group="model", outputs=("out", "empty", "error"),
             reads_source=True, text=True, model_param="model",
             name={"de": "Layout mit Modell (PaddleOCR-VL)",
                   "en-US": "Layout with a model (PaddleOCR-VL)"},
             description={
                 "de": "Für Seiten ohne brauchbare Textebene: die Geometrie"
                       " kommt aus der Erkennung, der Inhalt jeder Region aus"
                       " einem Modell mit seinen Aufgaben-Prompts. Teuer —"
                       " ein Modellaufruf je Region. Beispiel: eine"
                       " eingescannte Tabelle bekommt ihre Zellen zurück.",
                 "en-US": "For pages with no usable text layer: the geometry"
                          " comes from detection, each region's content from a"
                          " model with its task prompts. Expensive — one model"
                          " call per region. Example: a scanned table gets its"
                          " cells back."},
             params={
                 "model": {"type": "vision_model", "default": "paddleocr-vl",
                           "affects_output": True},
                 "engine": {"type": "select", "default": "full",
                            "options": ["full", "tesseract_regions"],
                            "affects_output": True},
                 "lang": {"type": "string", "default": "deu",
                          "affects_output": True},
                 "dpi": {"type": "int", "default": 200,
                         "affects_output": True},
                 # PaddleOCR-VL is a TASK model: it knows its trained prompts
                 # and answers a free-form instruction by echoing it or
                 # looping. One prompt per kind of region, so a table keeps its
                 # cell structure and everything else gets a plain read.
                 "prompt_text": {"type": "prompt", "default": "OCR:",
                                 "affects_output": True},
                 "prompt_table": {"type": "prompt",
                                  "default": "Table Recognition:",
                                  "affects_output": True},
                 "prompt_formula": {"type": "prompt",
                                    "default": "Formula Recognition:",
                                    "affects_output": True},
                 "heading_scale": {"type": "float",
                                   "default": layout.HEADING_SCALE,
                                   "affects_output": True},
                 "max_blocks": {"type": "int", "default": layout.MAX_BLOCKS,
                                "affects_output": True},
                 "num_ctx": {"type": "int", "default": 12288},
                 "max_tokens": {"type": "int", "default": 1200},
             })
def blocks_vlm(step, item):
    """A page a model has to look at, block by block.

    Two engines, and the difference is where the GEOMETRY comes from.

    `full` (the default) sends the rendered page to the PaddleOCR-VL parser
    service, which runs the official pipeline: PP-DocLayoutV3 detects,
    classifies and orders the blocks, and the VL model behind it recognises
    each region. One HTTP round for the whole page.

    `tesseract_regions` is the self-contained fallback: Tesseract segments the
    rendered page — its layout pass is the geometry source and its text is the
    first read — and each region is then re-read through the host's model with
    the task prompt its kind calls for. It needs no parser service, which is
    why it is here at all.

    **It does not declare `requires="tesseract"`, deliberately.** What this
    step needs hangs off a PARAMETER: in `full` it needs a parser service and
    no binary at all. A `requires` is a property of the KIND, and one declared
    here would have the scheduler hold back a step that could run perfectly
    well — a false negative that looks exactly like a broken deployment. The
    `searchable` and `blocks_ocr` nodes do declare it, because there the
    binary is the whole step.

    So without Tesseract AND without a parser the page degrades to ONE
    full-page block read as plain text. That is honest and it is better than
    nothing: the letters are in the index and the rectangle is the page.

    Like `blocks`, the composed page text comes back as a candidate reading of
    the page, and `store.text` decides.
    """
    page_no = int((item.get("locator") or {}).get("page_no") or 1)
    p = step.params
    dpi = int(p.get("dpi") or 200)
    max_blocks = int(p.get("max_blocks") or layout.MAX_BLOCKS)
    data = step.fetch_path(item)
    if (p.get("engine") or "full") == "full":
        return _blocks_vlm_full(step, data, page_no, dpi, max_blocks)
    return _blocks_vlm_regions(step, data, page_no, dpi, max_blocks)


def _blocks_vlm_full(step, data: engine.Source, page_no: int, dpi: int,
                     max_blocks: int) -> Result:
    """`blocks_vlm` on the `full` engine: the parser service's blocks."""
    # The parser is reached directly because it is not a MODEL: it is a
    # CPU detector this plugin's deployment runs beside it, and the host's
    # model door exists for the thing the brake has to be able to hold and
    # the thing that must not leave the house. The recognizer behind the
    # parser IS a model, and it is the host's; that it is reached without
    # passing the brake is a gap worth naming rather than hiding, and it is
    # the reason `tesseract_regions` exists. Its tokens are not hidden: they
    # are charged to the page, as reported or as an estimate
    # (`recognizer_tokens`).
    #
    # What the host CAN do, and what this asks it to, is wake the
    # recogniser. Nothing this step sends ever reaches the model, so there
    # is no request for the host to be patient with: on a deployment that
    # scales to zero, the parser would relay the recogniser's cold start as
    # a failure, once per page, and it would read as a model that cannot
    # see. The built-in step this replaced woke the service once per slice
    # and that call left with it. Cheap on repetition, so once per item is
    # once per slice.
    if not step.wake_model():
        return Result(outcome="error",
                      error="the recognizer service did not wake",
                      detail={"engine": "full"})
    try:
        found = layout.parse_page_full(
            pdf.render(data, page_no, dpi), dpi,
            model=str(step.params.get("model") or "paddleocr-vl"))[:max_blocks]
    except RuntimeError as exc:
        return Result(outcome="error", error=str(exc))
    if not found:
        return Result(outcome="empty", detail={"engine": "full"})
    return Result(outcome="out", items=_made_blocks(found, page_no),
                  text=layout.compose_page_text(found),
                  locator={"page_no": page_no},
                  detail={"blocks": len(found), "engine": "full",
                          "dpi": dpi})


def _blocks_vlm_regions(step, data: engine.Source, page_no: int, dpi: int,
                        max_blocks: int) -> Result:
    """`blocks_vlm` on the `tesseract_regions` engine: Tesseract's regions,
    each re-read through the host's model; one full-page block without
    Tesseract."""
    p = step.params
    prompts = {"text": str(p.get("prompt_text") or "OCR:"),
               "table": str(p.get("prompt_table") or "Table Recognition:"),
               "formula": str(p.get("prompt_formula")
                              or "Formula Recognition:")}

    def read(png: bytes, task: str):
        return step.chat(prompts[task], images=[png],
                         num_ctx=int(p.get("num_ctx") or 12288),
                         num_predict=int(p.get("max_tokens") or 1200))

    try:
        found = layout.extract_scan_blocks(
            data, page_no, lang=str(p.get("lang") or "deu"), dpi=dpi,
            heading_scale=float(p.get("heading_scale") or layout.HEADING_SCALE),
            max_blocks=max_blocks)
    except RuntimeError:
        found = None            # no Tesseract — one full-page block below

    if found is None:
        answer = read(pdf.render(data, page_no, dpi), "text")
        if not answer.ok:
            return Result(outcome="error", error=answer.error)
        box = pdf.page_box(data, page_no)
        found = [{"kind": "text", "source": "vlm", "bbox": box,
                  "text": answer.text.strip(), "detail": {"full_page": True}}]
    else:
        for b in found:
            _reread_region(b, read, data, page_no, dpi)

    if not found:
        return Result(outcome="empty", detail={"engine": "tesseract_regions"})
    return Result(outcome="out", items=_made_blocks(found, page_no),
                  text=layout.compose_page_text(found),
                  locator={"page_no": page_no},
                  detail={"blocks": len(found), "dpi": dpi,
                          "engine": "tesseract_regions"})


def _reread_region(b: dict, read, data: engine.Source, page_no: int, dpi: int) -> None:
    """One Tesseract region read again by the model with the task prompt its
    kind calls for, in place; kept as it was when there is nothing to re-read
    or the model does not answer."""
    if b["kind"] in layout.SKIP_REREAD or not (b["text"] or "").strip():
        return        # keep what the geometry source read
    task = layout.TASK_OF_KIND.get(b["kind"], "text")
    answer = read(pdf.render_region(data, page_no, b["bbox"], dpi), task)
    if not answer.ok:
        return        # keep the first read rather than lose the block
    text = answer.text.strip()
    detail = dict(b.get("detail") or {})
    # What the geometry source read is kept beside the model's answer,
    # not replaced by it: when a re-read goes wrong it is the only way
    # to see that it did.
    detail["ocr_text"] = (b["text"] or "")[:500]
    if task == "table":
        cells = layout.markup_cells(text)
        if cells:
            detail["cells"] = cells
        b["text"] = layout.markup_plain(text)
    else:
        b["text"] = text
    b["detail"] = detail
    b["source"] = "vlm"


#: Rendered-PNG cache. A results page shows 30 thumbnails at once, and each
#: one used to fetch the whole report and raster a full page at reading DPI —
#: for a 36-px image. The PNG is small and a pure function of
#: (file generation, place, dpi), so a bounded map is safe; the content_url
#: carries the generation, so replaced bytes miss naturally.
#:
#: Bounded by bytes, as the office plugin's is (2026-12-18): it was sixty-four
#: entries, and sixty-four pages at 300 dpi is not a size anybody chose. Under
#: a lock: the browser's drawings arrive on several threads at once.
_MEDIA_CACHE_BYTES = 64 * 1024 * 1024
_media_cache: "OrderedDict[tuple, bytes]" = OrderedDict()
_media_lock = threading.Lock()


def _media_cached(key: tuple, draw) -> bytes:
    with _media_lock:
        hit = _media_cache.get(key)
        if hit is not None:
            _media_cache.move_to_end(key)
            return hit
    data = draw()
    if len(data) > _MEDIA_CACHE_BYTES:
        return data         # larger than the whole budget: not kept
    with _media_lock:
        _media_cache[key] = data
        _media_cache.move_to_end(key)
        while sum(len(v) for v in _media_cache.values()) > _MEDIA_CACHE_BYTES:
            _media_cache.popitem(last=False)
    return data


def _asked_width(params) -> int | None:
    """The pixel width the caller will actually show, when it says so (`w`).
    A thumbnail asks for w=72 and gets a raster sized for it, instead of a
    full page at reading DPI that the browser then scales to an icon."""
    try:
        w = int(params.get("w") or 0)
    except (TypeError, ValueError):
        return None
    return max(16, min(2000, w)) if w > 0 else None


@plugin.media(content_type=FIGURE, media_type="image/png")
def draw_figure(step, item):
    """A figure or table, cut out of the report on demand.

    Nothing is stored, for the same reason nothing is stored for a page: the
    crop is a FUNCTION of the report's bytes, the rectangle and the DPI. The
    engine used to write one PNG per crop into the blob store — thirteen
    thousand of them for two hundred reports — and then carried a fallback that
    re-cut a missing one from the PDF, at a DPI that had to match what the
    detection used or a cited figure came back as a different image. Both the
    artefact and the agreement are gone."""
    loc = item.get("locator") or {}
    box = (float(loc["x0"]), float(loc["y0"]),
           float(loc["x1"]), float(loc["y1"]))
    dpi = int(step.params.get("dpi") or graphics.CROP_DPI)
    w = _asked_width(step.params)
    if w:
        # dpi that makes the crop come out about `w` pixels wide.
        dpi = max(12, min(300, round(w * 72 / max(box[2] - box[0], 1.0))))
    page_no = int(loc.get("page_no") or 1)
    key = (item.get("content_url"), "figure", page_no, box, dpi)
    return Media(data=_media_cached(
        key, lambda: graphics.crop(step.fetch_path(item), page_no, box, dpi)),
        media_type="image/png")


@plugin.media(content_type=PAGE, media_type="image/png")
def draw_page(step, item):
    """A page as a picture, drawn on demand.

    Nothing is stored. A page raster is a FUNCTION of the file's bytes and the
    page number, so there is no artefact to own, migrate or garbage-collect —
    and the host's address for it carries the file's generation, which is what
    makes it cacheable and what makes a rendering of replaced bytes fail rather
    than quietly be drawn from whatever is there now.

    This is the piece the contract did not have before stage 6: without it a
    plugin could contribute a viewer and have nothing to show in it."""
    page_no = int((item.get("locator") or {}).get("page_no") or 1)
    dpi = int(step.params.get("dpi") or pdf.DEFAULT_DPI)
    w = _asked_width(step.params)
    if w:
        # A4 portrait is 595 pt wide; dpi that yields about `w` pixels.
        dpi = max(12, min(300, round(w * 72 / 595)))
    key = (item.get("content_url"), "page", page_no, dpi)
    return Media(data=_media_cached(
        key, lambda: pdf.render(step.fetch_path(item), page_no, dpi)),
        media_type="image/png")


# The viewer — BUILT, from `js/pdf-plugin-ui`, into the directory below.
#
# Its source is a Vue package in the JavaScript workspace (single-file
# components, TypeScript, Tailwind over the host's design tokens), not a
# hand-written ESM file next to this one. What a plugin ships is the artefact;
# what it is written in is the same toolchain the application is written in.
# The module imports "vue" and "vue-i18n" and bundles everything else — the
# host's page resolves those two through its import map, so the component is
# created by the application's own Vue.
#
# The artefact is not in the repository. The image build makes it
# (`deploy/Dockerfile.backend`), a local instance makes it in watch mode
# (`scripts/dev.sh`), and `npm run build --workspace @mpa/pdf-plugin-ui` makes
# it by hand.
#
# Hence the check rather than a bare call: without a build this plugin is one
# WITHOUT a browser module, which the contract has always allowed and which the
# host draws honestly — the plugin is listed, its icon and its content types
# come from the manifest, and no viewer offers itself. That is a far better
# answer than refusing to import, which would take this plugin's analysis steps
# down with its surface.
#
# It IS the reader — pdf.js with a text layer, in-document search, citation
# highlighting and quoting into the chat. That reader used to be the host's,
# because what a contributed viewer could reach was not enough to build it: no
# way to ask for the searchable copy of a scan, no way to ship the worker
# pdf.js decodes on, no way to know where the host wanted it or whether the
# keyboard was its to take, and nowhere to hand a quote. Each of those is now
# something the contract carries, which is the only honest way to have a
# first-party reader: on the same terms as anyone else's.
#
# `assets` is what the worker and the WASM image decoders need. pdf.js
# rasterises off the main thread and fetches a decoder by name the moment it
# meets a JBIG2 scan, so neither can be part of the module; the host serves
# this directory next to it (`/api/plugins/{id}/ui/…`) and the bundle addresses
# it relative to `import.meta.url`.
UI_MODULE = HERE / "ui" / "module.js"
UI_STYLES = HERE / "ui" / "styles.css"
UI_ASSETS = HERE / "ui" / "ui"

#: The UI contract this reader declares — PINNED, and deliberately not the
#: SDK's current default.
#:
#: The string goes into the manifest, a manifest whose content moved under an
#: unchanged version is refused, and the version is in the fingerprint of every
#: step this plugin contributes. Following the default would therefore re-key
#: the entire corpus — thirteen thousand pages, transcription included — for a
#: line nobody reads: the host checks the MAJOR, and a module asks
#: `host.uiSdk` about what the HOST can do, never this.
#:
#: 3.0 since `host.desktop` went (2026-12-21), which the reader never used.
#: It calls what 2.2 added (dragging a marked passage) through
#: `view.dragQuote?.()`. It moves the next time this plugin's version moves for
#: a reason of its own.
UI_SDK_PIN = "3.0"

if UI_MODULE.is_file() and UI_STYLES.is_file():
    plugin.ui(module=UI_MODULE, styles=UI_STYLES,
              # A build that produced a module but no assets is a build that
              # went wrong, but it is not a reason to refuse to import: the
              # analysis steps of this plugin have nothing to do with the
              # reader, and taking them down with it would be the same mistake
              # as refusing over a missing module.
              assets=UI_ASSETS if UI_ASSETS.is_dir() else None,
              ui_sdk=UI_SDK_PIN)

#: The smallest PDF there is — one blank page. What the readiness check
#: below opens, so that "can this process read a PDF" is answered by
#: reading one rather than by asking a library how it feels.
_PROBE = bytes.fromhex(
    "255044462d312e370a25c2b5c2b60a25205772697474656e206279204d755044"
    "4620312e32392e300a0a312030206f626a0a3c3c2f547970652f436174616c6f"
    "672f50616765732032203020522f496e666f3c3c2f50726f6475636572284d75"
    "50444620312e32392e30293e3e3e3e0a656e646f626a0a0a322030206f626a0a"
    "3c3c2f547970652f50616765732f436f756e7420312f4b6964735b3420302052"
    "5d3e3e0a656e646f626a0a0a332030206f626a0a3c3c3e3e0a656e646f626a0a"
    "0a342030206f626a0a3c3c2f547970652f506167652f4d65646961426f785b30"
    "2030203120315d2f526f7461746520302f5265736f7572636573203320302052"
    "2f506172656e742032203020523e3e0a656e646f626a0a0a787265660a302035"
    "0a303030303030303030302036353533352066200a3030303030303030343220"
    "3030303030206e200a30303030303030313230203030303030206e200a303030"
    "30303030313732203030303030206e200a303030303030303139332030303030"
    "30206e200a0a747261696c65720a3c3c2f53697a6520352f526f6f7420312030"
    "20522f49445b3c43333845433241303641373133304333393243333839433238"
    "453141433239343e3c4533363132384635423239393839354439413544424142"
    "3443333039454246453e5d3e3e0a7374617274787265660a3238300a2525454f"
    "460a")


@plugin.readiness
def _ready():
    """What this process can do right now.

    Two answers, and the second is why the first is not enough. Opening a PDF
    is a library that is either installed or the import failed; OCR is a
    BINARY in this container, which can be missing on Tuesday and present on
    Wednesday without anything here changing. The `searchable` node names it
    (`requires="tesseract"`), and so does `blocks_ocr`, so the host's
    scheduler holds those steps back with a reason instead of handing them
    every scan in the holdings to fail one at a time — while `extract`,
    `blocks`, `figures` and `transcribe` keep running.

    `blocks_vlm` reaches for the same binary in its `tesseract_regions` mode
    and does NOT name it, which is the same judgement the built-in step it
    replaces made: what that step needs hangs off a PARAMETER, and a
    `requires` is a property of the kind. Reported here all the same — the
    report is what an operator reads to find out why a mode degrades.

    That probe was the engine's until 2026-08-24, in its scheduler, keyed to
    the one built-in node that needed it: the host knowing what Tesseract is
    for a format it may no longer open. It is a line here now.
    """
    try:
        ok, why = len(pdf.pages(_PROBE)) == 1, ""
    except Exception as exc:      # noqa: BLE001
        ok, why = False, str(exc)[:200]
    tess_ok, tess_why = searchable.available()
    return [Capability(id="decode", ok=ok, detail=why),
            Capability(id="tesseract", ok=tess_ok, detail=tess_why)]


plugin.file_type(
    media_type="application/pdf",
    extensions=[".pdf"],
    # What a PDF IS divided into, so the host can say "thirty files of this
    # kind and no branch produces their parts" before a run, and can refuse a
    # graph that would divide the same reports a second way.
    subdivides=PAGE,
    name={"de": "PDF-Bericht", "en-US": "PDF report"},
    # Sanitised by the host against an allowlist before it reaches a page —
    # this plugin is not trusted with markup any more than a third party is.
    #
    # A page with lines, in the host's own icon family (the body and the fold
    # are lucide's, to the unit). It is drawn at 16 pixels in a tree row, which
    # rules out what stood here before: the letters "PDF" inside the page, each
    # glyph less than three pixels tall, none of them legible and together a
    # smudge. A letterform in an icon this size can be one large mark or none;
    # three small ones are none.
    icon='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"'
         ' fill="none" stroke="currentColor" stroke-width="2"'
         ' stroke-linecap="round" stroke-linejoin="round">'
         '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1'
         ' 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"/>'
         '<path d="M14 2v5a1 1 0 0 0 1 1h5"/>'
         '<path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/></svg>',
)

__all__ = ["plugin"]
