"""The indexed words of the Postgres search (`item_terms`), and what a rung asks
of them: corrections, infix expansions, and the words a prefix stands for.

The last is what makes a rung fast. `pg_textsearch` ranks with `<@>` and walks
its index in score order, top-k with Block-Max WAND — but `<@>` scores words and
knows no prefix, and its planner only takes that ordered walk when every match
of the boolean filter contains a ranked word; a filter with `'schweiß':*` in it
falls back to a scan that tokenises every row of the table. So a rung is
planned (`plan`): its prefixes are looked up here, every indexed word a prefix
stands for goes into the ranked words, and the filter is checked on the rows
the ordered walk yields — `to_tsvector(...) @@ query`, which the index cannot
answer and so does not try to. A row that matches the filter contains a word
of each positive group, so the walk meets every match, best first, and stops
as soon as the page is full.

The walk meets every row that holds a ranked word, and where few of them
match — "Härte Vickers HV10", whose first word is on a thousand pages, all
three on fourteen — it tokenises every one of them to learn that. So a rung
whose matches must satisfy several parts at once first walks, for each part,
the rows holding one of its words, up to `DRIVE_CAP` (cheap: the walk
tokenises nothing); the part with the fewest, where it stays below the cap, is
the driver, and the filter tokenises only the rows that are among its rows.

A prefix that stands for more than `PREFIX_MAX` words (a one-letter "s") is
narrowed to the shortest of them, in the filter as in the ranking, so the two
still agree.

The words are what the index holds — lowercased, accents and ß spelled out by
the `mpa_search` configuration (`store.pg_fulltext`) — so a typed word is first
put through the same configuration (`lexemes`).
"""
from __future__ import annotations

from dataclasses import dataclass

from backend.data.search import shared
from backend.data.search.adapters import pg_query
from backend.data.search.adapters.pg_query import operand
from backend.data.store.pg_fulltext import BM25_INDEX, TEXT_CONFIG, search_text

PREFIX_MAX = 1000
# How many rows a part of an AND may hold to drive the rung.
DRIVE_CAP = 2000
# The words a person typed count this many times in the ranking, the words a
# prefix brought in once: a page that says "Härte" ten times ranks above one
# that has "Härteverlaufskurve" once, rare as that word is (FTS5 scores a
# prefix as one term, which has the same effect).
STEM_WEIGHT = 3


def _like_prefix(term: str) -> str:
    return term.translate(shared._LIKE_ESCAPE) + "%"


def like(conn, pattern: str, limit: int) -> list[str]:
    """Indexed words matching a LIKE pattern, shortest first: the btree
    (`COLLATE "C"`) answers a prefix, the trigram index an infix. A hyphenated
    word only where the pattern has a hyphen: the parser indexes its parts as
    words of their own, so they match already, and in the ranked words it
    would bring its other parts along — "kalt-hart" would rank "kalt" for a
    `hart*`."""
    whole = "" if "-" in pattern else " AND strpos(term, '-') = 0"
    rows = conn.execute(
        "SELECT term FROM item_terms WHERE term LIKE ? ESCAPE '\\'" + whole
        + " ORDER BY length(term), term LIMIT ?", (pattern, limit)).fetchall()
    return list(dict.fromkeys(r[0] for r in rows))


def lexemes(conn, words) -> dict[str, str]:
    """Each word as the index spells it; a word that is no single token (or
    none) has no entry."""
    words = list(dict.fromkeys(w for w in words if w))
    if not words:
        return {}
    rows = conn.execute(
        f"SELECT x, tsvector_to_array(to_tsvector('{TEXT_CONFIG}', x))"
        " FROM unnest(?::text[]) AS x", (words,)).fetchall()
    return {r[0]: r[1][0] for r in rows if r[1] and len(r[1]) == 1}


def pattern(conn, term: str) -> str:
    """An asterisk term -> a LIKE pattern over the indexed words, each piece
    between the asterisks spelled as the index spells it."""
    pieces = term.split("*")
    spelled = lexemes(conn, pieces)
    return "%".join(spelled.get(p, p).translate(shared._LIKE_ESCAPE)
                    for p in pieces)


def prefix_in_index(conn, term: str) -> bool:
    lexeme = lexemes(conn, [term]).get(term, term.lower())
    return conn.execute(
        "SELECT 1 FROM item_terms WHERE term LIKE ? ESCAPE '\\' LIMIT 1",
        (_like_prefix(lexeme),)).fetchone() is not None


