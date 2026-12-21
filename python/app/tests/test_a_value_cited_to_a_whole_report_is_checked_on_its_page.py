"""A value cited to a whole report is checked on the page that carries it
(2026-10-15).

Seen live on the shared vLLM services: an answer cited reports listed by
`filter_reports` — the report, no page — for specific values, and sixteen
claims came back unchecked with "Beleg ohne Adresse". A report listed by
`filter_reports` is registered with its file id now; the check looks for the
part of that file that repeats the claim's numbers and judges the claim
there, and says it found the page itself. A value no part carries stays
unchecked and is said to be (since 2026-11-06 a sentence is corrected where
it stands, against the page the check read; one without a page has none).

The store is a test database; the model is scripted.
"""
from __future__ import annotations

import pytest

from backend.services import evidence
from backend.services.agentgraph import sources
from backend.services.agentgraph import verify as V
from mpa_corpus import content, projection, testing

PAGE_TWO = ("Ergebnisse der Zugversuche: Die Zugfestigkeit Rm betrug im Mittel"
            " 512 MPa bei einer Dehngrenze von 340 MPa.")


@pytest.fixture()
def conn(db):
    c = db.connect()
    testing.seed_document(c, doc_id=1, pages=3)
    projection.put_item_text(c, content.PAGE, 102, 1, PAGE_TWO, ordinal=1,
                             locator={"page_no": 2})
    c.commit()
    yield c
    c.close()


def _whole_report(reg: dict) -> int:
    return sources.register(reg, "MPA_903_4711.pdf", None, file_id=1,
                            file_version=1)


def test_the_page_that_repeats_the_numbers_is_found(conn):
    part = evidence.locate_part(conn, 1, "Die Zugfestigkeit lag bei 512 MPa.")
    assert part == {"item_type": content.PAGE, "item_id": 102,
                    "locator": {"page_no": 2}}


def test_a_value_no_page_repeats_is_not_placed_anywhere(conn):
    assert evidence.locate_part(conn, 1, "Die Härte lag bei 230 HV10.") is None


def test_the_claim_is_judged_on_the_page_it_was_found_on(conn):
    reg = sources.new()
    no = _whole_report(reg)
    claims = V.claims_of(f"Die Zugfestigkeit lag bei 512 MPa [Quelle {no}].", reg)
    seen: list = []

    def ask(claim, excerpt, file, place):
        seen.append((excerpt, place))
        return V.SUPPORTED, "Rm betrug im Mittel 512 MPa"

    def relocate(entry, prose):
        return V.relocated(conn, entry, prose, "de")

    def fetch(entry):
        return V.page_text(conn, entry)

    [verdict] = list(V.run(claims, reg, "de", "m", ask=ask, fetch=fetch,
                           relocate=relocate, budget_s=5, concurrency=1))
    assert verdict.verdict == V.SUPPORTED and verdict.located
    assert verdict.place == content.render_locator(content.PAGE,
                                                   {"page_no": 2}, "de")
    assert "512 MPa" in seen[0][0]
    assert verdict.as_dict()["located"] is True
    assert V.to_mend([verdict]) == []


def test_a_value_without_a_page_stays_unchecked_and_is_not_corrected(conn):
    reg = sources.new()
    no = _whole_report(reg)
    claims = V.claims_of(f"Die Härte lag bei 230 HV10 [Quelle {no}].", reg)
    [verdict] = list(V.run(
        claims, reg, "de", "m",
        ask=lambda *a: pytest.fail("nothing to ask about"),
        fetch=lambda entry: V.page_text(conn, entry),
        relocate=lambda entry, prose: V.relocated(conn, entry, prose, "de"),
        budget_s=5, concurrency=1))
    assert (verdict.verdict, verdict.reason) == (V.UNCHECKED, V.NO_ADDRESS)
    assert V.to_mend([verdict]) == []


def test_a_find_with_a_place_is_not_looked_for_nor_sent_back(conn):
    # A registry entry with a place and no item address (a find the check
    # cannot open) is not a whole report: it is neither looked through nor
    # owed a page.
    reg = sources.new()
    no = sources.register(reg, "MPA_903_4711.pdf", "S. 3", file_id=1,
                          file_version=1)
    claims = V.claims_of(f"Die Zugfestigkeit lag bei 512 MPa [Quelle {no}].", reg)
    [verdict] = list(V.run(
        claims, reg, "de", "m",
        ask=lambda *a: pytest.fail("nothing to ask about"),
        fetch=lambda entry: V.page_text(conn, entry),
        relocate=lambda entry, prose: pytest.fail("not a whole report"),
        budget_s=5, concurrency=1))
    assert (verdict.reason, verdict.place, verdict.located) == (
        V.NO_ADDRESS, "S. 3", False)
    assert V.to_mend([verdict]) == []
