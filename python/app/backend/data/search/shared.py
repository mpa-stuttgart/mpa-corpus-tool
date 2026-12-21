"""Backend-neutral search logic -- shared by both index backends (FTS5 / pg_textsearch).

Here lives everything that does NOT depend on the full-text engine: stopwords,
spelling/language variants, synonym and material rings, the filename step,
the filter WHERE addendum, the document list, the snippet marking -- and the
ONE search ladder (`run_ladder`), which through an adapter module (sqlite |
postgres) calls the backend-specific primitives. No backend branch leaks in
here: the selection is made by `registry.get_adapter()`, the adapter comes as a
parameter.

The backend-specific parts live each in their own file:
  adapters/sqlite.py    -- FTS5 (MATCH/bm25()/snippet()/fts5vocab)
  adapters/postgres.py  -- pg_textsearch (<@> BM25, tsquery, ts_headline, item_terms)
"""
from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager

from mpa_corpus import content, exclusions
from mpa_corpus.spelling import spell

from backend import tracing
from backend.i18n import DEFAULT as DEFAULT_LANG, t

def steps_sql(steps: list[str] | None, column: str = "v.step_key") -> str:
    """`column IN (…)` for a set of step keys, spliced rather than bound.

    Two of the places that need it build a SELECT list by concatenation and
    have nowhere to put a parameter (`live_value_sql`), so the values go in as
    literals — which is only safe because a step key is a FINGERPRINT: sixteen
    hex characters out of `graph.step_key`. Anything else is dropped rather
    than quoted, so a pin somebody hand-edited cannot become SQL.

    `None` means the LIVE projection: the row the primary pipeline writes
    without a step key, which is what a read that names no data state is
    asking for."""
    if steps is None:
        return f"{column} = ''"
    clean = sorted({k for k in steps if _STEP_KEY.fullmatch(k or "")})
    if not clean:
        return "1=0"
    return f"{column} IN ({','.join(chr(39) + k + chr(39) for k in clean)})"


#: What a step key may look like — `graph.step_key`, a sha256 prefix.
_STEP_KEY = re.compile(r"[0-9a-f]{1,64}")


def live_value_sql(field: str, alias: str = "d",
                   steps: list[str] | None = None,
                   column: str = "value") -> str:
    """The live value of a field with no column, as a scalar subselect.

    For the handful of places that SELECT one into a hit row. The field name is
    a literal from `mpa_corpus.fields` and never user input — a clause the USER
    wrote goes through `lang._attribute_predicate`, where it travels as a bound
    parameter like everything else.

    `steps` is the data state's attribute projection: since 2026-08-26 every
    pipeline projects, so which answer this is depends on which graph you asked.
    `None` is the live one — the primary pipeline's unkeyed row.

    `LIMIT 1` because a hit row shows one: a multi-valued field is filtered on
    in full and displayed by its first entry, which is the order the producer
    stated it in.

    `column` picks the text or the NUMBER beside it (`sort_value_sql`). A sort
    on an `int` read the text with a `CAST` around it until 2026-08-29, which
    is arithmetic no index can serve.
    """
    if not _FIELD_ID.fullmatch(field):
        raise KeyError(f"not a usable field id: {field!r}")
    if column not in ("value", "num"):
        raise KeyError(f"not a usable column: {column!r}")
    return (f"(SELECT v.{column} FROM file_field_values v"
            f" WHERE v.file_id = {alias}.id AND v.field = '{field}'"
            f" AND {steps_sql(steps)}"
            f" ORDER BY v.ordinal LIMIT 1)")


#: What may be spliced into a SELECT by `live_value_sql`. It was a closed set of
#: five names — the safe form of building SQL by concatenation being a name
#: nobody outside this file chooses — and a closed set stopped being possible
#: on 2026-08-29, when a field became something a pipeline declares. So the
#: guard is a SHAPE rather than a list, and it is the shape a field id is
#: allowed to have at both ends (`mpa_corpus.fields._ID`, plus the host's
#: namespace for a plugin's): lowercase, digits, underscore, at most one
#: slash. Nothing in that alphabet can close a string literal or start a
#: comment, which is the property the closed list was really buying.
_FIELD_ID = re.compile(r"[a-z][a-z0-9_]{0,39}(/[a-z][a-z0-9_]{0,39})?")

def year_sql(steps: list[str] | None = None) -> str:
    """The year of a file — an attribute like any other since 2026-08-25.

    It was `COALESCE(CAST(substr(m.test_date, 1, 4) AS INTEGER), d.year_guess)`:
    a PRECEDENCE expressed in SQL, on two dialects, in seven places, over a
    column that nothing produced any more (the filename heuristic left with the
    importer in stage 8, and `store.attributes` has been clearing what it left
    behind ever since). Which step's answer is live is `work.attribute_steps`'s
    to decide, and a corpus that derives its year some third way needs no line
    here — it states `year` from whatever step knows it.

    A DISPLAY column since 2026-08-29, and nothing else: `year` is the second
    half of the subline under a report in the sources list (`mpa_no · year`),
    and it is selected into the hit row on five paths so the browser gets it
    without asking a second time. Sorting and ranging read the number beside
    the value now (`sort_value_sql`, `_field_clause`), so this is the last
    place in the ladder that names a field of the MPA's.

    It is a real remainder and not an oversight: which two facts a row shows is
    a question about the ROW, the same one for the agent's stored citations
    (`customer` travels with a saved chat), and answering it generically means
    deciding what a hit row is — not what it is sorted by.

    A function since 2026-08-26, because WHICH pipeline's year this is depends
    on the data state — `_YEAR_SQL` below is the live one, for the displays
    that name none.
    """
    return f"CAST({live_value_sql('year', steps=steps)} AS INTEGER)"


#: The live year — the primary pipeline's, for the half-dozen admin and display
#: surfaces that read the corpus as it is served rather than a chosen state.
_YEAR_SQL = year_sql()

#: What a report is CALLED, for the surfaces that show, sort or match a name.
#:
#: Two columns, because a file reaches the corpus two ways. `filename` is what
#: a report imported through the bulk path arrived under; `name` is what a file
#: is called in the TREE, and a file a plugin put there has only that. Reading
#: `filename` alone left such a file nameless in every listing, unfindable by a
#: filename match, and bunched at one end of every name sort — three silent
#: shortfalls of the kind that read as "the corpus does not have it".
#:
#: Not an identity, and nothing here treats it as one: WHICH file is
#: `d.id` (see the single-report scope in `_filter_sql`). This is the word a
#: person reads.
NAME_SQL = "COALESCE(NULLIF(d.filename, ''), d.name)"


def name_text_sql() -> str:
    """Every word that stands ON a report's row: its name and its columns.

    What `titel:` searches (`lang._TITLE_SQL`) and what the filename rung of
    the ladder matches on, so "in the title" means the same in both. It was
    `title_guess`, `project`, `filename` and `mpa_no` written out — four of the
    MPA's five columns, chosen by hand, in two places that had to agree.

    The COLUMNS and not the declared facts, and the reason is arithmetic: a
    column is on the row already, while a stated fact is a correlated subselect
    per field inside a LIKE over the whole corpus. A column-backed field is
    also exactly the set that cannot go away — `fields.columns()` is fixed,
    whatever a graph renames them to.
    """
    from mpa_corpus import fields as declarations

    parts = [NAME_SQL] + [f"COALESCE(d.{c}, '')"
                          for c in sorted(declarations.columns().values())]
    return "(" + " || ' ' || ".join(parts) + ")"

_MARK_RE = re.compile(r">>(.*?)<<")


# --- What a hit is -----------------------------------------------------------
#
# A hit is an ITEM, not a page. The retrieval reads the generic projection
# (`item_text` / `items_fts`, mpa_corpus.projection), so a passage carries its
# own address — the file, the generation those bytes were, the item and the
# LOCATOR — and the reader never has to know which table it came out of. That
# is what lets a plugin's `pdf/page` or an `xlsx/sheet` be found by the same
# ladder, ranked in the same list, without a line here learning about it.
#
# Nothing is filled BESIDE the address. A hit used to carry a `page_no` copied
# out of its own locator, and every surface that showed one read the copy — so
# the address was the truth and a page number was what people actually used,
# which is the same arrangement the locator was introduced to end. Where a hit
# sits, in words, is `place_of`; who says it is the type that owns the item.


