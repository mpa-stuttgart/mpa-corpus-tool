"""Routes: /api/search, /api/filters, /api/doc."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from fastapi import APIRouter, HTTPException, Request

from backend import tracing
from backend.api.deps import _path
from backend.data import access, connect
from backend.data.query_log import log_query
from backend.data.search import (DEFAULT_SEARCH_ORDER, decode_cursor,
                                 encode_cursor, list_documents,
                                 search_pages_ladder, search_prepared)
from backend.data.search import shared
from backend.data.search import lang as query_lang
from backend.data.search.lang import QueryError, compile_ast
from backend.data.search.scan import scan_pages
from backend.data.search.shared import QueryTimeout, query_timeout
from backend.i18n import normalize, t
from mpa_corpus import fields, tree

router = APIRouter()

# Page size caps per mode (page-level keyword search vs. document listing).
_SEARCH_MAX = 50
_LIST_MAX = 100
# Ceiling for an advanced (AST) query — see backend.data.search.shared.
_TIMEOUT_S = shared.QUERY_TIMEOUT_S


def _validate_order(order: str, allowed: tuple[str, ...],
                    fallback: str) -> str:
    """One requested order -> the order actually used.

    `allowed` and `fallback` are the DATA STATE's (`shared.list_orders`,
    `shared.default_list_order`): a sort key is the host's two plus one per
    sortable declared field since 2026-08-29, so what may be asked for changes
    with the adopted run, exactly as the filter bar does.

    An order this state cannot answer FALLS BACK, and the response says which
    one was used. It was a 400, which was right while the set of sort keys was
    a constant compiled into the software: the only way to get one wrong was to
    write it wrong. Now a perfectly good link — a bookmark, a shared search, a
    pagination cursor — names a field the adopted run may have stopped
    declaring, and refusing it turns the whole result page into an error
    banner. Same reading `_as_field` gives a filter key naming a field this
    state does not declare: a stale link is answered, not refused.

    The other half was already this: relevance without a score. Which of the
    two paths a query takes is decided HERE, from the compiled text — the
    caller cannot know it, since `typ:Bericht` and `titel:riss` both look like
    a search and both end up listing.
    """
    return order if order in allowed else fallback


#: Query parameters of this route that are NOT a filter. Everything else is
#: matched against the fields the corpus declares (`_flat_filters`) — the six
#: that used to be named arguments here (`doc_type`, `process`,
#: `material_group`, `standard`, `customer`, plus the year's two bounds) were
#: the MPA's facts in the signature of the endpoint, so a deployment could
#: declare a `mandant` and had no way to send one.
_RESERVED = frozenset({"q", "limit", "order", "cursor", "lang", "ast"})


def _flat_filters(request: Request, catalog: list[dict]) -> dict:
    """The flat filter parameters of a request, as of this corpus's fields.

    A parameter is a filter if it names a declared field or one of its bounds
    (`<field>_from`, `<field>_to` — `shared._as_field` reads the same two
    suffixes on the way into SQL). A repeated parameter is a multi-select and
    arrives as a list; `shared._filter_values` also accepts the comma-joined
    form the interface sends.

    Anything else is ignored rather than refused: an unknown parameter on a GET
    has always been ignored here, and a filter naming a field the adopted run
    stopped declaring is the same case — the alternative is a saved link that
    turns into a 400 when somebody switches the data state.
    """
    known = {f["id"] for f in catalog}
    out: dict = {}
    for key in request.query_params.keys():
        if key in _RESERVED:
            continue
        stem = key
        for suffix in ("_from", "_to"):
            if key.endswith(suffix):
                stem = key[:-len(suffix)]
                break
        if stem not in known and key != "file_id":
            continue
        values = [v for v in request.query_params.getlist(key) if v != ""]
        if values:
            out[key] = values if len(values) > 1 else values[0]
    return out


@dataclass
class _Query:
    """What one fresh search asks: the text, its exclusions and the knobs the
    query language sets."""
    filters: dict
    text: str
    exclude: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    scan: list[str] = field(default_factory=list)
    no_file_hits: bool = False
    strict: bool = False


def _parse_query(request: Request, q: str, ast: str | None, lang: str,
                 catalog: list[dict]) -> _Query:
    """The flat parameters, or the advanced search's AST that replaces them."""
    filters = _flat_filters(request, catalog)
    parsed = _Query(filters=filters, text=q.strip())
    if ast:
        compiled, parsed.filters = _from_ast(ast, lang, catalog)
        parsed.text, parsed.exclude = compiled.text, compiled.exclude
        parsed.hints = compiled.hints(lang)
        # A regular expression with nothing else to rank by answers
        # with page hits of its own (backend.data.search.scan). Under
        # an OR it must not: a report that satisfies only the other
        # side has no page to show and would fall out of the result.
        if not compiled.scan_in_or:
            parsed.scan = compiled.scan
        parsed.no_file_hits = compiled.content_only
        # The query language does not rewrite what the user wrote —
        # spelling variants, synonyms and DE/EN translations are the
        # plain field's tolerance. A `~` term asks for them back.
        parsed.strict = not compiled.expand
    return parsed


