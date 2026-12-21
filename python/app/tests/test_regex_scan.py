"""Page hits for a regular expression (backend.data.search.scan).

A regex has no index behind it, so it is scanned. The scan happened before this
module existed — as the gate that decides which reports match — and threw away
where it matched, which left the one query language construct that cannot cite
a page in a tool built on page-exact citations.

The tests run against the real index, like the rest of the search tests: what
they pin is the SHAPE of the answer (page level, page number, marked snippet,
ranking), not a hit count of the current corpus.
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from backend.api import app
from backend.data.search.lang import compile_ast
from backend.data.search.scan import compile_patterns, snippet

# Frequent enough in the corpus to make a ranking visible, cheap to scan.
PATTERN = "Ri[sß]{2}"


def ast_param(root) -> str:
    return json.dumps({"version": 1, "root": root, "diagnostics": []})


def regex_node(value: str = PATTERN, scope: str | None = None) -> dict:
    node = {"kind": "text", "mode": "regex", "value": value,
            "span": [0, len(value) + 2]}
    if scope:
        node["scope"] = scope
    return node


FILTER_NODE = {"kind": "filter", "field": "doc_type", "op": ":",
               "values": [{"raw": "Bericht", "value": "Bericht"}],
               "span": [0, 11]}
WORD_NODE = {"kind": "text", "mode": "analyzed", "value": "naht", "span": [0, 4]}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        # The answer tests run against the real index (module docstring). On
        # an empty database — the hermetic default of the suite — there is
        # nothing to find and nothing whose shape could be pinned: skip
        # instead of failing on the missing corpus.
        res = c.get("/api/search", params={"limit": 1, "lang": "de"})
        holdings = res.json() if res.status_code == 200 else {}
        if not (holdings.get("doc_total") or holdings.get("hits")):
            pytest.skip("empty holdings — the answer tests need the real index")
        yield c


def search(client, root, **params):
    res = client.get("/api/search", params={"ast": ast_param(root), "lang": "de",
                                            "limit": 5, **params})
    assert res.status_code == 200, res.text
    return res.json()


# --- what the compilation hands on -------------------------------------------


def test_a_positive_regex_over_the_page_text_is_collected_for_the_scan():
    compiled = compile_ast({"version": 1, "root": regex_node()})
    assert compiled.scan == [PATTERN]
    assert compiled.scan_in_or is False
    # It stays a gate as well — that is what keeps the boolean structure.
    assert "REGEXP" in compiled.sql or "~*" in compiled.sql


def test_what_the_scan_must_not_answer_with():
    # A negated pattern says where something is NOT — no page to cite.
    negated = compile_ast({"version": 1,
                           "root": {"kind": "not", "child": regex_node()}})
    assert negated.scan == []
    # A title pattern does not match in the page text at all.
    title = compile_ast({"version": 1, "root": regex_node(scope="title")})
    assert title.scan == []


def test_a_pattern_under_an_or_is_marked_and_keeps_the_listing():
    compiled = compile_ast({"version": 1, "root": {
        "kind": "or", "children": [regex_node(), FILTER_NODE]}})
    # Collected, but flagged: answering with the finds would drop every report
    # that satisfies only the other side of the OR.
    assert compiled.scan == [PATTERN]
    assert compiled.scan_in_or is True


def test_the_note_says_what_the_pattern_is_worth_here():
    alone = compile_ast({"version": 1, "root": regex_node()})
    with_word = compile_ast({"version": 1, "root": {
        "kind": "and", "children": [regex_node(), WORD_NODE]}})
    assert alone.notes == ["regex_scan"]
    # Next to a search word the ladder ranks, and the pattern only narrows.
    assert with_word.notes == ["regex_gate"]


# --- the scan itself ----------------------------------------------------------


def test_the_snippet_marks_the_find():
    text = "Ein " + "x" * 200 + " Rissbildung an der Naht " + "y" * 200
    out = snippet(compile_patterns([PATTERN]), text)
    assert ">>Riss<<" in out
    # A window, not the page: cut on both sides and said so.
    assert out.startswith("… ") and out.endswith(" …")


def test_an_empty_match_is_not_a_find():
    # `/x*/` matches between every pair of characters and points at nothing.
    assert snippet(compile_patterns(["x*"]), "abc") == ""


# --- the answer ---------------------------------------------------------------


def test_a_regex_alone_answers_with_page_hits(client):
    data = search(client, regex_node())
    assert data["doc_level"] is False
    assert data["order"] == "relevance"
    assert data["hits"], "the pattern does occur in the holdings"
    for hit in data["hits"]:
        assert hit["page_no"] >= 1
        assert ">>" in hit["snippet"]


def test_the_ranking_counts_the_finds_per_page(client):
    data = search(client, regex_node(), limit=10)
    scores = [hit["score"] for hit in data["hits"]]
    assert scores == sorted(scores, reverse=True)
    assert scores[0] >= 1


def test_the_next_page_continues_the_ranking(client):
    first = search(client, regex_node())
    assert first["next_cursor"]
    res = client.get("/api/search", params={"cursor": first["next_cursor"]})
    assert res.status_code == 200
    second = res.json()
    assert second["hits"]
    assert second["hits"][0]["score"] <= first["hits"][-1]["score"]
    # The same page must not appear twice.
    key = lambda hit: (hit["filename"], hit["page_no"])  # noqa: E731
    assert not {key(h) for h in first["hits"]} & {key(h) for h in second["hits"]}


def test_a_metadata_order_is_left_to_the_database(client):
    """`name` because it is one the HOST has of every file. The two metadata
    orders this test used to name (`date`, `type`) were the MPA's own `year`
    and `doc_type`; a sort key is `field:<id>` since 2026-08-29 and which ids
    exist is a property of the corpus this fixture built."""
    data = search(client, regex_node(), order="name")
    assert data["order"] == "name"
    assert data["hits"]


def test_a_pattern_under_an_or_stays_a_listing(client):
    data = search(client, {"kind": "or", "children": [regex_node(), FILTER_NODE]})
    assert data["doc_level"] is True


def test_a_pattern_next_to_a_search_word_leaves_the_ranking_to_the_index(client):
    data = search(client, {"kind": "and", "children": [regex_node(), WORD_NODE]})
    assert data["doc_level"] is False
    assert data["hits"]
