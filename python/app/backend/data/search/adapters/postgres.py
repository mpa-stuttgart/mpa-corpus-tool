"""Postgres adapter of the search (MPA_DB_BACKEND=postgres, pg_textsearch/BM25).

The backend-specific primitives of the search ladder for Postgres with Tiger
Data's `pg_textsearch` (PostgreSQL License): BM25 ranking with `<@>` over the
index's ordered walk, the boolean match as a `tsquery`, the snippet with core
`ts_headline`, and the typo correction and infix wildcards over a vocabulary of
the indexed words (`pg_vocabulary`, the counterpart of FTS5's `fts5vocab`). The
backend-neutral logic (rings, folding, filters, ladder) lives in shared.py;
run_ladder calls the functions defined here as `adapter`. Index, configuration,
vocabulary and the switch from ParadeDB's `pg_search` are laid by
`store.pg_fulltext`.

A rung is a `tsquery` text (`pg_query`): `'schweiß':*` a prefix (German
compounds), `'12.5'` or `'en iso 6892-1'` an operand the parser splits like
the index did (several tokens make a phrase), `|`, `&`, `!` and brackets.

Umlauts: the index folds them (`mpa_search` = unaccent + simple), so the folded
twin a term carries beside it — what the old pg_search index needed, which did
not fold — now spells the same word; `shared._fold` stays the comparison key of
the rings.

Scores are what `<@>` returns: the negative BM25 score, lower is better — the
same direction as FTS5's `bm25()`.
"""
from __future__ import annotations

import re

from backend.data.search import shared
from backend.data.search.adapters import pg_query, pg_vocabulary as vocab
from backend.data.search.adapters.pg_query import operand
from backend.data.store.pg_fulltext import TEXT_CONFIG, search_text
from backend.i18n import t

# i18n key of the asterisk step in the search-ladder trace (backend-dependent).
WILDCARD_LABEL_KEY = "search.step.wildcard.postgres"

# The snippet: one passage of about as many words as FTS5's snippet() gives
# (18 tokens), marked with the >>…<< the reranker, the agent and the reader
# take the found words from (`shared.snippet_hits`, `rerank._MARKED`).
_HEADLINE = ("StartSel=>>, StopSel=<<, MaxWords=18, MinWords=8, ShortWord=2,"
             " MaxFragments=1, FragmentDelimiter=\" … \"")

# How many indexed words the asterisk step may expand an infix pattern to (as
# FTS5's `_WILDCARD_MAX`).
_WILDCARD_MAX = 60


def _bm25_sql(filters: dict | None, score: str, driven: bool) -> str:
    """The hit row of one BM25 match, for the data state this read runs
    against — see the SQLite adapter's `_base_sql`. Three parameters: the
    filter tsquery (snippet), the ranked words (`score`, when it has a `?`) and
    the filter tsquery again (match). The partial index holds only rows with
    `indexed = 1` (`item_text.indexed`), so the clause is both the rule and
    what lets the planner walk it. The filter is `to_tsvector(...) @@`, which
    the index does not answer: it is checked on the rows the ordered walk
    yields (`pg_vocabulary`). `ts_headline` is costed high enough that Postgres
    evaluates it after the LIMIT, for the rows returned."""
    return f"""
    SELECT {shared.NAME_SQL} AS filename, d.storage_ref,
           d.parts AS doc_parts, d.part_type AS doc_part_type
           {shared.facts_sql(filters)},
           it.item_type, it.item_id, it.file_id, it.file_version,
           it.ordinal, it.locator,
           ts_headline('{TEXT_CONFIG}', it.text,
                       to_tsquery('{TEXT_CONFIG}', ?), '{_HEADLINE}') AS snippet,
           {score} AS score
    FROM item_text it
    JOIN files d ON d.id = it.file_id
    WHERE it.indexed = 1 AND {_match(driven)}
"""


def _score() -> str:
    return vocab.walk("it")


_MATCH = (f"to_tsvector('{TEXT_CONFIG}', {search_text('it')})"
          f" @@ to_tsquery('{TEXT_CONFIG}', ?)")


def _match(driven: bool) -> str:
    """The filter; with a driver (`pg_vocabulary`) only on its rows — a CASE,
    so the cheap test goes first whatever the planner costs. Parameters: [the
    driver's ids], the match tsquery."""
    if not driven:
        return _MATCH
    return f"CASE WHEN (it.id + 0) = ANY(?::bigint[]) THEN {_MATCH} ELSE false END"


_WORD_RE = re.compile(r"[\W_]")   # anything except a word character


def _pg_atom(term: str) -> str | None:
    """One lowercased term -> tsquery operand. Plain words become a prefix
    (German compounds), terms with special characters (material numbers,
    multi-word phrases) an operand the parser splits into a phrase."""
    term = term.strip()
    if not term:
        return None
    if _WORD_RE.search(term):
        return operand(term.replace('"', " "))
    return operand(term, prefix=True)