def _page_order(parsed: _Query, order: str | None, limit: int,
                catalog: list[dict]) -> tuple[int, str]:
    """(page size, validated order) of the first page: a search or scan
    orders by the search keys, a listing by the list keys."""
    search_orders = shared.search_orders(catalog)
    list_default = shared.default_list_order(catalog)
    if parsed.text or parsed.exclude or parsed.scan:
        return min(limit, _SEARCH_MAX), _validate_order(
            order or DEFAULT_SEARCH_ORDER, search_orders, list_default)
    return min(limit, _LIST_MAX), _validate_order(
        order or list_default, shared.list_orders(catalog), list_default)


def _first_page(conn, parsed: _Query, order: str, page_limit: int,
                lang: str) -> dict:
    """The first page of hits, scan hits or the listing."""
    if parsed.text or parsed.exclude:
        return _search_page(conn, parsed.text, parsed.filters, order,
                            page_limit, offset=0, lang=lang,
                            exclude=parsed.exclude,
                            no_file_hits=parsed.no_file_hits,
                            strict=parsed.strict)
    if parsed.scan:
        return _scan_page(conn, parsed.scan, parsed.filters, order,
                          page_limit, offset=0)
    return _list_page(conn, parsed.filters, order, page_limit, offset=0)


def _fresh_search(conn, request: Request, q: str, limit: int,
                  order: str | None, ast: str | None, lang: str, span,
                  t0: float) -> dict:
    """A search without a cursor: parse, run under the per-query ceiling."""
    # The data state, resolved once: it says which fields exist,
    # which decides both what a flat parameter may name and what
    # `verfahren:` means in an AST.
    state = shared.with_state(conn, None)
    catalog = (state[shared.STATE] or {}).get("fields") or []
    # Which sort keys exist is the same question one rung down:
    # `name` and `length` are the host's, the rest is one per
    # sortable field this state declares.
    list_default = shared.default_list_order(catalog)
    parsed = _parse_query(request, q, ast, lang, catalog)
    filters = parsed.filters
    tracing.set_inputs(span, {"query": parsed.text, "filters": filters,
                              "limit": limit, "order": order,
                              "lang": lang, "cursor": False,
                              "advanced": bool(ast)})
    try:
        # Per-query ceiling (docs/spec.md §10): a user-shaped query must
        # degrade into a message, never into a hanging UI. Only the
        # advanced path arms it — the flat params have always been
        # bounded by their own shape.
        with query_timeout(conn, _TIMEOUT_S if ast else 0):
            page_limit, order = _page_order(parsed, order, limit, catalog)
            result = _first_page(conn, parsed, order, page_limit, lang)
    except QueryTimeout:
        # 200 with an empty list and a hint: the field, the blocks and
        # the interpretation line stay usable, and the user can narrow
        # the query instead of staring at an error page.
        result = _empty_result(filters, order or list_default,
                               [t("search.hint.timeout", lang)])
    if parsed.hints:
        # What the AST could not be honoured literally in (see
        # lang._NOTES) belongs next to the ladder's own hints.
        result["hints"] = parsed.hints + result["hints"]
    _log_search(parsed.text, filters, result, t0)
    return result