def typo_candidates(conn, term: str) -> list[str]:
    """Indexed words one edit away from a term that has no prefix hit —
    pg_trgm's `%` finds the neighbours, the edit distance decides (the `~1`
    of pg_search). At most two, the most similar first."""
    lexeme = lexemes(conn, [term]).get(term)
    if not lexeme or len(lexeme) < 4 or not lexeme.isalpha():
        return []
    rows = conn.execute(
        "SELECT term FROM item_terms WHERE term % ?"
        " AND length(term) BETWEEN ? AND ?"
        " ORDER BY similarity(term, ?) DESC, term LIMIT 50",
        (lexeme, len(lexeme) - 1, len(lexeme) + 1, lexeme)).fetchall()
    near = [r[0] for r in rows
            if r[0] != lexeme and pg_query.within_one_edit(lexeme, r[0])]
    return list(dict.fromkeys(near))[:2]


def _either(words: list[str]) -> str:
    return "(" + " | ".join(operand(w) for w in words) + ")"


def _present(conn, words: list[str]) -> set[str]:
    rows = conn.execute("SELECT DISTINCT term FROM item_terms"
                        " WHERE term = ANY(?::text[])", (words,)).fetchall()
    return {r[0] for r in rows}


@dataclass
class Plan:
    """What a rung runs with: the filter tsquery, the ranked words and, for
    a rung that has a driver, the ids of its rows (None otherwise)."""
    query: str
    ranked: str
    driver: list[int] | None = None


def walk(alias: str) -> str:
    """The score of the ranked words in the parameter — `ORDER BY` it and the
    planner walks the BM25 index, the rows holding one of them first (a row
    without one scores 0)."""
    return f"{search_text(alias)} <@> to_bm25query(?, '{BM25_INDEX}')"


def _holders(conn, words: list[str]) -> list[int] | None:
    """The rows holding one of the words, or None from `DRIVE_CAP` on. Its
    own statement: a second walk of the index inside the one that ranks
    loses the index's top-k and scores row by row."""
    rows = conn.execute(
        f"SELECT id FROM (SELECT ix.id, {walk('ix')} AS s FROM item_text ix"
        f" WHERE ix.indexed = 1 ORDER BY s LIMIT {DRIVE_CAP}) walked"
        " WHERE s < 0", (" ".join(words),)).fetchall()
    return [r[0] for r in rows] if len(rows) < DRIVE_CAP else None


def _driver(conn, parts: list[list[str]]) -> list[int] | None:
    if len(parts) < 2:
        return None
    held = [ids for ids in (_holders(conn, words) for words in parts)
            if ids is not None]
    return min(held, key=len) if held else None


def plan(conn, compiled: pg_query.Compiled) -> Plan | None:
    """The `Plan` of a compiled rung — see the module docstring — or None
    when the vocabulary already says it matches nothing: an AND one of whose
    words no row contains would otherwise walk every row that holds one of
    the others."""
    texts = [text for text, _ in compiled.positive]
    prefixes = [text for text, prefix in compiled.positive if prefix]
    spelled = lexemes(conn, texts)
    # One word once, however many spellings of it the rung asks for.
    stems = list(dict.fromkeys(spelled.get(text, text) for text in texts))
    expansions: dict[str, list[str]] = {
        text: like(conn, _like_prefix(spelled[text]), PREFIX_MAX + 1)
        for text in prefixes if text in spelled}
    present = _present(conn, list(spelled.values()))

    def found(text: str, prefix: bool) -> bool:
        if text not in spelled:          # a phrase: the filter decides
            return True
        return bool(expansions.get(text)) if prefix else spelled[text] in present

    if not compiled.can_match(found):
        return None
    narrowed = {text: words[:PREFIX_MAX] for text, words in expansions.items()
                if len(words) > PREFIX_MAX}
    query = compiled.emit(
        lambda text, prefix: _either(narrowed[text])
        if prefix and text in narrowed else None)
    words = stems * STEM_WEIGHT + [
        w for expanded in expansions.values() for w in expanded[:PREFIX_MAX]]

    def words_of(text: str, prefix: bool) -> list[str]:
        if prefix and text in expansions:
            return expansions[text][:PREFIX_MAX]
        return [spelled.get(text, text)]

    driver = _driver(conn, [[w for op in part for w in words_of(*op)]
                            for part in compiled.conjuncts()])
    return Plan(query, " ".join(words), driver)
