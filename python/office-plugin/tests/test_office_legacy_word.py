"""The two other Word formats: `.docm` as the `.docx` it is, `.doc` as the
`.docx` the converter makes of it.

The converter itself is the `convert` helper's (`mpa_office_convert`, tested
there against LibreOffice). Here it is replaced by a function that answers
with a known package, because what is under test is the plugin's side: which
bytes go where, which step records the conversion, and which failure belongs
to whom.
"""
from __future__ import annotations

import pytest
from office_fixtures import WORD97, docm, draw, png, report_docx, run

from mpa_office_plugin import legacy
from mpa_plugin_sdk.helpers import HelperRefused, HelperUnavailable


def _texts(result):
    return [m.text for m in result.items]


def test_a_macro_enabled_document_divides_like_its_docx():
    plain = report_docx(picture=png())
    with_macros = run("sections", docm(plain))
    assert with_macros.outcome == "out"
    assert _texts(with_macros) == _texts(run("sections", plain))
    # Nothing was converted, so nothing is recorded.
    assert with_macros.rendition is None


@pytest.fixture
def converter(monkeypatch):
    """A converter that answers every Word 97 file with the test report."""
    asked: list[bytes] = []
    converted = report_docx(picture=png())

    def call(name, op, data, **_):
        assert (name, op) == (legacy.HELPER, legacy.WORD.op)
        asked.append(data)
        return converted

    monkeypatch.setenv("MPA_HELPER_CONVERT", "http://convert.invalid")
    monkeypatch.setattr(legacy, "call", call)
    return asked


def test_a_word97_file_is_divided_as_its_conversion(converter):
    result = run("sections", WORD97)
    assert result.outcome == "out"
    assert converter == [WORD97]
    assert _texts(result) == _texts(run("sections", report_docx(picture=png())))
    assert result.detail.get("converted") is True


def test_the_dividing_step_records_the_conversion(converter):
    result = run("sections", WORD97)
    assert result.rendition is not None
    assert result.rendition.kind == legacy.WORD.rendition
    assert result.rendition.media_type == legacy.DOCX


def test_the_figures_of_a_word97_file_are_found_in_its_conversion(converter):
    sections = run("sections", WORD97)
    with_picture = next(m for m in sections.items
                        if "Ergebnisse" in (m.label or ""))
    figures = run("section_figures", WORD97, item={
        "type": "office/section", "locator": with_picture.locator,
        "meta": with_picture.meta}, min_px=100)
    assert figures.outcome == "out"
    part = figures.items[0].locator["media"]
    # Drawn from the converted package, by the same address.
    png_bytes = draw("section_figure", WORD97, {"section_no": 2, "media": part})
    assert png_bytes.data[:8] == b"\x89PNG\r\n\x1a\n"


def test_a_file_the_converter_refuses_is_the_items_error(monkeypatch):
    monkeypatch.setenv("MPA_HELPER_CONVERT", "http://convert.invalid")

    def refuse(*args, **kwargs):
        raise HelperRefused("LibreOffice could not read the document")

    monkeypatch.setattr(legacy, "call", refuse)
    result = run("sections", WORD97)
    assert result.outcome == "error"
    assert "could not read" in result.error


def test_a_converter_away_holds_the_slice(monkeypatch):
    monkeypatch.setenv("MPA_HELPER_CONVERT", "http://convert.invalid")

    def away(*args, **kwargs):
        raise HelperUnavailable("helper 'convert' is not reachable")

    monkeypatch.setattr(legacy, "call", away)
    with pytest.raises(HelperUnavailable):
        run("sections", WORD97)


def test_a_deployment_without_a_converter_fails_the_doc_and_nothing_else(monkeypatch):
    """No converter configured is not a converter restarting: holding the
    slice would hold every .docx in it for a helper that is not coming."""
    monkeypatch.delenv("MPA_HELPER_CONVERT", raising=False)
    result = run("sections", WORD97)
    assert result.outcome == "error" and "MPA_HELPER_CONVERT" in result.error
    assert run("sections", report_docx()).outcome == "out"


def test_readiness_says_whether_a_doc_can_be_read(monkeypatch):
    from mpa_office_plugin import _ready

    monkeypatch.delenv("MPA_HELPER_CONVERT", raising=False)
    found = {c.id: c for c in _ready()}
    assert found["docx"].ok and not found["doc"].ok
    assert "MPA_HELPER_CONVERT" in found["doc"].detail


def _made_for_the_reader(data: bytes):
    """The rendition the reader has made on request, called as the SDK does."""
    from office_fixtures import FakeStep

    from mpa_office_plugin import plugin

    entry = plugin._made[legacy.WORD.rendition]
    return entry["handler"](FakeStep(data), {
        "id": 1, "type": "mpa/file", "content_url": "/api/content/1?version=1"})


def test_the_reader_has_a_word97_file_converted_on_request(converter):
    """Before any run has read it: the browser's own reader refused it, and
    the reader asks for the conversion instead of saying it has to wait."""
    from mpa_office_plugin import plugin

    declared = plugin.manifest()["presentation"]["renditions"]
    assert {"kind": "docx", "media_type": legacy.DOCX,
            "of": ["application/msword"]} in declared
    made = _made_for_the_reader(WORD97)
    assert converter == [WORD97]
    assert made.media_type == legacy.DOCX
    assert made.data == report_docx(picture=png())


def test_a_doc_that_is_a_docx_comes_back_as_itself(converter):
    plain = report_docx()
    assert _made_for_the_reader(plain).data == plain
    assert converter == []


def test_a_file_the_converter_refuses_is_refused_to_the_reader(monkeypatch):
    monkeypatch.setenv("MPA_HELPER_CONVERT", "http://convert.invalid")

    def refuse(*args, **kwargs):
        raise HelperRefused("LibreOffice could not read the document")

    monkeypatch.setattr(legacy, "call", refuse)
    with pytest.raises(HelperRefused):
        _made_for_the_reader(WORD97)


def test_without_a_converter_nothing_is_made_here(monkeypatch):
    """`NoConverter` is a `LookupError`: "not made here", and the host serves
    the file, as for any rendition it does not have."""
    monkeypatch.delenv("MPA_HELPER_CONVERT", raising=False)
    with pytest.raises(legacy.NoConverter):
        _made_for_the_reader(WORD97)
