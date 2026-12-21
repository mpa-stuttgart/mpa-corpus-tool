"""A citation list may repeat the word: `[Quelle 16, Quelle 39]`.

The model writes a list in one bracket both ways — `[Quelle 16, 39]` and
`[Quelle 16, Quelle 39]` — and the parser read only the first. The second was
left as text: not a button in the answer, not renumbered when a worker's
answer was folded into the swarm's.
"""
from backend.services.agentgraph import sources
from backend.services.agentgraph.subagents import _merge_subresult
from backend.services.citations import CITE_RE, expand_body


def _bodies(text: str) -> list[list[int]]:
    return [expand_body(m.group(1)) for m in CITE_RE.finditer(text)]


def test_every_element_of_a_list_may_carry_the_word():
    assert _bodies("FSW [Quelle 16, Quelle 39].") == [[16, 39]]
    assert _bodies("[Quelle 1-3, Quelle 7]") == [[1, 2, 3, 7]]
    assert _bodies("[Quelle 4, 5] und [Quelle 2]") == [[4, 5], [2]]


def test_a_bracket_that_is_no_citation_stays_text():
    assert _bodies("[Quelle 16, Quelle]") == []
    assert _bodies("[Quelle 16, Tabelle 3]") == []
    assert _bodies("[16, 39]") == []


def test_the_merge_renumbers_every_element():
    parent = sources.new()
    for i in range(10):
        sources.register(parent, f"p{i}.pdf", "1")
    sub = {"reg": sources.new(), "notes": [],
           "answer": "Riss [Quelle 1, Quelle 2], Naht [Quelle 2]."}
    sources.register(sub["reg"], "w1.pdf", "3")
    sources.register(sub["reg"], "w2.pdf", "4")
    text, _numbers = _merge_subresult(parent, [], sub)
    assert text == "Riss [Quelle 11, 12], Naht [Quelle 12]."
