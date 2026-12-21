"""An empty round needs no judge (2026-12-04).

The ledger judged every round of the lead with a model call. Following the
stuck detector of OpenHands, the obvious cases are now settled without one
(agentgraph/ledger.py `mechanical`, graph._keep_ledger):

  * a round whose calls brought no new source (the registry did not grow)
    is a dry round directly, with a mechanical entry, and the ledger model
    is not asked; so is a round of nothing but exact repeats;
  * a round that registered new sources is still judged by the model,
    because new sources do not mean progress; so is a round without a call
    that reads the holdings (a memory note, a requested analysis);
  * the thresholds stay: LEDGER_STALL_ROUNDS mechanical rounds put the note
    in front of the lead, with what the model last said is missing,
    LEDGER_FORCE_ROUNDS force the answer; the exact-repeat brake stays;
  * a worker of live research counts "new" the same way (`ledger.dry_call`);
  * the log says which rounds were settled mechanically.

No model: the ledger model, the tools and the worker are scripted.
"""
from __future__ import annotations

import logging

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import (AIMessage, HumanMessage,  # noqa: E402
                                     SystemMessage, ToolMessage)

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph import ledger as L  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402

from test_a_worker_takes_stock import _Script, _of, rig  # noqa: E402,F401

#: What a query finds: a page the state already has, a new one, nothing.
PAGES = {"known": [(41, "S. 4")], "new": [(42, "S. 5")], "nothing": []}


def _state(calls: list[tuple[str, dict]], dry: int = 0, previous=None,
           history: list | None = None) -> dict:
    reg = sources.new()
    sources.register(reg, "752329.pdf", "S. 4", file_id=1, file_version=1,
                     item_type="mpa/page", item_id=41, locator={"page_no": 4})
    return {"messages": [SystemMessage(content="Du bist der Agent."),
                         HumanMessage(content="Rm und Rp0,2 von 752329?"),
                         *(history or []),
                         AIMessage(content="", tool_calls=[
                             {"name": name, "args": args, "id": f"c{i}"}
                             for i, (name, args) in enumerate(calls)])],
            "sources": reg, "memory": [], "round": 3, "trace": [], "lang": "de",
            "model": "m", "think": False, "tier": C.TIER_MANUAL,
            "dry_rounds": dry, "ledger": previous or []}


@pytest.fixture()
def node(monkeypatch):
    seen = {"events": [], "asked": 0}
    monkeypatch.setattr(G, "_writer", lambda: seen["events"].append)
    monkeypatch.setattr(G, "current_request_class", lambda: "interactive")
    monkeypatch.setattr(L, "ledger_model", lambda: "small")
    monkeypatch.setattr(C, "LEDGER_STALL_ROUNDS", 2)
    monkeypatch.setattr(C, "LEDGER_FORCE_ROUNDS", 4)

    def dispatch(reg, mem, name, args, filters, lang, config_id, *a, **kw):
        found = PAGES.get(str(args.get("query") or ""), [])
        for item, place in found:
            sources.register(reg, "752329.pdf", place, file_id=1, file_version=1,
                             item_type="mpa/page", item_id=item,
                             locator={"page_no": int(place[3:])})
        return "Treffer." if found else "Keine Treffer.", len(found), []

    def ask(*a, **kw):
        seen["asked"] += 1
        return L.read("BUCH: fortschritt=ja | schleife=nein | fehlt=nichts")

    monkeypatch.setattr(G, "dispatch_readonly", dispatch)
    monkeypatch.setattr(L, "ask", ask)
    return seen


def _ledger_event(seen: dict) -> dict:
    [event] = [e for e in seen["events"] if e.get("node") == "ledger"]
    return event


def test_a_round_without_a_new_source_is_dry_without_the_model(node, caplog):
    with caplog.at_level(logging.INFO, logger=G._log.name):
        upd = G.tools_node(_state([("search", {"query": "known"}),
                                   ("search", {"query": "nothing"})]))
    assert node["asked"] == 0
    assert upd["dry_rounds"] == 1
    event = _ledger_event(node)
    assert event == {**event, "progress": False, "loop": None, "new_sources": 0,
                     "calls": 2, "model": "", "mechanical": True, "dry": 1}
    assert upd["ledger"][-1]["mechanical"] is True
    assert upd["trace"][-1]["kind"] == "ledger" and upd["trace"][-1]["mechanical"]
    assert "ledger round 3: settled mechanically — no new source" in caplog.text


