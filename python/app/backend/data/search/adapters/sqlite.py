"""FTS5 adapter of the search (MPA_DB_BACKEND=sqlite).

The backend-specific primitives of the search ladder for SQLite FTS5: MATCH,
bm25(), snippet() and the typo correction via the FTS vocabulary (fts5vocab
as a TEMP table -- no write access to the file, important with a concurrently
running ingest). The backend-neutral logic (rings, folding, filters, ladder)
lives in shared.py; run_ladder calls the functions defined here as `adapter`.
"""
from __future__ import annotations

import difflib
import re

from backend.data.search import shared
from backend.i18n import t

# i18n key of the asterisk step in the search-ladder trace (backend-dependent).
WILDCARD_LABEL_KEY = "search.step.wildcard.sqlite"

# The passage search reads the generic projection, not `pages`: `item_text`
# carries the file, the generation, the ordinal and the locator beside the
# text, so a hit says where it is without this SQL knowing what kind of thing
# it hit. `items_fts` is external-content over it (content='item_text'), which
# is why the join is on the fts rowid and why nothing here writes.
def _base_sql(filters: dict | None = None) -> str:
    """The hit row of one BM25 match, for the data state this read runs
    against. A function and not a constant since 2026-08-26: the file's own
    facts are projected per pipeline now, so they are read out of the same
    state's rows as the hit is — and WHICH facts a row carries is that state's
    declaration since 2026-08-29 (`shared.facts_sql`)."""
    return f"""
    SELECT {shared.NAME_SQL} AS filename, d.storage_ref,
           d.parts AS doc_parts, d.part_type AS doc_part_type
           {shared.facts_sql(filters)},
           it.item_type, it.item_id, it.file_id, it.file_version,
           it.ordinal, it.locator,
           snippet(items_fts, 0, '>>', '<<', ' … ', 18) AS snippet,
           bm25(items_fts) AS score
    FROM items_fts
    JOIN item_text it ON it.id = items_fts.rowid
    JOIN files d ON d.id = it.file_id
    WHERE items_fts MATCH ?
"""


def build_exact_query(raw: str, any_term: bool = False) -> str:
    """User input -> FTS5 query. Terms get a prefix wildcard so German
    compounds are found (schweiß* hits Schweißverbindung). any_term=True links
    with OR instead of AND (fallback for long questions). Already-quoted
    phrases stay untouched."""
    if '"' in raw:
        return raw
    terms = [t for t in re.split(r"\s+", raw.strip()) if re.search(r"\w", t)]
    quoted = [f'"{t}"*' for t in terms]
    return (" OR " if any_term else " ").join(quoted)


def exclude_query(terms: list[str]) -> str:
    """The excluded terms as ONE FTS5 query — `a OR b`, empty when there is
    nothing to exclude.

    Unlike the positive side, an excluded term gets NO prefix wildcard on its
    own — `-schweiß` must not also throw out "Schweißverbindung"; a user who
    wants that writes `-schweiß*`, and that pattern is kept."""
    atoms = []
    for term in terms:
        term = term.strip()
        if not term:
            continue
        if term.startswith('"'):        # phrase, already in FTS5 spelling
            atoms.append(term)
        elif term.endswith("*"):        # prefix pattern, kept as such
            atoms.append(f'"{term[:-1].replace("*", "")}"*')
        else:
            # FTS5 has no infix wildcard; a leading/inner `*` cannot be
            # excluded and degrades to the literal term.
            atoms.append(f'"{term.replace("*", "")}"')
    return " OR ".join(atoms)


def exclude_expr(fts_query: str, terms: list[str]) -> str:
    """Append the excluded terms of an advanced query (`-wort`, docs/spec.md §10) to
    a finished FTS5 query: `(rung) NOT (a OR b)`. Needs a rung to gate — when
    the query has no positive term, the exclusion becomes SQL instead
    (backend.data.search.lang._exclude_predicate)."""
    atoms = exclude_query(terms)
    if not atoms:
        return fts_query
    return f"({fts_query}) NOT ({atoms})"


