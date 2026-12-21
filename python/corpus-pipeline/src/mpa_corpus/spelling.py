"""One spelling for every text — what a step's words are stored as, and what a
query is folded to before it meets them.

The same character reaches the store in several shapes, and a search only
finds the shape it was given. Measured in a production corpus (2026-12-10),
five classes, none of them an umlaut problem alone:

1. **Symbol fonts.** Word and many PDF producers write a Symbol-font glyph as
   a private-use code: U+F073 is σ, U+F065 ε, U+F044 Δ (the code minus F000 is
   the position in Adobe's Symbol encoding). A strain ε_p or a stress σ_n is
   invisible to every search.
2. **Ligatures.** "Einﬂuss", "Oberﬂäche", "Deﬁnition" — one code point where
   the word has two letters.
3. **Spacing accents.** pdfTeX with the old font encoding draws ü as ¨ and u
   (`K¨uhl`): two characters, the accent first.
4. **Lookalikes.** U+2206 INCREMENT for the Greek Δ (∆K, ∆a), the micro sign
   µ for μ, ϕ for φ, ℃ for °C, the italic 𝜎 of an equation for σ.
5. **Damage.** UTF-8 read as Latin-1 (PrÃ¼fung), C1 controls, soft hyphens
   that split a word for every tokenizer, a workbook read as Shift-JIS (ｵm).

`spell` repairs all five, with ftfy for the encoding damage and explicit
tables for the rest. It is idempotent — `spell(spell(t)) == spell(t)` — and it
is applied where a step's OWN words come in (`items.make`, a plugin's reading,
a model's statement), never to a copy: a merge and a projection are done when
their text equals their input's (`text_key`), and a copy spelled differently
from its source would never be done. Text stored before this module existed
stays as it was until its step computes again.

What needs the glyphs and fonts — an accent that sits over a letter rather
than before it, a `£` that is really `≤` because its font is Symbol — cannot be
decided from the text; that is the PDF plugin's (`mpa_pdf_plugin.glyphs`). The
two Symbol tables are repeated there (`mpa_plugin_sdk.glyphs`), because a host
does not import the plugin SDK; `test_text_is_spelled_one_way.py` holds them
equal.
"""
from __future__ import annotations

import re
import unicodedata

from ftfy import TextFixerConfig, fix_text

#: Adobe's Symbol encoding, position → Unicode, where the position names a
#: character a search can use. The bracket and arrow extenders map to their
#: Unicode pieces; the radical extender (0x60) and the Apple logo are left out.
#: Repeated in `mpa_plugin_sdk.glyphs.SYMBOL`.
SYMBOL: dict[int, str] = {
    **{c: chr(c) for c in range(0x20, 0x7F) if c != 0x60},
    0x22: "∀", 0x24: "∃", 0x27: "∋", 0x2A: "∗", 0x2D: "−", 0x40: "≅",
    0x41: "Α", 0x42: "Β", 0x43: "Χ", 0x44: "Δ", 0x45: "Ε", 0x46: "Φ",
    0x47: "Γ", 0x48: "Η", 0x49: "Ι", 0x4A: "ϑ", 0x4B: "Κ", 0x4C: "Λ",
    0x4D: "Μ", 0x4E: "Ν", 0x4F: "Ο", 0x50: "Π", 0x51: "Θ", 0x52: "Ρ",
    0x53: "Σ", 0x54: "Τ", 0x55: "Υ", 0x56: "ς", 0x57: "Ω", 0x58: "Ξ",
    0x59: "Ψ", 0x5A: "Ζ", 0x5C: "∴", 0x5E: "⊥",
    0x61: "α", 0x62: "β", 0x63: "χ", 0x64: "δ", 0x65: "ε", 0x66: "φ",
    0x67: "γ", 0x68: "η", 0x69: "ι", 0x6A: "ϕ", 0x6B: "κ", 0x6C: "λ",
    0x6D: "μ", 0x6E: "ν", 0x6F: "ο", 0x70: "π", 0x71: "θ", 0x72: "ρ",
    0x73: "σ", 0x74: "τ", 0x75: "υ", 0x76: "ϖ", 0x77: "ω", 0x78: "ξ",
    0x79: "ψ", 0x7A: "ζ", 0x7E: "∼",
    0xA0: "€", 0xA1: "ϒ", 0xA2: "′", 0xA3: "≤", 0xA4: "⁄", 0xA5: "∞",
    0xA6: "ƒ", 0xA7: "♣", 0xA8: "♦", 0xA9: "♥", 0xAA: "♠", 0xAB: "↔",
    0xAC: "←", 0xAD: "↑", 0xAE: "→", 0xAF: "↓", 0xB0: "°", 0xB1: "±",
    0xB2: "″", 0xB3: "≥", 0xB4: "×", 0xB5: "∝", 0xB6: "∂", 0xB7: "•",
    0xB8: "÷", 0xB9: "≠", 0xBA: "≡", 0xBB: "≈", 0xBC: "…", 0xBD: "⏐",
    0xBE: "⎯", 0xBF: "↵", 0xC0: "ℵ", 0xC1: "ℑ", 0xC2: "ℜ", 0xC3: "℘",
    0xC4: "⊗", 0xC5: "⊕", 0xC6: "∅", 0xC7: "∩", 0xC8: "∪", 0xC9: "⊃",
    0xCA: "⊇", 0xCB: "⊄", 0xCC: "⊂", 0xCD: "⊆", 0xCE: "∈", 0xCF: "∉",
    0xD0: "∠", 0xD1: "∇", 0xD2: "®", 0xD3: "©", 0xD4: "™", 0xD5: "∏",
    0xD6: "√", 0xD7: "⋅", 0xD8: "¬", 0xD9: "∧", 0xDA: "∨", 0xDB: "⇔",
    0xDC: "⇐", 0xDD: "⇑", 0xDE: "⇒", 0xDF: "⇓", 0xE0: "◊", 0xE1: "⟨",
    0xE2: "®", 0xE3: "©", 0xE4: "™", 0xE5: "∑", 0xE6: "⎛", 0xE7: "⎜",
    0xE8: "⎝", 0xE9: "⎡", 0xEA: "⎢", 0xEB: "⎣", 0xEC: "⎧", 0xED: "⎨",
    0xEE: "⎩", 0xEF: "⎪", 0xF1: "⟩", 0xF2: "∫", 0xF3: "⌠", 0xF4: "⎮",
    0xF5: "⌡", 0xF6: "⎞", 0xF7: "⎟", 0xF8: "⎠", 0xF9: "⎤", 0xFA: "⎥",
    0xFB: "⎦", 0xFC: "⎫", 0xFD: "⎬", 0xFE: "⎭",
}

