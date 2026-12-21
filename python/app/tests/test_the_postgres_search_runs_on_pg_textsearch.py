"""The Postgres search runs on pg_textsearch (2026-12-16).

Until now the Postgres backend searched with ParadeDB's `pg_search`, which is
AGPL-3.0 — the one copyleft piece of the default deployment of an Apache-2.0
tool. It searches with Tiger Data's `pg_textsearch` now (PostgreSQL License):
`@@` with a `tsquery` decides what matches, `<@>` ranks it by BM25, core
`ts_headline` marks the snippet, and a vocabulary of the indexed words
(`item_terms`, contrib `pg_trgm`) does what FTS5's `fts5vocab` does for the
SQLite search: typo corrections, infix patterns, and here also the words a
prefix stands for, because `<@>` ranks words and knows no prefix.

The first half pins the query text the adapter writes, without a database.
The second half is about what a search FINDS, and runs on whichever backend the
suite runs on: SQLite by default, Postgres with `MPA_TEST_DB_BACKEND=postgres`
and `MPA_TEST_PG_DSN` (docs/develop/testing.md). The same assertions on both
is the point: the two indexes tokenise differently, and an identifier one of
them finds and the other does not is a hit that depends on the deployment.
"""
from __future__ import annotations

import pytest

from backend.data.search.adapters import pg_query
from backend.data.search.adapters import postgres as pg
from mpa_corpus import content, projection


# --- The query text ------------------------------------------------------------

def test_a_prefix_is_a_tsquery_prefix_and_an_identifier_a_phrase():
    q = pg.build_exact_query("Schweißnaht EN ISO 6892-1 12.5")
    assert "'schweißnaht':*" in q
    assert "'6892-1'" in q and "'12.5'" in q
    assert " & " in q


def test_the_ladder_joins_and_a_cursor_come_back_as_a_tsquery():
    """The ladder joins groups with AND/OR (`shared._run_ladder`), an exclusion
    appends `& !(…)`; whatever comes back through a cursor is rebuilt, never
    passed through."""
    rung = pg.exclude_expr(
        " AND ".join([pg.build_exact_query("riss"),
                      pg.build_exact_query("stahl")]), ["schweiß", "warm*"])
    compiled = pg_query.compile_query(rung)
    assert compiled.tsquery == \
        "(('riss':* & 'stahl':*) & !('schweiß' | 'warm':*))"
    assert compiled.positive == [("riss", True), ("stahl", True)]
    for junk in ("(((", "NOT", "'", ""):
        assert pg_query.compile_query(junk).positive == []
    assert pg_query.compile_query("a ) b").tsquery == "('a' & 'b')"


def test_an_excluded_word_is_no_prefix():
    assert pg.exclude_query(["schweiß"]) == "'schweiß'"
    assert pg.exclude_query(["für"]) == "'für' | 'fur'"
    assert pg.exclude_query(["schweiß*"]) == "'schweiß':*"


def test_a_typo_is_one_edit_away():
    assert pg_query.within_one_edit("zugfestigkiet", "zugfestigkeit")
    assert pg_query.within_one_edit("riss", "ris")
    assert pg_query.within_one_edit("stahl", "stall")
    assert not pg_query.within_one_edit("stahl", "stuhll")


# --- What a search finds, on either backend ------------------------------------

PAGES = {
    1: "Werkstoff 12.5/13.5 geprüft nach EN ISO 6892-1:2019 an Probe AB12-3.",
    2: "Die Schweißverbindung zeigt Berührungspunkte. Schweiß und Schweiß.",
    3: "Die Zugfestigkeit betrug 520 N/mm² im Zugversuch, kalt-gewalzt.",
    4: "Kalte Risse im Grundwerkstoff, keine Schweißnaht.",
    5: "Beide Schweißnähte wurden durchstrahlt.",
}


@pytest.fixture()
def conn(db):
    from mpa_corpus import tree

    connection = db.connect()
    project_id = tree.create_project(connection, "Vorhaben")
    file_id = tree.add_file(connection, project_id, "Bericht.pdf",
                            "application/pdf", tree.BUILTIN_STORAGE,
                            "p/Bericht.pdf", filename="Bericht.pdf")
    for item_id, text in PAGES.items():
        projection.put_item_text(connection, content.PAGE, item_id, file_id,
                                 text, ordinal=item_id,
                                 locator={"page_no": item_id})
    # A passage restates its page and stays out of the keyword index.
    projection.put_item_text(connection, content.PASSAGE, 9, file_id,
                             "Kerbschlagarbeit nur in der Passage", ordinal=9,
                             locator={"index": 1})
    connection.commit()
    yield connection
    connection.close()


def _found(conn, query: str, **kw) -> list[int]:
    from backend.data.search import search_pages_ladder

    hits, _hints, _trace, _resolved = search_pages_ladder(
        conn, query, no_file_hits=True, **kw)
    return [h["item_id"] for h in hits]


