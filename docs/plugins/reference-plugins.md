# Reference plugins

Four plugins ship with the tool. They are not privileged: each runs as its
own service, is registered through `MPA_PLUGINS`, fetches bytes back through
the core (called host in the SDK) and spends models through the core's door —
exactly the path a third party takes. A fault on that path should hit the
authors first. Read them as worked examples of the [contract](./contract).

| | PDF | Image | Office | Plain text |
| --- | --- | --- | --- | --- |
| Python package | `python/pdf-plugin` (`mpa_pdf_plugin`) | `python/image-plugin` (`mpa_image_plugin`) | `python/office-plugin` (`mpa_office_plugin`) | `python/plaintext-plugin` (`mpa_plaintext_plugin`) |
| UI package | `js/pdf-plugin-ui` | `js/image-plugin-ui` | `js/office-plugin-ui` | `js/plaintext-plugin-ui` |
| Service | `mpa_pdf_plugin.service:app` | `mpa_image_plugin.service:app` | `mpa_office_plugin.service:app` | `mpa_plaintext_plugin.service:app` (port 8095) |
| Helper | — | — | `convert` (`python/office-convert`) | — |
| Spends a model | yes (`transcribe`, `blocks_vlm`) | no | no | no |

## PDF plugin

**Claims** `application/pdf` (`.pdf`), `subdivides="mpa/page"`.

The page type is written in full, `mpa/page`, the one exception to "your types
are namespaced": the name appears in citations that were already handed out,
and a name a citation carries cannot change. The engine therefore declares the
type (locator `page_no`, label "p. 7") and marks it as one it does not
produce; the PDF plugin produces it.

**Content types**

| Type | Parent | Locator | Notes |
| --- | --- | --- | --- |
| `mpa/page` | file | `page_no` | declared by the engine, `visual="drawn"`, `described=False` (drawn to be read, not described) |
| `pdf/figure` | page | `page_no`, `x0`, `y0`, `x1`, `y1` | a crop, `visual="drawn"`: computed on demand, never stored |
| `pdf/block` | page | the box plus `kind` | a layout block; not indexable, not citable, no picture |

**Nodes** (each pinned with its own `version=`)

| Node | Input → output | Ports | What it does |
| --- | --- | --- | --- |
| `pdf:extract` | file → page | `out`, `empty`, `error` | One item per page with the text layer's text (`text=True`). A scan leaves through `empty` with empty pages, so an OCR branch can read them |
| `pdf:route` | file | `text`, `scan`, `error` | Router: text layer or scan? |
| `pdf:layout_route` | page | `native`, `vlm`, `error` | Router per page: is the page's own text layer usable? A usable text layer costs no model |
| `pdf:gate` | page | `has_graphics`, `text_only`, `error` | Does the page have graphics worth cropping? |
| `pdf:figures` | page → figure | `out`, `empty`, `error` | Crops figures out of a page |
| `pdf:transcribe` | page | `out`, `error` | Reads a page with a vision model (`model_param`, `text=True`) |
| `pdf:searchable` | file | `out`, `skipped`, `error` | OCRs a scan into a searchable PDF, recorded as rendition `searchable`; `requires="tesseract"`; reports progress per page |
| `pdf:blocks` | page → block | `out`, `empty`, `error` | Layout blocks from the text layer |
| `pdf:blocks_ocr` | page → block | `out`, `weak`, `empty`, `error` | Blocks with Tesseract: from the searchable copy where one exists (`step.rendition_path`), otherwise by recognising the page itself; `weak` for a table or fragments, so a stronger reader can take over |
| `pdf:blocks_vlm` | page → block | `out`, `empty`, `error` | Blocks with a document VLM (PaddleOCR-VL in the default setup), through the core's model door |

**Text as its glyphs show it** (`glyphs.py`, since 2026-12-10). The text layer
is a list of glyphs, each with a font and a box, and three things a reader sees
are not in the characters it encodes. pdfTeX with the old font encoding draws ü
as a spacing ¨ kerned back over a u (`K¨uhl`), an accented i on a dotless ı,
and a cedilla after its letter. An accent whose box lies mostly over a
neighbouring letter's box is merged into that letter, so the same ´ set beside
a letter (`t´s`, `γ´`) stays what it is. A glyph of a Symbol or Wingdings font
is read through that font's table (`mpa_plugin_sdk.glyphs`): `s` or U+F073
becomes σ, `£` becomes ≤; what PDFium already decoded (it knows the standard
Symbol font) is left as it is. Ligatures are read as their letters. `extract`,
`blocks`, `figures` (captions) and `layout_route` read this way; the steps that
only count characters do not.

