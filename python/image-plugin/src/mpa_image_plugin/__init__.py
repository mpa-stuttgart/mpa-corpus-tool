"""Standalone images for the corpus platform — as a plugin, on the public
contract.

A photograph, a micrograph, a scanned chart: a file whose whole content is one
picture. The platform has always been able to analyse pictures — it describes,
reviews, cross-checks and embeds the figures it cuts out of PDF pages — but
every one of those steps selected its work with

    FROM figures f JOIN pages p ON p.id = f.page_id JOIN files d ON …

so "has a picture" and "is a rectangle on a page of a PDF" were the same
sentence. A `.png` in a project folder had the first and not the second, and it
was therefore not refused and not queued: it was never selected, which is the
failure that leaves no trace anywhere.

This plugin exists because fixing that is not the plugin's job. Stage 9 moved
the fact onto the content type (`content.ContentType.visual`) and the vision
nodes onto a facet, so what is left here is small and honest:

  * one node that turns an image FILE into one picture ITEM,
  * one node that turns an SVG into one drawing ITEM, with its words as text,
  * one `@media` handler per type that draws the item on demand,
  * the file types, so a `.tif` in the tree has a name and an icon,
  * a viewer.

**It contributes no analysis of its own.** No describe step, no embedding, no
prompt. A drawing's words are not analysis either: they are read out of the
markup the way a PDF plugin lifts a text layer, and what is done WITH them —
indexing, embedding, a model reading a date out of them — is the platform's. That is the point being proved: `vision.describe` and
`embed.visual` are wired to `image/picture` in the editor exactly as
they are wired to `mpa/figure`, they run the same prompts through the same
models, and the statements land in the same shape. A plugin that had to bring
its own describe step would be a plugin that could not reach the local models —
and would have quietly forked the prompt the benchmark was built on.

Held to the rules a third party is:

  * it imports `mpa_plugin_sdk`, Pillow and resvg, and neither
    `mpa_corpus` nor `backend`. `tests/test_image_contract_only.py` reads the
    imports, because a comment claiming a boundary is not a boundary,
  * it never touches the database. It returns items and the host stores them,
  * it never receives bytes in a request. It asks for `content_url` like
    anyone else,
  * it runs as its own SERVICE — `mpa_image_plugin.service` behind uvicorn,
    `MPA_PLUGINS="image=http://image-plugin:8092"`. There is no shortcut for
    being first-party.

**Why `visual="drawn"` and not `"file"`.** The item IS the file, so the host
could read the bytes straight out of its own blob store and skip this plugin
entirely — one fewer round trip, and it would keep working while the plugin is
down. It is `drawn` because what a model should be shown is not the same thing
as what the corpus stores: a 40-megapixel photograph, a CMYK scan and a PNG
with a transparent background all need normalising first (see `image.render`),
and the host does not have a raster library and should not grow one for this.
Whoever declared the type is the one who knows what a picture of it looks like.

**What is deliberately not read: EXIF.** A camera header carries a caption, a
date, an orientation and sometimes a GPS position, and all four are tempting.
They are not read because none of them is verifiable against the pixels the
corpus holds — an orientation tag that disagrees with the raster would rotate
the model's view away from what a person sees in the viewer, and a date from a
camera clock stated as a fact about a test is worse than no date. What is known
about a file is derived by the pipeline, from rules an archive can see and
change (`attr.regex`, `attr.lookup`); a header this plugin reads silently would
be exactly the compiled-in vocabulary stage 8 took out of the import path.
"""
from __future__ import annotations

from pathlib import Path

from mpa_plugin_sdk import Capability, Made, Media, Plugin, Result

from mpa_image_plugin import image, svg

HERE = Path(__file__).resolve().parent

plugin = Plugin(
    id="image",
    # Bump with EVERY change to the manifest: the host refuses a manifest whose
    # content moved under an unchanged version. It no longer keys any step —
    # each node names the version of its own code below (2026-12-16.1, when
    # PyMuPDF gave way to Pillow and resvg). 2026-12-21.1: no `local` on the
    # file types (the desktop shell is gone), ui_sdk 3.0.
    version="2026-12-21.1",
    name={"de": "Bilder", "en-US": "Images"},
)

# The version of each node's code — what its results are keyed by
# (`Plugin.node(version=)`). Bump the one whose OUTPUT changes, and only that
# one: a step below it is computed again, its neighbours are not.
#
# 2026-10-12.1 is the plugin version both nodes ran under when the version
# became the node's (2026-12-16), so pinning to it kept every key there was.
# The decoder changed in the same release (PyMuPDF, AGPL-3.0, to Pillow and
# resvg) and neither version moved: what the nodes RETURN — a picture's size,
# colour space and alpha, a drawing's size and words — was compared on the
# old and the new decoder over real photographs, synthetic rasters of every
# claimed format and mode, and some hundred SVGs and size attributes, and it
# is the same (`image._colour`, `svg._declared` keep MuPDF's reading for that).
# What changed is the PICTURE drawn on demand (`draw`, `draw_drawing`), which
# keys nothing: a vision step reads it at run time.
V_EXTRACT = "2026-10-12.1"
V_DRAWING = "2026-10-12.1"

