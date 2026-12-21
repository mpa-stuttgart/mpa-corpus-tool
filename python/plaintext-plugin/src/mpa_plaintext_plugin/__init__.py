"""Plain text and Markdown files for the corpus platform — as a plugin, on the
public contract.

The smallest format family there is, and the one nothing claimed: a `.txt`
or a `.md` in a project folder had a name and no parts, so it was never
searched, never embedded and never cited. This plugin divides one into
SECTIONS — a Markdown file at its headings, a plain text file at its
paragraphs — each with its text, so it is findable and embeddable the moment
it exists, as a page of a PDF with a text layer is.

The address of a section is the one a person checks it by: its LINES, first
and last, as an editor numbers them. The citation reads "lines 120–158"; the
viewer opens the file there and is handed the byte range beside the lines, so
that a log file of four hundred megabytes is read where it is cited and not
from its first byte (`divide`).

Held to the rules a third party is:

  * it imports `mpa_plugin_sdk` and the standard library, and neither
    `mpa_corpus` nor `backend` (`tests/test_plaintext_contract_only.py`),
  * it never touches the database. It returns items and the host stores them,
  * it never receives bytes in a request. It fetches them back through the
    host like anyone else,
  * it runs as its own SERVICE — `mpa_plaintext_plugin.service` behind
    uvicorn, `MPA_PLUGINS="plaintext=http://plaintext-plugin:8095"`.

**Why `plaintext` and not `text`.** A content type is `<plugin>/<type>`, and
`text/section` would read as a media type in every list it appears in.

**What is not here: Markdown as a document model.** Dividing needs to know
where a heading is, and nothing else — not emphasis, not links, not tables —
so the file is read as lines with a handful of patterns (`divide`), and the
text of a section is the Markdown source, which is what a search should match
and what a model reads well. Drawing it is the viewer's (`js/plaintext-plugin-ui`).
"""
from __future__ import annotations

from pathlib import Path

from mpa_plugin_sdk import Made, Plugin, Result

from mpa_plaintext_plugin import divide

HERE = Path(__file__).resolve().parent

plugin = Plugin(
    id="plaintext",
    # Bump when what a node DOES changes: it enters the fingerprint of every
    # step built on these kinds that does not pin its own (`V_*` below), and
    # the host refuses a manifest whose content moved under an unchanged
    # version. 2026-12-21.1: no `local` on the file types (the desktop shell
    # is gone), ui_sdk 3.0; no node moved, each pins its own.
    version="2026-12-21.1",
    name={"de": "Text und Markdown", "en-US": "Text and Markdown"},
)

#: The version of each node's code, which keys its results (`plugin.node(
#: version=)`). Bump the one whose output changes — its code, `divide`, a
#: default — and only that one: the plugin's own version moves with every
#: manifest change and would otherwise take every step's results with it.
V_SECTIONS = "2026-12-20.1"

TEXT = "text/plain"
MARKDOWN = "text/markdown"
#: The spellings of Markdown a file may have been recorded under. The
#: manifest claims `text/markdown`; an import from elsewhere may say the older
#: one.
MARKDOWN_TYPES = frozenset({MARKDOWN, "text/x-markdown"})

SECTION = "section"

plugin.content_type(
    SECTION, parent="mpa/file",
    name={"de": "Abschnitt", "en-US": "Section"},
    name_plural={"de": "Abschnitte", "en-US": "Sections"},
    # The section's number is its position, counted in the order the file
    # reads. The lines are how a person finds it, and the bytes are how the
    # viewer reads it without reading the file. Lines and bytes are declared
    # as `line` and `byte`, not `int`: the host takes every `int` field of an
    # address for a number a person would say ("read me section 7"), and a
    # section that starts on line 7 is not section 7.
    locator={"section_no": "int", "first_line": "line", "last_line": "line",
             "start": "byte", "end": "byte"},
    label={"de": "Z. {first_line}–{last_line}",
           "en-US": "lines {first_line}–{last_line}"},
)


def is_markdown(media_type: str | None) -> bool:
    """Whether a file recorded under this media type is divided as Markdown."""
    return (media_type or "").split(";")[0].strip().lower() in MARKDOWN_TYPES


