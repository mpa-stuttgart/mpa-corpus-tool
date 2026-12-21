"""A run in a Symbol or Wingdings font is read as the glyphs it prints, and a
glyph inserted by number is read at all (`ooxml.in_fonts`)."""
from __future__ import annotations

import io

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from pptx import Presentation
from pptx.util import Inches

from office_fixtures import run


def _word() -> bytes:
    doc = Document()
    doc.add_heading("1 Ergebnisse", level=1)
    paragraph = doc.add_paragraph("Die Spannung ")
    # σ as Word writes a run in the Symbol font: the letter `s`.
    sigma = paragraph.add_run("s")
    sigma.font.name = "Symbol"
    paragraph.add_run("n und die Dehnung ")
    # ε inserted through Insert > Symbol: a `w:sym`, no `w:t` at all.
    sym = OxmlElement("w:sym")
    sym.set(qn("w:font"), "Symbol")
    sym.set(qn("w:char"), "F065")
    paragraph.add_run()._r.append(sym)
    paragraph.add_run("p.")
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _deck() -> bytes:
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Ergebnisse"
    box = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(6), Inches(1))
    paragraph = box.text_frame.paragraphs[0]
    paragraph.add_run().text = "Spannung "
    delta = paragraph.add_run()
    delta.text = "D"
    delta.font.name = "Symbol"
    paragraph.add_run().text = "K"
    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


def test_a_word_run_in_symbol_prints_greek():
    result = run("sections", _word())
    text = "\n".join(item.text for item in result.items)
    assert "Die Spannung σn und die Dehnung εp." in text


def test_a_slide_run_in_symbol_prints_greek():
    result = run("slides", _deck())
    assert "Spannung ΔK" in result.items[0].text


def test_a_workbook_cell_and_run_in_symbol_read_as_their_glyphs():
    """A cell in the Symbol font shows σ for `s`; a rich-text run in it shows
    Δ for `D` while the rest of the cell stays as typed. openpyxl's read-only
    mode folds the run to plain text, so it is read from the shared strings."""
    import io

    import openpyxl
    from openpyxl.cell.rich_text import CellRichText, TextBlock
    from openpyxl.cell.text import InlineFont
    from openpyxl.styles import Font

    from mpa_office_plugin import xlsx

    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"] = "s"
    sheet["A1"].font = Font(name="Symbol")
    sheet["B1"] = 12.5
    sheet["A2"] = CellRichText(["Schwingbreite ", TextBlock(InlineFont(rFont="Symbol"), "D"), "K"])
    sheet["A3"] = "Spannung s"
    buf = io.BytesIO()
    book.save(buf)
    text = xlsx.parse(buf.getvalue())[0].text
    assert text.splitlines()[1:] == ["σ | 12.5", "Schwingbreite ΔK", "Spannung s"]


def test_a_shared_rich_string_is_read_as_excel_writes_it():
    """Excel keeps a rich string in the shared strings, not inline."""
    import io

    from mpa_office_plugin import xlsx

    shared = (b'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              b'<si><t>plain</t></si>'
              b'<si><r><t>Spannung </t></r><r><rPr><rFont val="Symbol"/></rPr>'
              b'<t>s</t></r><r><t>n</t></r></si></sst>')
    rich: dict = {}
    xlsx._rich_of(io.BytesIO(shared), rich)
    assert rich == {"Spannung sn": [("Spannung ", None), ("s", "Symbol"), ("n", None)]}