@router.get("/api/search")
def api_search(request: Request, q: str = "", limit: int = 20,
               order: str | None = None, cursor: str | None = None,
               lang: str | None = None, ast: str | None = None) -> dict:
    """Keyword search or metadata listing with cursor pagination.

    Three modes, chosen by the input:
      - q present            -> page-level keyword hits (search ladder). order is
                                a SEARCH_ORDERS value (default relevance/BM25).
      - q empty + filters    -> document-level listing of the matching reports.
      - q empty + no filters -> document-level listing of the WHOLE corpus
                                (list-all; no 400 anymore).

    `ast` is the advanced search (docs/spec.md): the JSON AST of the query language,
    parsed by the client from what the user typed. It REPLACES q and the flat
    filter params — its filter clauses keep their boolean structure, its text
    terms feed the ladder. The AST is validated against the server-side registry
    (backend.data.search.lang); an unknown field or operator is a 400, not a
    silently ignored parameter. The flat params stay for programmatic callers.

    Pagination: pass the opaque `cursor` from a previous response's
    `next_cursor` to fetch the next page. The cursor carries the resolved query
    (incl. the computed spelling/synonym/material variants), filters and order,
    so every page is reproducible. When a cursor is given, all other query
    parameters are ignored (the cursor is authoritative)."""
    lang = normalize(lang)
    t0 = time.time()
    conn = connect()
    # Root span of the LLM-free path. The search ladder contributes its own
    # `retrieval` child span (backend.data.search.shared.run_ladder); a cursor
    # page reproduces a resolved query and runs no ladder — that difference is
    # visible in the trace instead of hidden.
    with tracing.span("search", tracing.CHAIN) as span:
        try:
            if cursor is not None:
                tracing.set_inputs(span, {"cursor": True, "lang": lang})
                result = _page_from_cursor(conn, cursor, lang, t0)
            else:
                result = _fresh_search(conn, request, q, limit, order, ast,
                                       lang, span, t0)
            tracing.set_outputs(span, {
                "hits": len(result["hits"]), "doc_level": result["doc_level"],
                "doc_total": result["doc_total"], "hints": result["hints"],
                "has_next_page": bool(result["next_cursor"])})
            return result
        finally:
            conn.close()


def _from_ast(raw: str, lang: str, catalog: list[dict] | None = None):
    """`ast` parameter -> (compiled query, filter dict for the search layer).

    The AST travels on in the filter dict (`_ast`), because every SQL path of
    the search goes through shared._filter_sql — including the cursor pages,
    whose token carries the filter dict verbatim."""
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise HTTPException(400, t("err.ast.invalid", lang))
    try:
        compiled = compile_ast(parsed, {"fields": catalog})
    except QueryError as exc:
        raise HTTPException(400, exc.message(lang))
    filters = {"_ast": parsed} if compiled.sql else {}
    return compiled, filters


def _search_page(conn, query: str, filters: dict, order: str, limit: int,
                 offset: int, lang: str,
                 resolved: str | None = "__ladder__",
                 exclude: list[str] | None = None,
                 no_file_hits: bool = False, strict: bool = False) -> dict:
    """One page of page-level keyword hits. On the first page (resolved is the
    sentinel) the search ladder runs and yields the resolved query + hints; on
    later pages the caller passes the resolved query from the cursor so the
    ladder is not recomputed. `limit + 1` probing decides whether a next page
    exists. `exclude` are the negated text terms of an advanced query; they are
    baked into the resolved query, so a cursor page inherits them."""
    hints: list[str] = []
    ladder: list[dict] = []
    if resolved == "__ladder__":
        hits, hints, ladder, resolved = search_pages_ladder(
            conn, query, limit=limit + 1, filters=filters or None,
            order=order, lang=lang, exclude=exclude or None,
            no_file_hits=no_file_hits, strict=strict)
        # search_pages_ladder prepends filename hits (page 1 only). Keep them,
        # but the has-more probe applies to the page-level rows the cursor pages.
        page_hits = [h for h in hits if not h.get("file_match")]
        file_hits = [h for h in hits if h.get("file_match")]
        has_more = len(page_hits) > limit
        page_hits = page_hits[:limit]
        hits = file_hits + page_hits
        page_count = len(page_hits)
    elif resolved:
        rows = search_prepared(conn, resolved, limit=limit + 1,
                               filters=filters or None, order=order,
                               offset=offset)
        has_more = len(rows) > limit
        hits = rows[:limit]
        page_count = len(hits)
    else:  # a first page that resolved to filename hits only -> no more pages
        hits, has_more, page_count = [], False, 0
    for h in hits:
        h["path"] = _path(h.get("storage_ref"))
    shared.attach_projects(conn, hits)
    next_cursor = encode_cursor({
        "mode": "search", "q": resolved, "filters": filters, "order": order,
        "limit": limit, "offset": offset + page_count, "lang": lang,
    }) if has_more and resolved else None
    return {"query": query, "hits": hits, "filters": filters,
            "doc_level": False, "doc_total": None, "hints": hints,
            "ladder": ladder, "order": order, "next_cursor": next_cursor}