@plugin.node(kind="sections", version=V_SECTIONS,
             input_type="mpa/file", output_type=SECTION,
             group="ingest", outputs=("out", "empty", "error"),
             reads_source=True, text=True,
             name={"de": "Textdatei in Abschnitte teilen",
                   "en-US": "Divide text file into sections"},
             description={
                 "de": "Teilt eine Markdown-Datei an ihren Überschriften und"
                       " eine Textdatei an ihren Absätzen und legt je Abschnitt"
                       " ein Item mit seinem Text an, adressiert über seine"
                       " Zeilen. Beispiel: das Kapitel „## Zugversuch“ eines"
                       " Messprotokolls wird als „Z. 120–158“ zitierbar.",
                 "en-US": "Divides a Markdown file at its headings and a text"
                          " file at its paragraphs and makes one item per"
                          " section with its text, addressed by its lines."
                          " Example: the chapter “## Tensile test” of a"
                          " test log becomes citable as “lines 120–158”."},
             params={
                 "split_level": {"type": "int", "default": divide.SPLIT_LEVEL,
                                 "affects_output": True},
                 "max_chars": {"type": "int", "default": divide.MAX_CHARS,
                               "affects_output": True},
             })
def divide_sections(step, item):
    """One text file in, its sections out.

    Markdown or not is the file's recorded media type, which the host sends
    with a file (`media_type`): the claimant of a kind of file is told which
    of its kinds it was handed, rather than guessing it from the bytes.

    `split_level` is the deepest Markdown heading that starts a section of its
    own; `max_chars` is where a section that runs on is cut, at a paragraph
    where there is one. A file without a single non-blank line leaves by
    `empty`; bytes that are no text are an error of the item, with the reason.
    """
    p = step.params
    markdown = is_markdown(item.get("media_type"))
    data = step.fetch(item)
    try:
        found = divide.divide(
            data, markdown,
            split_level=int(p.get("split_level") or divide.SPLIT_LEVEL),
            max_chars=int(p.get("max_chars") or divide.MAX_CHARS),
            progress=lambda done, total: step.progress(
                "dividing", done=done, total=total))
    except divide.Undecodable as exc:
        return Result(outcome="error", error=f"not a text file: {exc}"[:300],
                      detail={"bytes": len(data)})
    detail = {"encoding": found.encoding.name, "lines": found.lines,
              "bytes": len(data), "markdown": markdown}
    if not found.sections:
        return Result(outcome="empty", detail={**detail, "sections": 0})
    made = [Made(text=s.text, label=s.heading or None,
                 locator={"section_no": s.number, "first_line": s.first_line,
                          "last_line": s.last_line, "start": s.start,
                          "end": s.end},
                 meta={"heading": s.heading, "level": s.level,
                       "chars": s.chars})
            for s in found.sections]
    return Result(outcome="out", items=made,
                  detail={**detail, "sections": len(made),
                          "chars": sum(s.chars for s in found.sections)})


# --- the viewer ---------------------------------------------------------------
#
# BUILT, from `js/plaintext-plugin-ui`, into the directory below — the same
# arrangement as every first-party reader. Without a build this is a plugin
# without a browser module, which the contract allows: the file is listed and
# divided, and no viewer offers itself.
UI_MODULE = HERE / "ui" / "module.js"
UI_STYLES = HERE / "ui" / "styles.css"

#: The UI contract this viewer declares — pinned, for the reason spelled out
#: at `mpa_pdf_plugin.UI_SDK_PIN`: the string is in the manifest, and the
#: manifest's version is in the fingerprint of every step this plugin
#: contributes that does not pin its own. 3.0 since `host.desktop` went
#: (2026-12-21); the reader paints the sentences a claim rests on
#: (`PluginFocus.passages`, 2.3) and calls dragging a passage (2.2) through
#: `view.dragQuote?.()`.
UI_SDK_PIN = "3.0"

if UI_MODULE.is_file() and UI_STYLES.is_file():
    plugin.ui(module=UI_MODULE, styles=UI_STYLES, ui_sdk=UI_SDK_PIN)


# --- the file types -----------------------------------------------------------
#
# Icons in the host's own family: lucide's page with its fold, lines of prose
# inside for a text file and a hash mark for Markdown, drawn at 16 pixels in a
# tree row.

_PAGE = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"'
         ' fill="none" stroke="currentColor" stroke-width="2"'
         ' stroke-linecap="round" stroke-linejoin="round">'
         '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1'
         ' 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"/>'
         '<path d="M14 2v5a1 1 0 0 0 1 1h5"/>')
_LINES = '<path d="M8 13h8"/><path d="M8 17h5"/>'
_HASH = ('<path d="M10 11l-1 8"/><path d="M15 11l-1 8"/>'
         '<path d="M8 13.5h8"/><path d="M7.5 16.5h8"/>')

plugin.file_type(media_type=TEXT, extensions=[".txt"], subdivides=SECTION,
                 name={"de": "Textdatei", "en-US": "Text file"},
                 icon=_PAGE + _LINES + "</svg>")
plugin.file_type(media_type=MARKDOWN, extensions=[".md", ".markdown"],
                 subdivides=SECTION,
                 name={"de": "Markdown-Dokument", "en-US": "Markdown document"},
                 icon=_PAGE + _HASH + "</svg>")

__all__ = ["plugin"]
