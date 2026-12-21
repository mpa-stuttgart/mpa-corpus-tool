"""A `.ppt` as the `.pptx` and an `.xls` as the `.xlsx` the converter makes of
them — the way a `.doc` is read as its `.docx` (`test_office_legacy_word.py`).

The converter is replaced by a function that answers with a known package, as
there: under test is which bytes go where, which step records the conversion,
and which failure belongs to whom.
"""
from __future__ import annotations

import pytest
from office_fixtures import (PPT97, WORD97, XLS97, FakeStep, compound_file,
                             deck_pptx, draw, png, run, workbook_xlsx)

from mpa_office_plugin import PPT, XLS, legacy, plugin
from mpa_plugin_sdk.helpers import HelperRefused, HelperUnavailable


def _texts(result):
    return [m.text for m in result.items]


@pytest.fixture
def converter(monkeypatch):
    """A converter that answers each old format with its test package, and
    remembers which operation it was asked for."""
    asked: list[str] = []
    packages = {legacy.POWERPOINT.op: deck_pptx(picture=png()),
                legacy.EXCEL.op: workbook_xlsx()}

    def call(name, op, data, **_):
        assert name == legacy.HELPER
        asked.append(op)
        return packages[op]

    monkeypatch.setenv("MPA_HELPER_CONVERT", "http://convert.invalid")
    monkeypatch.setattr(legacy, "call", call)
    return asked


def test_a_powerpoint97_file_is_divided_as_its_conversion(converter):
    result = run("slides", PPT97)
    assert result.outcome == "out"
    assert converter == [legacy.POWERPOINT.op]
    assert _texts(result) == _texts(run("slides", deck_pptx(picture=png())))
    assert result.detail.get("converted") is True
    assert result.rendition.kind == "pptx"
    assert result.rendition.media_type == legacy.PPTX


def test_an_excel97_file_is_divided_as_its_conversion(converter):
    result = run("sheets", XLS97)
    assert result.outcome == "out"
    assert converter == [legacy.EXCEL.op]
    assert _texts(result) == _texts(run("sheets", workbook_xlsx()))
    assert result.detail.get("converted") is True
    assert result.rendition.kind == "xlsx"
    assert result.rendition.media_type == legacy.XLSX


def test_a_new_file_is_not_converted(converter):
    assert run("slides", deck_pptx()).rendition is None
    assert run("sheets", workbook_xlsx()).rendition is None
    assert converter == []


def test_each_divider_converts_only_its_own_format(converter):
    """A Word file sent to the slide divider is not a presentation: it goes
    to the reader, which refuses it, and nothing is converted."""
    result = run("slides", WORD97)
    assert result.outcome == "error"
    assert result.error.startswith("an OLE2 compound file, but not a PowerPoint")
    assert converter == []


def test_the_pictures_of_a_powerpoint97_file_are_found_in_its_conversion(converter):
    slides = run("slides", PPT97)
    pictured = next(m for m in slides.items if m.meta.get("pictures"))
    figures = run("slide_figures", PPT97, item={
        "type": "office/slide", "locator": pictured.locator}, min_px=100)
    assert figures.outcome == "out"
    part = figures.items[0].locator["media"]
    shown = draw("slide_figure", PPT97,
                 {"slide_no": pictured.locator["slide_no"], "media": part})
    assert shown.data[:8] == b"\x89PNG\r\n\x1a\n"


def test_a_file_the_converter_refuses_is_the_items_error(monkeypatch):
    monkeypatch.setenv("MPA_HELPER_CONVERT", "http://convert.invalid")

    def refuse(*args, **kwargs):
        raise HelperRefused("LibreOffice could not read the document")

    monkeypatch.setattr(legacy, "call", refuse)
    for kind, data in (("slides", PPT97), ("sheets", XLS97)):
        result = run(kind, data)
        assert result.outcome == "error" and "could not read" in result.error


def test_a_converter_away_holds_the_slice(monkeypatch):
    monkeypatch.setenv("MPA_HELPER_CONVERT", "http://convert.invalid")

    def away(*args, **kwargs):
        raise HelperUnavailable("helper 'convert' is not reachable")

    monkeypatch.setattr(legacy, "call", away)
    for kind, data in (("slides", PPT97), ("sheets", XLS97)):
        with pytest.raises(HelperUnavailable):
            run(kind, data)


def test_a_deployment_without_a_converter_fails_the_old_file_and_nothing_else(
        monkeypatch):
    monkeypatch.delenv("MPA_HELPER_CONVERT", raising=False)
    slides, sheets = run("slides", PPT97), run("sheets", XLS97)
    assert slides.outcome == "error" and "PowerPoint 97" in slides.error
    assert sheets.outcome == "error" and "Excel 97" in sheets.error
    assert run("slides", deck_pptx()).outcome == "out"
    assert run("sheets", workbook_xlsx()).outcome == "out"


def test_readiness_says_whether_old_files_can_be_read(monkeypatch):
    from mpa_office_plugin import _ready

    monkeypatch.delenv("MPA_HELPER_CONVERT", raising=False)
    found = {c.id: c for c in _ready()}
    assert found["pptx"].ok and found["xlsx"].ok
    assert not found["ppt"].ok and not found["xls"].ok


def test_the_reader_has_each_old_format_converted_on_request(converter):
    declared = plugin.manifest()["presentation"]["renditions"]
    assert sorted(declared, key=lambda r: r["kind"]) == [
        {"kind": "docx", "media_type": legacy.DOCX, "of": ["application/msword"]},
        {"kind": "pptx", "media_type": legacy.PPTX, "of": [PPT]},
        {"kind": "xlsx", "media_type": legacy.XLSX, "of": [XLS]},
    ]
    item = {"id": 1, "type": "mpa/file", "content_url": "/api/content/9?version=1"}
    made = plugin._made["pptx"]["handler"](FakeStep(PPT97), item)
    assert made.media_type == legacy.PPTX
    made = plugin._made["xlsx"]["handler"](FakeStep(XLS97), item)
    assert made.media_type == legacy.XLSX
    assert converter == [legacy.POWERPOINT.op, legacy.EXCEL.op]


def test_excel5_and_95_are_recognised_by_their_stream():
    book = compound_file("Book")
    assert legacy.EXCEL.holds(book)
    assert not legacy.POWERPOINT.holds(book)
    assert not legacy.EXCEL.holds(workbook_xlsx())