# A bare id — the host prefixes the namespace, so this becomes `image/picture`.
plugin.content_type(
    id="picture",
    # Off the FILE, not off a page. There is no page: inventing one would put
    # "S. 1" under every photograph in every citation the MPA is given, and a
    # citation that names a place the reader cannot find is worse than one that
    # names none. It also puts the type in `search.shared.passage_types()`,
    # whose rule is "indexable and hanging directly off a file" — which is how
    # a picture becomes findable without a line being added to the search.
    parent="mpa/file",
    name={"de": "Bild", "en-US": "Picture"},
    # Empty on purpose. A locator is an address WITHIN something, and this item
    # is the whole file; the citation is the file, and the viewer needs nothing
    # else to open it. A region of a picture would be a second type with a
    # rectangle, the day something detects one.
    locator={},
    # No label for the same reason: there is no place within the file to name.
    # The host falls back to its own rendering, which is the file.
    visual="drawn",
)

# An SVG is a picture that carries its labels as letters, so it is its own
# type rather than a `picture` with text: the type is what the seed draws a
# branch for, and a picture branch that read text would put a metadata
# extraction behind every photograph in the corpus, answering "nothing found"
# once per file for ever. Two types, two honest branches — one that is only
# looked at, and one that is looked at AND read.
plugin.content_type(
    id="drawing",
    # Off the file, without a locator, for every reason `picture` is: the item
    # is the whole file and there is no place within it to name.
    parent="mpa/file",
    name={"de": "Vektorgrafik", "en-US": "Vector graphic"},
    locator={},
    # Drawn on demand like a picture — resvg rasterises it (`svg.render`), so
    # the platform's vision steps see a PNG and never learn it was vector.
    visual="drawn",
)


@plugin.node(kind="extract", version=V_EXTRACT,
             input_type="mpa/file", output_type="picture",
             group="ingest", outputs=("out", "error"),
             name={"de": "Bild als Ganzes aufnehmen",
                   "en-US": "Take the image as one picture"},
             description={
                 "de": "Macht aus einer Bilddatei genau ein Bild-Item, ohne"
                       " sie zu kopieren — das, was die Sehschritte danach"
                       " beschreiben und einbetten. Beispiel: ein Foto der"
                       " Naht aus einer Bildreihe wird eine beschreibbare"
                       " Stelle.",
                 "en-US": "Turns an image file into exactly one picture item"
                          " without copying it — what the vision steps then"
                          " describe and embed. Example: a photograph of the"
                          " seam from a picture series becomes a describable"
                          " place.",
             },
             params={"max_megapixels": {"type": "float", "default": 400.0,
                                        "affects_output": True}},
             reads_source=True)
def extract(step, item):
    """One image file in, the one picture it is out.

    Nothing is stored and nothing is copied: the item is a row saying "this
    file is a picture", and the bytes stay where the corpus already put them.
    That is what makes this step cheap enough to run over a mirrored share of
    fifty thousand photographs, and what makes re-running it free.

    The text of the item is empty. A picture has no text until something has
    looked at it, and writing the filename in here as a stand-in would put a
    path into the search index dressed as content — the file's name is already
    searchable as the file's name.

    `max_megapixels` is a refusal, not a resize. A raster past it is almost
    always a mistake (a scanner left at 4800 dpi, a mosaic export), and letting
    one through means every downstream vision step decodes it again per slice.
    It routes to `error` with the size in the detail, so the ceiling is visible
    in the runs page rather than being a silent skip.
    """
    try:
        facts = image.facts(step.fetch(item))
    except image.Unreadable as exc:
        return Result(outcome="error", detail={"reason": str(exc)[:200]})
    ceiling = float(step.params.get("max_megapixels") or 0)
    if ceiling and facts.megapixels > ceiling:
        return Result(outcome="error",
                      detail={"reason": "too large", "width": facts.width,
                              "height": facts.height,
                              "megapixels": facts.megapixels,
                              "limit": ceiling})
    return Result(
        outcome="out",
        items=[Made(
            text="",
            ordinal=0,
            locator={},
            # What the routing rules and the prompts read. `kind` is the word
            # that reaches the model ("Beschreibe diese Abbildung"), and it is
            # `image` rather than `figure` because this is not a crop out of
            # anything — the platform renders that as "Abbildung" and would
            # render a fourth word the same way.
            meta={"kind": "image", "width": facts.width,
                  "height": facts.height, "colorspace": facts.colorspace,
                  "megapixels": facts.megapixels},
        )],
        detail={"width": facts.width, "height": facts.height,
                "megapixels": facts.megapixels,
                "colorspace": facts.colorspace})