#: The Wingdings positions Office documents use as bullets and check marks.
#: Only a font name says a glyph is Wingdings, so this table is the plugins'
#: (`mpa_plugin_sdk.glyphs.WINGDINGS`); the one position the text alone
#: settles is U+F0A7 below. Repeated here so the test can hold the copies equal.
WINGDINGS: dict[int, str] = {
    0x6C: "●", 0x6E: "■", 0x6F: "□", 0x71: "❑", 0x75: "◆", 0x76: "❖",
    0xA7: "▪", 0xA8: "◻", 0xD8: "➢", 0xE8: "➔", 0xFB: "✗", 0xFC: "✓",
    0xFD: "☒", 0xFE: "☑",
}

#: Adobe's own private-use pieces (bracket and arrow extenders, serif marks).
_ADOBE_PUA = {
    0xF8E6: "⏐", 0xF8E7: "⎯", 0xF8E8: "®", 0xF8E9: "©", 0xF8EA: "™",
    0xF8EB: "⎛", 0xF8EC: "⎜", 0xF8ED: "⎝", 0xF8EE: "⎡", 0xF8EF: "⎢",
    0xF8F0: "⎣", 0xF8F1: "⎧", 0xF8F2: "⎨", 0xF8F3: "⎩", 0xF8F4: "⎪",
    0xF8F5: "⎮", 0xF8F6: "⎞", 0xF8F7: "⎟", 0xF8F8: "⎠", 0xF8F9: "⎤",
    0xF8FA: "⎥", 0xF8FB: "⎦", 0xF8FC: "⎫", 0xF8FD: "⎬", 0xF8FE: "⎭",
}

#: One character, one spelling. The Greek letter is the one a person types,
#: and the one the Symbol table above produces.
LOOKALIKES = {
    "∆": "Δ", "µ": "μ", "ϕ": "φ", "ϑ": "θ", "ϵ": "ε", "ɛ": "ε", "ϰ": "κ",
    "ϱ": "ρ", "ϖ": "π", "℃": "°C", "℉": "°F", "ℎ": "h", "ﬅ": "st",
}

#: Characters that carry nothing and split a word for every tokenizer.
INVISIBLE = "­​⁠﻿\x00"


