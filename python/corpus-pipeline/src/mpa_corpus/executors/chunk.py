"""Cutting a part's text into passages — the retrieval unit of a textbook RAG.

The finest text unit the engine published until 2026-09-28 was the PART: one
vector per page, made from its first 6,000 characters (`store.item.max_chars`),
the rest of a long page never embedded at all. The reference method of the RAG
literature embeds PASSAGES instead — a few hundred words each, overlapping into
their neighbours so that a statement cut in two is whole in at least one of
them — and ranks those. This module is the cut, and nothing else: no model, no
database, plain functions over a string, so a boundary is reproducible from the
text and three numbers alone (the numbers are in the step fingerprint;
`test_text_rag_chunking.py` pins the boundaries).

Three rules, tried in this order at every cut:

  1. a PARAGRAPH boundary (a blank line) — the author's own unit,
  2. a SENTENCE boundary (`.`, `!`, `?`, `:`, `;` followed by whitespace),
  3. a hard cut at the last whitespace, and at the target size only where a
     run of text carries no whitespace at all.

A cut never lands closer than `min_chars` to the start of a passage, so no
rule can make a passage out of a line, and a tail shorter than `min_chars`
joins the passage before it rather than standing alone. The offsets handed back
are into the ORIGINAL text — a passage is a slice, never a rewrite, which is
what keeps its words citable at the part they were cut from.

The CONTEXT LINE is the other half of the method ("contextual retrieval",
Anthropic 2024): a passage embedded without its report and page has lost the
sentence that says what it is about. The line names the report, the place and
the nearest heading above the passage — deterministic, read off the text and
the address, so it costs no model and re-keys nothing when a model changes. It
travels as the item's `label` (what the maker knew) and is embedded TOGETHER
with the verbatim text by `store.item` (`embed.item_text`), while the text a
person is shown stays the text.
"""
from __future__ import annotations

import re

#: A blank line: the author's paragraph boundary.
_PARAGRAPH_RE = re.compile(r"\n[ \t\r]*\n")
#: The end of a sentence — punctuation followed by whitespace. The colon and
#: the semicolon count, because a test report lists its results behind them
#: and a cut after one keeps the list with the line that introduces it.
_SENTENCE_RE = re.compile(r"[.!?:;](?=\s)")
_WHITESPACE_RE = re.compile(r"\s")

#: What reads as a heading without a model: a numbered section title
#: ("3.2 Zugversuch", "4 Ergebnisse") or a Markdown heading ("## Ergebnisse",
#: which is how a transcription writes one). Short, a letter after the number,
#: not ending like a sentence, no date. Deliberately narrow: a heading guessed
#: wrong is a wrong context under every passage below it.
_HEADING_RE = re.compile(
    r"^(?:#{1,6}\s+(?P<md>\S.{1,78}?)"
    r"|(?P<num>\d{1,2}(?:\.\d{1,2}){0,3}\.?)\s+(?P<title>[A-ZÄÖÜ][^\n]{1,77}?))\s*$")
_SENTENCE_END_RE = re.compile(r"[.,;:!?]$")
_MONTH_RE = re.compile(r"\b(?:Januar|Februar|März|April|Mai|Juni|Juli|August"
                       r"|September|Oktober|November|Dezember)\b")
_EXTENSION_RE = re.compile(r"\.[A-Za-z0-9]{1,5}$")
MAX_HEADING_CHARS = 80
MAX_HEADING_WORDS = 12


