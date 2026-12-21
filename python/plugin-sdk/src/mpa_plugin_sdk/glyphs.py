"""What a glyph of a pictograph font means.

Symbol and Wingdings are not Unicode fonts: their glyphs sit at the positions
of Latin letters, and a document that uses them says `s` (or the private-use
U+F073) where it prints σ. Only the font name tells the two apart, and the
font name is known only where the document is read — so the plugin that reads
it maps the glyph (`from_font`), and the host's spelling catches what no font
name came with (`mpa_corpus.spelling`, which repeats these tables, because a
host does not import this SDK; `test_text_is_spelled_one_way.py` holds the
copies equal).
"""
from __future__ import annotations

import re

#: Adobe's Symbol encoding, position → Unicode, for the positions that name a
#: character a search can use. Positions 0x20–0x7E not listed are ASCII, but
#: for 0x60, the radical extender.
SYMBOL: dict[int, str] = {
    **{c: chr(c) for c in range(0x20, 0x7F) if c != 0x60},
    0x22: '∀', 0x24: '∃', 0x27: '∋', 0x2A: '∗', 0x2D: '−', 0x40: '≅',
    0x41: 'Α', 0x42: 'Β', 0x43: 'Χ', 0x44: 'Δ', 0x45: 'Ε', 0x46: 'Φ',
    0x47: 'Γ', 0x48: 'Η', 0x49: 'Ι', 0x4A: 'ϑ', 0x4B: 'Κ', 0x4C: 'Λ',
    0x4D: 'Μ', 0x4E: 'Ν', 0x4F: 'Ο', 0x50: 'Π', 0x51: 'Θ', 0x52: 'Ρ',
    0x53: 'Σ', 0x54: 'Τ', 0x55: 'Υ', 0x56: 'ς', 0x57: 'Ω', 0x58: 'Ξ',
    0x59: 'Ψ', 0x5A: 'Ζ', 0x5C: '∴', 0x5E: '⊥', 0x61: 'α', 0x62: 'β',
    0x63: 'χ', 0x64: 'δ', 0x65: 'ε', 0x66: 'φ', 0x67: 'γ', 0x68: 'η',
    0x69: 'ι', 0x6A: 'ϕ', 0x6B: 'κ', 0x6C: 'λ', 0x6D: 'μ', 0x6E: 'ν',
    0x6F: 'ο', 0x70: 'π', 0x71: 'θ', 0x72: 'ρ', 0x73: 'σ', 0x74: 'τ',
    0x75: 'υ', 0x76: 'ϖ', 0x77: 'ω', 0x78: 'ξ', 0x79: 'ψ', 0x7A: 'ζ',
    0x7E: '∼', 0xA0: '€', 0xA1: 'ϒ', 0xA2: '′', 0xA3: '≤', 0xA4: '⁄',
    0xA5: '∞', 0xA6: 'ƒ', 0xA7: '♣', 0xA8: '♦', 0xA9: '♥', 0xAA: '♠',
    0xAB: '↔', 0xAC: '←', 0xAD: '↑', 0xAE: '→', 0xAF: '↓', 0xB0: '°',
    0xB1: '±', 0xB2: '″', 0xB3: '≥', 0xB4: '×', 0xB5: '∝', 0xB6: '∂',
    0xB7: '•', 0xB8: '÷', 0xB9: '≠', 0xBA: '≡', 0xBB: '≈', 0xBC: '…',
    0xBD: '⏐', 0xBE: '⎯', 0xBF: '↵', 0xC0: 'ℵ', 0xC1: 'ℑ', 0xC2: 'ℜ',
    0xC3: '℘', 0xC4: '⊗', 0xC5: '⊕', 0xC6: '∅', 0xC7: '∩', 0xC8: '∪',
    0xC9: '⊃', 0xCA: '⊇', 0xCB: '⊄', 0xCC: '⊂', 0xCD: '⊆', 0xCE: '∈',
    0xCF: '∉', 0xD0: '∠', 0xD1: '∇', 0xD2: '®', 0xD3: '©', 0xD4: '™',
    0xD5: '∏', 0xD6: '√', 0xD7: '⋅', 0xD8: '¬', 0xD9: '∧', 0xDA: '∨',
    0xDB: '⇔', 0xDC: '⇐', 0xDD: '⇑', 0xDE: '⇒', 0xDF: '⇓', 0xE0: '◊',
    0xE1: '⟨', 0xE2: '®', 0xE3: '©', 0xE4: '™', 0xE5: '∑', 0xE6: '⎛',
    0xE7: '⎜', 0xE8: '⎝', 0xE9: '⎡', 0xEA: '⎢', 0xEB: '⎣', 0xEC: '⎧',
    0xED: '⎨', 0xEE: '⎩', 0xEF: '⎪', 0xF1: '⟩', 0xF2: '∫', 0xF3: '⌠',
    0xF4: '⎮', 0xF5: '⌡', 0xF6: '⎞', 0xF7: '⎟', 0xF8: '⎠', 0xF9: '⎤',
    0xFA: '⎥', 0xFB: '⎦', 0xFC: '⎫', 0xFD: '⎬', 0xFE: '⎭',
}

#: The Wingdings positions documents use as bullets and check marks; any
#: other Wingdings glyph is a picture and is left out (`from_font`).
WINGDINGS: dict[int, str] = {
    0x6C: '●', 0x6E: '■', 0x6F: '□', 0x71: '❑', 0x75: '◆', 0x76: '❖',
    0xA7: '▪', 0xA8: '◻', 0xD8: '➢', 0xE8: '➔', 0xFB: '✗', 0xFC: '✓',
    0xFD: '☒', 0xFE: '☑',
}

_SYMBOL_FONT = re.compile(r"^(?:[A-Z]{6}\+)?Symbol(?:MT|PS)?(?:[-,].*)?$",
                          re.IGNORECASE)
_WINGDINGS_FONT = re.compile(r"^(?:[A-Z]{6}\+)?Wingdings(?:[-,].*)?$",
                             re.IGNORECASE)


def table_of(font: str | None) -> dict[int, str] | None:
    """The table of a font name — a PDF's (`ABCDEF+SymbolMT`) or Office's
    (`Symbol`) — or None for a font whose letters are letters."""
    name = (font or "").strip()
    if _SYMBOL_FONT.match(name):
        return SYMBOL
    if _WINGDINGS_FONT.match(name):
        return WINGDINGS
    return None


def from_font(text: str, font: str | None) -> str:
    """`text` as printed in `font`: each glyph of a Symbol or Wingdings font
    as the character it shows. A glyph comes as its position (`s`, `£`) or as
    the private-use code Word and many PDF producers give it (U+F073); a
    character beyond both (a σ a correct font already gave) stays. A position
    the table does not name is a picture that means nothing to a search, and
    is left out: kept, it would be read as a letter it is not."""
    table = table_of(font)
    if table is None or not text:
        return text
    out = []
    for ch in text:
        code = ord(ch)
        if 0xF020 <= code <= 0xF0FF:
            code -= 0xF000
        # A space is a space in every font, also where the table names none.
        out.append(table.get(code, " " if code == 0x20 else "")
                   if code <= 0xFF else ch)
    return "".join(out)