# --- Which pipeline's answer -------------------------------------------------
#
# Every pipeline projects since 2026-08-26 (`mpa_corpus.projection`), so a
# retrieval has to say WHOSE text it is reading, exactly as it already says
# which vector channels it is fusing. The state rides in the filter dict under
# `_state`, the way the query-language AST rides in it: every caller of the
# ladder — page search, document list, agent tools — passes filters through,
# so there is no second plumbing path and the pagination cursor carries it too.

#: The key the data state travels under.
STATE = "_state"

#: The files a conversation may see although they are not holdings: what was
#: put into THIS chat (`services.corpus.uploads`). Set by the agent engine on
#: the turn's filters and never taken from a client (`search` strips it off a
#: cursor) — it is the one key that widens rather than narrows.
CHAT_FILES = "_chat_files"


def holdings_sql(filters: dict | None = None, alias: str = "d") -> tuple[str, list]:
    """`AND …` over `files {alias}`: what the asker may read — the holdings of
    the projects they see, plus this conversation's own files.

    Which projects they see is `access.visible_of` (2026-10-14): a group's
    members see its projects, a share adds one, the global admin sees all.
    A file in a private project (the chat uploads, `projects.private`) is
    analysed like any other and shown by nothing that shows the holdings — no
    project list, no search, no other chat. The conversation it was put into
    sees it, by id (`CHAT_FILES`). One clause for every reader, so a list, a
    search arm and a tool cannot disagree about what is in the holdings."""
    from backend.data import access

    own = sorted({int(i) for i in (filters or {}).get(CHAT_FILES) or ()})
    clause, params = access.holdings_clause(access.visible_of(filters), alias)
    sql = f" AND ({clause}"
    if own:
        sql += f" OR {alias}.id IN ({','.join('?' for _ in own)})"
    return sql + ")", [*params, *own]


def with_state(conn, filters: dict | None, state: dict | None = None) -> dict:
    """The filter dict a search runs with, carrying the data state it reads.

    Resolved ONCE, at the entry point, so the dozen places downstream that need
    a step key find one rather than each asking the database. A caller that
    already holds a data state (a research pinned to a run, a comparison
    column) hands it in; one that does not gets the live corpus — the primary
    pipeline's projection, which is what every read meant before there was
    anything else to mean."""
    out = dict(filters or {})
    # The live corpus of the group the read is for (`mpa_corpus.domains`):
    # a turn carries its group (`access.GROUP`), a request has its asker's.
    from backend.data import access
    domain = (access.domain_of_group(conn, out.get(access.GROUP))
              if access.GROUP in out else access.current_domain(conn))
    if state is not None:
        out[STATE] = dict(state)
    elif STATE not in out:
        from mpa_corpus import graph as pipelines
        out[STATE] = {
            "text_steps": pipelines.active_projection_steps(
                conn, domain=domain),
            # `None` and not the primary pipeline's attribute step: the live
            # answer is the unkeyed row it writes beside its own, which is what
            # every display in the app has always read.
            "attribute_steps": None,
        }
    if "fields" not in out[STATE]:
        # A cursor does not carry the catalogue (`encode_cursor` drops it), and
        # neither does a caller who built a state by hand. Both are the same
        # case: the catalogue is DERIVABLE from the graph the state names, so
        # carrying it would be carrying a copy that can go stale — and paying
        # for it in every pagination token.
        from mpa_corpus import fields as catalog
        from mpa_corpus import graph as pipelines
        out[STATE]["fields"] = catalog.json(
            pipelines.active_pipeline_or_none(conn, domain)
            or pipelines.active_pipeline_or_none(conn))
    return out


def field_catalog(filters: dict | None) -> dict[str, dict]:
    """Which facts this read's data state knows about a file: id -> declaration.

    The third thing a state carries, beside whose text and whose facets. It
    exists because a field is declared by the STEP that states it since
    2026-08-29, so "is `customer` a thing here" is a question about a graph and
    not about the engine — and every rung of the ladder, the filter compiler
    and the query language have to be able to ask it without a database.

    Empty for a caller that never went through `with_state`, which is the same
    permissive default `text_steps` has: an unscoped read is what it always
    was.
    """
    return {f["id"]: f for f in field_json(filters)}


def field_json(filters: dict | None) -> list[dict]:
    """The same declarations in the order the state published them — which for
    a declared field is the graph's topology, and is what `default_list_order`
    reads "the first date this corpus states" out of."""
    state = (filters or {}).get(STATE) or {}
    return list(state.get("fields") or ())


def text_steps(filters: dict | None) -> list[str] | None:
    """The projection steps this read is scoped to, or None for every row.

    None is what a call that never went through `with_state` gets, and it is
    deliberately permissive: an unscoped read of a corpus with one projecting
    pipeline is exactly what it always was."""
    state = (filters or {}).get(STATE) or {}
    steps = state.get("text_steps")
    return list(steps) if steps else None


def attribute_steps(filters: dict | None) -> list[str] | None:
    """The attribute projection this read filters by; None is the live one."""
    state = (filters or {}).get(STATE) or {}
    steps = state.get("attribute_steps")
    return list(steps) if steps else None


def passage_types() -> list[str]:
    """The content types a passage search looks in — the SHALLOWEST indexable
    level of a file, and nothing under it.

    The rule and the reasoning are `content.is_passage`; this stays as the name
    the retrieval modules ask it by. It used to be spelled here, as "hangs
    directly off a FILE", which is the same answer for every type that exists
    today and the wrong one for the first plugin that puts an indexable level
    between a file and its text."""
    return content.passage_types()


def scope_sql(types: list[str] | None = None, alias: str = "it",
              filters: dict | None = None) -> tuple[str, list]:
    """WHERE addendum restricting a projection query to one set of types, to
    the CURRENT generation of the file, to ONE PIPELINE'S projection, and past
    whatever an operator has switched off.

    The generation clause is not an optimisation. The projection deliberately
    holds two generations side by side while a changed file is being re-derived
    (mpa_corpus.retention), and without this line a search would answer out of
    bytes that have already been replaced — quietly, because the older text
    reads exactly like a report.

    Neither is the step clause. Every pipeline publishes its own reading of
    every item since 2026-08-26, so without it a corpus with two graphs offers
    every passage twice — once per graph, both plausible, neither marked.

    The EMPTY key is not in it, and that is the point rather than an omission.
    It means no step claims the row, and a corpus answers with what a
    PUBLISHING NODE put there — otherwise what the agent can retrieve is
    decided by nothing in any graph, a producer that gets re-keyed leaves
    readable rows behind under nobody's name, and the cleanup that later
    collects them changes the answers. A backfill gave the rows written
    before this their publisher; what is still unclaimed is a type no live
    graph publishes.

    Neither is the exclusion clause an optimisation: it is a decision. What it
    leaves out is a row somebody looked at and switched off, per publishing
    step, so the other pipeline's reading of the same item is untouched
    (`mpa_corpus.exclusions`)."""
    types = list(types if types is not None else passage_types())
    if not types:
        # No indexable part type at all: refuse everything rather than answer
        # from every type there is.
        return " AND 1=0", []
    ph = ",".join("?" for _ in types)
    sql = (f" AND {alias}.file_version = d.content_version"
           f" AND {alias}.item_type IN ({ph})"
           # And not a reading an operator has switched off. Here rather than
           # in each arm because this is the one place that says what a data
           # state may retrieve, and an exclusion is that same question asked
           # about one row (`mpa_corpus.exclusions`).
           + exclusions.absent_sql(alias, exclusions.TEXT))
    params = list(types)
    steps = text_steps(filters)
    if steps is not None:
        marks = ",".join("?" for _ in steps)
        sql += f" AND {alias}.step_key IN ({marks})"
        params.extend(steps)
    return sql + as_if_sql(filters, alias), params


