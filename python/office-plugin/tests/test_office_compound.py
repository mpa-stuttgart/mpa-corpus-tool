"""Which Office 97–2003 format a file is, read from its compound-file
directory (`mpa_plugin_sdk.compound`, 2026-10-28) — and what a file that
is no Office file at all is told.

Until then the format was found by lower-casing the whole file and searching
it for a stream name: a copy of a 400 MB file to find a few bytes, and a Word
file that embeds a workbook, or merely mentions a `Book`, counted as one.
"""
from __future__ import annotations

import pytest
from office_fixtures import (WORD97, FakeStep, compound_file, deck_pptx, run,
                             workbook_xlsx)

from mpa_office_plugin import legacy, plugin
from mpa_plugin_sdk import compound
from mpa_plugin_sdk.helpers import HelperRefused


def test_the_streams_are_those_of_the_root_storage():
    word = compound_file("WordDocument", "1Table",
                         storages={"ObjectPool": ("Workbook", "PowerPoint Document")})
    assert compound.streams(word) == {"worddocument", "1table"}
    assert legacy.WORD.holds(word)
    assert not legacy.EXCEL.holds(word)
    assert not legacy.POWERPOINT.holds(word)


def test_a_stream_name_in_the_text_is_not_a_stream():
    mentions = WORD97 + "Workbook".encode("utf-16-le") * 4
    assert not legacy.EXCEL.holds(mentions)


def test_the_case_of_a_name_does_not_matter():
    """Apache POI bug 47950: a Word file whose stream is `WORDDOCUMENT`."""
    assert legacy.WORD.holds(compound_file("WORDDOCUMENT"))


def test_a_directory_only_the_difat_reaches_is_read():
    """Past 109 sectors of allocation table — about 7 MB at 512-byte
    sectors — the table is found along the DIFAT; a large `.xls` is there."""
    big = compound_file("Workbook", filler=14_500)
    assert len(big) > 7_000_000
    assert compound.streams(big) == {"workbook"}


@pytest.mark.parametrize("damage", [
    lambda data: data[:600],                                   # cut short
    lambda data: data[:30] + b"\x0b\x00" + data[32:],          # sector size
    lambda data: data[:48] + b"\xff\xff\x00\x00" + data[52:],  # directory
    lambda data: b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",          # header only
])
def test_a_damaged_directory_holds_no_streams(damage):
    assert compound.streams(damage(WORD97)) == frozenset()


def test_what_is_no_office_file_is_told_so():
    """Not "not a zip file": the remedy is to save the file again in Office,
    and the finding says so."""
    result = run("sheets", b"%PDF-1.7 a report under an .xls name")
    assert result.outcome == "error"
    assert result.error.startswith(
        "neither an Office Open XML package nor an Excel 97–2003 file")
    assert "save it again" in result.error


def test_a_compound_file_of_another_format_is_told_so():
    result = run("sheets", WORD97)
    assert result.error.startswith("an OLE2 compound file, but not an Excel")


def test_a_file_saved_with_a_password_is_told_so():
    locked = compound_file("EncryptionInfo", "EncryptedPackage")
    result = run("sections", locked)
    assert result.outcome == "error" and "password" in result.error


def test_a_zip_still_goes_to_the_reader():
    """A `.ppt` that is really a `.pptx` under the old name is read as one."""
    assert run("slides", deck_pptx()).outcome == "out"
    assert run("sheets", workbook_xlsx()).outcome == "out"


def test_the_reader_is_refused_what_is_no_office_file():
    entry = plugin._made[legacy.EXCEL.rendition]
    with pytest.raises(HelperRefused, match="neither an Office Open XML"):
        entry["handler"](FakeStep(b"plain text"), {
            "id": 1, "type": "mpa/file", "content_url": "/api/content/1?version=1"})