**Lines and blocks** (`textlayout.py`). The PDF engine is PDFium
(`engine.py`, through pypdfium2), and PDFium hands out the characters of a
page in the order of its text layer, with no structure. Blocks of lines of
spans are built from them by MuPDF's rule, so a page divides where it divided
while the plugin read through PyMuPDF: a character continues the line when it
sits on the baseline and starts within 0.8 of its size of where the last one
ended (a gap from 0.15 on is a word gap, a space), a new line in the same
block when it is up to 1.5 of its size off the baseline, a new block beyond
that or in another direction. PDFium's own line breaks and spaces are not
used; a thin space it does not answer at all is read from the gap it leaves.
Every box is on the page as shown, rotated pages included (PyMuPDF measured
their text on the unrotated paper). A recognised page (the searchable copy, or
a page recognised for `pdf:blocks_ocr`) is read as Tesseract's words: only the
invisible words in its `GlyphLessFont`, not a stamp the original page carried,
each line at its height, and its paragraphs where the gaps between lines are;
Tesseract sets every word as a text object of its own, so MuPDF's rule that an
indented line from a new object starts a paragraph does not apply there. The
images under the words are the scan, and none of them is a figure, also when
the scan is stored in strips or layers that only together cover the page.

**Drawings:** `@plugin.media` for `mpa/page` and `pdf/figure` — a page raster
or a crop at a requested dpi, computed from the PDF and the locator.

**Figures and tables** (`graphics.py`, `tables.py`). A figure is a raster
image placed on the page, an inline one included, between 3 % and 85 % of the
page and at least 24 points each way. A table is a ruled grid: pdfplumber's
table finder, given the edges and the settings PyMuPDF's `find_tables` used, so
a report reads the same tables it was read with before; its cells are read from
the PDFium text layer and its Markdown has the shape `to_markdown` gave it. A
page without a vector path or without a character is not searched for a
table. Every box, a figure's, a table's and a caption's, is in the frame of
the page as shown (crop box, `/Rotate`), and so is the crop drawn from it; a
caption is the numbered block just below a figure or above a table, as the
caption's words read, so a turned page finds it too.

**Readiness:** capabilities `decode` and `tesseract`. Every recognition is the
`tesseract` command line, one process per call, started by `ocr_seats` and
nowhere else (`MPA_PDF_OCR_SEATS` at once, default 4, each with
`OMP_THREAD_LIMIT=1`; `MPA_PDF_OCR_TIMEOUT_S` per call, default 300, then the
process is killed). A crash in Tesseract ends that process, not the plugin. A
crash is tried once more; a page that brings down both is read as no words
(`pdf:blocks_ocr` → `empty`, a page of the searchable copy as it was,
without words), and a page rendered under 16 px on a side is not sent at all. A rendered page
holds one of `MPA_PDF_RENDER_SEATS` (default 8) from `engine.Page.render` until
its caller lets it go — through the wait for an OCR seat — so a pod's memory is
bounded by its seats, not by how many slices its Service sent it.

**What a recognised page is:** Tesseract reads the page in grey and writes
only the words (`textonly_pdf`): an invisible text layer (render mode 3,
`GlyphLessFont`, one text object per word stretched to its box, real spaces
between words), measuring pixels / dpi × 72 points. Where `pdf:blocks_ocr`
recognises a page itself, the layer is laid over the page image, a JPEG at
quality 85 in colour, or in grey where the page is grey.

