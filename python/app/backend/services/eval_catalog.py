"""Question-catalog parsing for the comparison lab.

One entry point, `parse_catalog(filename, data)`: turns an uploaded file into
`(questions, warnings)`, where each question is `{"question", "ground_truth",
"notes"}`. Five formats, chosen by extension:

  CSV/XLSX  header row names the columns (question and, optionally, the
            expected answer). Header-less single-column files count every
            line as a question; header-less multi-column files are refused —
            guessing which column holds the questions would grade the wrong
            text all night.
  JSON      a list of strings, a list of objects, or {"fragen"/"questions": …}.
  TXT       one question per non-empty line, `#` lines are comments.
  MD        list items are questions; an indented follow-up line starting
            with "Soll:"/"Antwort:" is the expected answer.

Errors raise CatalogError with an i18n key (the route localizes); warnings
come back as (key, kwargs) pairs the same way — both languages must exist.
"""
from __future__ import annotations

import csv
import io
import json
import re

MAX_QUESTIONS = 500
MIN_QUESTION_CHARS = 5

# Column headers that mean "the question" / "the expected answer", compared
# case-insensitively with whitespace, dashes and underscores collapsed.
QUESTION_HEADERS = {"frage", "fragen", "question", "questions", "prompt"}
GROUND_TRUTH_HEADERS = {"soll", "sollantwort", "musterantwort",
                        "groundtruth", "erwarteteantwort", "expected",
                        "expectedanswer", "answer", "antwort", "gt"}


class CatalogError(ValueError):
    """A parse refusal, carrying an i18n key + kwargs for the route to
    localize (backend.i18n.t)."""

    def __init__(self, key: str, **kwargs):
        super().__init__(key)
        self.key = key
        self.kwargs = kwargs


def _norm_header(value) -> str:
    return re.sub(r"[\s\-_]+", "", str(value or "").strip().lower())


