"""A presentation, divided into slides — and what a slide's text is."""
from __future__ import annotations

from office_fixtures import deck_pptx, draw, png, run


def _slides(data: bytes, **params):
    result = run("slides", data, **params)
    assert result.outcome == "out", result
    return result.items


def test_every_slide_is_a_part_even_one_without_text():
    """The last slide holds only a picture. It is still where that picture
    is, and the figure needs a part to hang off."""
    items = _slides(deck_pptx(picture=png()))
    assert [i.locator for i in items] == [{"slide_no": n} for n in range(1, 6)]
    assert items[-1].text == ""


def test_the_title_leads_and_names_the_slide():
    items = _slides(deck_pptx())
    assert items[1].label == "Befund"
    assert items[1].text.startswith("# Befund\n")
    assert "Bindefehler in Probe 3\nPorosität unauffällig" in items[1].text


def test_a_table_and_a_chart_are_read_as_tables():
    items = _slides(deck_pptx())
    assert "| P2 | 612 |" in items[2].text
    # The numbers behind the chart, so it is findable by its values.
    assert "| HV10 | 182 | 215.5 | 240 |" in items[3].text
    assert "| GW | WEZ | SG |" in items[3].text


def test_the_speaker_notes_come_after_a_rule():
    items = _slides(deck_pptx(notes="Rückfrage an den Kunden"))
    assert items[1].text.endswith("---\nRückfrage an den Kunden")
    quiet = _slides(deck_pptx(notes="Rückfrage an den Kunden"), notes=False)
    assert "Rückfrage" not in quiet[1].text


def test_a_hidden_slide_says_so():
    items = _slides(deck_pptx(hidden_last=True))
    assert items[-1].meta.get("hidden") is True
    assert "hidden" not in items[0].meta


def test_a_picture_is_a_figure_with_the_alt_text_a_person_wrote():
    data = deck_pptx(picture=png())
    result = run("slide_figures", data,
                 {"type": "office/slide", "locator": {"slide_no": 5}})
    [figure] = result.items
    assert figure.locator == {"slide_no": 5, "media": "ppt/media/image1.png"}
    # Office's own "automatically generated" suffix is not the document's.
    assert figure.label == "Schliffbild der Naht."
    assert figure.meta["kind"] == "figure"


def test_a_slide_without_pictures_leaves_by_empty():
    result = run("slide_figures", deck_pptx(picture=png()),
                 {"type": "office/slide", "locator": {"slide_no": 2}})
    assert result.outcome == "empty"


def test_a_figure_is_drawn_from_the_part_its_locator_names():
    data = deck_pptx(picture=png(640, 480))
    media = draw("slide_figure", data,
                 {"slide_no": 5, "media": "ppt/media/image1.png"}, max_px=200)
    assert media.media_type == "image/png"
    assert media.data.startswith(b"\x89PNG")
    from PIL import Image
    import io
    assert max(Image.open(io.BytesIO(media.data)).size) == 200


def test_a_locator_cannot_name_a_part_that_is_not_in_the_file():
    import pytest

    with pytest.raises(LookupError):
        draw("slide_figure", deck_pptx(picture=png()),
             {"slide_no": 5, "media": "../../etc/passwd"})
