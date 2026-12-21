"""The Postgres search keeps umlauts (2026-10-29).

The BM25 index (pg_search then) lowercased and did not fold diacritics: it
held "berührungspunkte". The
adapter used to fold every term the way FTS5's unicode61 folds its index and
sent "beruhrungspunkte*", which matches no token there — in production no word
with an umlaut was ever found. A term now goes in as written, with its folded
form beside it, so the query matches whether the index folds or not.

Second fault on the same road: the stopword list holds "für" and "über", but
was compared against the FOLDED term ("fur"), so neither was ever dropped, and
on Postgres the unmatched "fur*" sank the AND of every question containing it.

The atoms are tsquery operands since the move to pg_textsearch: `'word':*` is
a prefix, and the typo tolerance is a correction out of the indexed words
(`postgres._typo_candidates`), which needs a database and is pinned in
test_the_postgres_search_runs_on_pg_textsearch.py.
"""
from __future__ import annotations

from backend.data.search import shared
from backend.data.search.adapters import postgres as pg


def test_an_umlaut_word_is_asked_for_as_written():
    q = pg.build_exact_query("Berührungspunkte")
    assert "'berührungspunkte':*" in q
    assert "'beruhrungspunkte':*" in q


def test_the_variants_carry_the_umlaut_and_its_spellings():
    (group,), *_ = pg.variant_groups(None, "Berührungspunkte")
    for atom in ("'berührungspunkte':*", "'beruehrungspunkte':*",
                 "'beruhrungspunkte':*"):
        assert atom in group


def test_a_typed_ue_also_asks_for_the_umlaut():
    (group,), *_ = pg.variant_groups(None, "Beruehrungspunkte")
    assert "'berührungspunkte':*" in group


def test_a_synonym_ring_brings_its_members_with_umlauts():
    (group,), applied, *_ = pg.variant_groups(None, "FSW")
    assert "'rührreibschweißen':*" in group
    assert "reibrührschweißen" in applied[0]


def test_a_wildcard_and_an_exclusion_keep_the_umlaut():
    groups, _ = pg.wildcard_groups(None, "berühr*")
    assert "'berühr':*" in groups[0] and "'beruhr':*" in groups[0]
    assert "'für'" in pg.exclude_query(["für"])


def test_für_is_a_stopword():
    core, dropped = shared._core_terms("Berührungspunkte für Schweißen über")
    assert core == ["Berührungspunkte", "Schweißen"]
    assert dropped == ["für", "über"]