def _clean(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _finalize(rows: list[dict]) -> tuple[list[dict], list[tuple[str, dict]]]:
    """Shared tail of every format: drop the too-short, flag duplicates, cap
    the count. Duplicates stay in (a catalog may repeat a question on
    purpose), but the upload response says so."""
    questions, warnings = [], []
    skipped = 0
    seen: set[str] = set()
    duplicates = 0
    for row in rows:
        q = _clean(row.get("question"))
        if len(q) < MIN_QUESTION_CHARS:
            if q or row.get("ground_truth"):
                skipped += 1
            continue
        key = q.casefold()
        if key in seen:
            duplicates += 1
        seen.add(key)
        gt = _clean(row.get("ground_truth"))
        entry = {"question": q, "ground_truth": gt or None}
        if row.get("notes"):
            entry["notes"] = row["notes"]
        questions.append(entry)
    if skipped:
        warnings.append(("eval.warn.short_skipped", {"n": skipped}))
    if duplicates:
        warnings.append(("eval.warn.duplicates", {"n": duplicates}))
    if not questions:
        raise CatalogError("err.eval.catalog_empty")
    if len(questions) > MAX_QUESTIONS:
        raise CatalogError("err.eval.catalog_too_many", max=MAX_QUESTIONS)
    return questions, warnings


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _map_columns(header: list) -> tuple[int | None, int | None]:
    q_col = gt_col = None
    for idx, cell in enumerate(header):
        name = _norm_header(cell)
        if q_col is None and name in QUESTION_HEADERS:
            q_col = idx
        elif gt_col is None and name in GROUND_TRUTH_HEADERS:
            gt_col = idx
    return q_col, gt_col


def _rows_from_table(table: list[list]) -> list[dict]:
    table = [row for row in table
             if any(_clean(cell) for cell in row)]
    if not table:
        raise CatalogError("err.eval.catalog_empty")
    q_col, gt_col = _map_columns(table[0])
    if q_col is None:
        width = max(len(row) for row in table)
        if width == 1:
            return [{"question": row[0]} for row in table]
        raise CatalogError("err.eval.catalog_header")
    rows = []
    for row in table[1:]:
        cell = row[q_col] if q_col < len(row) else ""
        gt = row[gt_col] if gt_col is not None and gt_col < len(row) else None
        extras = {str(table[0][i]): _clean(row[i])
                  for i in range(len(row))
                  if i not in (q_col, gt_col) and _clean(row[i])}
        rows.append({"question": cell, "ground_truth": gt,
                     "notes": extras or None})
    return rows


def _parse_csv(data: bytes) -> list[dict]:
    text = _decode(data)
    sample = text[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t")
    except csv.Error:
        # A single-column file has no delimiter to sniff — semicolon is the
        # German Excel default and harmless for one column.
        dialect = csv.excel
        dialect.delimiter = ";" if ";" in sample else ","
    reader = csv.reader(io.StringIO(text), dialect)
    return _rows_from_table([list(row) for row in reader])


def _parse_xlsx(data: bytes) -> list[dict]:
    from openpyxl import load_workbook   # lazy — only XLSX uploads need it
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        sheet = wb.worksheets[0]
        table = [["" if c is None else c for c in row]
                 for row in sheet.iter_rows(values_only=True)]
    finally:
        wb.close()
    return _rows_from_table(table)


def _parse_json(data: bytes) -> list[dict]:
    try:
        payload = json.loads(_decode(data))
    except ValueError:
        raise CatalogError("err.eval.catalog_json")
    if isinstance(payload, dict):
        for key in ("fragen", "questions"):
            if isinstance(payload.get(key), list):
                payload = payload[key]
                break
        else:
            raise CatalogError("err.eval.catalog_json")
    if not isinstance(payload, list):
        raise CatalogError("err.eval.catalog_json")
    rows = []
    for entry in payload:
        if isinstance(entry, str):
            rows.append({"question": entry})
        elif isinstance(entry, dict):
            q = next((entry[k] for k in ("frage", "question", "prompt")
                      if entry.get(k)), None)
            gt = next((entry[k] for k in ("soll", "soll_antwort",
                                          "ground_truth", "musterantwort",
                                          "expected", "antwort", "answer")
                       if entry.get(k)), None)
            extras = {k: v for k, v in entry.items()
                      if k not in ("frage", "question", "prompt", "soll",
                                   "soll_antwort", "ground_truth",
                                   "musterantwort", "expected", "antwort",
                                   "answer") and v not in (None, "")}
            rows.append({"question": q, "ground_truth": gt,
                         "notes": extras or None})
    return rows


def _parse_txt(data: bytes) -> list[dict]:
    rows = []
    for line in _decode(data).splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        rows.append({"question": line})
    return rows


_MD_ITEM = re.compile(r"^\s{0,3}(?:[-*+]|\d+[.)])\s+(.*)$")
_MD_GT = re.compile(r"^\s+(?:Soll|Antwort|Ground[ -]?Truth|Expected)\s*:\s*(.*)$",
                    re.IGNORECASE)


def _parse_md(data: bytes) -> list[dict]:
    rows: list[dict] = []
    for line in _decode(data).splitlines():
        m = _MD_ITEM.match(line)
        if m:
            rows.append({"question": m.group(1)})
            continue
        g = _MD_GT.match(line)
        if g and rows:
            prev = rows[-1].get("ground_truth")
            rows[-1]["ground_truth"] = \
                (prev + " " + g.group(1)) if prev else g.group(1)
    return rows


_PARSERS = {"csv": _parse_csv, "xlsx": _parse_xlsx, "json": _parse_json,
            "txt": _parse_txt, "md": _parse_md, "markdown": _parse_md}


def parse_catalog(filename: str,
                  data: bytes) -> tuple[list[dict], list[tuple[str, dict]]]:
    ext = (filename.rsplit(".", 1)[-1] if "." in filename else "").lower()
    parser = _PARSERS.get(ext)
    if parser is None:
        raise CatalogError("err.eval.catalog_format", ext=ext or "?")
    return _finalize(parser(data))
