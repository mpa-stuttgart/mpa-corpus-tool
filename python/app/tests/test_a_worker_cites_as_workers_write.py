"""A worker's citation is read as workers write it (2026-10-15).

Seen live on the shared vLLM services, one swarm of five workers: 26
brackets like `[Quelle 14, S.4]`, `[Quelle 16/21]` and `[Quelle 20, S.5;
Quelle 19, S.2]` in reports, check-ins and answers. The lead's `CITE_RE`
reads none of them, so they passed every mapping untouched: the page showed
a worker's own number under the swarm's numbering, and the merge handed the
lead a number from another registry. The worker side reads the place out of
the bracket and keeps the sources.

No model: a registry is built by hand.
"""
from __future__ import annotations

from backend.services.agentgraph import sources
from backend.services.agentgraph import subagents as SA


def _registry() -> dict:
    reg = sources.new()
    for page in (1, 2, 3, 4, 5):
        sources.register(reg, "bericht.pdf", f"S. {page}")
    return reg


def test_a_page_in_the_bracket_is_a_place_not_a_source():
    assert SA._cite_numbers("14, S.4") == [14]
    assert SA._cite_numbers("16/21") == [16, 21]
    assert SA._cite_numbers("20, S.5; Quelle 19, S.2") == [20, 19]
    assert SA._cite_numbers("3, Tabelle 2") == [3]
    assert SA._cite_numbers("1-3") == [1, 2, 3]


def test_the_page_never_sees_a_workers_own_number():
    reg = _registry()
    text = ("Pinbruch [Quelle 4, S.4]. Pin abgebrochen [Quelle 3/5]."
            " Beides [Quelle 2, S.2; Quelle 1, S.1].")
    readable = SA._readable(text, reg)
    assert "[Quelle" not in readable
    assert "(bericht.pdf, S. 4)" in readable
    out, cites, _ = SA.answer_for_page(text, reg, 0)
    assert "[Quelle" not in out
    assert [c["place"] for c in cites] == ["S. 4", "S. 3", "S. 5", "S. 2", "S. 1"]


def test_the_lead_gets_its_own_numbers_for_them():
    parent = sources.new()
    sources.register(parent, "anderer.pdf", "S. 9")      # the lead's #1
    reg = _registry()
    sub = {"reg": reg, "answer": "Pinbruch [Quelle 4, S.4] und [Quelle 3/5].",
           "notes": []}
    text, _ = SA._merge_subresult(parent, [], sub)
    # The worker's #4 (S. 4) is the lead's #5, its #3 and #5 the lead's #4
    # and #6 — the lead's own #1 sits in front of them.
    assert text == "Pinbruch [Quelle 5] und [Quelle 4, 6]."
