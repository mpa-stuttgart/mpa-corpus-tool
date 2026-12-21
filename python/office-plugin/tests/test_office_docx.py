"""A Word document, divided at its headings — and what the parts say."""
from __future__ import annotations

from office_fixtures import png, report_docx, run

from mpa_office_plugin import docx


def _sections(data: bytes, **params):
    result = run("sections", data, **params)
    assert result.outcome == "out", result
    return result.items


def test_a_document_is_divided_at_its_chapters():
    items = _sections(report_docx())
    assert [i.locator for i in items] == [
        {"section_no": 1}, {"section_no": 2}, {"section_no": 3}]
    # The title page is a section: it is where the customer is named.
    assert items[0].label == "Prüfbericht Schweißverbindungen"
    assert "Auftraggeber: Muster GmbH" in items[0].text
    assert [i.label for i in items[1:]] == ["1 Auftrag", "2 Ergebnisse"]


def test_a_heading_with_nothing_under_it_yet_is_not_a_section():
    """"1 Auftrag" is followed at once by "1.1 Anlass": one section that
    starts with both, not an empty one."""
    chapter = _sections(report_docx())[1]
    assert chapter.text.startswith("# 1 Auftrag\n\n## 1.1 Anlass")


def test_a_deeper_heading_stays_inside_its_section():
    chapter = _sections(report_docx())[1]
    assert "### 1.1.1 Einzelheiten" in chapter.text
    assert "Die dritte Ebene bleibt im Abschnitt." in chapter.text


def test_the_split_level_is_a_parameter():
    items = _sections(report_docx(), split_level=3)
    assert "1.1.1 Einzelheiten" in [i.label for i in items]


def test_tables_and_lists_keep_their_shape():
    text = "\n".join(i.text for i in _sections(report_docx()))
    assert "| Probe | Rm in MPa | Bruchlage |" in text
    assert "| P2 | 612 | Grundwerkstoff |" in text
    assert "- Probe 1 mit Sichtprüfung" in text


def test_the_running_head_is_read_once_into_the_first_section():
    items = _sections(report_docx())
    assert "MPA-Bericht Nr. 4711" in items[0].text
    assert not any("MPA-Bericht Nr. 4711" in i.text for i in items[1:])
    off = _sections(report_docx(), furniture=False)
    assert "MPA-Bericht Nr. 4711" not in off[0].text


def test_a_long_chapter_continues_under_its_own_heading():
    items = _sections(report_docx(long_chapter=30), max_chars=2000)
    tail = [i for i in items if i.label == "2 Ergebnisse"]
    assert len(tail) > 2
    assert all(i.text.startswith("# 2 Ergebnisse") for i in tail)
    assert all(len(i.text) < 2000 + 600 for i in tail)
    # Never cut inside the table: it is all in the first part of the chapter.
    assert "| P2 | 612 | Grundwerkstoff |" in tail[0].text


def test_each_section_says_which_blocks_it_spans():
    """What the figure step reads instead of dividing the document again."""
    items = _sections(report_docx())
    spans = [i.meta["blocks"] for i in items]
    assert spans[0][0] == 0
    assert all(a[1] == b[0] for a, b in zip(spans, spans[1:]))


def test_a_figure_comes_with_its_caption_and_number():
    data = report_docx(picture=png(), icon=png(20, 20))
    chapter = _sections(data)[2]
    result = run("section_figures", data,
                 {"type": "office/section", "locator": chapter.locator,
                  "meta": chapter.meta}, min_px=100)
    assert result.outcome == "out"
    [figure] = result.items
    assert figure.locator == {"section_no": 3, "media": "word/media/image1.png"}
    assert figure.label == "Abbildung 3: Bruchfläche Probe 2"
    assert figure.meta["ref_no"] == "3"
    # The 20-pixel icon is not a figure.
    assert result.detail == {"found": 1, "skipped": 1}


def test_a_section_without_pictures_leaves_by_empty():
    data = report_docx(picture=png())
    first = _sections(data)[0]
    result = run("section_figures", data,
                 {"type": "office/section", "locator": first.locator,
                  "meta": first.meta})
    assert result.outcome == "empty"


def test_something_that_is_not_a_word_document_is_refused_by_name():
    result = run("sections", b"%PDF-1.7 not a zip")
    assert result.outcome == "error"
    assert result.error.startswith(
        "neither an Office Open XML package nor a Word 97–2003 file")
    assert "BytesIO" not in result.error


def test_deleted_text_is_not_read():
    """A tracked deletion is still in the file, and it is not what the
    document says."""
    from docx import Document
    from docx.oxml import parse_xml
    import io

    doc = Document()
    p = doc.add_paragraph("Rm beträgt ")
    p._p.append(parse_xml(
        '<w:del xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/'
        '2006/main" w:id="1" w:author="x"><w:r><w:delText>580</w:delText>'
        '</w:r></w:del>'))
    p.add_run("612 MPa")
    out = io.BytesIO()
    doc.save(out)
    [section] = docx.sections(docx.parse(out.getvalue()))
    assert section.text == "Rm beträgt 612 MPa"
