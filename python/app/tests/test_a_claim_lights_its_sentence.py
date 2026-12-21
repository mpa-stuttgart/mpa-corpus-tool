"""A click on a citation lights the sentence the claim rests on.

It lit the search words: every "Rm" on the page, when the answer said "Rm lag
bei 235 MPa". The claim now travels with the click and `services.evidence`
ranks the cited item's sentences against it (2026-09-26) — by the
cross-encoder since 2026-11-29, which may also say that no sentence of the
passage carries the claim.
"""
from __future__ import annotations

import numpy as np
import pytest

from backend.services import evidence


@pytest.fixture(autouse=True)
def _no_reranker(monkeypatch):
    """No reranker served, unless a test brings one: the tests below the
    cross-encoder's own exercise what answers without it."""
    def none(claim, candidates):
        raise RuntimeError("no reranker is served")
    monkeypatch.setattr(evidence, "_default_scorer", none)

PAGE = ("Prüfbericht 755389. Die Zugprobe Z1 wurde bei Raumtemperatur geprüft. "
        "Die Zugfestigkeit Rm lag bei 235 MPa, die Dehngrenze bei 180 MPa. "
        "Die Bruchdehnung betrug 12 %, z. B. an Probe Z2 gemessen. "
        "Im Schliffbild zeigt die Naht keine intermetallischen Phasen.\n\n"
        "Tabelle 3: Übersicht der Proben")


def test_a_passage_splits_into_its_sentences():
    got = evidence.sentences(PAGE)
    assert got[1] == "Die Zugfestigkeit Rm lag bei 235 MPa, die Dehngrenze bei 180 MPa."
    # No break after an abbreviation.
    assert "Die Bruchdehnung betrug 12 %, z. B. an Probe Z2 gemessen." in got
    # A fragment joins its neighbour, a blank line still breaks.
    assert got[0].startswith("Prüfbericht 755389. Die Zugprobe")
    assert got[-1] == "Tabelle 3: Übersicht der Proben"


def test_an_over_long_run_is_cut():
    table = "\n".join(f"Probe {i} | 235 | 180 | 12" for i in range(60))
    assert all(len(s) <= evidence.MAX_SENTENCE_CHARS
               for s in evidence.sentences(table))


def test_the_claim_loses_its_citations_and_marks():
    assert (evidence.clean_claim("**Rm** lag bei 235 MPa [Quelle 4, Quelle 7].")
            == "Rm lag bei 235 MPa .")


def test_the_number_decides_between_two_sentences_on_one_property():
    candidates = evidence.sentences(PAGE)
    scores = evidence.lexical_scores("Die Dehngrenze lag bei 180 MPa", candidates)
    best = candidates[int(np.argmax(scores))]
    assert "180 MPa" in best


def _fake_embedder(target: str):
    """Claim and the target sentence point one way, everything else another."""
    def embed(texts):
        out = []
        for i, text in enumerate(texts):
            v = np.array([1.0, 0.0]) if (i == 0 or text == target) \
                else np.array([0.0, 1.0])
            out.append(v)
        return out
    return embed


def test_a_dense_ranking_picks_the_carrying_sentence(db):
    conn = db.connect()
    _seed(conn)
    target = "Im Schliffbild zeigt die Naht keine intermetallischen Phasen."
    got = evidence.locate(conn, "mpa/page", 1,
                          "Bei FSW entstehen kaum intermetallische Phasen [Quelle 16].",
                          embed=_fake_embedder(target))
    assert got["method"] == "dense"
    assert got["sentences"] == [target]
    assert got["candidates"] >= 4 and got["readings"] == 1
    assert set(got["ms"]) == {"split", "rank"}


def test_without_an_embedder_the_words_rank_alone(db):
    conn = db.connect()
    _seed(conn)

    def down(texts):
        raise TimeoutError("cold")
    got = evidence.locate(conn, "mpa/page", 1, "Rm lag bei 235 MPa [Quelle 4]",
                          embed=down)
    assert got["method"] == "lexical"
    assert got["sentences"] == [
        "Die Zugfestigkeit Rm lag bei 235 MPa, die Dehngrenze bei 180 MPa."]


def test_nothing_in_common_lights_nothing(db):
    conn = db.connect()
    _seed(conn)
    got = evidence.locate(conn, "mpa/page", 1, "Wetter morgen sonnig",
                          embed=lambda texts: (_ for _ in ()).throw(OSError()))
    assert got["sentences"] == []