def _scan_page(conn, patterns: list[str], filters: dict, order: str,
               limit: int, offset: int) -> dict:
    """One page of hits from a scan over the page text (a regular expression).

    Same shape as `_search_page`, deliberately: the rows, the yellow marking in
    the PDF viewer and the pagination work off the page number and the `>>…<<`
    snippet, and they must not have to ask which engine produced them. The
    cursor carries the patterns rather than a resolved query — a scan has
    nothing to resolve, it simply runs again."""
    hits, has_more = scan_pages(conn, patterns, filters or None, order,
                                limit=limit, offset=offset)
    for h in hits:
        h["path"] = _path(h.get("storage_ref"))
    shared.attach_projects(conn, hits)
    next_cursor = encode_cursor({
        "mode": "scan", "scan": patterns, "filters": filters, "order": order,
        "limit": limit, "offset": offset + len(hits),
    }) if has_more else None
    return {"query": "", "hits": hits, "filters": filters, "doc_level": False,
            "doc_total": None, "hints": [], "ladder": [], "order": order,
            "next_cursor": next_cursor}


def _list_page(conn, filters: dict, order: str, limit: int,
               offset: int) -> dict:
    """One page of the document-level listing (filter research or list-all)."""
    hits, total = list_documents(conn, filters or None, limit=limit,
                                 offset=offset, order=order)
    for h in hits:
        h["path"] = _path(h.get("storage_ref"))
    shared.attach_projects(conn, hits)
    has_more = offset + len(hits) < total
    next_cursor = encode_cursor({
        "mode": "list", "filters": filters, "order": order,
        "limit": limit, "offset": offset + len(hits),
    }) if has_more else None
    return {"query": "", "hits": hits, "filters": filters, "doc_level": True,
            "doc_total": total, "hints": [], "ladder": [], "order": order,
            "next_cursor": next_cursor}


def _page_from_cursor(conn, cursor: str, lang: str, t0: float) -> dict:
    try:
        data = decode_cursor(cursor)
    except ValueError:
        raise HTTPException(400, t("err.cursor.invalid", lang))
    # A cursor is the client's to hand back, so it does not get to say which
    # chat's files it may see (`shared.CHAT_FILES`).
    # Nor which projects it sees (`access.VISIBLE`): that is the asker's.
    filters = {k: v for k, v in (data.get("filters") or {}).items()
               if k not in (shared.CHAT_FILES, access.VISIBLE)}
    order = data.get("order") or shared.default_list_order(
        (shared.with_state(conn, None)[shared.STATE] or {}).get("fields"))
    limit = int(data.get("limit") or 20)
    offset = int(data.get("offset") or 0)
    if data.get("mode") == "search":
        result = _search_page(conn, "", filters, order, limit, offset,
                              lang=data.get("lang") or lang,
                              resolved=data.get("q"))
    elif data.get("mode") == "scan":
        result = _scan_page(conn, list(data.get("scan") or []), filters, order,
                            limit, offset)
    else:
        result = _list_page(conn, filters, order, limit, offset)
    return result


def _empty_result(filters: dict, order: str, hints: list[str]) -> dict:
    """A well-formed but empty answer — used when the query was cut short."""
    return {"query": "", "hits": [], "filters": filters, "doc_level": True,
            "doc_total": 0, "hints": hints, "ladder": [], "order": order,
            "next_cursor": None}


def _log_search(query: str, filters: dict, result: dict, t0: float) -> None:
    log_query("search", query or "(nur Filter)", filters=filters or None,
              hits=len(result["hits"]), empty=not result["hits"],
              hint="; ".join(result["hints"]) if result["hints"]
              else ("Filter-Recherche" if result["doc_level"] else None),
              duration_s=time.time() - t0)


