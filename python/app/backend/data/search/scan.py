"""Page hits for the query constructs that scan instead of using the index.

A regular expression of the query language has no index behind it: it runs row
by row over the page text. That scan ALREADY happened — as the
`EXISTS (… pages … REGEXP ?)` gate of `lang._regex_predicate` — and everything
it learned was thrown away but one bit per report. So a regex query listed
reports without a single citation, in a tool whose whole point is the
page-exact citation.

Keeping the finds costs the same scan: the pattern runs once per page either
way (measured over the 11.705 pages / 19 MB of the corpus: 0,14–0,22 s, the
same as the gate). What comes out has the shape of an index hit — page number,
`>>…<<` snippet, score — so the result rows, the yellow marking in the PDF
viewer (`snippet_hits`) and the pagination cursor need no second path.

Two bounds, because the pattern comes from a user: a page stops counting after
`MAX_MATCHES_PER_PAGE` (a pattern that matches everywhere must not turn one
page into thousands of finds), and empty matches are not finds — `/x*/` matches
between every pair of characters and points at nothing.
"""
from __future__ import annotations

import re

from backend.data.search import shared

#: Finds counted per page. Beyond this the ranking is "very many" either way.
MAX_MATCHES_PER_PAGE = 200
#: Characters of context around the first find in the snippet.
SNIPPET_CONTEXT = 90
#: Finds marked inside one snippet — the rest are outside its window anyway.
MAX_MARKS = 20

# The scan reads the same projection the index does (stage 7): one text per
# item, with its address beside it. A regex is the one query construct that can
# reach text no index covers, so it is also the one that would silently stop
# short at report pages while everything else searched a plugin's own kind of
# part as well.
def _select(filters: dict | None = None) -> str:
    return f"""SELECT it.id, it.item_type, it.item_id, it.file_id,
                     it.file_version, it.ordinal, it.locator, it.text,
                     {shared.NAME_SQL} AS filename, d.storage_ref,
                     d.parts AS doc_parts, d.part_type AS doc_part_type
                     {shared.facts_sql(filters)}
              FROM item_text it
              JOIN files d ON d.id = it.file_id"""


def compile_patterns(patterns: list[str]) -> list[re.Pattern]:
    """The patterns as Python regexes — case-folded like the whole index.

    They were compiled once already, when the query was validated (`lang`), so
    an invalid pattern never reaches this module."""
    return [re.compile(p, re.IGNORECASE) for p in patterns]


def _finds(regexes: list[re.Pattern], text: str) -> list[tuple[int, int]]:
    """Where the patterns match, in text order, empty matches skipped."""
    spans: list[tuple[int, int]] = []
    for rx in regexes:
        for seen, match in enumerate(rx.finditer(text)):
            if match.end() > match.start():
                spans.append((match.start(), match.end()))
            # `seen` bounds the iteration itself: a pattern that matches empty
            # yields one match per character, and the span cap alone would
            # never stop it.
            if len(spans) >= MAX_MATCHES_PER_PAGE or seen >= 5 * MAX_MATCHES_PER_PAGE:
                break
    spans.sort()
    return spans


def snippet(regexes: list[re.Pattern], text: str) -> str:
    """A window around the first find, every find inside it marked `>>…<<`.

    The same shape FTS5's `snippet()` produces, deliberately: the result row
    highlights it, and the PDF viewer takes its yellow marks from exactly these
    marked pieces (`shared.snippet_hits`)."""
    spans = _finds(regexes, text)
    if not spans:
        return ""
    start = max(0, spans[0][0] - SNIPPET_CONTEXT)
    end = min(len(text), spans[0][1] + SNIPPET_CONTEXT)
    parts: list[str] = []
    cursor = start
    for begin, stop in spans[:MAX_MARKS]:
        if begin < cursor or stop > end:
            continue  # outside the window, or overlapping a mark already set
        parts += [text[cursor:begin], ">>", text[begin:stop], "<<"]
        cursor = stop
    parts.append(text[cursor:end])
    body = " ".join("".join(parts).split())
    return ("… " if start > 0 else "") + body + (" …" if end < len(text) else "")