def chunk_text(text: str, target_chars: int = 1500, overlap_chars: int = 200,
               min_chars: int = 200) -> list[dict]:
    """The passages of one text: `[{"text", "start", "end"}, ...]` in order,
    offsets into `text`, each stripped of surrounding whitespace.

    `overlap_chars` and `min_chars` are clamped to half the target: an overlap
    the size of a passage would stand still, and a floor above the target could
    never be met. Whitespace-only text has no passages."""
    if not text or not text.strip():
        return []
    n = len(text)
    target = max(int(target_chars), 1)
    overlap = max(0, min(int(overlap_chars), target // 2))
    floor = max(0, min(int(min_chars), target // 2))
    spans: list[tuple[int, int]] = []
    start = 0
    while True:
        if n - start <= target:
            spans.append((start, n))
            break
        cut = _cut(text, start, start + target, floor)
        spans.append((start, cut))
        start = _resume(text, start, cut, overlap)
    spans = [_strip(text, a, b) for a, b in spans]
    spans = [(a, b) for a, b in spans if b > a]
    # A tail below the floor joins the passage before it: three lines are
    # noise as a retrieval object, and their words are in the passage they
    # join — which, because of the overlap, already held most of them.
    if len(spans) > 1 and spans[-1][1] - spans[-1][0] < floor:
        a, _ = spans[-2]
        _, b = spans[-1]
        spans[-2:] = [(a, b)]
    return [{"text": text[a:b], "start": a, "end": b} for a, b in spans]


def _cut(text: str, start: int, end: int, floor: int) -> int:
    """Where the passage beginning at `start` ends, `end` at the latest:
    paragraph before sentence before whitespace before the hard limit, and
    never closer to `start` than `floor`."""
    low = start + floor
    best = None
    for m in _PARAGRAPH_RE.finditer(text, start, end):
        if m.start() >= low:
            best = m.start()
    if best is not None:
        return best
    for m in _SENTENCE_RE.finditer(text, start, end):
        if m.end() >= low:
            best = m.end()
    if best is not None:
        return best
    for m in _WHITESPACE_RE.finditer(text, start, end):
        if m.start() >= low:
            best = m.start()
    return best if best is not None else end


def _resume(text: str, start: int, cut: int, overlap: int) -> int:
    """Where the next passage begins: `overlap` characters before the cut,
    moved forward to a word boundary so no passage opens mid-word; always past
    `start`, so the walk cannot stand still."""
    at = max(start + 1, cut - overlap)
    if at >= cut:
        return cut
    m = _WHITESPACE_RE.search(text, at, cut)
    return m.end() if m else cut


def _strip(text: str, a: int, b: int) -> tuple[int, int]:
    while a < b and text[a].isspace():
        a += 1
    while b > a and text[b - 1].isspace():
        b -= 1
    return a, b


def nearest_heading(text: str, offset: int) -> str:
    """The nearest line at or above `offset` that reads as a heading, "" when
    none does. The line the passage opens on counts: a passage that begins
    with its section title is under that title."""
    found = ""
    pos = 0
    for line in text.split("\n"):
        if pos > offset:
            break
        pos += len(line) + 1
        m = _HEADING_RE.match(line.strip())
        if not m:
            continue
        title = m.group("md") or f"{m.group('num')} {m.group('title')}"
        title = re.sub(r"\s+", " ", title).strip()
        if (_SENTENCE_END_RE.search(title) or _MONTH_RE.search(title)
                or len(title.split()) > MAX_HEADING_WORDS):
            continue
        found = title[:MAX_HEADING_CHARS]
    return found


def context_line(filename: str, place: str = "", heading: str = "") -> str:
    """The context line of a passage — the report, the place and the nearest
    heading, whichever are known, comma-joined; "" when none is. German, like
    every string the corpus stores about itself: it is read by a German
    embedding of a German report, not by code."""
    parts = []
    name = _report_name(filename)
    if name:
        parts.append(f"Bericht {name}")
    if place and place.strip():
        parts.append(place.strip())
    if heading and heading.strip():
        parts.append(f"Abschnitt: {heading.strip()}")
    return ", ".join(parts)


def _report_name(filename: str) -> str:
    """The report as a person names it: the file's base name without its
    extension. A path is not a name and an extension says nothing."""
    base = (filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    return _EXTENSION_RE.sub("", base)