@router.get("/api/filters")
def api_filters() -> dict:
    """WHAT THIS CORPUS KNOWS about a file, with document counters.

    One shape for every field, since 2026-08-29. It answered six named keys
    before — `doc_types`, `process`, `material_groups`, `standards` and the two
    year bounds — plus a `fields` list for whatever a plugin had contributed,
    and the six were the MPA's facts written into the response of the endpoint
    that is supposed to say what the facts ARE. A deployment with a `mandant`
    and a `revision` got a filter bar showing material groups.

    Two things follow from the fields being a property of the DATA STATE
    (`mpa_corpus.fields.catalog`):

      * the counts are read under the state's attribute projection. They were
        read across every step key at once, and `doc_types` came off the
        `files.doc_type` column — which is the primary pipeline's copy. So the
        facet counts of a second pipeline's research were the first one's, in
        an endpoint whose whole job is to say what can be filtered on.
      * the answer changes when the adopted run does. That is the point: the
        filter bar of the corpus is the set of facts the steps that made it
        declared they can read.
    """
    conn = connect()
    try:
        state = shared.with_state(conn, None)
        catalog = (state[shared.STATE] or {}).get("fields") or []
        steps = shared.attribute_steps(state)
        keys = query_lang.registry(catalog)
        out = []
        for f in sorted(catalog, key=lambda f: f["id"]):
            key = fields.query_name(f["id"])
            entry = keys.get(key)
            if entry is None or entry.get("attribute") != f["id"]:
                # Not something the compiler will answer — a column nobody
                # made a facet, or a collision. Offering it here would be
                # suggesting a filter the server then refuses.
                continue
            item = {"key": key, "id": f["id"], "type": entry["type"],
                    "multi": entry["multi"], "facet": bool(f.get("facet")),
                    "operators": sorted(entry["ops"]), "nullable": True,
                    "name": dict(f.get("name") or {}),
                    "aliases": list(f.get("aliases") or ()),
                    "icon": f.get("icon") or "", "plugin": f.get("plugin") or ""}
            # `facet` decides whether the VALUES ride along. A field nobody
            # wants to pick from is not worth a `GROUP BY` over the whole
            # corpus, and until 2026-08-29 it decided nothing else, because the
            # filter bar was a fixed six-badge `FilterState`. It is also what
            # puts a badge there now.
            if f.get("facet"):
                if entry["type"] == "enum":
                    item["values"] = _facet_values(conn, f, steps)
                elif entry["type"] == "number":
                    item["min"], item["max"] = _facet_bounds(conn, f, steps)
            out.append(item)
        # How many files anything has stated a fact about — the progress line
        # over the corpus, under this state's projection like everything else.
        # Both within the holdings: a chat's own files are not the corpus.
        held, held_params = shared.holdings_sql()
        meta_docs = conn.execute(
            "SELECT COUNT(DISTINCT file_id) FROM file_field_values v"
            f" WHERE {shared.steps_sql(steps)}"
            f" AND v.file_id IN (SELECT d.id FROM files d WHERE 1=1{held})",
            held_params).fetchone()[0]
        total_docs = conn.execute(
            f"SELECT COUNT(*) FROM files d WHERE 1=1{held}",
            held_params).fetchone()[0]
        return {"fields": out, "orders": _orders(catalog),
                "default_order": shared.default_list_order(catalog),
                "meta_docs": meta_docs, "total_docs": total_docs}
    finally:
        conn.close()


def _orders(catalog: list[dict]) -> list[dict]:
    """The sort keys of this data state, in the order they are offered.

    Answered here rather than mirrored in the browser, because half of them are
    a property of the data set: `name` and `length` are the host's own, and the
    rest is one per sortable declared field. A client that derived the list
    itself would have to know `SORTABLE`, and the day the two disagreed the
    symptom would be a menu entry the server refuses.

    A host key carries no name of its own — `name` and `length` are labelled
    from the interface catalogue (`sources.sort.*`); a field is labelled by
    what it is CALLED, which is what its declaration says and what its badge
    above the list says.
    """
    named = {f["id"]: dict(f.get("name") or {}) for f in catalog}
    return [{"key": key,
             "name": named.get(shared.field_order(key), {})}
            for key in shared.list_orders(catalog)]