def _either(atoms: list[str]) -> str:
    return atoms[0] if len(atoms) == 1 else "(" + " | ".join(atoms) + ")"


def _exact_group(term: str) -> str | None:
    """A term as written and, where folding changes it, folded — the exact
    step of FTS5 matches both "für" and "fur" too."""
    w = term.lower()
    atoms = [a for a in dict.fromkeys(
        _pg_atom(x) for x in (w, shared._fold(w))) if a]
    return _either(atoms) if atoms else None


def build_exact_query(raw: str, any_term: bool = False) -> str:
    """User input -> tsquery text (prefixes, & / |). Counterpart to
    sqlite.build_exact_query."""
    atoms = [a for a in (_exact_group(t) for t in shared._terms(raw)) if a]
    return (" | " if any_term else " & ").join(atoms)


def exclude_query(terms: list[str]) -> str:
    """The excluded terms as ONE tsquery text — `a | b`, empty when there is
    nothing to exclude. Counterpart to sqlite.exclude_query; it goes to
    `to_tsquery` as it is (`text_match_expr`)."""
    atoms = []
    for term in terms:
        term = term.strip().lower()
        if not term:
            continue
        if term.startswith('"'):        # phrase
            atoms.append(operand(term.replace('"', " ")))
        elif term.endswith("*") and "*" not in term[:-1]:
            atoms.append(operand(term[:-1], prefix=True))
        else:
            # No prefix on the excluded side: `-schweiß` must not also throw
            # out "Schweißverbindung"; a leading or inner `*` cannot be
            # excluded and degrades to the literal term (as under FTS5).
            w = term.replace("*", "").replace('"', " ").strip()
            atoms.extend(dict.fromkeys(
                operand(x) for x in (w, shared._fold(w)) if x))
    return " | ".join(atoms)


def exclude_expr(pg_query: str, terms: list[str]) -> str:
    """Excluded terms of an advanced query -> `(rung) & !(a | b)`.
    Counterpart to sqlite.exclude_expr."""
    atoms = exclude_query(terms)
    if not atoms:
        return pg_query
    return f"({pg_query}) & !({atoms})"


def text_match_expr(steps: list[str] | None = None) -> str:
    """SQL for "this document has a part whose text matches the tsquery in the
    parameter" — counterpart to sqlite.text_match_expr, at document level for
    the same reason."""
    scope = ("" if steps is None
             else f" AND {shared.steps_sql(steps, 'ix.step_key')}")
    return ("EXISTS (SELECT 1 FROM item_text ix WHERE ix.file_id = d.id"
            " AND ix.file_version = d.content_version" + scope
            + f" AND ix.indexed = 1 AND to_tsvector('{TEXT_CONFIG}',"
            f" {search_text('ix')}) @@ to_tsquery('{TEXT_CONFIG}', ?))")


def regex_expr(column: str) -> str:
    """SQL for "this column matches the regular expression in the parameter".
    Postgres has POSIX regexes built in; `~*` is the case-insensitive form, so
    both backends fold case the same way. Note that POSIX regexes are not
    perfectly identical to Python's — the client validates against the Python
    dialect, and a pattern using a Python-only construct fails here, not there."""
    return f"{column} ~* ?"


def _matches_sql(driven: bool) -> str:
    """Every match, enumerated by the ordered walk (best first, which here
    only makes the index do the walking) — for a sort that is not relevance,
    which needs them all. Parameters: those of `_match`, the ranked words."""
    return (f"it.id IN (SELECT it.id FROM item_text it WHERE it.indexed = 1"
            f" AND {_match(driven)} ORDER BY {_score()} OFFSET 0)")


def run_prepared(conn, pg_query_text: str, limit: int,
                 filters: dict | None = None,
                 order: str = shared.DEFAULT_SEARCH_ORDER,
                 offset: int = 0, types: list[str] | None = None) -> list[dict]:
    """Run a finished rung (tsquery text). order is a SEARCH_ORDERS value
    (relevance = BM25 score, lower is better as under FTS5); offset paginates.
    `types` scopes the hunt to a set of content types and defaults to the parts
    a passage search looks in."""
    compiled = pg_query.compile_query(pg_query_text)
    if not compiled.positive:
        return []
    p = vocab.plan(conn, compiled)
    if p is None:
        return []
    driven = p.driver is not None
    match = [p.driver, p.query] if driven else [p.query]
    filters = shared.with_state(conn, filters)
    ssql, sparams = shared.scope_sql(types, filters=filters)
    if order == "relevance":
        sql = _bm25_sql(filters, _score(), driven)
        params: list = [p.query, p.ranked, *match]
        order_by = "score"
    else:
        sql = (_bm25_sql(filters, "0.0", False)
               + f" AND {_matches_sql(driven)}")
        params = [p.query, p.query, *match, p.ranked]
        order_by = shared.doc_order_sql(order, tie="it.ordinal",
                                        filters=filters)
    sql += ssql
    params += sparams
    fsql, fparams = shared._filter_sql(filters)
    sql += fsql + f" ORDER BY {order_by} LIMIT ? OFFSET ?"
    params += [*fparams, limit, offset]
    return [shared.as_hit(r, filters) for r in conn.execute(sql, params)]


