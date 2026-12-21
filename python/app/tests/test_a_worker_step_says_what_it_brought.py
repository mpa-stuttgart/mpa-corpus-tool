"""A worker's step says what it brought (2026-09-27).

Feedback on a worker's lane that read "Suche · Zugversuch 6892-1, Schritt 10"
eleven times over: "da sieht man doch nicht, was der Agent genau gemacht
hat". The page knew the call and, from `found`, only the finds that were
new. Now every tool call of a worker is followed by `outcome`:

  * its hits, each as the find it registered — the key `found` uses, the
    address, the passage it matched — and whether this call registered it;
  * how many hits the tool reported and how many finds were new;
  * where there are no hits, the head of what the worker read, readable;
  * the step that already made exactly this call, if one did.

Never the worker's own numbers. No model: scripted workers and tools.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import AIMessage  # noqa: E402

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402

from test_a_swarm_tells_what_it_found import FINDS  # noqa: E402


class _Searching:
    """Searches its queries in turn, then answers."""

    def __init__(self, queries: list[str]):
        self.queries = queries

    def invoke(self, messages, config=None):
        done = sum(1 for m in messages if isinstance(m, AIMessage))
        if done < len(self.queries):
            return AIMessage(content="", tool_calls=[
                {"name": "search", "args": {"query": self.queries[done]},
                 "id": f"s{done}"}])
        return AIMessage(content="Befund [Quelle 1].")


@pytest.fixture()
def rig(monkeypatch):
    """A search registers what FINDS says and returns its rows as the
    real handlers do: the worker's number, the report, the passage."""
    def dispatch(reg, mem, name, args, filters, lang, config_id, run_id=None, as_if=None):
        query = str(args.get("query") or "")
        lines, rows = [], []
        for file, place, address in FINDS.get(query, []):
            n = sources.register(reg, file, place, matches=[query],
                                 **(address or {}))
            lines.append(f"[Quelle {n}] {file} {place or ''}: Treffer zu {query}")
            rows.append({"no": n, "file": file, "place": place,
                         "snippet": f"Treffer zu {query}", **(address or {})})
        return "\n".join(lines) or "Keine Treffer.", len(rows), rows

    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    SC.reset()
    yield
    SC.reset()


def _outcomes(queries: list[str]) -> tuple[list[dict], list[dict]]:
    swarm = SC.Swarm("t-outcome", 1, ["Teilaufgabe"])
    worker = _Searching(queries)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SA, "make_llm", lambda model=None, **kw: worker)
        SA.run_subagent("Teilaufgabe", [], None, "de", "m", swarm=swarm,
                        index=0, round_no=1, max_steps=8)
    events = swarm.drain()
    return ([e for e in events if e.get("status") == "outcome"],
            [e for e in events if e.get("status") == "found"])


def test_every_call_says_what_it_brought(rig):
    outcomes, found = _outcomes(["p41", "p41+p47", "nothing"])
    assert [o["step"] for o in outcomes] == [1, 2, 3]
    first, second, third = outcomes
    assert first["tool"] == "search" and first["count"] == 1 and first["fresh"] == 1
    assert [(h["key"], h["fresh"]) for h in first["hits"]] == [("1:mpa/page:41", True)]
    assert first["hits"][0]["snippet"] == "Treffer zu p41"
    # The second search finds page 41 again and page 47 anew.
    assert second["count"] == 2 and second["fresh"] == 1
    assert [(h["key"], h["fresh"]) for h in second["hits"]] == [
        ("1:mpa/page:41", False), ("1:mpa/page:47", True)]
    # Keyed as `found` keys them, and never with the worker's number.
    told = {f["key"] for ev in found for f in ev["finds"]}
    for outcome in outcomes:
        for hit in outcome["hits"]:
            assert hit["key"] in told
            assert "no" not in hit
            assert set(sources.ADDRESS_KEYS) <= set(hit)
        assert outcome["repeat_of"] is None
    # No hits: the head of what the worker read instead.
    assert third["hits"] == [] and third["count"] == 0 and third["fresh"] == 0
    assert third["text"] == "Keine Treffer."


def test_a_repeated_call_names_the_step_that_made_it(rig):
    outcomes, _ = _outcomes(["p41", "p99", "p41", "p99"])
    assert [o["repeat_of"] for o in outcomes] == [None, None, 1, 2]
    # Nothing new the second time round.
    assert [o["fresh"] for o in outcomes] == [1, 1, 0, 0]
    assert all(not h["fresh"] for o in outcomes[2:] for h in o["hits"])


def test_the_hits_are_capped_and_say_how_many_are_left(rig, monkeypatch):
    monkeypatch.setattr(C, "SWARM_OUTCOME_HITS", 1)
    [outcome], _ = _outcomes(["p41+p47"])
    assert len(outcome["hits"]) == 1 and outcome["more"] == 1


def test_every_hit_of_one_page_comes_along():
    # 2026-09-28: "volle Transparenz" — what a step counts and what
    # the page can open are the same rows. The cap is the largest page a tool
    # returns, so `more` stays for a deployment that lowers it.
    assert C.SWARM_OUTCOME_HITS >= max(C.SNIPPET_LIMIT, C.REPORT_LIMIT,
                                       C.FIGURE_BROWSE_LIMIT)


def test_the_text_reads_without_the_workers_numbers():
    reg = sources.new()
    n = sources.register(reg, "752329.pdf", "S. 4", matches=[])
    outcome = SA.step_outcome(1, "read_page", None, [],
                              f"Seite gelesen [Quelle {n}]: Rm = 510 MPa", reg, 0, None)
    assert outcome["text"] == "Seite gelesen (752329.pdf, S. 4): Rm = 510 MPa"
    assert "Quelle" not in outcome["text"]


def test_the_same_call_is_the_same_however_the_arguments_are_ordered():
    assert SA.call_signature("search", {"query": "a", "k": 5}) == \
        SA.call_signature("search", {"k": 5, "query": "a"})
    assert SA.call_signature("search", {"query": "a"}) != \
        SA.call_signature("search", {"query": "b"})