def text_match_expr(steps: list[str] | None = None) -> str:
    """SQL for "this document has a part whose text matches the FTS query in
    the parameter" — document level, so it composes with the filter SQL of
    _filter_sql, whose two callers join `files d` but not always the parts.

    Scoped to the data state's projection, so an exclusion throws a report out
    for what THIS pipeline reads in it and not for what a neighbouring graph
    happened to transcribe. The empty key is NOT in it — what a corpus offers
    is what a publishing node put there (`shared.scope_sql`), and the Postgres
    twin of this expression has said so since the rule was written. The keys
    are spliced rather than bound because there is one placeholder here and it
    belongs to the query (`shared.steps_sql` checks their shape)."""
    scope = ("" if steps is None
             else f" AND {shared.steps_sql(steps, 'ix.step_key')}")
    return ("EXISTS (SELECT 1 FROM items_fts"
            " JOIN item_text ix ON ix.id = items_fts.rowid"
            " WHERE ix.file_id = d.id AND ix.file_version = d.content_version"
            + scope + " AND items_fts MATCH ?)")


def regex_expr(column: str) -> str:
    """SQL for "this column matches the regular expression in the parameter".

    SQLite has the syntax but not the function; `store.db_sqlite` registers it
    on every connection (case-insensitive, like the rest of the index)."""
    return f"{column} REGEXP ?"


def run_prepared(conn, fts_query: str, limit: int, filters: dict | None = None,
                 order: str = shared.DEFAULT_SEARCH_ORDER,
                 offset: int = 0, types: list[str] | None = None) -> list[dict]:
    """Run a finished FTS5 query (MATCH string). For the search ladder, which
    builds its groups itself; search_pages wraps a user input beforehand. order
    is a SEARCH_ORDERS value (relevance = BM25 score, lower is better in FTS5);
    offset paginates. `types` scopes the hunt to a set of content types and
    defaults to the parts a passage search looks in."""
    filters = shared.with_state(conn, filters)
    ssql, sparams = shared.scope_sql(types, filters=filters)
    sql = _base_sql(filters) + ssql
    params: list = [fts_query, *sparams]
    fsql, fparams = shared._filter_sql(filters)
    sql += fsql
    params += fparams
    order_by = ("score" if order == "relevance"
                else shared.doc_order_sql(order, tie="it.ordinal",
                                         filters=filters))
    sql += f" ORDER BY {order_by} LIMIT ? OFFSET ?"
    params += [limit, offset]
    return [shared.as_hit(r, filters) for r in conn.execute(sql, params)]


def search_pages(conn, query: str, limit: int = 10,
                 any_term: bool = False,
                 filters: dict | None = None) -> list[dict]:
    """Direct BM25 search over FTS5. Takes a user input and links the terms as
    prefix wildcards."""
    return run_prepared(conn, build_exact_query(query, any_term), limit,
                        filters)


def _vocabulary(conn) -> None:
    """Provide the FTS vocabulary as a TEMP table (idempotent per connection)."""
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.fts_vocabulary"
                 " USING fts5vocab(main, 'items_fts', 'row')")


def _prefix_in_index(conn, term: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM temp.fts_vocabulary WHERE term >= ? AND term < ? LIMIT 1",
        (term, term + "￿")).fetchone() is not None


def _typo_candidates(conn, term: str) -> list[str]:
    """Nearest index terms to a term without any prefix hit. Candidates share
    the first two characters (heuristic) and are similar in length; ranking
    via difflib."""
    if len(term) < 4:
        return []
    rows = conn.execute(
        "SELECT term FROM temp.fts_vocabulary WHERE term >= ? AND term < ?"
        " AND length(term) BETWEEN ? AND ?",
        (term[:2], term[:2] + "￿", len(term) - 2, len(term) + 2)).fetchall()
    return difflib.get_close_matches(term, [r[0] for r in rows], n=2, cutoff=0.78)


