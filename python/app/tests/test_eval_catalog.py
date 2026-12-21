"""Catalog parsing: what an uploaded question file must and must not become.

The parser is the gate between "a colleague saved something from Excel" and a
night of GPU work — a silently misread column would grade the wrong text for
hours. Hence: recognized headers, refusal on ambiguous shapes, and warnings
that say what was skipped instead of dropping it silently.
"""
from __future__ import annotations

import io
import json

import pytest

from backend.services.eval_catalog import CatalogError, parse_catalog


def test_csv_with_headers_maps_question_and_ground_truth():
    data = ("Frage;Soll-Antwort;Kommentar\n"
            "Welche Berichte zu Reibschweißen gibt es?;Bericht 9012345;alt\n"
            "Was steht im Bericht zu 1.4301?;;\n").encode("utf-8")
    questions, warnings = parse_catalog("fragen.csv", data)
    assert len(questions) == 2
    assert questions[0]["ground_truth"] == "Bericht 9012345"
    assert questions[0]["notes"] == {"Kommentar": "alt"}
    assert questions[1]["ground_truth"] is None
    assert warnings == []


def test_csv_single_column_without_header_is_one_question_per_line():
    data = "Wie wurde die Schweißnaht geprüft?\nWelche Normen gelten?\n" \
        .encode("utf-8")
    questions, _ = parse_catalog("fragen.csv", data)
    assert [q["question"] for q in questions] == [
        "Wie wurde die Schweißnaht geprüft?", "Welche Normen gelten?"]


def test_csv_multi_column_without_recognized_header_is_refused():
    data = "Spalte1;Spalte2\nText A;Text B\n".encode("utf-8")
    with pytest.raises(CatalogError) as exc:
        parse_catalog("fragen.csv", data)
    assert exc.value.key == "err.eval.catalog_header"


def test_csv_umlauts_survive_cp1252():
    data = "Frage\nWie prüft man Schweißnähte?\n".encode("cp1252")
    questions, _ = parse_catalog("fragen.csv", data)
    assert questions[0]["question"] == "Wie prüft man Schweißnähte?"


def test_xlsx_first_sheet_with_headers():
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Question", "Expected"])
    ws.append(["Which friction-welding reports exist?", "Report 9012345"])
    buf = io.BytesIO()
    wb.save(buf)
    questions, _ = parse_catalog("fragen.xlsx", buf.getvalue())
    assert questions == [{"question": "Which friction-welding reports exist?",
                          "ground_truth": "Report 9012345"}]


def test_json_accepts_strings_and_objects():
    payload = ["Wie ist die Zugfestigkeit dokumentiert?",
               {"frage": "Welche Berichte zu Kupfer?", "soll": "9034567"}]
    questions, _ = parse_catalog("fragen.json",
                                 json.dumps(payload).encode("utf-8"))
    assert questions[0]["ground_truth"] is None
    assert questions[1]["ground_truth"] == "9034567"


def test_json_wrong_shape_is_refused():
    with pytest.raises(CatalogError) as exc:
        parse_catalog("fragen.json", b'{"foo": 1}')
    assert exc.value.key == "err.eval.catalog_json"


def test_txt_lines_and_comments():
    data = "# Katalog Reibschweißen\nWelche Verfahren wurden geprüft?\n\n" \
        .encode("utf-8")
    questions, _ = parse_catalog("fragen.txt", data)
    assert [q["question"] for q in questions] == \
        ["Welche Verfahren wurden geprüft?"]


def test_md_list_items_with_soll_lines():
    data = ("# Fragen\n"
            "1. Welche Berichte zu 1.4301 gibt es?\n"
            "   Soll: Mindestens der Bericht 9012345.\n"
            "- Wie lief die Härteprüfung?\n").encode("utf-8")
    questions, _ = parse_catalog("fragen.md", data)
    assert questions[0]["ground_truth"] == "Mindestens der Bericht 9012345."
    assert questions[1]["ground_truth"] is None


def test_warnings_name_skipped_and_duplicate_rows():
    data = ("Frage\nabc\nWelche Berichte zu Kupfer gibt es?\n"
            "Welche Berichte zu Kupfer gibt es?\n").encode("utf-8")
    questions, warnings = parse_catalog("fragen.csv", data)
    assert len(questions) == 2   # the duplicate stays, the short line goes
    keys = {key for key, _ in warnings}
    assert keys == {"eval.warn.short_skipped", "eval.warn.duplicates"}


def test_empty_and_unknown_formats_are_refused():
    with pytest.raises(CatalogError) as exc:
        parse_catalog("fragen.txt", b"\n\n")
    assert exc.value.key == "err.eval.catalog_empty"
    with pytest.raises(CatalogError) as exc:
        parse_catalog("fragen.docx", b"x")
    assert exc.value.key == "err.eval.catalog_format"


def test_question_cap_is_enforced():
    lines = "\n".join(f"Frage Nummer {i} zu Werkstoffen?"
                      for i in range(501))
    with pytest.raises(CatalogError) as exc:
        parse_catalog("fragen.txt", lines.encode("utf-8"))
    assert exc.value.key == "err.eval.catalog_too_many"