@plugin.media(content_type="picture", media_type=image.MEDIA_TYPE)
def draw(step, item):
    """The picture, normalised, drawn on demand.

    Nothing is stored: a rendering is a FUNCTION of the file's bytes and the
    requested size, so there is no artefact to own, migrate or garbage-collect
    — and the host's address for it carries the file's generation, which is
    what makes it cacheable and what makes a rendering of replaced bytes fail
    rather than quietly be drawn from whatever is there now.

    Two callers with different needs, one handler. The browser asks for a big
    one and gets it; the analysis asks with `max_px` and gets something a
    vision model can actually read. Both get an opaque PNG in sRGB (grey where
    the raster is grey) — see `image.render` for why each of those is a
    correctness matter and not a preference.
    """
    try:
        max_px = int(step.params.get("max_px") or image.DEFAULT_MAX_PX)
    except (TypeError, ValueError):
        max_px = image.DEFAULT_MAX_PX
    return Media(data=image.render(step.fetch(item), max_px=max_px),
                 media_type=image.MEDIA_TYPE)


@plugin.node(kind="drawing", version=V_DRAWING,
             input_type="mpa/file", output_type="drawing",
             group="ingest", outputs=("out", "error"),
             name={"de": "Vektorgrafik aufnehmen",
                   "en-US": "Take in a vector graphic"},
             description={
                 "de": "Macht aus einer SVG-Datei genau ein Grafik-Item: mit"
                       " den Wörtern, die sie trägt, als Text, und gezeichnet"
                       " für die Sehschritte. Beispiel: ein Kraft-Weg-Diagramm"
                       " wird über seine Achsenbeschriftung gefunden und vom"
                       " Bildmodell beschrieben.",
                 "en-US": "Turns an SVG file into exactly one graphic item:"
                          " with the words it carries as its text, and drawn"
                          " for the vision steps. Example: a force-displacement"
                          " chart is found by its axis labels and described by"
                          " the vision model.",
             },
             reads_source=True, text=True)
def drawing(step, item):
    """One SVG file in, the one drawing it is out — with its words.

    The text is what the drawing SAYS: its `<title>` and `<desc>` and every
    label, read out of the markup (`svg.words`). That is a reading like a PDF's
    text layer — the file's own letters, at no model's cost — and it is
    declared as one (`text=True`), so the platform publishes, indexes and
    embeds it, and reads a test date out of it, with the steps it already has.

    The picture is the other half and is not this step's to analyse: the type
    says it is `drawn`, so `vision.describe` and `embed.visual` are offered it
    exactly as they are offered a photograph. What this step adds for them is
    the caption — the drawing's own title, description and first labels —
    because a model told "Kraft in kN" and "Probe 3" describes a chart, and a
    model told nothing describes some lines. It is the drawing's own text, not
    borrowed from the folder it sits in (`visuals.context_for`).

    A drawing without a single word is not an error: most icons and many
    sketches have none, and the empty text says exactly that.
    """
    data = step.fetch(item)
    try:
        said = svg.words(data)
        facts = svg.facts(data)
    except image.Unreadable as exc:
        return Result(outcome="error", detail={"reason": str(exc)[:200]})
    caption = (said.caption or said.text)[:svg.CAPTION_CHARS]
    meta = {"kind": "drawing", "width": facts.width, "height": facts.height,
            "sized": facts.sized, "words": len(said.text.split())}
    if caption:
        meta["caption"] = caption
    if said.clipped:
        meta["text_clipped"] = True
    return Result(
        outcome="out",
        items=[Made(text=said.text, ordinal=0, locator={}, meta=meta)],
        detail={"width": facts.width, "height": facts.height,
                "words": meta["words"], "clipped": said.clipped})


@plugin.media(content_type="drawing", media_type=image.MEDIA_TYPE)
def draw_drawing(step, item):
    """The drawing, rasterised on demand — PNG, opaque, like a picture.

    Scaled to the requested edge in both directions (see
    `svg.DEFAULT_MAX_PX`): a vector has the detail an upscaled raster only
    pretends to, so the browser's zoom steps and the vision model's size are
    each drawn sharp."""
    try:
        max_px = int(step.params.get("max_px") or svg.DEFAULT_MAX_PX)
    except (TypeError, ValueError):
        max_px = svg.DEFAULT_MAX_PX
    return Media(data=svg.render(step.fetch(item), max_px=max_px),
                 media_type=image.MEDIA_TYPE)