def as_if_sql(filters: dict | None, alias: str = "it") -> str:
    """The row-level half of a data state narrowed AS IF
    (`configs.seen_as_if`), for rows of `item_text` under `alias`; empty for
    every other state.

    Two clauses, each only where the state asks for it:

    * a published text needs the aspects of the step whose WORDS it is, not
      only its publisher's — a page a vision model transcribed is published
      under the merge's cheap gate (`item_text.source_step`). An empty source
      is the publisher's own words, which the step list already decided;
    * without what was requested, a row goes where a request ran its publisher
      or the step it quotes for a file that did not want it (`item_demands`,
      the shape `item_exclusions` has and the same kind of clause).

    Spliced rather than bound, like `steps_sql`, so the dense arms can put it
    into statements that bind nothing else.
    """
    view = ((filters or {}).get(STATE) or {}).get("as_if")
    if not view:
        return ""
    sql = ""
    if view.get("open") is not None:
        opened = steps_sql(view["open"], f"{alias}.source_step")
        sql += f" AND ({alias}.source_step = '' OR {opened})"
    if view.get("requested") is False:
        sql += (" AND NOT EXISTS (SELECT 1 FROM item_demands dm"
                f" WHERE dm.item_type = {alias}.item_type"
                f" AND dm.item_id = {alias}.item_id AND dm.in_scope = 0"
                f" AND dm.step_key IN ({alias}.step_key, {alias}.source_step))")
    return sql


# --- What a hit row SAYS about the report it came from -----------------------
#
# Five facts of the MPA's, picked by name in eight SELECTs (`d.mpa_no`,
# `d.doc_type`, `d.project`, a year, a client) and a document-level snippet
# that fell back through `test_object`, `summary`, `title_guess`. A different
# archive got a result list saying nothing about its reports and a citation
# with four empty slots — in the one place a person decides whether a find is
# worth opening, and the one place a model decides whether to read on.
#
# Which facts is a DECLARATION now (`mpa_corpus.fields`, `display`): `title`
# for what the report is called where its file name is not it, `line` for a
# short one that identifies it, `summary` for the sentence that describes it.
# How they are rendered stays each surface's own — a subline joins values, a
# text a model reads labels them, and neither is the other's business.


def fact_fields(filters: dict | None, role: str = "line") -> list:
    """The declared fields a hit row shows in one role, for this data state."""
    from mpa_corpus import fields as declarations

    return declarations.shown(field_json(filters), role)


def facts_sql(filters: dict | None) -> str:
    """The SELECT fragment carrying this state's shown facts, or "".

    Both the `title` and the `line` roles: a row wants what the report is
    CALLED and what identifies it, and they come off the same file row.

    One aliased column per declared fact, quoted because a plugin's field id
    carries its namespace (`docx/author`) and a slash is not a bare SQL alias.
    Empty for a state that declares none — then a hit row is a name and a
    place, which is the whole truth about a corpus nobody has told anything.

    Out of the PROJECTION for every fact, the five with a column on `files`
    included. A column is the PRIMARY pipeline's copy (2026-08-26), so reading
    it here would label a second data state's hits with the first one's
    extraction — in the rows a person reads to decide what to open. The filter
    side has answered out of `file_field_values` since that day for exactly the
    same reason.
    """
    steps = attribute_steps(filters)
    out = ""
    for f in fact_fields(filters, "title") + fact_fields(filters, "line"):
        out += f', {live_value_sql(f.id, steps=steps)} AS "{f.id}"'
    return out


def summary_sql(filters: dict | None) -> str:
    """What a DOCUMENT-level hit says, when the find is the report itself.

    The first declared `summary` field that has something to say, in the order
    they were declared. A corpus that declares none answers with the empty
    string and the row shows its name alone — which is true, and better than
    the filename heuristic that used to sit at the end of this chain and
    repeated the line above it.
    """
    steps = attribute_steps(filters)
    parts = [f"NULLIF({live_value_sql(f.id, steps=steps)}, '')"
             for f in fact_fields(filters, "summary")]
    return f"COALESCE({', '.join(parts)}, '')" if parts else "''"


def as_hit(row, filters: dict | None = None) -> dict:
    """One projected row as a search hit: the address decoded, the facts named.

    The locator arrives as the text it is stored as and leaves as the shape the
    type declared — a hit says what type it is and where in its file it sits,
    and both the model's citation line and the browser's list render that
    through the type's own template.

    `filters` carries the data state, which is what says WHICH facts a row
    shows (`facts_sql`). Without one a hit carries none, which is the same
    permissive default the rest of this module has for a caller that never went
    through `with_state`."""
    hit = dict(row)
    locator = hit.get("locator")
    if isinstance(locator, str):
        try:
            locator = json.loads(locator) if locator else {}
        except ValueError:
            locator = {}
    hit["locator"] = locator or {}
    # The facts this state declares a row shows, gathered under one key and in
    # the declared order, so no surface downstream has to know which they are.
    # Values ride along under their field ids in the row; they are moved rather
    # than copied, because a top-level `mpa_no` beside them is exactly the
    # invitation this change exists to remove.
    for key, role in (("titles", "title"), ("facts", "line")):
        out = []
        for f in fact_fields(filters, role):
            value = hit.pop(f.id, None)
            if value not in (None, ""):
                out.append({"id": f.id, "name": dict(f.name),
                            "value": str(value), "vocabulary": f.vocabulary})
        hit[key] = out
    return hit


def attach_projects(conn, hits: list[dict]) -> list[dict]:
    """Fill in which PROJECT each hit's file belongs to, and where in it.

    One query for a whole page of hits rather than a join in each of the eight
    SELECTs that produce them — the adapters differ per backend and per kind of
    search, and adding a column to all of them to answer one question would
    mean eight places to forget it in.

    Why a hit needs this at all: since a project holds a tree, a match can lie
    in a manuscript, a measurement series or an annex, and five files called
    `zugversuch.csv` in five projects are indistinguishable without it. The
    result list groups by project and names the file inside it, so it needs
    both — and `file_count` tells it whether there is a tree to speak of.
    """
    ids = {h["file_id"] for h in hits if h.get("file_id")}
    if not ids:
        return hits
    marks = ",".join("?" for _ in ids)
    rows = {
        r["id"]: r for r in conn.execute(
            f"""SELECT f.id, f.project_id, f.path_in_project, p.name AS project_name,
                       (SELECT COUNT(*) FROM files f2
                         WHERE f2.project_id = f.project_id
                           AND f2.content_type <> 'inode/directory') AS file_count
                FROM files f JOIN projects p ON p.id = f.project_id
                WHERE f.id IN ({marks})""", tuple(ids))
    }
    for hit in hits:
        row = rows.get(hit.get("file_id"))
        if row is None:
            continue
        hit["project_id"] = row["project_id"]
        hit["project_name"] = row["project_name"]
        hit["path_in_project"] = row["path_in_project"]
        hit["file_count"] = row["file_count"]
    return hits


def place_of(hit: dict, lang: str | None = None) -> str:
    """Where a hit sits, in words — for the text a MODEL reads (the citation
    line, the reranker's candidate list, the retrieval trace) and for every
    list that shows a find beside its report.

    The type that owns the item renders it (`content.render_locator`), and that
    is the whole of it. There was a fallback under this — `S.{page_no}`, read
    straight out of the locator — for the one type that declared no template,
    and it made this function two answers: a rendering for anything a plugin
    owns and a page number for a report. `mpa/page` carries its template now,
    so the host has no opinion left about what a place is called.

    Empty for a hit with no place at all: a whole file, a filename match. The
    report IS the find and the caller already prints its name."""
    return content.render_locator(hit.get("item_type") or "",
                                  hit.get("locator"), lang)


# --- Ordering ----------------------------------------------------------------
#
# A sort key is one of two things, and until 2026-08-29 the difference was not
# drawn: `name` and `length` are properties the HOST has of every file — what a
# report is called and how many parts it fell into — while `date` and `type`
# were two of the MPA's own FACTS, `year` and `doc_type`, written into this
# module under names of their own. So a department that indexes contracts got a
# "Datum" sorting by a year nothing states and no way to sort by its own
# revision, in the one list its people spend the day in.
#
# Now: the host's two, plus one per SORTABLE field the data state declares
# (`mpa_corpus.fields.SORTABLE`). Which is the sentence the filter bar already
# answers to — switching the data set changes what the list can be sorted by,
# because it changes what is known about a file.

