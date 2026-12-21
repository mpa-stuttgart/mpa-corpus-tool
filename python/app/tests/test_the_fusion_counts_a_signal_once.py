"""The fusion counts a signal once, and the reranker reads where it matched
(2026-11-29).

Three things a page's analysis level used to decide instead of its relevance:

  * an item counted once per HIT, not per arm — three passages of a page were
    three votes;
  * every arm voted on its own — a page analysed at every level stood in
    four arms, one analysed at the lowest in BM25 alone;
  * the reranker's pool was the fused top — a page only BM25 could see lost
    its place before the cross-encoder judged it, and the cross-encoder read
    the head of the page rather than where the words matched.

Plus what reranking now adds: the house reranker where a pipeline names
none, a note when no candidate clearly answers, and the finds several
workers of a swarm agree on.
"""
from __future__ import annotations

import pytest

from backend.data import configs, embeddings
from backend.services import rerank


def _key(h):
    return h["id"]


def _hits(*ids, **extra):
    return [{"id": i, "item_type": "mpa/page", "item_id": i, **extra}
            for i in ids]


def test_an_item_counts_once_per_arm_at_its_best_rank():
    # Three passages of page 1 reported at it, then page 2.
    arm = _hits(1, 1, 1, 2)
    other = _hits(2, 1)
    fused = embeddings.rrf(arm, other, key=_key, limit=5)
    score = {h["id"]: h["score"] for h in fused}
    k = embeddings.K_RRF
    assert score[1] == round(1 / (k + 1) + 1 / (k + 2), 5)
    # Page 2 is rank 4 in the first arm by position, but its best rank
    # there is where it stands.
    assert score[2] == round(1 / (k + 4) + 1 / (k + 1), 5)


def test_arms_of_one_signal_vote_once():
    """Two dense arms agreeing on page 1 are one dense judgement: page 1
    and page 2 (first in the lexical arm) tie — summed per arm, the page
    with more vectors won."""
    page_vectors, passage_vectors, bm25 = _hits(1), _hits(1), _hits(2)
    fused = embeddings.rrf(page_vectors, passage_vectors, bm25, key=_key,
                           limit=5, families=["dense", "dense", "lexical"])
    assert fused[0]["score"] == fused[1]["score"]
    # Without families, as before: the two dense arms add up.
    plain = embeddings.rrf(page_vectors, passage_vectors, bm25, key=_key,
                           limit=5)
    assert plain[0]["id"] == 1 and plain[0]["score"] > plain[1]["score"]


@pytest.mark.parametrize("name, family", [
    ("bm25", "lexical"), ("keyword:mpa/analysis", "lexical"),
    ("items:mpa/passage", "dense"), ("items:mpa/page", "dense"),
    ("items-visual:pdf/figure", "visual")])
def test_an_arm_names_its_signal(name, family):
    assert embeddings.arm_family(name) == family


def test_every_arm_keeps_its_best_in_the_pool():
    """Pages 1-4 are found by two dense arms; page 9 only by BM25, first.
    A pool of three keeps page 9 when each arm reserves its best."""
    dense_a, dense_b = _hits(1, 2, 3, 4), _hits(1, 2, 3, 4)
    lexical = _hits(9)
    # Two lexical votes for the dense pages so the sums beat page 9.
    lexical_b = _hits(1, 2, 3, 4)
    lists = (dense_a, dense_b, lexical, lexical_b)
    fams = ["dense", "visual", "lexical", "keyword"]
    without = embeddings.rrf(*lists, key=_key, limit=3, families=fams)
    assert 9 not in {h["id"] for h in without}
    kept = embeddings.rrf(*lists, key=_key, limit=3, families=fams, reserve=1)
    assert 9 in {h["id"] for h in kept} and len(kept) == 3
    # Still in fused order.
    assert [h["score"] for h in kept] == sorted((h["score"] for h in kept),
                                                reverse=True)