def _table() -> dict[int, str | None]:
    table: dict[int, str | None] = {ord(c): None for c in INVISIBLE}
    for code, char in SYMBOL.items():
        table[0xF000 + code] = char
    # Symbol's 0xA7 is a club suit; as a private-use code in a document it is
    # the Wingdings bullet every list in Word is drawn with (production: always
    # before a space and a capital).
    table[0xF0A7] = WINGDINGS[0xA7]
    table.update(_ADOBE_PUA)
    table.update({ord(k): v for k, v in LOOKALIKES.items()})
    return table


_TABLE = _table()

_FTFY = TextFixerConfig(
    unescape_html=False,      # an `&amp;` in a report is what the report says
    uncurl_quotes=False,      # „…“ is German, not damage
    fix_line_breaks=False,    # a line break is a line break; the reader counts them
    normalization="NFC",
    explain=False,
)

#: pdfTeX's ü with the old font encoding: the spacing diaeresis, then the
#: letter. Only the diaeresis is repaired from the text: a ´ before a letter is
#: as often an apostrophe (`t´s`) or a prime (`γ´`) — the PDF plugin decides
#: that one from where the glyph sits.
_DIAERESIS = re.compile("¨([AEIOUYaeiouyı])")

#: A halfwidth katakana in this corpus is a Windows-1252 byte read as
#: Shift-JIS (0xB5 µ became ｵ, 0xB0 ° became ｰ): a program wrote a cell that
#: way, and the rest of the workbook is typed correctly. The same reading
#: joins a lowercase umlaut with the letter after it into one kanji (0xE4 ä
#: and `n` became 舅) or a private-use code (ö with ß); those pairs are
#: undone too. A ü starts no pair Shift-JIS knows and was lost as U+FFFD.
_HALFWIDTH_KANA = re.compile("[｡-ﾟ]")
#: What Shift-JIS can have made of two bytes: kana, kanji, its private use.
_SHIFTED = re.compile("[぀-ヿ㐀-鿿\ue000-\ue757]")

#: Mathematical alphanumerics (𝜎, 𝑥, 𝟏): an equation's letter is a letter.
_MATH_ALNUM = re.compile("[\U0001d400-\U0001d7ff]")


def _diaeresis(m: re.Match) -> str:
    base = "i" if m.group(1) == "ı" else m.group(1)
    return unicodedata.normalize("NFC", base + "̈")


def _unshift(text: str) -> str:
    """Undo a Shift-JIS reading of Windows-1252 bytes, only where the text
    shows it (a halfwidth katakana) and every kana or kanji in it undoes to
    a Latin letter and the ASCII character after it. Real Japanese fails
    that: half of its characters end in a byte above ASCII, and it has
    kana."""
    if not _HALFWIDTH_KANA.search(text):
        return text
    pairs = {ch: _pair(ch) for ch in set(_SHIFTED.findall(text))}
    if not all(pairs.values()):
        return text
    text = _SHIFTED.sub(lambda m: pairs[m.group()], text)
    return _HALFWIDTH_KANA.sub(
        lambda m: bytes([ord(m.group()) - 0xFF61 + 0xA1]).decode("cp1252",
                                                                 "replace"),
        text)


def _pair(ch: str) -> str | None:
    """The two Windows-1252 characters Shift-JIS read as `ch`, when they are
    a lowercase accented letter (à–ÿ, bytes E0–FF) and the letter or ASCII
    character after it; otherwise None. Kana and the common kanji start with
    other bytes, so real Japanese does not pass."""
    try:
        raw = ch.encode("cp932")
    except UnicodeEncodeError:
        return None
    if len(raw) != 2 or raw[0] < 0xE0:
        return None
    try:
        pair = raw.decode("cp1252")
    except UnicodeDecodeError:
        return None
    second = pair[1]
    return pair if pair[0].isalpha() and (
        0x40 <= raw[1] <= 0x7E or second.isalpha()) else None


_CONTROL = re.compile("[\x00-\x08\x0b\x0e-\x1f\x7f]")


def _settled(text: str) -> bool:
    """ASCII without a control character has nothing to repair."""
    return text.isascii() and not _CONTROL.search(text)


def spell(text: str | None) -> str:
    """The one spelling of `text`. Idempotent; "" for nothing."""
    if not text:
        return ""
    if _settled(text):
        return text
    text = _unshift(text)
    text = fix_text(text, _FTFY)
    text = text.translate(_TABLE)
    text = _DIAERESIS.sub(_diaeresis, text)
    text = _MATH_ALNUM.sub(lambda m: unicodedata.normalize("NFKC", m.group()),
                           text)
    return unicodedata.normalize("NFC", text)
