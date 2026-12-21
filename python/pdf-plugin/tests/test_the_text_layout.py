"""Blocks, lines and spans out of a page's characters (`textlayout`): MuPDF's
rule over PDFium's characters, and held to what MuPDF answered (recorded when
PyMuPDF left the repository, 2026-12-16)."""
from __future__ import annotations

import io

import pytest
from reportlab.pdfgen import canvas

from mpa_pdf_plugin import engine, textlayout

SIZE = 10.0
ADVANCE = 5.0           # every synthetic glyph is half its size wide


def _chars(*rows) -> list[engine.Char]:
    """Characters from rows of (text, x, baseline y, run[, angle]): one
    character per letter, each `ADVANCE` wide, set from x on."""
    out = []
    for text, x, y, run, *angle in rows:
        up = bool(angle) and angle[0] == 90.0       # set upwards
        for letter in text:
            box = ((x - 8, y - ADVANCE, x + 2, y) if up
                   else (x, y - 8, x + ADVANCE, y + 2))
            out.append(engine.Char(len(out), letter, box, (x, y),
                                   "Helvetica", SIZE, 0, 400,
                                   90.0 if up else 0.0, run, False, False))
            x, y = (x, y - ADVANCE) if up else (x + ADVANCE, y)
    return out


def _flow(chars) -> list[list[str]]:
    flow = textlayout._Flow()
    found = textlayout.glyphs(chars)
    for i, g in enumerate(found):
        flow.add(g, found[i + 1].text if i + 1 < len(found) else "")
    return [[line.text for line in block] for block in flow.blocks]


def test_a_word_gap_is_a_space_and_kerning_is_not():
    # 0.05 of the size apart: kerning; 0.3 apart: a word gap.
    chars = _chars(("Zug", 0, 100, 0), ("versuch", 15.5, 100, 0),
                   ("nach", 15.5 + 35 + 3, 100, 0))
    assert _flow(chars) == [["Zugversuch nach"]]


def test_a_thin_space_between_objects_is_a_word_gap():
    """PDFium does not answer a thin space set as an object of its own; the
    gap it leaves (an eighth of an em) is read as the space MuPDF read."""
    chars = _chars(("z.", 0, 100, 0), ("B.", 10 + 1.25, 100, 1))
    assert _flow(chars) == [["z. B."]]
    within = _chars(("z.", 0, 100, 0), ("B.", 10 + 1.25, 100, 0))
    assert _flow(within) == [["z.B."]]


def test_a_line_close_below_is_the_same_block_and_a_far_one_is_not():
    chars = _chars(("eins", 0, 100, 0), ("zwei", 0, 112, 1),
                   ("drei", 0, 130, 2))
    assert _flow(chars) == [["eins", "zwei"], ["drei"]]


def test_an_indented_first_line_opens_a_block():
    chars = _chars(("Ende.", 0, 100, 0), ("Neu", 12, 112, 1))
    assert _flow(chars) == [["Ende."], ["Neu"]]


def test_a_recognised_page_reads_tesseracts_words_by_lines_and_gaps():
    """Tesseract sets every word as a text object of its own, so the indent
    rule would split a centred paragraph line by line; a stamp the original
    page carried is not one of its words; and a line's size is its height,
    not the drawn size its per-word horizontal scaling makes."""
    words = _chars(("Diese", 0, 100, 0), ("Broschüre", 12, 112, 1),
                   ("Ende", 6, 140, 2))
    words = [c._replace(font=textlayout.RECOGNISED_FONT,
                        size=13.0 if c.run == 1 else SIZE) for c in words]
    stamp = [c._replace(index=c.index + 100, run=c.run + 10)
             for c in _chars(("GEPRÜFT", 200, 300, 0))]
    read = textlayout._recognised(words + stamp)
    assert "".join(c.text for c in read) == "DieseBroschüreEnde"
    assert {c.size for c in read} == {10.0}          # the box, y - 8 to y + 2
    flow = textlayout._Flow(indent=False)
    for g in textlayout.glyphs(read):
        flow.add(g)
    assert [[line.text for line in block] for block in flow.blocks] == \
        [["Diese", "Broschüre"], ["Ende"]]


def test_a_page_with_no_recognised_words_is_read_whole():
    chars = _chars(("Seite", 0, 100, 0))
    assert textlayout._recognised(chars) == chars


def test_a_far_gap_on_the_baseline_is_a_new_line():
    chars = _chars(("Seite", 0, 100, 0), ("5", 300, 100, 1))
    assert _flow(chars) == [["Seite", "5"]]