#: The orders that are not a field. `relevance` is the BM25 score and exists
#: only for a keyword search; a pure filter listing has none, which is why it
#: is not in here and why a listing needs a default of its own.
HOST_ORDERS = ("name", "length")
DEFAULT_SEARCH_ORDER = "relevance"

#: What marks the rest. An order travels in a saved link and inside a
#: pagination cursor, and which of two things `name` means must not depend on
#: what some graph happens to declare — a field id may perfectly well BE
#: `name`, and a link that quietly changed meaning when a pipeline was edited
#: would be worse than one that stops working. Same reason a result is
#: addressed as `<target_kind>:<id>` and a step as `<run_id>:<node_id>`.
FIELD_ORDER = "field:"


def field_order(order: str | None) -> str:
    """The field id an order names, or "" for one of the host's own."""
    text = str(order or "")
    return text[len(FIELD_ORDER):] if text.startswith(FIELD_ORDER) else ""


def _sortable(catalog: list[dict] | None) -> list[dict]:
    from mpa_corpus import fields as declarations

    entries = declarations.json() if catalog is None else list(catalog)
    return [f for f in entries
            if (f.get("type") or "string") in declarations.SORTABLE]


def list_orders(catalog: list[dict] | None = None) -> tuple[str, ...]:
    """The orders a LISTING offers, as of one data state.

    Every sortable field, whether or not it is a facet: sorting and filtering
    are different questions, and `mpa_no` is the clearest case — nobody wants a
    badge for a report number and everybody wants the list in its order.
    """
    return HOST_ORDERS + tuple(
        FIELD_ORDER + f["id"] for f in _sortable(catalog))


def search_orders(catalog: list[dict] | None = None) -> tuple[str, ...]:
    """The orders a KEYWORD SEARCH offers — the listing's, plus the score."""
    return (DEFAULT_SEARCH_ORDER,) + list_orders(catalog)


def default_list_order(catalog: list[dict] | None = None) -> str:
    """What a listing that names no order is sorted by.

    Newest first, and what "newest" is is the state's first declared `date` —
    else its first `int`, else the report name. It was the constant `date`,
    meaning the year: a corpus that states no date has nothing to be recent by,
    and listing it by name says so, rather than sorting everything by a field
    nobody fills.
    """
    for kind in ("date", "int"):
        for f in _sortable(catalog):
            if (f.get("type") or "") == kind:
                return FIELD_ORDER + f["id"]
    return "name"


def sort_value_sql(field: dict, steps: list[str] | None = None) -> str:
    """The live value of one field, in the shape it SORTS in.

    A comparable field sorts on `file_field_values.num` — the number written
    beside the text (`mpa_corpus.fields.numeric`), which is the whole reason
    that column exists: text orders "100" before "99", and a `CAST` around it
    gets the arithmetic right and an index never. Everything else sorts on the
    text, which for a name is what alphabetical means.
    """
    from mpa_corpus import fields as declarations

    column = "num" if field["type"] in declarations.COMPARABLE else "value"
    return live_value_sql(field["id"], steps=steps, column=column)


def doc_order_sql(order: str, tie: str | None = None,
                  filters: dict | None = None) -> str:
    """ORDER BY clause for a metadata sort.

    `tie` is the within-a-file tie-break of a keyword search, where one report
    contributes several hits: the item's ordinal over the projection
    (`it.ordinal`) — the position a part sits at, which is an order for every
    kind of part and not only for one that counts in pages. A document listing
    passes nothing — there is one row per report and nothing to break.

    `filters` carries the data state, so a field order reads the projection of
    the graph being searched. An order this state cannot answer falls back to
    the name rather than raising: the caller validates first (`_validate_order`
    in the route), and what reaches here anyway is a link or a cursor minted
    before a pipeline was edited — stale, not wrong.

    Sorts that leave a value NULL push the NULLs to the end on both backends (a
    boolean/0-1 sort key sorts non-null first), which is the reading a person
    has of such a list: the reports nobody stated this about are at the bottom,
    whichever direction it runs in.
    """
    tie = f", {tie}" if tie else ""
    by_name = f"{NAME_SQL} ASC{tie}"
    if order == "name":
        return by_name
    if order == "length":
        return f"d.parts DESC, {NAME_SQL}{tie}"
    field = field_catalog(filters).get(field_order(order))
    if field is None:
        return by_name
    value = sort_value_sql(field, attribute_steps(filters))
    # Descending where "newest / highest first" is what a reader means by
    # sorting on it, ascending for a word — a list of clients runs A to Z.
    direction = "DESC" if field["type"] in ("int", "date") else "ASC"
    return f"({value} IS NULL), {value} {direction}, {NAME_SQL}{tie}"


# --- Cursor codec (opaque, base64url JSON) -----------------------------------
#
# The pagination cursor is an opaque token the client passes back verbatim. It
# carries EVERYTHING needed to reproduce the next page deterministically: the
# mode, the RESOLVED full-text query (the search ladder's winning query incl.
# the computed spelling/synonym/material variants — so page 2 does not recompute
# and possibly diverge), the filters, the order and the offset. Encoding it
# keeps the wire format free to change without touching the client.
_CURSOR_VERSION = 1