#: How many values of one enum reach the browser. A value list is a suggestion
#: surface, not the corpus.
_FIELD_VALUE_LIMIT = 40


#: `_facet_values`' group when the caller names none: the request's
#: (`rings.group_of`).
_REQUEST = object()


def _facet_values(conn, f: dict, steps, group=_REQUEST) -> list[dict]:
    """The values a field actually holds, labelled and illustrated.

    Three sources, and they are the three a built-in facet always drew on: the
    values from `file_field_values` (what the corpus contains), the labels and
    icons from the `vocabulary` group the field declared, and the name from the
    declaration itself. The label lookup used to name two vocabulary groups per
    facet in a literal tuple; a field says which groups are its own.

    Stored spellings of one value count as that value, as the rings of
    `group` say (else the request's group, `rings.group_of`).
    """
    if group is _REQUEST:
        from backend.data.search import rings
        group = rings.group_of(None)
    declared = {v["value"]: v for v in fields.declared_values(conn, f)}
    held, held_params = shared.holdings_sql()
    scope = (" FROM file_field_values v WHERE v.field = ?"
             f" AND {shared.steps_sql(steps)}"
             f" AND v.file_id IN (SELECT d.id FROM files d WHERE 1=1{held})")
    rows = [(r["value"], r["n"]) for r in conn.execute(
        f"SELECT value, COUNT(DISTINCT file_id) AS n{scope}"
        " GROUP BY value ORDER BY n DESC, value", (f["id"], *held_params))]
    counted = _by_canonical(conn, f, rows, scope, held_params, group)
    return [
        {"value": value,
         "label": (declared.get(value) or {}).get("label"),
         "icon": (declared.get(value) or {}).get("icon") or None,
         "docs": n}
        for value, n in counted[:_FIELD_VALUE_LIMIT]]


def _by_canonical(conn, f: dict, rows: list[tuple[str, int]], scope: str,
                  held_params: list,
                  group: int | None = None) -> list[tuple[str, int]]:
    """The counts per stored spelling folded onto their canonical values
    (2026-11-30, `mpa_corpus.vocabulary`, by `group`'s search rings since
    2026-12-04): one entry per value, not one per spelling. Where a value is held under several spellings its files are
    counted again over all of them, since one file may hold two."""
    from mpa_corpus import vocabulary
    groups = [g for g, _, _ in fields.vocabulary_groups(f.get("vocabulary") or "")]
    if not groups:
        return rows
    spelled: dict[str, list[str]] = {}
    for value, _ in rows:
        canon = value
        for g in groups:
            canon = vocabulary.canonical(conn, g, value, group)
            if canon != value:
                break
        spelled.setdefault(canon, []).append(value)
    counts = dict(rows)
    out = []
    for canon, values in spelled.items():
        if len(values) == 1:
            out.append((canon, counts[values[0]]))
            continue
        marks = ",".join("?" * len(values))
        n = conn.execute(f"SELECT COUNT(DISTINCT file_id) AS n{scope}"
                         f" AND v.value IN ({marks})",
                         (f["id"], *held_params, *values)).fetchone()["n"]
        out.append((canon, n))
    return sorted(out, key=lambda vn: (-vn[1], vn[0]))


def _facet_bounds(conn, f: dict, steps) -> tuple:
    """Lowest and highest value of a comparable field — the ends of its slider.

    It was one hand-written query over `_YEAR_SQL`; a range is a property of an
    `int` field and a deployment may declare more than one. Off `num` since
    2026-08-29 — the same number line the range filter and the sort read, so
    the ends of the slider cannot disagree with what dragging it selects.
    """
    # Within what the asker may read, like the values and the counts: the
    # ends of a slider are a fact about the files behind it.
    held, held_params = shared.holdings_sql()
    row = conn.execute(
        "SELECT MIN(num) AS lo, MAX(num) AS hi"
        " FROM file_field_values v WHERE v.field = ?"
        f" AND {shared.steps_sql(steps)}"
        f" AND v.file_id IN (SELECT d.id FROM files d WHERE 1=1{held})",
        (f["id"], *held_params)).fetchone()
    lo, hi = row["lo"], row["hi"]
    return (None if lo is None else int(lo), None if hi is None else int(hi))