def test_a_round_of_repeats_only_is_dry_and_the_repeat_brake_stays(node):
    earlier = [AIMessage(content="", tool_calls=[
                   {"name": "search", "args": {"query": "new"}, "id": "e1"}]),
               ToolMessage(content="Treffer.", tool_call_id="e1", name="search")]
    state = _state([("search", {"query": "new"})], history=earlier)
    state["stalled"] = 1
    upd = G.tools_node(state)
    assert node["asked"] == 0
    event = _ledger_event(node)
    assert event["mechanical"] is True and event["loop"] is True
    # The exact-repeat brake counts as it always did and forces the answer
    # at STALLED_ROUNDS.
    assert upd["stalled"] == 2 and upd["finalize"] is True


def test_a_round_with_a_new_source_is_judged_by_the_model(node):
    upd = G.tools_node(_state([("search", {"query": "known"}),
                               ("search", {"query": "new"})]))
    assert node["asked"] == 1
    event = _ledger_event(node)
    assert "mechanical" not in event and event["model"] == "small"
    assert event["new_sources"] == 1 and upd["dry_rounds"] == 0


def test_a_round_that_reads_no_holdings_is_judged_by_the_model(node):
    G.tools_node(_state([("memory_write", {"note": "Rm gesucht"})]))
    assert node["asked"] == 1
    assert "mechanical" not in _ledger_event(node)


def test_the_thresholds_stay_and_the_note_says_what_the_model_said_is_missing(node):
    said = L.Entry(2, False, False, "die Prüfnorm", "S. 7", model="small").as_dict()
    upd = G.tools_node(_state([("search", {"query": "nothing"})], dry=1,
                              previous=[said]))
    assert node["asked"] == 0 and upd["dry_rounds"] == 2
    event = _ledger_event(node)
    assert event["stalled"] is True and event["forced"] is False
    note = upd["messages"][-1]
    assert note.name == G.LEDGER_NOTE and "die Prüfnorm" in note.content
    node["events"].clear()
    upd = G.tools_node(_state([("search", {"query": "nothing"})], dry=3))
    assert upd["dry_rounds"] == 4 and upd["finalize"] is True
    assert _ledger_event(node)["forced"] is True
    assert (C.LEDGER_STALL_ROUNDS, C.LEDGER_FORCE_ROUNDS) == (2, 4)


def test_a_mechanical_entry_is_kept_and_read_back():
    entry = L.mechanical(5, [{"tool": "search"}], False, 0)
    assert entry is not None and entry.mechanical and entry.moving is False
    assert L.Entry.from_dict(entry.as_dict()) == entry
    assert L.mechanical(5, [{"tool": "search"}], False, 2) is None
    assert L.mechanical(5, [{"tool": "memory_read"}], False, 0) is None
    assert L.mechanical(5, [{"tool": "search"}], True, 0).loop is True


# -- one notion of "new" ------------------------------------------------------------------

def test_new_means_the_registry_grew_for_the_lead_and_for_a_worker():
    assert L.dry_call("search", 3, 4) is False
    assert L.dry_call("read_page", 3, 3) is True
    assert L.dry_call("delegate", 3, 3) is True
    for name in ("share", SA.SHARE, "memory_write", "memory_read",
                 "request_analysis", "ask_user"):
        assert L.dry_call(name, 3, 3) is None


class _Notes(_Script):
    """Searches, writes memory notes in between, then answers."""

    def __init__(self, calls: list[tuple[str, dict]]):
        super().__init__([])
        self.calls = calls

    def invoke(self, messages, config=None):
        done = sum(1 for m in messages if isinstance(m, AIMessage) and m.tool_calls)
        last = str(getattr(messages[-1], "content", ""))
        if done < len(self.calls) and not last.startswith("Ergebnis"):
            name, args = self.calls[done]
            return AIMessage(content="", tool_calls=[
                {"name": name, "args": args, "id": f"n{done}"}])
        return super().invoke(messages, config)


def _worker(calls):
    from backend.services.agentgraph import swarm_control as SC
    swarm = SC.Swarm("t-new", 1, ["Teilaufgabe"])
    script = _Notes(calls)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SA, "make_llm", lambda model=None, **kw: script)
        SA.run_subagent("Teilaufgabe", [], None, "de", "m", swarm=swarm,
                        index=0, round_no=1, budget=False, max_steps=8)
    return swarm.drain()


def test_a_worker_counts_a_memory_note_neither_way(rig):
    # SWARM_STALL_STEPS is 2 here. Two memory notes after a find are not two
    # dry calls: nothing was searched.
    events = _worker([("search", {"query": "p41"}),
                      ("memory_write", {"note": "a"}),
                      ("memory_write", {"note": "b"})])
    assert _of(events, "stalled") == []
    # Two searches that bring nothing new are.
    events = _worker([("search", {"query": "p41"}),
                      ("search", {"query": "nothing"}),
                      ("memory_write", {"note": "a"}),
                      ("search", {"query": "p41"})])
    [stalled] = _of(events, "stalled")
    assert stalled["dry"] == 2