@pytest.mark.parametrize("query", ["12.5", "13.5", "EN ISO 6892-1", "AB12-3",
                                   "6892"])
def test_an_identifier_is_found_as_written(conn, query):
    assert _found(conn, query) == [1]


def test_a_word_is_found_in_its_compounds_and_with_its_umlauts(conn):
    """Both indexes fold the umlaut, so a prefix also finds the inflected form
    that has one ("Nähte" for "Naht")."""
    assert sorted(_found(conn, "Schweiß")) == [2, 4, 5]
    assert sorted(_found(conn, "Schweißnaht")) == [4, 5]
    assert _found(conn, "Berührungspunkte") == [2]
    assert _found(conn, "beruehrungspunkte") == [2]


def test_a_row_out_of_the_index_is_never_a_hit(conn):
    assert _found(conn, "Kerbschlagarbeit") == []


def test_the_snippet_marks_what_was_found(conn):
    from backend.data.search import search_pages_ladder

    hits, *_ = search_pages_ladder(conn, "Zugfestigkeit", no_file_hits=True)
    assert ">>Zugfestigkeit<<" in hits[0]["snippet"]
    hits, *_ = search_pages_ladder(conn, "Schweißnaht", no_file_hits=True)
    marked = " ".join(h["snippet"] for h in hits)
    assert ">>Schweißnähte<<" in marked and ">>Schweißnaht<<" in marked


def test_a_typo_is_corrected_from_the_indexed_words(conn):
    from backend.data.search import search_pages_ladder

    hits, hints, *_ = search_pages_ladder(conn, "Zugfestigkiet",
                                          no_file_hits=True)
    assert [h["item_id"] for h in hits] == [3]
    assert any("zugfestigkeit" in h for h in hints)


def test_an_infix_pattern_is_expanded_over_the_indexed_words(conn):
    assert _found(conn, "*festigkeit") == [3]
    assert sorted(_found(conn, "*werkstoff")) == [1, 4]


def test_an_excluded_word_throws_its_page_out(conn):
    assert sorted(_found(conn, "Schweiß", exclude=["Schweißnaht"])) == [2, 5]


def test_a_sort_that_is_not_relevance_sees_every_match(conn):
    from backend.data.search import search_prepared
    from backend.data.search.registry import get_adapter

    query = get_adapter().build_exact_query("Schweiß")
    hits = search_prepared(conn, query, limit=10, order="name")
    assert sorted(h["item_id"] for h in hits) == [2, 4, 5]


def test_an_and_of_a_common_and_a_rare_word_finds_both(conn):
    """On Postgres the rarer part drives the rung (`pg_vocabulary._driver`):
    only its rows are tokenised, in either sort."""
    from backend.data.search import search_prepared
    from backend.data.search.registry import get_adapter

    assert _found(conn, "Schweiß Risse") == [4]
    query = get_adapter().build_exact_query("Schweiß Risse")
    hits = search_prepared(conn, query, limit=10, order="name")
    assert [h["item_id"] for h in hits] == [4]


def test_more_of_a_word_ranks_higher(conn):
    """Page 2 has the word three times, page 4 once inside a compound."""
    assert _found(conn, "Schweiß")[0] == 2


def test_the_postgres_index_is_partial_and_keeps_a_vocabulary(conn):
    from backend.data import store
    from backend.data.store.pg_fulltext import BM25_INDEX

    if store.backend_name() != "postgres":
        pytest.skip("the Postgres index")
    definition = conn.execute(
        "SELECT pg_get_indexdef(c.oid) FROM pg_class c WHERE c.relname = ?",
        (BM25_INDEX,)).fetchone()[0]
    assert "USING bm25" in definition and "indexed = 1" in definition
    words = {r[0] for r in conn.execute("SELECT term FROM item_terms")}
    assert {"zugfestigkeit", "13.5", "beruhrungspunkte",
            "schweissnahte"} <= words
    assert "kerbschlagarbeit" not in words


def test_the_rarer_part_drives_and_a_prefix_brings_no_hyphenated_word(conn):
    from backend.data import store
    from backend.data.search.adapters import pg_vocabulary as vocab

    if store.backend_name() != "postgres":
        pytest.skip("the Postgres plan")
    plan = vocab.plan(conn, pg_query.compile_query("'schweiß':* & 'risse':*"))
    assert plan.driver is not None and len(plan.driver) == 1
    assert vocab.plan(conn, pg_query.compile_query("'risse':*")).driver is None
    assert vocab.plan(conn, pg_query.compile_query("'risse' & 'xyz'")) is None
    # "kalt-gewalzt" is indexed whole and as its parts; a prefix takes the
    # parts, so its ranked words bring no "gewalzt" along.
    assert vocab.like(conn, "kalt%", 10) == ["kalt", "kalte"]
    assert vocab.like(conn, "kalt-%", 10) == ["kalt-gewalzt"]