def test_what_was_found_below_rides_along():
    page = _hits(1, snippet="Seite 4 Kopf")
    deep = _hits(1, snippet="Bild 7: >>Härteverlauf<< HV10",
                 matched_type="mpa/analysis")
    [fused] = embeddings.rrf(page, deep, key=_key, limit=5)
    assert fused["snippet"] == "Seite 4 Kopf"
    assert fused["found_below"] == [{"type": "mpa/analysis",
                                     "snippet": "Bild 7: >>Härteverlauf<< HV10"}]


# -- what the cross-encoder reads -------------------------------------------------------

def test_the_reranker_reads_around_the_matched_words(monkeypatch):
    text = ("Kopf der Seite. " * 120) + "Die Zugfestigkeit Rm betrug 510 MPa." \
        + (" Fußzeile." * 50)
    monkeypatch.setattr(rerank, "_excerpt", lambda conn, hit, steps=None: text)
    hit = {"item_type": "mpa/page", "item_id": 1, "filename": "752329.pdf",
           "locator": {"page_no": 4}, "snippet": "Die >>Zugfestigkeit<< Rm",
           "found_below": [{"type": "mpa/analysis",
                            "snippet": "Diagramm: >>Rm<< über Temperatur"}]}
    doc = rerank._document_of(None, hit)
    head, matched, own = doc.split("\n")
    assert head.startswith("752329.pdf")
    assert matched == "Diagramm: Rm über Temperatur"
    assert "510 MPa" in own and own.startswith("…")
    assert len(doc) <= rerank.EXCERPT_CHARS + 40
    assert ">>" not in doc


def test_a_short_page_is_read_whole():
    assert rerank.window("kurz", ["x"], 100) == "kurz"
    assert rerank.window("a" * 300, [], 100) == "a" * 100


def test_a_claim_is_told_what_to_check():
    q = rerank.instructed("Prüfe X", "Rm lag bei 510 MPa")
    assert q == "<Instruct>: Prüfe X\n<Query>: Rm lag bei 510 MPa\n"


# -- the house reranker ------------------------------------------------------------------

def test_a_pipeline_that_names_none_takes_the_house_reranker(monkeypatch):
    from backend.services import llm

    monkeypatch.setattr(configs, "RERANKER_DEFAULT", "qwen3-reranker-8b")
    monkeypatch.setattr(llm, "compat_service",
                        lambda m: "rag-text-rerank" if m == "qwen3-reranker-8b"
                        else None)
    assert configs.reranker_of({}) == "qwen3-reranker-8b"
    assert configs.reranker_of(None) == "qwen3-reranker-8b"
    # Said off is off; named is named.
    assert configs.reranker_of({"reranker_model": ""}) == ""
    assert configs.reranker_of({"reranker_model": "other"}) == "other"
    # Not served: none rather than a call that fails on every search.
    monkeypatch.setattr(llm, "compat_service", lambda m: None)
    assert configs.reranker_of({}) == ""
    monkeypatch.setattr(configs, "RERANKER_DEFAULT", "")
    assert configs.reranker_of({}) == ""


def test_a_search_no_candidate_clearly_answers_says_so():
    from backend.services.agentgraph import tools as T

    weak = [{"rerank_score": 0.05}, {"rerank_score": 0.11}]
    assert T._weak_rerank(weak) == 0.11
    assert T._weak_rerank([{"rerank_score": 0.9}, {"rerank_score": 0.01}]) is None
    # Not reranked: nothing to say.
    assert T._weak_rerank([{"score": 0.01}]) is None


# -- a swarm's agreed finds ----------------------------------------------------------------

def test_the_finds_several_workers_cite_lead_the_merge():
    from backend.services.agentgraph import subagents as SA

    texts = ["Rm 510 MPa [Quelle 3]; Härte [Quelle 7].",
             "Bestätigt [Quelle 3], dazu [Quelle 9] und [Quelle 7]",
             "Nur [Quelle 3, 4]."]
    assert SA.agreed_finds(texts) == [(3, 3), (7, 2)]
    line = SA.agreed_line(texts, "de")
    assert line.startswith("Von mehreren Workern")
    assert "[Quelle 3] (3 Worker)" in line and "[Quelle 9]" not in line
    assert SA.agreed_line(["[Quelle 1]", "[Quelle 2]"], "de") == ""