def search_pages(conn, query: str, limit: int = 10,
                 any_term: bool = False,
                 filters: dict | None = None) -> list[dict]:
    """Direct BM25 search. Takes a user input and links the terms as
    prefixes."""
    return run_prepared(conn, build_exact_query(query, any_term=any_term), limit,
                        filters)


# --- Tolerant search (variants/synonyms/typos) -------------------------------

def _ring_variants(term: str, rings) -> tuple[set[str], set[str], set[str]]:
    """(variants, synonyms applied, material ring applied) of one term."""
    keys = shared._spelling_variants(shared._fold(term))    # ring lookup: folded
    variants = shared._unfolded_variants(term.lower())
    synonyms: set[str] = set()
    for k in keys:
        synonyms |= rings.syn_l.get(k, frozenset())
    synonyms -= variants
    for sy in synonyms:
        variants |= shared._unfolded_variants(sy) if " " not in sy else {sy}
    mring = rings.material.get(shared._wnorm(term), frozenset()) - variants
    return variants | mring, synonyms, mring


def variant_groups(conn, raw: str, lang: str | None = None,
                   rings=None) -> tuple[
        list[str], list[str], list[str], list[str], list[str]]:
    """Per term one OR group of spelling/language/synonym/material variants.
    Returns the same 5-tuple as sqlite.variant_groups (groups, synonym hints,
    material hints, typo corrections, trace detail lines). A term none of
    whose variants starts an indexed word gets its nearest indexed words
    beside it (`pg_vocabulary.typo_candidates`), as FTS5 does over its vocabulary; without
    a connection (a unit test) there is no vocabulary to ask."""
    if rings is None:
        from backend.data.search import rings as R
        rings = R.compiled(conn, None)
    groups, corrections, synonyms_applied, materials_applied = [], [], [], []
    for term in shared._terms(raw):
        if not re.search(r"\w", term):
            continue
        variants, synonyms, mring = _ring_variants(term, rings)
        if synonyms:
            synonyms_applied.append(f"{term} → {', '.join(sorted(synonyms))}")
        if mring:
            materials_applied.append(f"{term} → {', '.join(sorted(mring))}")
        if conn is not None and not any(
                vocab.prefix_in_index(conn, v) for v in variants):
            hits = vocab.typo_candidates(conn, term.lower())
            if hits:
                variants |= set(hits)
                corrections.append(f"{term} → {', '.join(hits)}")
        atoms = [a for a in (_pg_atom(v) for v in sorted(variants)) if a]
        if atoms:
            groups.append(_either(atoms))
    typo_detail = [t("search.detail.typo", lang, value=k) for k in corrections]
    return groups, synonyms_applied, materials_applied, corrections, typo_detail


def _wildcard_group(conn, f: str, term: str,
                    lang: str | None) -> tuple[str | None, str]:
    """One asterisk term -> (group, hint). A trailing `*` is a tsquery prefix;
    a leading or inner one is expanded over the vocabulary, as FTS5 does."""
    core = f.replace("*", "")
    if f.endswith("*") and "*" not in f[:-1]:
        atoms = dict.fromkeys(operand(x[:-1], prefix=True)
                              for x in (f, shared._fold(f)))
        return _either(list(atoms)), t("search.wc.prefix", lang, term=term)
    words = (vocab.like(conn, vocab.pattern(conn, f), _WILDCARD_MAX)
             if conn is not None else [])
    if not words:
        return (operand(core, prefix=True),
                t("search.wc.no_match", lang, term=term, core=core))
    short_list = ", ".join(words[:6]) + ("…" if len(words) > 6 else "")
    return (_either([operand(w) for w in words]),
            t("search.wc.expanded", lang, term=term, count=len(words),
              terms=short_list))


def wildcard_groups(conn, raw: str,
                    lang: str | None = None) -> tuple[list[str], list[str]]:
    """Asterisk syntax -> tsquery groups. Returns (groups, hints)."""
    groups, hints = [], []
    for term in shared._terms(raw):
        f = term.lower()
        if "*" not in f:
            a = _exact_group(f)
            if a:
                groups.append(a)
            continue
        if not f.replace("*", ""):
            continue
        group, hint = _wildcard_group(conn, f, term, lang)
        groups.append(group)
        hints.append(hint)
    return groups, hints