@router.get("/api/doc")
def api_doc(file: str | None = None, file_id: int | None = None,
            lang: str | None = None, request: Request = None) -> dict:
    """Document info for the citation view: storage path, part count, metadata.
    One endpoint instead of dragging fields through all source structures.

    **By id where the caller has one**, which since 2026-08-25 is nearly
    everywhere: a citation carries the address it points at, and `file_id` is
    part of it. The name is what a citation READS as and what the agent writes,
    so it stays an accepted way in — for a quote chip, a report attached to a
    prompt, a link somebody kept.

    Either way the answer carries the file's `id`, `content_type` and
    `content_version`, because everything that opens a report needs the id: the
    one door to a byte is `/api/content/{id}`, and a viewer contributed by a
    plugin is handed a file rather than a name.

    The name arm matches `name` as well as `filename`. `filename` is what a
    report imported through the bulk path has; a file a plugin put in the tree
    has only a `name`, so asking by `filename` alone answered 404 for it — the
    same NULL that `_resolve_file` in the agent tools had to learn about.
    """
    if file_id is None and not file:
        raise HTTPException(400, t("err.doc.unknown", normalize(lang)))
    from backend.api.deps import optional_user
    from backend.services.corpus import uploads
    user = optional_user(request) if request is not None else None
    conn = connect()
    # By name also by the path a chat upload is referred to with
    # (`Chat-Uploads/<person>/<token>/<file>`), which is what its chip carries.
    where, params = ((" WHERE d.id = ?", (int(file_id),)) if file_id is not None
                     else (" WHERE d.filename = ? OR d.name = ? OR"
                           " (SELECT p.name FROM projects p"
                           " WHERE p.id = d.project_id) || '/'"
                           " || d.path_in_project = ?", (file, file, file)))
    state = shared.with_state(conn, None)
    rows = conn.execute(
        f"""SELECT d.id, d.filename, d.name, d.storage_ref, d.content_type,
                   d.content_version, d.parts, d.part_type, d.project_id,
                   d.parent_id, d.path_in_project,
                   (SELECT p.name FROM projects p WHERE p.id = d.project_id)
                       AS project_name,
                   (SELECT p.private FROM projects p WHERE p.id = d.project_id)
                       AS project_private
                   {shared.facts_sql(state)}
            FROM files d{where}""", params).fetchall()
    # A file put into a chat is its person's, a holding its project's
    # readers'; to anybody else it does not exist (`uploads.readable`), by id
    # or by a name it shares.
    row = next((r for r in rows if uploads.readable(conn, int(r["id"]), user)),
               None)
    # The folders above the file, outermost first: what a list showing the
    # project's tree opens to reveal it there. A tree is a few levels deep.
    ancestors = tree.ancestors(conn, int(row["id"])) if row is not None else []
    # Whether this person administers the file's project — the global admin
    # and the admins of its group (`access.project_level`). What the reader
    # offers a way into the project page on: everybody else has no page there
    # to be sent to.
    from backend.data import access
    manages = (row is not None and row["project_id"] is not None
               and not row["project_private"]
               and access.project_level(conn, user, int(row["project_id"]))
               == "manage")
    conn.close()
    if row is None:
        raise HTTPException(404, t("err.doc.unknown", normalize(lang)))
    # The same `facts` a hit row carries: what this corpus DECLARES it knows
    # about a file, labelled, in the declared order. It was five of the MPA's
    # named here.
    d = shared.as_hit(row, state)
    d.pop("locator", None)
    # A file a plugin placed has no `filename`. Everything downstream shows
    # this as the report's name, so the tree's name stands in — the fallback
    # `_resolve_file` and `_file_row` have made on the read side for a while.
    d["filename"] = d["filename"] or d["name"]
    d["path"] = _path(d["storage_ref"])
    # Which project holds it, so a list of sources can say so and the reader
    # can reveal it in the project's tree. The chat uploads are no project
    # anybody browses, and they are not named as one.
    d.pop("parent_id", None)
    if d.pop("project_private", None):
        d["project_id"] = d["project_name"] = None
        ancestors = []
    d["ancestors"] = ancestors
    d["can_manage"] = bool(manages)
    return d
