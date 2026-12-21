"""A parsed Office file leaves no cyclic garbage behind.

python-docx, python-pptx and openpyxl build a package whose parts point back
at it, so a document dropped after parsing is a reference cycle that still
holds every part of the file. CPython collects a cycle only when its cyclic
collector runs, which is triggered by object counts, not bytes: the installed
plugin climbed to 22 GiB of decks nobody referenced and was OOM-killed
(2026-12-17). Every parser therefore ends with a full collection
(`ooxml.lets_go`), and this holds it there: with the automatic collector off,
a parse leaves nothing for the next collection to find.
"""
from __future__ import annotations

import gc
import io

import pytest
from docx import Document
from openpyxl import Workbook
from pptx import Presentation

from mpa_office_plugin import docx, pptx, xlsx


def _docx() -> bytes:
    document = Document()
    document.add_heading("Zugversuch", 1)
    document.add_paragraph("Probe 1, Probe 2")
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def _xlsx() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    for row in range(50):
        sheet.append([row, "Probe", 1.5])
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def _pptx() -> bytes:
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "Zugfestigkeit"
    out = io.BytesIO()
    presentation.save(out)
    return out.getvalue()


@pytest.fixture()
def no_automatic_collection():
    gc.collect()
    gc.disable()
    try:
        yield
    finally:
        gc.enable()


@pytest.mark.parametrize(("parse", "data"), [
    (docx.parse, _docx), (xlsx.parse, _xlsx), (pptx.parse, _pptx)],
    ids=["docx", "xlsx", "pptx"])
def test_a_parse_leaves_nothing_to_collect(parse, data,
                                           no_automatic_collection):
    raw = data()
    gc.collect()
    parse(raw)
    assert gc.collect() == 0


def test_a_refused_file_leaves_nothing_to_collect(no_automatic_collection):
    from mpa_office_plugin.ooxml import Unreadable

    with pytest.raises(Unreadable):
        pptx.parse(b"PK\x03\x04 not really a deck")
    assert gc.collect() == 0
