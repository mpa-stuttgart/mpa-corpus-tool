"""Reading a page as an IMAGE — what `pdf:transcribe` is made of.

A vision model reads the rendered page and returns Markdown: body text, tables
as Markdown tables, figures as short descriptions. It is what makes a scan
without a text layer readable at all — the 38 old ones in the MPA's holdings
came in this way.

Like `pdf.py` and `graphics.py`, this file knows about PDFs and the answer
shape, and nothing about the contract. It does not call the model itself
either: `step.chat` does, through the host, which is what keeps a page image
inside the house and lets the deployment's one brake hold this step with every
other that spends a model.
"""
from __future__ import annotations

import re

#: The DPI a page is drawn at. A page that carries its own text layer is read
#: for its LAYOUT and its tables, and 150 is enough for that; a scan is read for
#: its letters and needs the resolution. Two numbers rather than one because a
#: scan at 150 loses small print and a text page at 200 costs the model tokens
#: for nothing.
DPI_TEXT = 150
DPI_SCAN = 200

#: Seed prompt of the page transcription — German, because the holdings are and
#: because a model reading a German report is prompted in German. It is a node
#: PARAMETER with this as its default, so an archive that phrases it differently
#: changes the node and the change lands in the fingerprint.
#:
#: It was `mpa_corpus.prompts.PAGE_PROMPT` while this step was the engine's. The
#: engine's prompt catalogue is for the engine's steps, and this is not one any
#: more.
#:
#: It named one department's subject until
#: 2026-10-21, when the tool became the whole MPA's; that change is the
#: plugin's version 2026-10-21.1. It named the institute and the document kind
#: until 2026-11-30 and carries the group's description as `{holdings}` since,
#: which the host substitutes before the step gets its parameters. The node's
#: version stayed then (see `V_TRANSCRIBE`); it moved on 2026-12-16 with every
#: other node.
PAGE_PROMPT = """Du liest eine Seite eines Dokuments.{holdings} Gib den \
vollständigen Inhalt der Seite als Markdown wieder:
- Fließtext wortgetreu; Überschriften als Markdown-Überschriften.
- Tabellen als Markdown-Tabellen mit allen Zellen und Kopfzeile.
- Abbildungen, Diagramme, Fotos: kurze Beschreibung im Format \
[Abbildung: Beschreibung]; bei Diagrammen Achsenbeschriftung und Kernaussage nennen.
- Formeln in LaTeX-Schreibweise ($...$).
- Handschriftliche Vermerke und Stempel wiedergeben, als [Vermerk: ...] bzw. [Stempel: ...].
- Kopf-/Fußzeilen und reine Seitenzahlen weglassen.
- Ist die Seite leer, antworte exakt: [Leere Seite]
Gib NUR den Markdown-Inhalt zurück, keine Einleitung, keine Kommentare."""

def fallback_prompt() -> str:
    """The default for a node whose prompt is set empty: the host fills
    `{holdings}` into the parameters it sends, and an empty parameter has
    nothing to fill, so the placeholder goes rather than reach the model."""
    return PAGE_PROMPT.replace("{holdings}", "")


_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*\n(.*?)\n?```\s*$", re.DOTALL)


def strip_fence(text: str) -> str:
    """Some models wrap the whole page in a ```markdown fence — take it off.

    Only when it wraps EVERYTHING: a page that legitimately contains a code
    block has fences in the middle, and stripping those would join two
    paragraphs that are not one."""
    m = _FENCE_RE.match(text)
    return m.group(1).strip() if m else text
