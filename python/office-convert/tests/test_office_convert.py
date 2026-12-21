"""The converter: what it admits, and — where LibreOffice is installed — that a
Word, PowerPoint or Excel 97–2003 file comes out as the OOXML package the
plugin reads.

LibreOffice is not in the development environment by default; set
`MPA_CONVERT_SOFFICE` to a `soffice` to run the conversions here. The image
runs them in its own build (`deploy/Dockerfile.office-convert`).
"""
from __future__ import annotations

import io
import struct
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import mpa_office_convert as convert
from mpa_plugin_sdk.helpers import Refused

needs_soffice = pytest.mark.skipif(convert.soffice() is None,
                                   reason="LibreOffice (soffice) is not installed")


def _docx() -> bytes:
    from docx import Document

    doc = Document()
    doc.add_heading("1 Auftrag", level=1)
    doc.add_paragraph("Zu prüfen waren drei Stumpfnähte an 1.4301.")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _pptx() -> bytes:
    from pptx import Presentation

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "Zugversuch"
    slide.placeholders[1].text = "Drei Stumpfnähte an 1.4301"
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


def _xlsx() -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    book.active.title = "Zugversuche"
    book.active.append(["Probe", "Rm"])
    book.active.append(["Stumpfnähte 1", 512])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


#: What each old format is written from, and as.
_WRITTEN = {"doc": (_docx, "doc:MS Word 97"),
            "ppt": (_pptx, "ppt:MS PowerPoint 97"),
            "xls": (_xlsx, "xls:MS Excel 97")}


def _old(tmp_path: Path, suffix: str = "doc") -> bytes:
    """A real 97–2003 file, written by the same LibreOffice."""
    from mpa_plugin_sdk.helpers import isolated

    write, target = _WRITTEN[suffix]
    source = tmp_path / f"report.{suffix}x"
    source.write_bytes(write())
    ran = isolated([convert.soffice(), "--headless", "--norestore",
                    f"-env:UserInstallation={(tmp_path / 'p').as_uri()}",
                    "--convert-to", target, "--outdir", str(tmp_path),
                    str(source)], cwd=tmp_path, timeout=120,
                   env=convert.passed_env())
    made = tmp_path / f"report.{suffix}"
    assert made.is_file(), ran.stderr
    return made.read_bytes()


def _compound(stream: str) -> bytes:
    """A compound file whose root storage holds one empty stream: one
    allocation sector, one directory sector ([MS-CFB]; the plugin's tests
    build larger ones, `office_fixtures.compound_file`)."""
    end, free, none = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFF
    header = (convert.CFB_MAGIC + b"\0" * 16
              + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\0" * 6
              + struct.pack("<IIIIIIIII", 0, 1, 1, 0, 4096, end, 0, end, 0)
              + struct.pack("<109I", 0, *[free] * 108))
    fat = struct.pack("<128I", 0xFFFFFFFD, end, *[free] * 126)

    def entry(name: str, kind: int, child: int) -> bytes:
        raw = name.encode("utf-16-le") + b"\0\0"
        return (raw.ljust(64, b"\0") + struct.pack("<HBB", len(raw), kind, 1)
                + struct.pack("<III", none, none, child) + b"\0" * 36
                + struct.pack("<IQ", end, 0))

    return header + fat + (entry("Root Entry", 5, 1)
                           + entry(stream, 2, none)).ljust(512, b"\0")


def test_the_converter_reads_compound_files_as_the_plugin_does():
    """One reader for both, deployed apart: the SDK's `compound`."""
    import mpa_office_plugin.legacy as plugins_side

    assert convert.compound is plugins_side.compound


def test_a_stream_name_in_the_text_is_not_admitted():
    """Only the directory counts: a Word file that mentions a workbook, or
    embeds one, is not converted as a workbook."""
    mentions = _compound("WordDocument") + "Workbook".encode("utf-16-le") * 4
    assert not convert.EXCEL.holds(mentions)
    assert convert.WORD.holds(mentions)


def test_only_a_word97_file_is_admitted():
    with pytest.raises(Refused, match="not a Word 97"):
        convert.convert(_docx())
    with pytest.raises(Refused, match="not a Word 97"):
        convert.convert(b"%PDF-1.7 not a word file")
    # A compound file that holds a workbook, not a document.
    with pytest.raises(Refused, match="not a Word 97"):
        convert.convert(_compound("Workbook"))


def test_each_operation_admits_only_its_own_format():
    """Three converters, not one door: a workbook is not converted as a
    presentation, and nothing is converted as what it is not."""
    assert set(convert.OPERATIONS) == {"doc-to-docx", "ppt-to-pptx", "xls-to-xlsx"}
    with pytest.raises(Refused, match="not a PowerPoint 97"):
        convert.convert(_compound("Workbook"), convert.POWERPOINT)
    with pytest.raises(Refused, match="not a PowerPoint 97"):
        convert.convert(_pptx(), convert.POWERPOINT)
    with pytest.raises(Refused, match="not an Excel 97"):
        convert.convert(_compound("PowerPoint Document"), convert.EXCEL)
    with pytest.raises(Refused, match="not an Excel 97"):
        convert.convert(_xlsx(), convert.EXCEL)
    # Excel 5 and 95 call the stream `Book`.
    assert convert.EXCEL.holds(_compound("Book"))
    assert convert.POWERPOINT.holds(_compound("PowerPoint Document"))


def test_a_refusal_is_a_422_at_the_door():
    client = TestClient(convert.app)
    answer = client.post("/doc-to-docx", content=b"plain text")
    assert answer.status_code == 422
    assert "not a Word 97" in answer.json()["detail"]
    answer = client.post("/xls-to-xlsx", content=_compound("WordDocument"))
    assert answer.status_code == 422
    assert "not an Excel 97" in answer.json()["detail"]


def test_the_profile_runs_no_macro_and_fetches_no_link():
    assert "<value>true</value>" in convert.PROFILE.split("DisableMacrosExecution")[1]
    assert "Writer/Content/Update" in convert.PROFILE
    assert "Calc/Content/Update" in convert.PROFILE


@needs_soffice
def test_a_word97_file_comes_out_as_a_docx(tmp_path):
    out, media_type = convert.convert(_old(tmp_path))
    assert media_type == convert.DOCX
    with zipfile.ZipFile(io.BytesIO(out)) as archive:
        body = archive.read("word/document.xml").decode("utf-8")
    assert "Stumpfnähte" in body


@needs_soffice
def test_a_damaged_word97_file_is_refused_not_a_crash(tmp_path):
    damaged = _old(tmp_path)[:2048]
    with pytest.raises(Refused):
        convert.convert(damaged)


@needs_soffice
def test_a_powerpoint97_file_comes_out_as_a_pptx(tmp_path):
    out, media_type = convert.convert(_old(tmp_path, "ppt"), convert.POWERPOINT)
    assert media_type == convert.PPTX
    with zipfile.ZipFile(io.BytesIO(out)) as archive:
        slides = [n for n in archive.namelist()
                  if n.startswith("ppt/slides/slide") and n.endswith(".xml")]
        body = archive.read(slides[0]).decode("utf-8")
    assert "Stumpfnähte" in body


@needs_soffice
def test_an_excel97_file_comes_out_as_an_xlsx(tmp_path):
    out, media_type = convert.convert(_old(tmp_path, "xls"), convert.EXCEL)
    assert media_type == convert.XLSX
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(out), read_only=True, data_only=True)
    assert book.sheetnames == ["Zugversuche"]
    rows = list(book["Zugversuche"].iter_rows(values_only=True))
    assert rows[1] == ("Stumpfnähte 1", 512)