def test_another_direction_is_another_block():
    chars = _chars(("quer", 0, 100, 0), ("hoch", 50, 300, 1, 90.0))
    blocks = textlayout.glyphs(chars)
    assert [g.dir for g in blocks][-1] == (0.0, -1.0)
    assert _flow(chars) == [["quer"], ["hoch"]]


def test_a_ligature_reads_as_its_letters():
    """PDFium answers ﬁ as `f` and `i` with one box and one origin: the
    second letter stands at the glyph's end with no width. A ligature it did
    not take apart is taken apart here."""
    split = [engine.Char(0, "f", (0, 92, 6, 102), (0, 100), "Times", SIZE, 0,
                         400, 0.0, 0, False, False),
             engine.Char(1, "i", (0, 92, 6, 102), (0, 100), "Times", SIZE, 0,
                         400, 0.0, 0, False, False)]
    found = textlayout.glyphs(split)
    assert [g.text for g in found] == ["f", "i"]
    assert found[1].bbox == (6, 92, 6, 102)
    whole = [split[0]._replace(text="ﬃ")]
    assert "".join(g.text for g in textlayout.glyphs(whole)) == "ffi"


def test_a_glyph_drawn_twice_is_read_once():
    once = _chars(("A", 0, 100, 0))
    twice = once + [once[0]._replace(index=1, origin=(0.4, 100), run=1)]
    assert _flow(twice) == [["A"]]


def test_generated_characters_are_left_out_and_a_hyphen_ends_its_line():
    chars = _chars(("Schwei", 0, 100, 0))
    chars.append(chars[-1]._replace(text="-", bbox=(30, 92, 33, 102),
                                    origin=(30, 100), hyphen=True))
    chars.append(engine.Char(99, "\r", None, None, "", 0.0, 0, 0, 0.0, -1,
                             True, False))
    chars += _chars(("ßen", 0, 112, 1))
    assert _flow(chars) == [["Schwei-", "ßen"]]


def _report(cv) -> None:
    cv.setFont("Helvetica-Bold", 16)
    cv.drawString(72, 780, "3 Ergebnisse")
    cv.setFont("Helvetica", 10)
    y = 750
    for line in ("Die Zugfestigkeit der Probe 3 lag bei 512 MPa,",
                 "die Bruchdehnung bei 21 %. Das Gefüge ist",
                 "ferritisch-perlitisch."):
        cv.drawString(72, y, line)
        y -= 12
    cv.drawString(320, 750, "Rechte Spalte mit einem Satz")
    cv.drawString(320, 738, "über zwei Zeilen.")
    cv.drawString(72, 680, "Bild 4: Schliffbild der Naht")
    cv.drawString(500, 40, "Seite 7")


#: What PyMuPDF 1.28.2 answered for `_report` (`get_text("dict")`, ligatures
#: apart), recorded 2026-12-16 when it left the repository: the lines of each
#: block and their boxes.
MUPDF_BLOCKS = [
    [("3 Ergebnisse", (72.0, 44.77, 171.6, 66.8))],
    [("Die Zugfestigkeit der Probe 3 lag bei 512 MPa,", (72.0, 81.14, 279.32, 94.88)),
     ("die Bruchdehnung bei 21 %. Das Gefüge ist", (72.0, 93.14, 266.55, 106.88)),
     ("ferritisch-perlitisch.", (72.0, 105.14, 155.34, 118.88))],
    [("Rechte Spalte mit einem Satz", (320.0, 81.14, 451.72, 94.88)),
     ("über zwei Zeilen.", (320.0, 93.14, 395.58, 106.88))],
    [("Bild 4: Schliffbild der Naht", (72.0, 151.14, 186.49, 164.88))],
    [("Seite 7", (500.0, 791.14, 531.13, 804.88))],
]


def test_the_blocks_are_the_ones_mupdf_found():
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(595.28, 841.89))
    _report(cv)
    cv.showPage()
    cv.save()
    with engine.open(out.getvalue()) as doc:
        ours = textlayout.as_dict(textlayout.read(doc.page(0)), doc.page(0),
                                  images=False)["blocks"]
    ours = [[("".join(s["text"] for s in line["spans"]), line["bbox"])
             for line in block["lines"]] for block in ours]
    assert [[t for t, _ in b] for b in ours] == [[t for t, _ in b]
                                                for b in MUPDF_BLOCKS]
    for block, other in zip(ours, MUPDF_BLOCKS):
        for (_, box), (_, theirs_box) in zip(block, other):
            # Across as MuPDF; up and down within what the two make of
            # Helvetica's ascent and descent (`test_the_pdf_engine`).
            assert box[::2] == pytest.approx(theirs_box[::2], abs=0.75)
            assert box[1::2] == pytest.approx(theirs_box[1::2], abs=2.0)