def encode_cursor(data: dict) -> str:
    # Everything needed to reproduce the page, and nothing that can be worked
    # out again. The field catalogue is the second kind: it is a function of
    # the graph the state already names (`with_state` refills it), and putting
    # a dozen declarations with names and vocabularies into every "next page"
    # link would be a kilobyte of URL restating what the server can read.
    state = data.get("filters", {}).get(STATE) if data.get("filters") else None
    if isinstance(state, dict) and "fields" in state:
        data = {**data, "filters": {**data["filters"],
                                    STATE: {k: v for k, v in state.items()
                                            if k != "fields"}}}
    raw = json.dumps({"v": _CURSOR_VERSION, **data}, ensure_ascii=False,
                     separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> dict:
    """Opaque cursor -> its payload dict. Raises ValueError on anything that is
    not a current, well-formed cursor (the route turns that into a 400)."""
    try:
        pad = "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode((cursor + pad).encode()).decode()
        data = json.loads(raw)
    except Exception as exc:
        raise ValueError("malformed cursor") from exc
    if not isinstance(data, dict) or data.get("v") != _CURSOR_VERSION:
        raise ValueError("unsupported cursor version")
    return data


def snippet_hits(snippet: str | None) -> list[str]:
    """Marked found terms (>>…<<) of an FTS snippet -- basis of the yellow
    hit marking a viewer paints over its own text layer. The hint
    ">>Match in filename<<" is not a hit in the page text and is skipped;
    duplicates (case-insensitive) too."""
    hits: list[str] = []
    seen: set[str] = set()
    for word in _MARK_RE.findall(snippet or ""):
        word = word.strip()
        core = word.lower()
        if not word or core == "match in filename" or core in seen:
            continue
        seen.add(core)
        hits.append(word)
    return hits

#: The keys of a filter dict that are NOT a field. Everything else is one, and
#: is answered by the same predicate over `file_field_values` — see
#: `_filter_sql`, which had seven hand-written clauses until 2026-08-29.
_STRUCTURAL = ("file_id", "_ast", STATE, CHAT_FILES, "_visible")

#: The suffixes that turn a field name into a COMPARISON. One control in the
#: interface (a from/to pair) drives two parameters, and it does so for any
#: comparable field rather than only for the year: `year_from`/`year_to` was
#: two clauses of its own, and a deployment whose reports carry a `revision`
#: got no range for it.
_BOUNDS = {"_from": ">=", "_to": "<="}


def _filter_values(v) -> list[str]:
    """Filter value -> list of values. Multi-select (meeting 2026-07-14) comes
    as a list or comma-separated string; single values stay single values."""
    if isinstance(v, (list, tuple)):
        vals = [str(x).strip() for x in v]
    else:
        vals = [x.strip() for x in str(v).split(",")]
    return [x for x in vals if x]


def _as_field(key: str, catalog: dict[str, dict]) -> tuple[dict | None, str]:
    """A filter key -> the field it names and the comparison it asks for.

    `("year_from", …)` is the field `year` and `>=`; a bare key is the field
    itself and no comparison. A key naming nothing the state declares answers
    (None, "") and is IGNORED — a filter dict comes over the wire and reaches
    here after a pipeline may have stopped declaring the field it names, and
    dropping the clause is the only reading that does not silently widen or
    narrow the result.
    """
    field = catalog.get(key)
    if field is not None:
        return field, ""
    for suffix, op in _BOUNDS.items():
        if key.endswith(suffix):
            field = catalog.get(key[:-len(suffix)])
            if field is not None and field["type"] == "int":
                return field, op
    return None, ""


#: `spelled`'s group when the caller names none: the search's own
#: (`rings.group_of`).
_SEARCHING = object()


def _field_clause(field: dict, op: str, value, steps,
                  group=_SEARCHING) -> tuple[str, list]:
    """One field filter -> its EXISTS over the live values, and its parameters.

    Three shapes, and they are the three the six hand-written clauses had
    between them: a comparison for an `int`, an `IN` for a closed list, a
    `LIKE` for free text. Which one a field gets is its declared TYPE and not
    its name, so a deployment that declares a `revision` gets the range and a
    `client` gets the substring match without a line here.
    """
    if op:
        # A bound reads the NUMBER beside the text, so the comparison is
        # arithmetic and an index can serve it — it was a `CAST` around a
        # correlated subselect, evaluated once per file of the corpus. An
        # EXISTS like the other two shapes, which also makes it NULL-safe: a
        # file that states nothing is outside the range rather than unknown.
        num = _bound(field, value)
        if num is None:
            return "", []
        return (f" AND EXISTS (SELECT 1 FROM file_field_values v"
                f" WHERE v.file_id = d.id AND v.field = ?"
                f" AND {steps_sql(steps)} AND v.num {op} ?)",
                [field["id"], num])
    values = _filter_values(value)
    if not values:
        return "", []
    exists = (" AND EXISTS (SELECT 1 FROM file_field_values v"
              " WHERE v.file_id = d.id AND v.field = ?"
              f" AND {steps_sql(steps)}")
    if field["type"] in ("enum", "multi"):
        values = spelled(field, values, group)
        marks = ",".join("?" * len(values))
        return exists + f" AND v.value IN ({marks}))", [field["id"], *values]
    # Free text: a substring, and a multi-valued request is OR-ed rather than
    # refused — the badge sends one, a hand-written call may send several.
    likes = " OR ".join("v.value LIKE ?" for _ in values)
    return (exists + f" AND ({likes}))",
            [field["id"], *(f"%{v}%" for v in values)])


def spelled(field: dict, values: list[str], group=_SEARCHING) -> list[str]:
    """The requested values with their other spellings (2026-11-30; from the
    search rings since 2026-12-04): the members of a value's ring and the
    value a member spells, within the vocabulary groups the field names,
    compared folded and without separators (`mpa_corpus.vocabulary`). So
    `material:"<member>"` finds files stored under the value, and the value
    finds files stored under a member, as this group's rings say (`group`,
    else the search's own, `rings.group_of`). A ring writes its members
    lowercased, so the field's stored spellings of the same key join them.
    The values unchanged for a field without a vocabulary or without a ring,
    so the clause is the plain `IN` it always was."""
    from mpa_corpus import fields as catalog
    from mpa_corpus import vocabulary
    groups = [g for g, _, _ in catalog.vocabulary_groups(field.get("vocabulary") or "")]
    if not groups:
        return values
    from backend.data import connect
    from backend.data.search import rings
    if group is _SEARCHING:
        group = rings.group_of(None)
    out: list[str] = []
    for value in values:
        for s in vocabulary.spellings(connect, groups, str(value), group):
            if s not in out:
                out.append(s)
    if len(out) > len(values):
        out += _stored_spellings(field, out)
    return out


def _stored_spellings(field: dict, spellings: list[str]) -> list[str]:
    """The field's stored values that spell one of `spellings` another way
    (case, spaces, separators: `vocabulary.wnorm`) and are not among them."""
    from mpa_corpus import vocabulary
    from backend.data import connect
    field_id = field.get("id") or field.get("attribute")   # a query-language spec
    if not field_id:
        return []
    keys = {vocabulary.wnorm(s) for s in spellings}
    conn = connect()
    try:
        stored = [r["value"] for r in conn.execute(
            "SELECT DISTINCT value FROM file_field_values WHERE field = ?",
            (field_id,)).fetchall()]
    finally:
        conn.close()
    return [v for v in stored
            if v not in spellings and vocabulary.wnorm(str(v)) in keys]


def _bound(field: dict, value) -> float | None:
    """One end of a range, on the same number line the rows are stored on.

    Through `fields.numeric`, so what a bound means is decided in the one place
    that decided what the stored number means. A bound that is not a number of
    this field's kind drops the clause: it arrives over the wire, and widening
    or narrowing a result because a link is malformed is worse than ignoring
    it — the same reading `_as_field` gives an unknown key.
    """
    from mpa_corpus import fields as declarations

    return declarations.numeric(
        declarations.Field(field["id"], type=field["type"]), value)


def _filter_sql(filters: dict | None,
                holdings: bool = True) -> tuple[str, list]:
    """Filter dict -> WHERE addendum + parameters. Unknown keys are ignored;
    an enum field allows multi-select (IN list). Standard SQL -- runs on both
    backends (PgConnection translates ? -> %s).

    Always within the holdings (`holdings_sql`), so a chat's own files are
    found only by that chat. `holdings=False` leaves that clause to the
    caller — the dense arms mask it on their own (`embeddings._hidden_docs`).

    ONE loop over the fields the data state declares, since 2026-08-29. It was
    The `doc_type` argument that stood beside `filters` is gone with them
    (2026-08-29): a convenience parameter for ONE of this archive's fields,
    threaded through four signatures and a command-line flag, when the dict
    beside it takes any field the data state declares.

    It was seven hand-written clauses — `doc_type`, four tag categories in a
    module constant, `customer`, and the year's two bounds — which between them
    said the same `EXISTS` over `file_field_values` three ways. What decided
    which way was the NAME of the filter, so the set of filterable facts was
    fixed at the moment this file was written, and a department whose reports
    have a client and a revision instead of a customer and a test date got
    neither.
    """
    steps = attribute_steps(filters)
    catalog = field_catalog(filters)
    # Whose rings spell a vocabulary value (`spelled`).
    from backend.data.search import rings
    group = rings.group_of(filters)
    filters = dict(filters or {})
    sql, params = "", []
    if filters.get("file_id"):
        # Single-report scope (agent search_document, find_figures): restrict
        # to one file, BY ID. It was `d.filename = ?` — a name, which in a tree
        # of projects is not an identity: two projects may both hold a
        # `Bericht.pdf`, so scoping to "the report the user named" searched
        # both. And a file a plugin put in the tree has no `filename` at all,
        # only a `name`, so scoping to one of those found nothing and said so
        # as "no hits in that report". The tools resolve the name to a row
        # before they get here; what travels is what they resolved it to.
        sql += " AND d.id = ?"
        params.append(int(filters["file_id"]))
    for key in sorted(filters):
        if key in _STRUCTURAL or not filters.get(key):
            continue
        field, op = _as_field(key, catalog)
        if field is None:
            continue
        clause, values = _field_clause(field, op, filters[key], steps,
                                       group)
        sql += clause
        params += values
    if filters.get("_ast"):
        # Advanced search (docs/spec.md §10): the filter part of a query-language AST,
        # with its own boolean structure. It rides in the filter dict so every
        # caller of _filter_sql — page search, document list, agent tools — gets
        # it without a second plumbing path. Compiling here also means the
        # pagination cursor carries the AST, not a flattened copy of it.
        from backend.data.search.lang import compile_ast
        compiled = compile_ast(filters["_ast"],
                               {"attributes": steps,
                                "group": group,
                                "text": text_steps(filters),
                                # WHICH fields exist, so `verfahren:` means
                                # what this data state's graph declared and
                                # not what the engine was compiled with.
                                "fields": (filters.get(STATE) or {}).get(
                                    "fields")})
        sql += compiled.sql
        params += compiled.params
    if holdings:
        clause, values = holdings_sql(filters)
        sql += clause
        params += values
    return sql, params


# --- Per-query timeout (docs/spec.md §10) ----------------------------------------
#
# An advanced query can be arbitrarily shaped by the user, so it needs a ceiling
# that is enforced by the database, not by good intentions: a leading wildcard
# over a large vocabulary or a deeply bracketed filter tree must degrade into a
# message, never into a hanging UI. Both backends can interrupt themselves —
# SQLite through a progress handler, Postgres through statement_timeout.
QUERY_TIMEOUT_S = float(os.environ.get("MPA_QUERY_TIMEOUT_S", "10"))


class QueryTimeout(Exception):
    """The query hit the ceiling. The caller answers with a message, not a hang."""


@contextmanager
def query_timeout(conn, seconds: float = QUERY_TIMEOUT_S):
    """Interrupt whatever runs inside after `seconds`, on either backend."""
    if seconds <= 0:
        yield
        return
    handler = getattr(conn, "set_progress_handler", None)
    if handler is not None:                     # SQLite
        deadline = time.monotonic() + seconds
        # The handler runs every N virtual-machine instructions; returning
        # non-zero aborts the statement with OperationalError("interrupted").
        handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
        try:
            yield
        except sqlite3.OperationalError as exc:
            if "interrupt" in str(exc).lower():
                raise QueryTimeout(str(exc)) from exc
            raise
        finally:
            handler(None, 0)
        return
    try:                                        # Postgres
        conn.execute(f"SET statement_timeout = {int(seconds * 1000)}")
        yield
    except Exception as exc:                    # psycopg QueryCanceled and kin
        if type(exc).__name__ in ("QueryCanceled", "QueryCanceledError"):
            raise QueryTimeout(str(exc)) from exc
        raise
    finally:
        try:
            conn.execute("SET statement_timeout = 0")
        except Exception:                       # a dead connection needs no reset
            pass


def list_documents(conn, filters: dict | None, limit: int = 20, offset: int = 0,
                   order: str = "") -> tuple[list[dict], int]:
    """List reports at document level by metadata filters -- without a
    full-text query (FTS5 MATCH requires one; here the document level is the
    right thing). Common basis for /api/search (with or without q) and the agent
    tool filter_reports. Filter keys as in _filter_sql; filters may be empty/None
    -- then it lists the whole corpus (the list-all path). order is one of
    `list_orders(...)`; empty means this state's default. offset/limit
    paginate.

    Returns (reports, total) -- the total shows whether the list is capped.
    Field shape as the passage hits (score=0), so UI and callers do not need
    two hit shapes: each row addresses the FILE itself, which is what a
    document listing lists — and therefore carries no page, because a report is
    not on a page.

    **One row per PROJECT, not per file** (2026-08-21). A project has a tree
    below it since stage 1, and enumerating `files` listed every leaf of it:
    the folders came back as rows with no name, no bytes and no metadata — 52
    blank lines under fourteen reports — and a manuscript, a measurement series
    and an annex each claimed a place beside the report they belong to. So the
    row is the project's PRIMARY file (the report), and what else the project
    holds arrives through `file_count` and is fetched, as a tree, when someone
    opens it. A project whose primary was never set falls back to its
    lowest-numbered file rather than dropping out of the corpus.

    The filters therefore apply to the primary. That is the point of a project
    listing: `doc_type:Bericht` asks for reports of that type, not for every
    `.tex` in a tree whose name happens to contain the word."""
    filters = with_state(conn, filters)
    order = order or default_list_order(field_json(filters))
    fsql, fparams = _filter_sql(filters)
    steps = attribute_steps(filters)
    # The folder marker is spelled out rather than bound: this string is used
    # for the COUNT and the SELECT with one parameter list, and a value in the
    # middle of it would have to be threaded through both. It is
    # `mpa_corpus.tree.FOLDER`.
    base = ("FROM files d"
            " JOIN projects pr ON pr.id = d.project_id"
            " WHERE d.content_type <> 'inode/directory'"
            "   AND d.id = COALESCE(pr.primary_file_id,"
            "        (SELECT MIN(f2.id) FROM files f2"
            "          WHERE f2.project_id = pr.id"
            "            AND f2.content_type <> 'inode/directory'))" + fsql)
    total = conn.execute(f"SELECT COUNT(*) {base}", fparams).fetchone()[0]
    rows = conn.execute(
        f"""SELECT {NAME_SQL} AS filename, d.storage_ref,
                   d.parts AS doc_parts, d.part_type AS doc_part_type
                   {facts_sql(filters)},
                   d.id AS file_id, d.content_version AS file_version,
                   d.id AS item_id, 0 AS ordinal, '' AS locator,
                   {summary_sql(filters)} AS snippet,
                   0.0 AS score
            {base}
            ORDER BY {doc_order_sql(order, filters=filters)}
            LIMIT ? OFFSET ?""",
        (*fparams, limit, offset),
    ).fetchall()
    hits = []
    for row in rows:
        h = dict(row)
        h["item_type"] = content.FILE
        h["snippet"] = (h["snippet"] or "")[:300]
        hits.append(as_hit(h, filters))
    return hits, total


# --- Tolerant search: spelling variants, synonyms, typos --------------------
#
# The FTS index is built with unicode61/remove_diacritics: umlauts there are
# folded to a/o/u, ß stays ß. The variants per term therefore cover:
# ue/ae/oe spelling, ss<->ß, synonym rings (technical term, abbreviation, DE/EN,
# word swaps of a compound) and typos (FTS5: via the
# vocabulary; Postgres: via its vocabulary `item_terms`). The rings and the folding are
# backend-neutral and therefore live here.

# The rings themselves (synonyms, abbreviations, material equivalences) are
# data per group, not code (2026-11-30): `backend.data.search.rings`, seeded
# from `seed/search_rings.json`. What stays here is generic: the folding.

# Folding and the comparison key of a designation are shared with the
# vocabulary's aliases (`mpa_corpus.vocabulary`), so a ring and an alias
# compare spellings the same way.
from mpa_corpus.vocabulary import fold as _fold  # noqa: E402
from mpa_corpus.vocabulary import wnorm as _wnorm  # noqa: E402


def _spelling_variants(f: str) -> set[str]:
    """ue/ae/oe- and ss/ß spelling variants of a folded term."""
    v = {f}
    for a, b in (("ue", "u"), ("ae", "a"), ("oe", "o")):
        if a in f:
            v.add(f.replace(a, b))
    for w in list(v):
        for a, b in (("ss", "ß"), ("ß", "ss")):
            if a in w:
                v.add(w.replace(a, b))
    return v


_UMLAUTS = (("ü", "ue"), ("ä", "ae"), ("ö", "oe"))


def _unfolded_variants(w: str) -> set[str]:
    """Spelling variants of a lowercased, UNFOLDED term for an index that keeps
    umlauts: the term itself, ü<->ue, ss<->ß, and the folded form (u for ü) as
    the unicode61 index would hold it."""
    v = {w, _fold(w)}
    for a, b in _UMLAUTS:
        for x in list(v):
            if a in x:
                v.add(x.replace(a, b))
            if b in x:
                v.add(x.replace(b, a))
    for x in list(v):
        for a, b in (("ss", "ß"), ("ß", "ss")):
            if a in x:
                v.add(x.replace(a, b))
    return v


# Stopwords removed before the search (meeting 2026-07-14) -- users type whole
# questions into the search field, and "welche" or "gibt" dilute the AND of
# the search ladder. Also basis of the keyword fallback in rag.py.
STOPWORDS = frozenset(
    "der die das den dem des ein eine einer eines einem einen und oder aber auch "
    "als bei mit von zum zur zu für auf aus nach über unter durch gegen ohne um "
    "welche welcher welches was wie wann warum wo wer gab gibt es sind ist war "
    "waren wurde wurden werden kann können hat haben sich nicht kein keine im in "
    "am an dass wenn dann noch nur schon mal je desto etwa ggf bzw sowie".split()
)
# Compared against folded terms, so "für" and "fur" are both a stopword.
_STOP_F = frozenset(_fold(w) for w in STOPWORDS)


def _terms(raw: str) -> list[str]:
    return [t for t in re.split(r"\s+", raw.strip()) if re.search(r"\w", t)]


def _core_terms(raw: str) -> tuple[list[str], list[str]]:
    """Split search terms into (core terms, removed stopwords). If the input
    consists ONLY of stopwords, it stays untouched."""
    terms = _terms(raw)
    core = [t for t in terms if _fold(t) not in _STOP_F]
    if not core:
        return terms, []
    return core, [t for t in terms if _fold(t) in _STOP_F]


_LIKE_ESCAPE = str.maketrans({"\\": r"\\", "%": r"\%", "_": r"\_"})


def _file_hits(conn, terms: list[str], filters: dict | None = None,
               limit: int = 5) -> list[dict]:
    """Reports whose name or one of their columns contains ALL search terms
    (meeting 2026-07-14: filenames must be findable). '*' in the term acts as
    a wildcard. Hit shape as the passage search, and its address is the FILE
    itself — an item of type `mpa/file` with an empty locator, because what
    matched is the report and not a place in it. Standard SQL (LIKE) --
    backend-neutral."""
    if not terms:
        return []
    conds, params = [], []
    words = name_text_sql()
    for t in terms:
        pattern = "%" + t.translate(_LIKE_ESCAPE).replace("*", "%") + "%"
        conds.append(f"({words} LIKE ? ESCAPE '\\')")
        params.append(pattern)
    fsql, fparams = _filter_sql(filters)
    steps = attribute_steps(filters)
    rows = conn.execute(
        f"""SELECT {NAME_SQL} AS filename, d.storage_ref,
                   d.parts AS doc_parts, d.part_type AS doc_part_type
                   {facts_sql(filters)},
                   d.id AS file_id, d.content_version AS file_version,
                   d.id AS item_id, 0 AS ordinal, '' AS locator,
                   {summary_sql(filters)} AS title
            FROM files d
            WHERE {' AND '.join(conds)}{fsql}
            ORDER BY {doc_order_sql(default_list_order(
                field_json(filters)), filters=filters)}
            LIMIT ?""",
        (*params, *fparams, limit),
    ).fetchall()
    hits = []
    for row in rows:
        h = dict(row)
        title = h.pop("title")
        h["item_type"] = content.FILE
        h["snippet"] = (">>Match in filename<<"
                        + (f" — {title[:200]}" if title else ""))
        h["score"] = 0.0
        h["file_match"] = True
        hits.append(as_hit(h, filters))
    return hits


# --- The one search ladder, backend-neutral via an adapter module ------------

def run_ladder(adapter, conn, query: str, limit: int = 10,
               filters: dict | None = None,
               order: str = DEFAULT_SEARCH_ORDER, lang: str = DEFAULT_LANG,
               exclude: list[str] | None = None, no_file_hits: bool = False,
               strict: bool = False,
               ) -> tuple[list[dict], list[str], list[dict], str | None]:
    """Traced entry point of the search ladder — the ONE retrieval choke point
    of the backend (UI search, agent `search` tool, reranker, embeddings), so a
    single span here covers every retrieval. The rung trace the ladder builds
    anyway goes into the span outputs: which rung won, how many hits per rung,
    which expansions were applied — no step hidden, same as in the UI.

    The logic lives in _run_ladder; see there for the ladder itself."""
    # Whose projection this reads, resolved once for the whole ladder — six
    # rungs, a filename step and a filter compilation, all of which would
    # otherwise each ask the database which pipeline is primary.
    filters = with_state(conn, filters)
    # The query in the spelling the stored text is in (`mpa_corpus.spelling`):
    # a pasted ∆K finds the ΔK the store holds, a µm the μm.
    query = spell(query)
    exclude = [spell(term) for term in exclude] if exclude else exclude
    with tracing.span("retrieval", tracing.RETRIEVER) as span:
        tracing.set_inputs(span, {
            "query": query, "limit": limit, "filters": filters, "order": order,
            "exclude": exclude, "no_file_hits": no_file_hits,
            "strict": strict,
            # adapter is the sqlite/postgres module (registry.get_adapter)
            "backend": adapter.__name__.rsplit(".", 1)[-1]})
        hits, hints, ladder, resolved = _run_ladder(
            _Ladder(adapter, conn, limit, filters, order, lang, exclude),
            query, no_file_hits=no_file_hits, strict=strict)
        tracing.set_outputs(span, {
            "hits": len(hits), "resolved_query": resolved, "hints": hints,
            "ladder": [{k: v for k, v in step.items() if k != "detail"}
                       for step in ladder],
            "top": [f"{h['filename']} {place_of(h, lang)}".strip()
                    for h in hits[:10]]})
        return hits, hints, ladder, resolved


class _Ladder:
    """One run of the search ladder: what it searches with, the rung trace it
    builds and the hints that apply to every outcome."""

    def __init__(self, adapter, conn, limit: int, filters: dict | None,
                 order: str, lang: str, exclude: list[str] | None) -> None:
        self.adapter, self.conn, self.limit = adapter, conn, limit
        self.filters, self.order, self.lang = filters, order, lang
        self.exclude = exclude
        self.ladder: list[dict] = []
        self.base_hints: list[str] = []
        self.file_hits: list[dict] = []

    def step(self, node: str, label: str, **rest) -> None:
        self.ladder.append({"node": node, "label": label, **rest})

    def gate(self, fts_query: str) -> str:
        """Append the exclusions to a rung's query (backend-specific syntax)."""
        return (self.adapter.exclude_expr(fts_query, self.exclude)
                if self.exclude else fts_query)

    def rung(self, node: str, label_key: str, fts_query: str) -> list[dict]:
        """Run one full-text rung (exclusions appended by the caller) and
        record it in the trace."""
        t0 = time.time()
        hits = self.adapter.run_prepared(self.conn, fts_query, self.limit,
                                         self.filters, order=self.order)
        self.step(node, t(label_key, self.lang), query=fts_query,
                  count=len(hits), duration_s=round(time.time() - t0, 3),
                  status="done" if hits else "empty")
        return hits

    def skip(self, rungs: tuple[str, ...], reason: str) -> None:
        for node in rungs:
            self.step(node, t(f"search.step.{node}", self.lang),
                      status="skipped", reason=reason)

    def combined(self, part_hits: list[dict]) -> list[dict]:
        """Prepend the filename hits; a hit into the file's FIRST part keeps
        precedence, because it says the same thing with a real snippet.

        The first part rather than "page 1": the file rung addresses the file
        itself and a passage hit addresses a part of it, so the two are never
        the same item and comparing addresses would suppress nothing. An
        ordinal of 0 or 1 is where a file starts, whatever its parts are
        called."""
        if not self.file_hits:
            return part_hits
        opens = {h["filename"] for h in part_hits if (h.get("ordinal") or 0) <= 1}
        front = [h for h in self.file_hits if h["filename"] not in opens]
        return front + part_hits


def _same_find(hit: dict) -> tuple:
    """What makes two hits the same find."""
    return (hit.get("item_type"), hit.get("item_id"), hit.get("filename"))


def _drop_stopwords(lad: _Ladder, query: str) -> str:
    # Step 0: remove stopwords (meeting 2026-07-14) -- whole questions in
    # the search field should not fail on the AND over "welche"/"gibt".
    # This one runs in strict mode too: it drops pure filler, brings in no
    # foreign vocabulary, and says which words it dropped. Switching it off
    # would only turn a question typed into the query language into a silent
    # zero-result.
    lang = lad.lang
    core, stopwords = _core_terms(query)
    if stopwords:
        query = " ".join(core)
        lad.base_hints.append(t("search.hint.stopwords", lang,
                                words=", ".join(stopwords)))
        lad.step("stopwords", t("search.step.stopwords", lang),
                 count=len(stopwords), status="done",
                 detail=[t("search.step.stopwords.removed", lang,
                           words=", ".join(stopwords)),
                         t("search.step.stopwords.searched", lang, query=query)])
    return query


def _file_rung(lad: _Ladder, query: str, no_file_hits: bool) -> None:
    # Step 0b: filename/MPA no (document level) -- reports are also findable
    # via their filename (meeting 2026-07-14). `no_file_hits` switches this
    # rung off: whoever writes `inhalt:riss` has said that a report must
    # carry the word in its TEXT, so its filename must not qualify it.
    lang = lad.lang
    t0 = time.time()
    if no_file_hits:
        lad.step("file", t("search.step.file", lang), count=0, status="skipped",
                 reason=t("search.skip.content_only", lang))
    else:
        lad.file_hits = _file_hits(lad.conn, _terms(query), filters=lad.filters)
        lad.step("file", t("search.step.file", lang), count=len(lad.file_hits),
                 duration_s=round(time.time() - t0, 3),
                 status="done" if lad.file_hits else "empty")
    if lad.file_hits:
        lad.base_hints.append(t("search.hint.file_hits", lad.lang,
                                count=len(lad.file_hits)))


def _wildcard_path(lad: _Ladder, query: str):
    """Asterisk path: pattern instead of synonym rewriting."""
    t0 = time.time()
    groups, wc_hints = lad.adapter.wildcard_groups(lad.conn, query, lang=lad.lang)
    lad.step("wildcard", t(lad.adapter.WILDCARD_LABEL_KEY, lad.lang),
             count=len(groups), duration_s=round(time.time() - t0, 3),
             detail=wc_hints or None,
             status="done" if groups else "empty")
    if not groups:
        return lad.combined([]), lad.base_hints, lad.ladder, None
    q_and = lad.gate(" AND ".join(groups))
    hits = lad.rung("wc-and", "search.step.wc_and", q_and)
    resolved = q_and
    if not hits and len(groups) > 1:
        q_or = lad.gate(" OR ".join(groups))
        hits = lad.rung("wc-or", "search.step.wc_or", q_or)
        resolved = q_or
    return lad.combined(hits), lad.base_hints + wc_hints, lad.ladder, resolved


def _variant_groups(lad: _Ladder, query: str):
    t0 = time.time()
    from backend.data.search import rings
    groups, synonyms, materials, corrections, typo_detail = \
        lad.adapter.variant_groups(
            lad.conn, query, lang=lad.lang,
            rings=rings.compiled(lad.conn, rings.group_of(lad.filters)))
    lang = lad.lang
    lad.step("variants", t("search.step.variants", lang),
             count=len(groups), duration_s=round(time.time() - t0, 3),
             detail=([t("search.detail.synonyms", lang, value=s) for s in synonyms]
                     + [t("search.detail.materials", lang, value=w)
                        for w in materials]
                     + typo_detail
                     or None),
             status="done" if groups else "empty")
    return groups, synonyms, materials, corrections


def _variant_path(lad: _Ladder, query: str, exact: list[dict], exq: str):
    """The variant rungs: spelling variants, synonyms and materials joined
    with AND, relaxed to OR when that finds nothing."""
    lang = lad.lang
    groups, synonyms, materials, corrections = _variant_groups(lad, query)
    if not groups:
        lad.skip(("and", "or"), t("search.skip.no_terms", lang))
        return lad.combined(exact), lad.base_hints, lad.ladder, exq

    expansions = ([t("search.hint.synonyms", lang, value=s) for s in synonyms]
                  + [t("search.hint.materials", lang, value=w)
                     for w in materials]
                  + corrections)
    # No implicit AND after a bracket group -- hence the explicit AND
    # ("(a OR b) (c)" is a syntax error in the FTS5 parser).
    q_and = lad.gate(" AND ".join(groups))
    hits = lad.rung("and", "search.step.and", q_and)
    if hits:
        lad.skip(("or",), t("search.skip.and_hits", lang))
        # Did the rewriting actually find something the exact rung did not?
        # Compared by ADDRESS: two hits are the same find when they are the
        # same item, which is the only comparison that holds for a kind of part
        # that has no page number to compare.
        expanded = ({_same_find(h) for h in hits}
                    != {_same_find(h) for h in exact})
        hints = ([t("search.hint.expanded_and", lang)] + expansions
                 if expanded else [])
        return lad.combined(hits), lad.base_hints + hints, lad.ladder, q_and
    q_or = lad.gate(" OR ".join(groups))
    hits = lad.rung("or", "search.step.or", q_or)
    if hits:
        return (lad.combined(hits), lad.base_hints
                + [t("search.hint.expanded_or", lang)] + expansions,
                lad.ladder, q_or)
    return lad.combined([]), lad.base_hints + corrections, lad.ladder, None


def _run_ladder(lad: _Ladder, query: str, *, no_file_hits: bool = False,
                strict: bool = False,
                ) -> tuple[list[dict], list[str], list[dict], str | None]:
    """Search ladder for the UI: stopwords out -> filename/MPA no ->
    (asterisk path OR exact -> variants (AND) -> variants (OR)).
    Returns (hits, hints about applied expansions, search-ladder trace,
    resolved query). The resolved query is the winning rung's full-text query
    (with all computed variants baked in) -- the pagination cursor carries it so
    the next page reproduces exactly this result set (None if only filename hits
    matched or nothing did). order sorts the hits, lang localizes the hints.

    The steps are backend-neutral; the full-text primitives come from `adapter`
    (sqlite | postgres), which `registry.get_adapter()` selects once:
      adapter.build_exact_query(raw)          -> backend query for the exact step
      adapter.run_prepared(conn, q, limit, f) -> run a finished backend query
      adapter.variant_groups(conn, raw, lang)  -> (groups, synonyms, materials,
                                                  corrections, typo_detail)
      adapter.wildcard_groups(conn, raw, lang) -> (groups, hints)
      adapter.WILDCARD_LABEL_KEY               -> i18n key of the asterisk step

    The variant step ALWAYS runs (not only at zero exact hits): an
    abbreviation and its spelled-out forms lie side by side in the corpus --
    whoever searches only one spelling would otherwise get only its subset. The
    exact hits are a subset of the variant hits; hints appear only when the
    expansion actually finds more.

    If the input contains asterisks, the wildcard path runs instead of the
    variant steps -- whoever gives a pattern wants no synonym rewriting.

    The trace drives the decision tree of the UI: per step node/label,
    status (done | empty | skipped), query, count, duration_s and for skipped
    steps the reason -- no step is hidden.

    `exclude` holds full-text terms that must NOT occur (the negated text terms
    of the advanced search, docs/spec.md §10: negation is a hard gate). They are
    appended to EVERY rung's query, so no rung can bring an excluded hit back
    in, and they are part of the resolved query the cursor carries.

    `strict` stops after the exact rung: no spelling variants, no synonyms, no
    material equivalence, no typo correction, no relaxation of AND to OR. That
    is the query language's default -- whoever writes `inhalt:zugversuch` wants
    that word, not "tensile test". The tolerance is not lost, it is opt-in: a
    `~` on a term turns it back on (backend.data.search.lang, Compiled.expand).
    Stopword removal is NOT part of this: it drops filler, not meaning, and it
    names what it dropped."""
    if '"' not in query:
        query = _drop_stopwords(lad, query)
        _file_rung(lad, query, no_file_hits)

    if "*" in query and '"' not in query:
        return _wildcard_path(lad, query)

    exq = lad.gate(lad.adapter.build_exact_query(query))
    exact = lad.rung("exact", "search.step.exact", exq)
    if strict or '"' in query:
        # Two reasons not to rewrite: a phrase is quoted for a reason, and the
        # query language is the mode where the user says what they mean. The
        # variant rungs (spelling variants, DE/EN synonyms, material
        # equivalence, typo correction) are the tolerance of the plain search
        # field; `wort~` asks for them back.
        reason = t("search.skip.strict" if strict else "search.skip.phrase",
                   lad.lang)
        lad.skip(("variants", "and", "or"), reason)
        return lad.combined(exact), lad.base_hints, lad.ladder, exq
    return _variant_path(lad, query, exact, exq)