def variant_groups(conn, raw: str, lang: str | None = None,
                   rings=None) -> tuple[
        list[str], list[str], list[str], list[str], list[str]]:
    """Per search term one OR group of spelling/language/synonym variants.
    Returns (FTS groups, synonym hints, material hints, typo corrections,
    trace detail lines about the typo correction) -- the last two feed the
    hints and trace detail of the search ladder."""
    _vocabulary(conn)
    if rings is None:
        from backend.data.search import rings as R
        rings = R.compiled(conn, None)
    groups, corrections, synonyms_applied, materials_applied = [], [], [], []
    for term in re.split(r"\s+", raw.strip()):
        if not re.search(r"\w", term):
            continue
        f = shared._fold(term)
        variants = shared._spelling_variants(f)
        synonyms: set[str] = set()
        for v in list(variants):
            synonyms |= rings.syn_f.get(v, frozenset())
        synonyms -= variants
        if synonyms:
            synonyms_applied.append(f"{term} → {', '.join(sorted(synonyms))}")
            for s in synonyms:
                variants |= shared._spelling_variants(s) if " " not in s else {s}
        # Material ring: same alloy under another standard/another country
        mring = rings.material.get(shared._wnorm(term), frozenset()) - variants
        if mring:
            materials_applied.append(f"{term} → {', '.join(sorted(mring))}")
            variants |= mring
        if not any(_prefix_in_index(conn, v) for v in variants):
            hits = _typo_candidates(conn, f)
            if hits:
                variants |= set(hits)
                corrections.append(f"{term} → {', '.join(hits)}")
        parts = [f'"{v}"' if " " in v else f'"{v}"*' for v in sorted(variants)]
        groups.append(parts[0] if len(parts) == 1 else "(" + " OR ".join(parts) + ")")
    typo_detail = [t("search.detail.typo", lang, value=k) for k in corrections]
    return groups, synonyms_applied, materials_applied, corrections, typo_detail


_WILDCARD_MAX = 60   # cap of the vocabulary expansion per asterisk term


def wildcard_groups(conn, raw: str,
                    lang: str | None = None) -> tuple[list[str], list[str]]:
    """Asterisk syntax (meeting 2026-07-14): one FTS group per term.
    'schweiß*' stays a native prefix search; '*schweiß' and '*schweiß*' are
    expanded via the FTS vocabulary to the matching index terms (FTS5 knows no
    leading wildcards). Terms without an asterisk run along as a prefix
    wildcard as before. Returns (groups, hints)."""
    _vocabulary(conn)
    groups, hints = [], []
    for term in shared._terms(raw):
        f = shared._fold(term)
        if "*" not in f:
            groups.append(f'"{f}"*')
            continue
        core = f.replace("*", "")
        if not core:
            continue
        if f.endswith("*") and "*" not in f[:-1]:
            groups.append(f'"{f[:-1]}"*')
            hints.append(t("search.wc.prefix", lang, term=term))
            continue
        pattern = f.translate(shared._LIKE_ESCAPE).replace("*", "%")
        rows = conn.execute(
            "SELECT term FROM temp.fts_vocabulary WHERE term LIKE ? ESCAPE '\\'"
            " ORDER BY doc DESC LIMIT ?", (pattern, _WILDCARD_MAX)).fetchall()
        terms = [r[0] for r in rows]
        if not terms:
            groups.append(f'"{core}"*')
            hints.append(t("search.wc.no_match", lang, term=term, core=core))
            continue
        groups.append("(" + " OR ".join(f'"{b}"' for b in terms) + ")")
        short_list = ", ".join(terms[:6]) + ("…" if len(terms) > 6 else "")
        hints.append(t("search.wc.expanded", lang, term=term,
                       count=len(terms), terms=short_list))
    return groups, hints
