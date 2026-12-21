"""Reading a part IN DEPTH — what `vision.analyze` is made of.

A vision model sees the picture of one part beside the part's authoritative
text and says what the picture shows that the text cannot: the curves of a
diagram with their read-off values, the cells of a table that has no text
layer, the findings on a photograph, the references the page names, and — as
a section of its own — what it could not read. The answer is Markdown under
six fixed headings, and it becomes an ITEM of its own (`content.ANALYSIS`)
under the part, never a reading of the part: the text layer stays the text
layer (decision of 2026-07-22, "Whole-page VLM superseded").

Like `describe.py` and `docgraph.py`, this module is pure over strings and
bytes: rendering the prompt, choosing the resolution, checking the answer's
shape and asking the model once more when it is not one. The executor in
`runner.py` does the database IO around it, which keeps this testable without
a corpus and without a GPU.
"""
from __future__ import annotations

import re

from mpa_corpus import prompts
from mpa_corpus.llm import ollama_chat, strip_think

#: The headings an answer is asked for, in order. The first and the last are
#: what an answer has to carry to be one at all (`missing_headings`): a text
#: without "Aufbau" has not looked at the page, and one without "Unsicher" has
#: not said what it could not read — which is the section that keeps a guessed
#: value out of the corpus.
HEADINGS = ("## Aufbau", "## Tabellen", "## Diagramme", "## Fotos",
            "## Bezüge", "## Unsicher")
REQUIRED_HEADINGS = ("## Aufbau", "## Unsicher")

#: The one thing said to the model when its first answer had no shape.
#: German, because it is prompt text; appended rather than replacing the
#: prompt, so the retry carries the page and its text unchanged and only adds
#: what was missing — and so the seed the sampler derives from the prompt
#: moves, which is what makes a second draw a different draw.
RETRY_NOTE = (
    "\n\nDeine vorige Antwort hatte nicht alle Pflichtüberschriften. Antworte "
    "noch einmal vollständig und halte genau diese Reihenfolge ein: "
    + ", ".join(HEADINGS) + "."
)

# The fallback for an empty prompt: nothing filled it, so `{holdings}` goes
# (`mpa_corpus.holdings`).
DEFAULT_ANALYZE_PROMPT = prompts.DEFAULT_ANALYZE_PROMPT.replace("{holdings}", "")

#: What the model is told instead of the page text when the part has none —
#: a scan nothing has read yet. Said out loud rather than handing over an
#: empty quotation, because an empty quotation reads as "this page is blank"
#: and the model would then describe a blank page.
NO_TEXT_NOTE = ("(keine Textebene vorhanden — lies die Werte vorsichtig aus "
                "dem Bild und nenne jeden unsicheren Wert unter „Unsicher“)")

_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*\n(.*?)\n?```\s*$", re.DOTALL)
_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$", re.MULTILINE)


class Unusable(RuntimeError):
    """The model answered, twice, and neither answer had the shape asked for.
    The executor charges the item an attempt for it, exactly as a link answer
    with no readable JSON is charged."""


def render_prompt(template: str, context: str, context_chars: int) -> str:
    """The prompt for one part: the template with the part's text in it.

    The text is cut at `context_chars` from the front — the top of a page is
    where its heading, its table captions and its figure numbers are, and a
    model grounding a diagram needs those more than the last paragraph. Cut
    at a word, so the quotation does not end mid-number."""
    text = (context or "").strip()
    if context_chars > 0 and len(text) > context_chars:
        cut = text[:context_chars]
        at = cut.rfind(" ")
        text = (cut[:at] if at > context_chars // 2 else cut).rstrip() + " …"
    return template.format(context=text or NO_TEXT_NOTE)


def strip_fence(text: str) -> str:
    """Some models wrap the whole answer in a ```markdown fence — take it off.
    Only when it wraps EVERYTHING, as `pdf:transcribe` does it."""
    m = _FENCE_RE.match(text)
    return m.group(1).strip() if m else text


def headings_of(text: str) -> list[str]:
    """The `## …` headings an answer carries, as written, in order."""
    return [f"## {m.group(2).strip()}" for m in _HEADING_RE.finditer(text)
            if len(m.group(1)) == 2]


def missing_headings(text: str) -> list[str]:
    """Which of the required headings the answer lacks. Matched on the
    heading's WORD and not its exact spelling, so `## Aufbau der Seite` and
    `##Unsicher` both count — a model that varies a heading has still
    answered the section."""
    found = {re.sub(r"[^a-zäöüß]", "", h.lower()) for h in headings_of(text)}
    # `##Unsicher` (no space) is not a Markdown heading to the regex above
    # but is one to every reader, so look for the bare word as well.
    flat = re.sub(r"[^a-zäöüß#\n]", "", text.lower())
    out = []
    for heading in REQUIRED_HEADINGS:
        word = re.sub(r"[^a-zäöüß]", "", heading.lower())
        if not any(word in h for h in found) and f"##{word}" not in flat:
            out.append(heading)
    return out


def dpi_for(native_chars: int, parts: int, scan_chars: int,
            dpi: int, dpi_scan: int) -> int:
    """The resolution to draw the part at.

    A part with letters of its own is read for its LAYOUT — the model takes
    the numbers from the text it is given — and the lower resolution is enough
    for that; a scan is read for its letters and needs the higher one. Which a
    file is comes from the host's own measurement of its subdivision
    (`files.native_chars` over `files.parts`), which is the same average the
    PDF plugin's `route` step decides scans by, and the threshold is the
    node's parameter so a deployment that disagrees changes the step."""
    if parts <= 0:
        return dpi_scan
    return dpi_scan if (native_chars / parts) < scan_chars else dpi


def read(png: bytes, prompt: str, model: str, num_ctx: int, max_tokens: int,
         sampling=None) -> tuple[str, dict]:
    """Ask the model for the deep reading of one part, and insist on the
    shape once.

    Returns the Markdown and a detail dict for the step's result row (which
    headings came back, how many calls it took, how long the text is). Raises
    `Unusable` when two answers in a row lack the required headings — the
    caller charges the item an attempt, the way `docgraph.link` charges a link
    answer with no readable JSON. A call that fails to arrive raises whatever
    the model door raises, which is the model's failure and not the item's.
    """
    import base64

    image = base64.b64encode(png).decode()
    calls = 0
    text = ""
    for attempt, asked in enumerate((prompt, prompt + RETRY_NOTE)):
        calls += 1
        result = ollama_chat(asked, images=[image], model=model,
                             num_ctx=num_ctx, num_predict=max_tokens,
                             sampling=sampling)
        text = strip_fence(strip_think(result.text or "").strip())
        truncated = getattr(result, "done_reason", None) == "length"
        if text and not truncated and not missing_headings(text):
            return text, {"headings": headings_of(text), "calls": calls,
                          "chars": len(text), "complete": True}
    if truncated:
        raise Unusable("the deep reading reached its output limit before completion twice")
    raise Unusable(
        "the deep reading came back without its required sections "
        f"({', '.join(missing_headings(text) or ['(leer)'])}) — twice")