**What the searchable copy is:** the original file with each page's words
laid over it and nothing else changed. Every page, picture, font and
annotation stays as it was; the page's own content is not rewritten, only
wrapped in `q`/`Q`; the words are a form of their own on the page, whose
matrix stretches the layer to the page's width and turns it back by the
page's `/Rotate` onto its crop box. So the copy draws pixel for pixel as the
original and is about its size (a 16-page scan: 0.96 MB, its copy 1.00 MB;
drawn again under its words, as copies were made until 2026-12-16, it was
2.94 MB). Text a scan already carries (a stamp, a typed header) stays beside
the recognised words, which are told apart by their font, `GlyphLessFont`. A
page Tesseract cannot read stays as it was. An original locked only for its
owner gives an open copy; where pypdf cannot carry the original at all
(damaged past what it repairs), each page is drawn again as its picture under
its words. The copy's metadata says how it was made (`mpa-searchable dpi=200
lang=deu ocr=tesseract-cli`), and `pdf:blocks_ocr` reads a copy only when it
was made this way at its own resolution. A copy made by MuPDF before 2026-12
has no `ocr=` and is recognised again.

**How the standard pipeline uses it:** a text layer that can be trusted goes
straight through (`native`); scans are read by Tesseract first, and only pages
Tesseract read weakly or not at all go to the VLM. Several readings of a page
meet in a merge, and the edge's precedence decides which wins.

**UI:** the PDF reader — pdf.js with its worker and WASM decoders (JBIG2,
JPEG 2000) shipped as assets, search, zoom that keeps the point under the
pointer, focus on a cited place, passage highlighting from `focus.passages`,
quoting by dragging a selection, and a stall timeout with "reload" for a
reader that stops making progress. It reads `rendition: "searchable"` where it
exists, so a scanned report can be searched and highlighted.

A long report costs what is near the view, not what is in the file
(`pageColumn.ts`): every page holds its box, but only a page within one and a
half views is drawn, and one beyond four gives its canvas, text layer and
pdf.js state back. One pair of observers watches the whole column, the page
on screen is found by bisection, a page's proxy is asked for when it first
comes near, and the text of every page is read only when the search opens.
Before that, a 2000-page report kept every page it passed and walked the whole
column on every scroll frame.

## Image plugin

**Claims** PNG, JPEG, TIFF, BMP and GIF (`subdivides="picture"`), and SVG/SVGZ
(`subdivides="drawing"`).

| Type | Locator | Notes |
| --- | --- | --- |
| `image/picture` | none | the whole file is the picture; no label, because there is no place within it to name; `visual="drawn"` |
| `image/drawing` | none | an SVG: its words from the XML are its text, resvg rasterises it for the vision steps |

| Node | Input → output | What it does |
| --- | --- | --- |
| `image:extract` | file → picture | One item per raster image. EXIF is deliberately not read |
| `image:drawing` | file → drawing | One item per SVG, with the words found in it as text (`text=True`); the root element must be `<svg>` |

One `@plugin.media` drawer per type. Why `visual="drawn"` and not `"file"`:
the browser cannot decode TIFF or BMP, and only the plugin knows how to turn
one into a PNG.

Rasters are decoded with Pillow (an embedded colour profile is converted to
sRGB through LittleCMS, CMYK becomes RGB, transparency is flattened onto
white, the first page or frame is the picture), SVG is drawn with resvg. A
reference in an SVG that leaves the file's own bytes (`<image href>` to a URL
or a path) is removed before resvg sees the markup, so a drawing never shows a
file of the plugin's machine. Until 2026-12-16 both were PyMuPDF (AGPL-3.0);
both nodes kept their versions, because what they return was compared on the
old and the new decoder and is the same: the size, colour space and alpha of a
picture are reported as MuPDF reported them, and a drawing without a size is
still laid out on a US Letter page in points (612 × 792).

The plugin brings **no analysis of its own**. A picture without words is read
by looking at it: the platform's `vision.describe` step describes every item
whose type declares a picture, and that description is the picture's reading
from the standard level up. Showing another component's statement about your
own item is exactly what the contract is for.

**UI:** the smallest useful plugin UI. It draws the picture through the
plugin, shows the platform's description underneath and offers a "Quote"
button (`cite`). No locator means no scroll target and no invented "p. 1" in a
citation. Until `image:extract` has run, it shows the file itself with a line
saying what is pending — storing and analysing are two different things.

## Office plugin

**Claims** seven file types in three families:

| Family | Extensions (one file type each) | Divided into |
| --- | --- | --- |
| Word: document, macro-enabled document, Word 97–2003 | `.docx`, `.docm`, `.doc` | `office/section` |
| PowerPoint: presentation, PowerPoint 97–2003 | `.pptx`, `.ppt` | `office/slide` |
| Excel: workbook, Excel 97–2003 | `.xlsx`, `.xls` | `office/sheet` |

| Type | Parent | Locator | Label |
| --- | --- | --- | --- |
| `office/section` | file | `section_no` | "sect. {section_no}" |
| `office/slide` | file | `slide_no` | "slide {slide_no}" |
| `office/sheet` | file | `sheet_no`, `sheet` | "sheet {sheet}" |
| `office/section_figure` | section | `section_no`, `media` | `visual="drawn"` |
| `office/slide_figure` | slide | `slide_no`, `media` | `visual="drawn"` |

| Node | Input → output | Records rendition |
| --- | --- | --- |
| `office:sections` | file → section | `docx` (for a `.doc`) |
| `office:slides` | file → slide | `pptx` (for a `.ppt`) |
| `office:sheets` | file → sheet | `xlsx` (for an `.xls`) |
| `office:section_figures` | section → section_figure | — |
| `office:slide_figures` | slide → slide_figure | — |

A Word document is divided **at its headings**, not into pages — a `.docx`
has no pages until something lays it out. Embedded images become figures that
the platform's vision steps can describe.

**Old binary formats.** A `.doc`, `.ppt` or `.xls` is read as the `.docx`,
`.pptx` or `.xlsx` that the `convert` helper makes of it. The dividing step
asks through `step.derived(item, "docx", …)`, which converts once per file
and generation and records the result as a rendition; the figure steps, the
figure drawer and the viewer then read that copy. Without a configured helper,
an old file is an item error ("needs the converter"), and the other formats
are unaffected. A `.doc` that is really a `.docx` under the old name is read as
itself.

**Fonts that are not letters.** A Word or PowerPoint run in a Symbol or
Wingdings font is read as the glyphs it prints (`ooxml.in_fonts`): Word names
the font of the ASCII range and of the rest separately, and DrawingML names a
symbol font of its own (`a:sym`). A glyph inserted by number (`w:sym`, Insert →
Symbol) is read at all; before 2026-12-10 it was dropped. A workbook cell in
such a font is read the same way, and so is a run of a rich-text cell:
openpyxl's read-only mode gives the cell's font but folds a rich string to
plain text, so those runs are read from the shared strings
(`xlsx._rich_strings`). What still arrives as a Symbol private-use code is
spelled by the core ([data model](../develop/data-model.md#one-spelling)).

**A parsed file is let go at once.** python-docx, python-pptx and openpyxl
build a package whose parts point back at it, so a document dropped after
parsing is a reference cycle that still holds every part of the file. CPython
frees a cycle only when its cyclic collector runs, and that is triggered by
how many objects were made, not by how many bytes they hold: the installed
plugin climbed to 22 GiB of decks nobody referenced and was OOM-killed
(2026-12-17). Every parser therefore ends with a full collection
(`ooxml.lets_go`); measured with eight threads parsing a 250 MB deck, RSS
stays at 0.3 GiB instead of climbing past 13 GiB. Guard
`test_a_parsed_office_file_leaves_no_garbage.py`.

**Readiness:** one capability per format. `docx`, `pptx`, `xlsx` are probed
by actually reading a minimal file of each kind; `doc`, `ppt`, `xls` by asking
whether the helper answers (`helpers.ready`).

**Routing.** Existing pipelines learn newly claimed file types through
`tools/route_claimed_file_types.py`, which says beforehand what will
recompute. A file-type switch in a pipeline is an exclusive table over one
fact (plugin, content type or extension), and a step below it is keyed by its
output port, so adding a branch does not re-key the others.

**UI:** a reader built on WebAssembly OOXML parsers, with one chunk per format
so a workbook does not load the presentation engine; all of it shipped under
the `assets` directory. A section is found again by its sentences. For an old
binary file the reader first tries to draw it itself and asks for a conversion
(`contentUrl(id, { rendition: "docx", make: true })`, served by
`plugin.rendition("docx", …, of=["application/msword"])`) only for what it
cannot read.

## Plain text plugin

**Claims** `text/plain` (`.txt`) and `text/markdown` (`.md`, `.markdown`),
both `subdivides="section"`. Nothing else: a `.csv`, a `.log` or source code
is text too, but whether it is worth dividing into sections is a decision of
its own, and a claim cannot be taken back from a file once it is divided.

| Type | Parent | Locator | Label |
| --- | --- | --- | --- |
| `plaintext/section` | file | `section_no`, `first_line`, `last_line`, `start`, `end` | "lines {first_line}–{last_line}" (German „Z. 120–158“) |

The address is the **line range**, and the **byte range** `[start, end)`
beside it. A person checks a citation into a text file by going to a line in
an editor; the reader asks the core for exactly those bytes. Lines are counted
as an editor counts them (`\r\n`, `\r` and `\n` each end one, 1-based), and
both ranges come from the same pass over the same line breaks. Lines and bytes
are declared as `line` and `byte`, not `int`, so the core does not treat them
as numbers a person would say ("section 3" is one, byte 48213 is not).

The text of a section is **exactly its lines**, with `\n` between them;
nothing is repeated and nothing is dropped. A chapter that runs on is
continued in a second section with the same heading as its label, not
repeated in the text.

| Node | Input → output | Ports | Parameters |
| --- | --- | --- | --- |
| `plaintext:sections` | file → section | `out`, `empty`, `error` | `split_level` (default 2), `max_chars` (default 3000) |

`text=True` and pinned (`V_SECTIONS`). How it divides:

- **Markdown** at every ATX (`#`) or setext (`===`, `---` under a line)
  heading down to `split_level`; deeper headings stay inside their section.
  A `#` in a fenced code block or in YAML front matter is not a heading, and
  headings that follow each other directly start one section together.