# The viewer — BUILT, from `js/image-plugin-ui`, into the directory below.
#
# Not in the repository: the image build makes it
# (`deploy/Dockerfile.backend`), a local instance makes it in watch mode
# (`scripts/dev.sh`), and `npm run build --workspace @mpa/image-plugin-ui`
# makes it by hand. Hence the check rather than a bare call: without a build
# this is a plugin WITHOUT a browser module, which the contract has always
# allowed and which the host draws honestly — the plugin is listed, its icon
# and its content type come from the manifest, and no viewer offers itself.
# Refusing to import instead would take this plugin's analysis down with its
# surface.
UI_MODULE = HERE / "ui" / "module.js"
UI_STYLES = HERE / "ui" / "styles.css"

#: The UI contract this viewer declares — pinned rather than following the
#: SDK's default, for the reason spelled out at `mpa_pdf_plugin.UI_SDK_PIN`:
#: the string is in the manifest, a manifest that moved under an unchanged
#: version is refused, and the version is in the fingerprint of every step this
#: plugin contributes. 3.0 since `host.desktop` went (2026-12-21), which this
#: viewer never used; it shows a picture and has nothing to select.
UI_SDK_PIN = "3.0"

if UI_MODULE.is_file() and UI_STYLES.is_file():
    plugin.ui(module=UI_MODULE, styles=UI_STYLES, ui_sdk=UI_SDK_PIN)


# What this plugin claims to present. Every raster here is a format Pillow
# decodes, and SVG is one resvg draws (below the loop) — HEIC and camera RAW
# are absent on purpose, because a file type a plugin claims and cannot open
# gets an icon, a viewer and no content at all, which reads as a broken corpus
# rather than an unsupported format.

#: A page with a picture on it, in the host's own icon family (the body and
#: the fold are lucide's, to the unit). A picture frame would have been the
#: prettier drawing and the wrong one: what this stands for in a tree row is a
#: file, next to other files, and the row is 16 pixels tall.
_ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"'
         ' fill="none" stroke="currentColor" stroke-width="2"'
         ' stroke-linecap="round" stroke-linejoin="round">'
         '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1'
         ' 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"/>'
         '<path d="M14 2v5a1 1 0 0 0 1 1h5"/>'
         '<circle cx="10" cy="12" r="2"/>'
         '<path d="m20 17-1.296-1.296a2.41 2.41 0 0 0-3.408 0L9 22"/></svg>')

for _media_type, _extensions, _de, _en in (
        ("image/png", [".png"], "PNG-Bild", "PNG image"),
        ("image/jpeg", [".jpg", ".jpeg"], "JPEG-Bild", "JPEG image"),
        ("image/tiff", [".tif", ".tiff"], "TIFF-Bild", "TIFF image"),
        ("image/bmp", [".bmp"], "BMP-Bild", "BMP image"),
        ("image/gif", [".gif"], "GIF-Bild", "GIF image"),
):
    plugin.file_type(
        media_type=_media_type,
        extensions=_extensions,
        # A picture is divided into the one unit that is the whole file. It is
        # still a division — the analysis works on parts, not on files, and
        # "one part" is the honest answer for a format that has no inside.
        subdivides="picture",
        name={"de": _de, "en-US": _en},
        # Sanitised by the host against an allowlist before it reaches a page —
        # this plugin is not trusted with markup any more than a third party is.
        icon=_ICON,
    )

# A vector graphic, divided into the one drawing that is the whole file.
# `.svgz` is the same format gzipped, under the same media type — `svg.inflate`
# opens it, so claiming it is not a promise the plugin cannot keep.
plugin.file_type(
    media_type=svg.MEDIA_TYPE,
    extensions=[".svg", ".svgz"],
    subdivides="drawing",
    name={"de": "SVG-Grafik", "en-US": "SVG graphic"},
    icon=_ICON,
)


@plugin.readiness
def _ready():
    """What this build can actually open, tested by opening it.

    A codec set is a property of the BUILD, not of the version: a Pillow built
    from source without libtiff, a platform without a resvg wheel. A file
    type this manifest claims and the process cannot decode is the worst shape
    available — the file gets an icon, a viewer and a place in the tree, and
    every step over it fails one item at a time, which reads as a bad file
    rather than as a missing codec.

    Reported per media type rather than as one flag, because losing TIFF and
    losing everything are different days."""
    found = {**image.decodable(), svg.MEDIA_TYPE: svg.decodable()}
    return [Capability(id=media.split("/", 1)[1].split("+", 1)[0],
                       ok=not why, detail=why)
            for media, why in found.items()]


__all__ = ["plugin"]
