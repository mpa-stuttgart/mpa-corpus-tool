"""An Excel workbook, divided into sheets.

A sheet is what a workbook has of its own and what a person cites ("Blatt
Zugversuche"), so it is the part. Its text is the used range as rows, the
cells of a row joined by ` | `, which keeps a row a row for a keyword search
and is short enough to embed — a Markdown table would spend half of every
line on its own punctuation for a grid that has no head row to speak of.

**The values, not the formulas.** A cell reads as what Excel last computed
for it (`data_only`), which is the number a person sees. A workbook saved by a
program that does not compute (a script, a converter) has no stored result,
and those cells read as empty: inventing a value by evaluating the formula
here would be a second spreadsheet engine that disagrees with the first.

**Bounded.** A measurement export with two hundred thousand rows is a sheet of
numbers, not a passage; the text stops at `max_rows` rows or `max_chars`
characters, and the part says that it was cut (`meta.truncated`).

**As its fonts print it.** A cell in the Symbol font holds `s` and shows σ;
the cell's font says so, and a run of a rich string may say so for part of
the cell. openpyxl's read-only mode gives the cell's font but folds a rich
string to its plain text, so the runs in a Symbol or Wingdings font are read
from the shared strings or the inline strings here (`_rich_strings`),
keyed by that plain text.
"""
from __future__ import annotations

import datetime as dt
import io
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree

from mpa_plugin_sdk import glyphs
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from mpa_office_plugin.ooxml import clean, lets_go, refusal

MAX_ROWS = 2000
MAX_CHARS = 30000


@dataclass
class Sheet:
    number: int                     # 1-based, as cited
    name: str
    text: str
    rows: int                       # non-empty rows read
    truncated: bool = False
    hidden: bool = False

    @property
    def chars(self) -> int:
        return len(self.text)


@lets_go
def parse(data: bytes, max_rows: int = MAX_ROWS,
          max_chars: int = MAX_CHARS) -> list[Sheet]:
    max_rows = max(1, int(max_rows or MAX_ROWS))
    max_chars = max(100, int(max_chars or MAX_CHARS))
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True,
                                 data_only=True)
    except (InvalidFileException, zipfile.BadZipFile, KeyError,
            ValueError, OSError) as exc:
        raise refusal("an Excel workbook", exc) from exc
    rich = _rich_strings(data)
    try:
        sheets = []
        for number, sheet in enumerate(workbook.worksheets, start=1):
            lines: list[str] = []
            size = 0
            truncated = False
            rows = 0
            for row in sheet.iter_rows():
                cells = [_value(_shown(c, rich)) for c in row]
                while cells and not cells[-1]:
                    cells.pop()
                if not cells:
                    continue
                if rows >= max_rows or size >= max_chars:
                    truncated = True
                    break
                line = " | ".join(cells)
                lines.append(line)
                size += len(line) + 1
                rows += 1
            text = "\n".join(lines)
            if len(text) > max_chars:
                text = text[:max_chars].rsplit("\n", 1)[0]
                truncated = True
            sheets.append(Sheet(
                number=number, name=sheet.title,
                text=f"## {sheet.title}\n{text}" if text else "",
                rows=rows, truncated=truncated,
                hidden=getattr(sheet, "sheet_state", "visible") != "visible"))
        return sheets
    finally:
        workbook.close()


_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _rich_strings(data: bytes) -> dict[str, list[tuple[str, str | None]]]:
    """The rich strings with a run in a Symbol or Wingdings font, by the
    plain text openpyxl gives for them: their runs as (text, font), a run
    without a font of its own as None (it prints in the cell's). Excel keeps
    them in the shared strings, other writers inline in the sheet (`is`); a
    part is parsed only when it names a run font at all, so a workbook
    without one costs a byte scan."""
    rich: dict[str, list[tuple[str, str | None]]] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for name in archive.namelist():
                low = name.lower()
                if not (low.endswith("sharedstrings.xml") or (
                        "/worksheets/" in low and low.endswith(".xml"))):
                    continue
                if not _names_a_run_font(archive, name):
                    continue
                with archive.open(name) as stream:
                    _rich_of(stream, rich)
    except (zipfile.BadZipFile, ElementTree.ParseError, OSError, KeyError):
        return rich
    return rich


def _names_a_run_font(archive: zipfile.ZipFile, name: str) -> bool:
    tail = b""
    with archive.open(name) as stream:
        while chunk := stream.read(1 << 20):
            if b"rFont" in tail + chunk:
                return True
            tail = chunk[-8:]
    return False


def _rich_of(stream, rich: dict[str, list[tuple[str, str | None]]]) -> None:
    for _, node in ElementTree.iterparse(stream):
        if node.tag not in (f"{_MAIN}si", f"{_MAIN}is"):
            if node.tag in (f"{_MAIN}row",):
                node.clear()
            continue
        runs = []
        for r in node.findall(f"{_MAIN}r"):
            font = r.find(f"{_MAIN}rPr/{_MAIN}rFont")
            runs.append(("".join(t.text or "" for t in r.findall(f"{_MAIN}t")),
                         None if font is None else font.get("val")))
        if any(glyphs.table_of(font) for _, font in runs):
            rich["".join(text for text, _ in runs)] = runs
        node.clear()


def _shown(cell, rich: dict[str, list[tuple[str, str | None]]]):
    """A cell's value, and a text as its fonts print it."""
    value = getattr(cell, "value", None)
    if not isinstance(value, str):
        return value
    font = getattr(getattr(cell, "font", None), "name", None)
    runs = rich.get(value)
    if runs is not None:
        return "".join(glyphs.from_font(text, own or font) for text, own in runs)
    return glyphs.from_font(value, font)


def _value(value) -> str:
    """One cell as a person reads it, in as few characters as that takes."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value))
        return f"{value:.10g}"
    if isinstance(value, dt.datetime):
        if value.time() == dt.time(0, 0):
            return value.date().isoformat()
        return value.isoformat(sep=" ", timespec="minutes")
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    return clean(str(value)).replace("\n", " ").replace("|", "/")
