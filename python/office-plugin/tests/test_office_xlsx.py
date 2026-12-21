"""A workbook, divided into sheets — and what a sheet's text is."""
from __future__ import annotations

from office_fixtures import run, workbook_xlsx


def _sheets(data: bytes, **params):
    result = run("sheets", data, **params)
    assert result.outcome == "out", result
    return result


def test_a_sheet_with_anything_in_it_is_a_part():
    """The empty sheet is not a place anything can be found in."""
    result = _sheets(workbook_xlsx())
    assert [i.locator for i in result.items] == [
        {"sheet_no": 1, "sheet": "Zugversuche"},
        {"sheet_no": 3, "sheet": "Werkstoffe"}]
    assert result.detail["sheets"] == 3
    assert [i.label for i in result.items] == ["Zugversuche", "Werkstoffe"]


def test_a_row_reads_as_a_row_of_values():
    [results, _] = _sheets(workbook_xlsx()).items
    lines = results.text.split("\n")
    assert lines[0] == "## Zugversuche"
    assert lines[1] == "Probe | Rm in MPa | A in % | Datum | bestanden"
    # Whole numbers without a decimal point, a date without a midnight.
    assert lines[2] == "P1 | 600 | 31.25 | 2026-09-01 | TRUE"


def test_a_long_sheet_is_cut_and_says_so():
    [results, _] = _sheets(workbook_xlsx(rows=50), max_rows=10).items
    assert results.meta["truncated"] is True
    assert results.meta["rows"] == 10
    assert len(results.text.split("\n")) == 11


def test_a_hidden_sheet_is_read_and_marked():
    [_, lookup] = _sheets(workbook_xlsx(hidden=True)).items
    assert lookup.meta["hidden"] is True
    assert "1.4301 | X5CrNi18-10" in lookup.text


def test_a_workbook_with_nothing_in_it_leaves_by_empty():
    import io

    from openpyxl import Workbook

    out = io.BytesIO()
    Workbook().save(out)
    assert run("sheets", out.getvalue()).outcome == "empty"