def _candidate_sql(filters: dict | None) -> tuple[str, list]:
    """The filter SQL for the candidate pages — WITHOUT the gate of the very
    pattern that is about to be scanned.

    The gate is an `EXISTS (… REGEXP ?)` per report, and it answers exactly the
    question this scan answers better. Running both means reading every page
    twice, which on a cold cache is the difference between an answer and the
    query ceiling. Everything else of the AST stays: the filter clauses, a
    negated pattern, a `titel:` pattern — those still have to gate."""
    rest = {key: value for key, value in (filters or {}).items() if key != "_ast"}
    sql, params = shared._filter_sql(rest)
    ast = (filters or {}).get("_ast")
    if ast is not None:
        from backend.data.search import rings
        from backend.data.search.lang import compile_ast
        compiled = compile_ast(
            ast, {"attributes": shared.attribute_steps(filters),
                  "group": rings.group_of(filters),
                  "text": shared.text_steps(filters),
                  "fields": (filters or {}).get(shared.STATE, {}).get(
                      "fields")}, gate_scan=False)
        sql += compiled.sql
        params += compiled.params
    return sql, params


def scan_pages(conn, patterns: list[str], filters: dict | None, order: str,
               limit: int, offset: int) -> tuple[list[dict], bool]:
    """Item hits for the scan patterns, ordered and paginated.

    Two passes, because the ranking needs every item but a page of results
    needs only its own texts: the first counts the finds per item and keeps
    nothing but a row id and a number, the second fetches the rows of the
    requested slice and builds their snippets. Holding all texts instead would
    mean carrying the whole corpus in memory to answer one page of ten hits.

    `filters` carries the AST, so its filter clauses narrow the candidates
    before the scan sees them (`_candidate_sql`) — `/Riss/ typ:Bericht` reads
    the pages of the Berichte, not of every report.

    Returns (hits, has_more)."""
    regexes = compile_patterns(patterns)
    filters = shared.with_state(conn, filters)
    fsql, fparams = _candidate_sql(filters)
    ssql, sparams = shared.scope_sql(filters=filters)
    # The metadata orders are decided by the database; relevance is decided
    # below, by the number of finds — which no SQL here knows.
    order_by = shared.doc_order_sql(order, tie="it.ordinal",
                                   filters=filters)
    # The filter runs as a subquery over the DOCUMENTS, not in the WHERE of the
    # page join. It contains the regex gate itself, and that gate is an EXISTS
    # over the pages of a report: evaluated once per page it turns into a scan
    # per page — tens of thousands of pages instead of a few hundred reports, which ran into the
    # query ceiling. The inner `d`/`m` shadow the outer ones, which are only
    # needed for the ORDER BY.
    rows = conn.execute(
        f"""SELECT it.id AS id, it.text AS text
            FROM item_text it
            JOIN files d ON d.id = it.file_id
            WHERE it.file_id IN (
                SELECT d.id FROM files d
                WHERE 1=1{fsql}){ssql}
            ORDER BY {order_by}""", (*fparams, *sparams))

    ranked: list[tuple[int, int]] = []
    for row in rows:
        text = row["text"]
        if not text:
            continue
        count = len(_finds(regexes, text))
        if count:
            ranked.append((row["id"], count))
    if order == shared.DEFAULT_SEARCH_ORDER:
        # Stable sort: pages with equally many finds keep the metadata order.
        ranked.sort(key=lambda entry: -entry[1])

    window = ranked[offset:offset + limit + 1]
    has_more = len(window) > limit
    return _hits(conn, regexes, window[:limit], filters), has_more


def _hits(conn, regexes: list[re.Pattern],
          window: list[tuple[int, int]],
          filters: dict | None = None) -> list[dict]:
    """The rows of one result page, in the order of `window`."""
    if not window:
        return []
    ids = [row_id for row_id, _ in window]
    marks = ",".join("?" * len(ids))
    by_id = {row["id"]: row for row in
             conn.execute(f"{_select(filters)} WHERE it.id IN ({marks})", ids)}
    hits = []
    for row_id, count in window:
        row = by_id.get(row_id)
        if row is None:
            continue
        hit = shared.as_hit(row, filters)
        text = hit.pop("text")
        hit.pop("id")
        hit["snippet"] = snippet(regexes, text)
        # Positive and "more is better", unlike BM25 — this path does its own
        # ordering, so the number can say what it is: the count of finds.
        hit["score"] = float(count)
        hits.append(hit)
    return hits