def _seed(conn):
    from mpa_corpus import testing
    testing.seed_document(conn, doc_id=1, pages=1)
    conn.execute("DELETE FROM item_text")
    conn.execute(
        "INSERT INTO item_text (item_type, item_id, step_key, file_id, ordinal,"
        " text, char_count) VALUES ('mpa/page', 1, 'k', 1, 0, ?, ?)",
        (PAGE, len(PAGE)))
    conn.commit()


def test_the_route_answers_with_sentences_and_timings(db, monkeypatch, sign_in):
    from fastapi.testclient import TestClient

    from backend.api import app

    conn = db.connect()
    _seed(conn)
    conn.close()

    def down(texts):
        raise TimeoutError("cold")
    monkeypatch.setattr(evidence, "_default_embedder", down)
    with TestClient(app) as client:
        sign_in(client)
        res = client.post("/api/evidence", json={
            "item_type": "mpa/page", "item_id": 1,
            "claim": "Die Bruchdehnung betrug 12 % [Quelle 3]"})
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["sentences"] == [
            "Die Bruchdehnung betrug 12 %, z. B. an Probe Z2 gemessen."]
        assert body["method"] == "lexical"
        missing = client.post("/api/evidence", json={
            "item_type": "mpa/page", "item_id": 99, "claim": "x"})
        assert missing.status_code == 404


@pytest.mark.parametrize("claim", ["", "[Quelle 3]"])
def test_an_empty_claim_asks_for_nothing(db, claim):
    conn = db.connect()
    _seed(conn)
    got = evidence.locate(conn, "mpa/page", 1, claim,
                          embed=lambda texts: pytest.fail("embedded"))
    assert got == {"sentences": [], "method": "none", "readings": 1,
                   "candidates": got["candidates"], "ms": got["ms"]}


# -- the cross-encoder (2026-11-29) ---------------------------------------------------

def _judge(scores: dict[str, float]):
    """A scorer that judges each sentence by the first key it contains."""
    def scorer(claim, candidates):
        assert claim.startswith("Die Dehngrenze")
        return [next((v for k, v in scores.items() if k in s), 0.02)
                for s in candidates]
    return scorer


def test_the_reranker_picks_the_sentence_that_states_the_claim(db):
    conn = db.connect()
    _seed(conn)
    got = evidence.locate(conn, "mpa/page", 1,
                          "Die Dehngrenze lag bei 180 MPa [Quelle 2].",
                          embed=lambda texts: pytest.fail("embedded"),
                          scorer=_judge({"180 MPa": 0.99, "12 %": 0.4}))
    assert got["method"] == "rerank"
    assert got["sentences"] == [
        "Die Zugfestigkeit Rm lag bei 235 MPa, die Dehngrenze bei 180 MPa."]
    assert got["unsupported"] is False and got["best"] > 0.99


def test_a_claim_no_sentence_states_lights_nothing(db):
    """Below SUPPORT_MIN the passage does not carry the claim, and the
    viewer paints what it painted before — not the least bad sentence."""
    conn = db.connect()
    _seed(conn)
    got = evidence.locate(conn, "mpa/page", 1,
                          "Die Dehngrenze lag bei 999 MPa [Quelle 2].",
                          scorer=_judge({"180 MPa": 0.3}))
    assert got["method"] == "rerank"
    assert got["sentences"] == [] and got["unsupported"] is True


def test_the_number_breaks_a_tie_the_reranker_leaves(db):
    conn = db.connect()
    _seed(conn)
    got = evidence.locate(conn, "mpa/page", 1,
                          "Die Dehngrenze lag bei 180 MPa [Quelle 2].",
                          scorer=_judge({"180 MPa": 0.9, "12 %": 0.9}))
    # Both judged alike; the one that repeats the number leads, and the other
    # is within the margin only where its bonus is too.
    assert got["sentences"][0].startswith("Die Zugfestigkeit Rm")


def test_a_reranker_that_does_not_answer_leaves_the_embedding(db):
    conn = db.connect()
    _seed(conn)
    target = "Im Schliffbild zeigt die Naht keine intermetallischen Phasen."

    def cold(claim, candidates):
        raise TimeoutError("cold")
    got = evidence.locate(conn, "mpa/page", 1,
                          "Bei FSW entstehen kaum intermetallische Phasen.",
                          embed=_fake_embedder(target), scorer=cold)
    assert got["method"] == "dense" and got["sentences"] == [target]
    assert "unsupported" not in got

