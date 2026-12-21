"""A page's text as its glyphs show it, not as its fonts encode it.

The text layer of a PDF is a list of glyphs, each with a font and a box, and
three things a reader sees are not in the characters the engine reads out:

- **An accent drawn over a letter.** pdfTeX with the old font encoding sets ü
  as a spacing ¨ and a u, the accent kerned back over the letter: `K¨uhl`. An
  accented i is drawn on a dotless ı (`Echeverr´ıa`), a cedilla after its
  letter (`Elc¸i`). Whether an accent belongs to a letter is a matter of where
  it sits — the same ´ beside a letter is an apostrophe (`t´s`) or a prime
  (`γ´`) — so it is decided from the boxes: an accent whose box lies mostly
  over a letter's is that letter's.
- **A Symbol or Wingdings font.** Its glyphs sit at Latin positions; without
  a usable ToUnicode map the text says `s` or U+F073 where the page prints σ,
  `£` where it prints ≤. The font name says which table applies
  (`mpa_plugin_sdk.glyphs`). PDFium already decodes the standard Symbol font
  by its built-in encoding — σ, ≤, ×; the table maps what it could not, and
  leaves what it did (`_shown`).
- **Ligatures.** The builder reads them as their letters (`textlayout`).

`page_text`, `page_dict` and `page_blocks` are what MuPDF's `get_text()`,
`get_text("dict")` and `get_text("blocks")` were, built by `textlayout` from
the engine's characters and repaired here line by line: the same lines, in the
same order, with what is shown in place of what was encoded.

The host spells every text it stores (`mpa_corpus.spelling`); what is here is
the part that needs the page itself.
"""
from __future__ import annotations

import unicodedata

from mpa_plugin_sdk import glyphs

from mpa_pdf_plugin import engine, textlayout

#: A spacing accent → the combining mark it draws. The ASCII ` ^ ~ are among
#: them because some TeX fonts map their accents there; the boxes decide.
ACCENTS = {
    "¨": "̈", "´": "́", "`": "̀", "ˆ": "̂",
    "^": "̂", "˜": "̃", "~": "̃", "˚": "̊",
    "ˇ": "̌", "˘": "̆", "¯": "̄",
    "˙": "̇", "˝": "̋", "¸": "̧",
    "˛": "̨",
}
#: The letter an accent is drawn on, where it is not the letter itself.
_DOTLESS = {"ı": "i", "ȷ": "j"}
#: How much of the narrower box the accent and its letter must share.
OVERLAP = 0.5

#: What PDFium makes of a Symbol glyph that is a Latin-1 character standing
#: at ANOTHER Symbol position (× is Symbol's 0xB4, and Symbol's 0xD7 is ⋅):
#: mapped again, it would become that other character.
_DECODED = frozenset(
    shown for shown in glyphs.SYMBOL.values()
    if len(shown) == 1 and ord(shown) <= 0xFF
    and glyphs.SYMBOL.get(ord(shown)) != shown)


def _overlap(a: tuple, b: tuple) -> float:
    """The shared width of two boxes, as a share of the narrower one."""
    shared = min(a[2], b[2]) - max(a[0], b[0])
    narrower = min(a[2] - a[0], b[2] - b[0])
    return shared / narrower if narrower > 0 and shared > 0 else 0.0


def _with_accent(base: str, accent: str) -> str | None:
    """The letter carrying the accent, composed; None where it is no letter."""
    if not base.isalpha():
        return None
    return unicodedata.normalize("NFC", _DOTLESS.get(base, base)
                                 + ACCENTS[accent])


def _undecoded(text: str) -> bool:
    """A glyph of a pictograph font no engine decoded: still a Latin letter,
    or the private-use code a producer gave it."""
    return (text.isascii() and text.isalpha()) or "" <= text <= ""


def _shown(line: textlayout.Line) -> None:
    """Every glyph of a Symbol or Wingdings font as the character it shows.
    A ×, ÷ or ¬ stays as PDFium decoded it unless its text object shows that
    nothing in it was decoded."""
    raw_runs = {g.run for g in line.glyphs
                if glyphs.table_of(g.font) and _undecoded(g.text)}
    for g in line.glyphs:
        if not g.text or glyphs.table_of(g.font) is None:
            continue
        if g.text in _DECODED and g.run not in raw_runs:
            continue
        g.text = glyphs.from_font(g.text, g.font)


def _accents_merged(line: textlayout.Line) -> None:
    """Every accent that sits over a letter merged into it."""
    cells = [g for g in line.glyphs if g.text]
    for i, cell in enumerate(cells):
        if cell.text not in ACCENTS:
            continue
        best, best_overlap = None, OVERLAP
        for j in (i - 1, i + 1):
            if 0 <= j < len(cells) and cells[j].text:
                share = _overlap(cell.bbox, cells[j].bbox)
                if share >= best_overlap and _with_accent(cells[j].text,
                                                          cell.text):
                    best, best_overlap = j, share
        if best is not None:
            cells[best].text = _with_accent(cells[best].text, cell.text)
            cell.text = None


def repair(blocks: list[textlayout.Block]) -> list[textlayout.Block]:
    """The blocks, in place, as their glyphs show them."""
    for block in blocks:
        for line in block:
            if any(glyphs.table_of(g.font) for g in line.glyphs):
                _shown(line)
            if any(g.text in ACCENTS for g in line.glyphs):
                _accents_merged(line)
    return blocks


def read(page: engine.Page) -> list[textlayout.Block]:
    """The page's blocks of lines, as the glyphs show them."""
    return repair(textlayout.read(page))


def page_text(page: engine.Page) -> str:
    """What `get_text()` was, as the glyphs show it."""
    return textlayout.text(read(page))


def page_dict(page: engine.Page, sort: bool = True) -> dict:
    """What `get_text("dict", sort=sort)` was, as the glyphs show it."""
    return textlayout.as_dict(read(page), page, sort=sort)


def page_blocks(page: engine.Page) -> list[tuple]:
    """What `get_text("blocks")` was (text blocks), as the glyphs show it:
    `(x0, y0, x1, y1, text, block_no, 0)` on the page as shown."""
    return textlayout.block_tuples(read(page))