- **Plain text** at blank lines, paragraphs packed into a section up to
  `max_chars`.
- A section longer than `max_chars` is cut at a paragraph where there is one,
  otherwise at a line, and a single line longer than that inside the line (at a
  space where there is one). A log file without blank lines becomes sections of
  whole lines.
- **Encoding:** a byte order mark decides (UTF-8, UTF-16 LE, UTF-16 BE);
  without one, valid UTF-8 is UTF-8 and anything else is Windows-1252, whose
  five undefined bytes are read as the C1 controls a browser reads them as.
  A file without a mark whose first 4 KiB hold NULs on one side of the code
  units only (at least half of them, at most a tenth as many on the other
  side) and that decodes as UTF-16 throughout is UTF-16 LE or BE; the viewer
  looks at the same 4 KiB, so both read the file alike. Any other NUL byte is
  refused: a binary file under a text extension is an item error ("not a text
  file"), not noise in the index. An empty or blank file leaves through
  `empty`.

The node tells which kind it got from the item's `media_type`, the file's
recorded content type, which the core puts into every `mpa/file` item it hands
a claimant ([contract](./contract)).

**Memory.** Only the standard library. The SDK hands the file over whole, so
the file is held once; lines are decoded one at a time and only the section
being built is kept as text. Measured on a 300 MB plain file: 6.7 s, 101,420
sections, a peak of about twice the file during the division (the bytes plus
the sections' text); serialising the result for the core adds roughly the
same again. The release gives the plugin 2 GiB.

**Routing.** A newly seeded pipeline draws a branch for the section type like
any other text part type: the divider, then `store.item` (text from the lowest
level, vector from standard), `llm.extract` and the attribute derivation, and
no vision step. `tools/route_claimed_file_types.py` adds nothing to an existing
pipeline: it extends a file-type switch only for a part type the pipeline
already has a branch for, and a pipeline seeded before this plugin has no
section branch. Draw one in the editor (or start from a new seed).

**UI:** a reader that never holds the whole file. It lists the file's sections
(addresses, not text), groups them into ranges of about 48 KB and asks the
core for those byte ranges only, a few around what is shown, more as one
scrolls and the far ones let go; a core that does not know a file's size
answers with the whole file, and the reader then reads the stream only up to
the end of its range. Plain text is shown with line numbers; Markdown is drawn
(GitHub's extensions, through `mdast` into Vue nodes, never `innerHTML`) with a
switch to its source. Raw HTML is not drawn, an image shows as its alternative
text and is not fetched, and a link keeps its target only for `http`, `https`
and `mailto`. A citation opens at its section, which is painted with the
evidence sentences (`focus.passages`) where they stand, otherwise with the
search terms. A file not yet divided is read from the start, a range at a time,
and says so. Go to line, download, quoting by dragging a selection, a stale
pin with "open the current version", and a drawn scrollbar like the other
readers'.

## The helper: `office-convert`

`python/office-convert` is a separate service with no network that runs
LibreOffice behind three operations, `doc-to-docx`, `ppt-to-pptx` and
`xls-to-xlsx`. It is the worked example on the [Helpers](./helpers) page.

## What to copy for your own plugin

| You want to … | Look at |
| --- | --- |
| divide a file and offer its text | `pdf:extract`, `office:sections`, `plaintext:sections` |
| route items to branches | `pdf:route`, `pdf:layout_route` |
| spend a vision model | `pdf:transcribe`, `pdf:blocks_vlm` |
| make and record a whole-file form | `pdf:searchable`, `office:sections` with `step.derived` |
| use a form if it exists | `pdf:blocks_ocr` with `step.rendition_path` |
| read a large file a range at a time in the browser | `js/plaintext-plugin-ui` (`ranges.ts`, `items.chunksOf`) |
| report readiness per capability | `mpa_office_plugin._ready`, the PDF plugin's `decode`/`tesseract` |
| pin node versions | `V_*` constants in `mpa_pdf_plugin/__init__.py` |
| draw crops on demand | `@plugin.media` in the PDF and office plugins |
| call a network-less helper | `mpa_office_plugin/legacy.py` |
