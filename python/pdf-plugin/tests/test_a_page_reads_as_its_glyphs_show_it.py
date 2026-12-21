"""A page's text is what its glyphs show, not what its fonts encode
(`mpa_pdf_plugin.glyphs`)."""
from __future__ import annotations

import io

from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from mpa_pdf_plugin import engine, glyphs, layout, pdf


def _page(draw) -> bytes:
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(595, 842))
    draw(cv)
    cv.showPage()
    cv.save()
    return out.getvalue()


def _write(cv, x, y, text, font="Times-Roman"):
    """`text` at (x, y) from the top, as a reader measures; answers where
    it ends."""
    cv.setFont(font, 11)
    cv.drawString(x, 842 - y, text)
    return x + stringWidth(text, font, 11)


def _accented(cv):
    """`K`, then a `u` with a spacing ¨ drawn over it (pdfTeX's ü), then a ´
    set beside its letters as an apostrophe."""
    x = _write(cv, 72, 100, "K")
    _write(cv, x, 100, "¨")
    x = _write(cv, x, 100, "u")
    _write(cv, x, 100, "hl t´s")


def _symbol(cv):
    """σ and × as the Symbol font draws them: positions 0x73 and 0xB4."""
    x = _write(cv, 72, 72, "Spannung ", font="Helvetica")
    _write(cv, x, 72, "σ × 2", font="Symbol")


def test_an_accent_over_a_letter_is_that_letters():
    text = pdf.pages(_page(_accented), shown=True)[0].text
    assert "Kü" in text
    assert "¨" not in text


def test_an_accent_beside_a_letter_stays_where_it_is():
    """The same ´ set on its own advance is an apostrophe or a prime: the
    boxes, not the characters, decide."""
    assert "t´s" in pdf.pages(_page(_accented), shown=True)[0].text


def test_a_symbol_glyph_is_the_character_it_prints():
    """PDFium decodes the standard Symbol font itself; what it decoded is not
    mapped a second time (× is Symbol's 0xB4, and 0xD7 — × in Latin-1 — is
    Symbol's ⋅)."""
    data = _page(_symbol)
    assert pdf.pages(data, shown=True)[0].text == "Spannung σ × 2"
    assert pdf.pages(data)[0].text == "Spannung σ × 2"


def test_the_blocks_read_as_the_page_does():
    blocks = layout.extract_native_blocks(_page(_symbol), 1)
    assert "σ" in layout.compose_page_text(blocks)


def test_a_page_without_either_reads_the_same_both_ways():
    def plain(cv):
        _write(cv, 72, 72, "Zugversuch nach DIN EN ISO 6892-1",
               font="Helvetica")
        _write(cv, 72, 84, "Probe 3, Härte 212 HV10", font="Helvetica")
    data = _page(plain)
    assert (pdf.pages(data, shown=True)[0].text == pdf.pages(data)[0].text
            == "Zugversuch nach DIN EN ISO 6892-1\nProbe 3, Härte 212 HV10")
    with engine.open(data) as doc:
        (x0, y0, x1, y1, text, number, kind), = glyphs.page_blocks(doc.page(0))
    assert text.splitlines() == ["Zugversuch nach DIN EN ISO 6892-1",
                                 "Probe 3, Härte 212 HV10"]
    assert (number, kind) == (0, 0)
    assert 71 < x0 < 73 and 60 < y0 < 64 and 84 < y1 < 88


def test_a_symbol_glyph_nobody_decoded_is_mapped():
    """A Symbol glyph that came through as its Latin position (or the
    private-use code a producer gave it) is the character it prints; a ×
    PDFium decoded stays ×, unless the same text object shows that nothing
    in it was decoded."""
    from mpa_pdf_plugin import textlayout

    def line_of(*texts: str) -> textlayout.Line:
        line = textlayout.Line((1.0, 0.0))
        for i, text in enumerate(texts):
            line.glyphs.append(textlayout.Glyph(
                text, (10.0 * i, 0, 10.0 * i + 8, 10), (10.0 * i, 8),
                "Symbol", 10.0, 0, 0, (1.0, 0.0)))
        return line

    decoded, raw = line_of("σ", "×"), line_of("s", "×", "")
    glyphs.repair([[decoded, raw]])
    assert decoded.text == "σ×"
    assert raw.text == "σ⋅α"


def test_a_wingdings_bullet_and_a_private_use_code_are_mapped():
    from mpa_plugin_sdk.glyphs import from_font
    assert from_font("\uf073\uf065", "ABCDEF+SymbolMT") == "σε"
    assert from_font("£", "Symbol") == "≤"
    assert from_font("\uf0a7 l", "Wingdings") == "▪ ●"
    assert from_font("s", "Helvetica") == "s"
    assert from_font("s", "SymbolPi") == "s"   # another encoding, not ours
