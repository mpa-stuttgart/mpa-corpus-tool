"""The lead keeps a progress ledger (2026-10-13).

After every round of tool calls a small model judges whether the round
moved the research (agentgraph/ledger.py, graph._keep_ledger):

  * the line is read forgivingly, in both languages; a model that did not
    say leaves the count as it was — silence is no evidence;
  * rounds in a row that did not move the research are counted; at
    LEDGER_STALL_ROUNDS the lead is told, in the swarm tier asked for a
    differently framed wave; at LEDGER_FORCE_ROUNDS the answer is forced; a
    round that moved resets the count;
  * the ledger is kept only where somebody reads the research, and only
    with a model;
  * nobody reviews the new wave (2026-11-29, "The lead agent runs the
    subagents"): it runs as the lead planned it.

No model: the ledger model and the workers are scripted.
"""
from __future__ import annotations

import threading
import time

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import (AIMessage, HumanMessage,  # noqa: E402
                                     SystemMessage)

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph import ledger as L  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402

TID = "t-ledger"


# -- the line --------------------------------------------------------------------------

@pytest.mark.parametrize("line, want", [
    ("BUCH: fortschritt=ja | schleife=nein | fehlt=die Prüfnorm | nächstes=Seite 7 lesen",
     {"progress": True, "loop": False, "missing": "die Prüfnorm", "next": "Seite 7 lesen"}),
    ("BUCH: progress=no | loop=yes | missing=nothing | next=answer",
     {"progress": False, "loop": True, "missing": "", "next": "answer"}),
    ("BUCH: fortschritt=vielleicht | fehlt=<der Wert>",
     {"progress": None, "loop": None, "missing": "der Wert", "next": ""}),
])
def test_the_line_is_read_in_both_languages(line, want):
    assert L.parse(line) == want


def test_the_line_is_found_anywhere_and_the_prefill_glued_on():
    assert L.read("<think>x</think>\nBUCH: fortschritt=nein | schleife=ja")["loop"] is True
    assert L.read("nothing here") is None
    assert L.read(L.PREFILL + "ja | schleife=nein")["progress"] is True


def test_an_entry_knows_whether_it_moved():
    assert L.Entry(1, True, False, "", "").moving is True
    assert L.Entry(1, True, True, "", "").moving is False
    assert L.Entry(1, False, None, "", "").moving is False
    assert L.Entry(1, None, None, "", "").moving is None
    assert L.Entry.from_dict({"round": "x"}) is None
    kept = L.Entry.from_dict(L.Entry(2, False, True, "m", "n", 3, 2, "s", 40).as_dict())
    assert kept == L.Entry(2, False, True, "m", "n", 3, 2, "s", 40)


def test_dry_rounds_count_stalls_and_force(monkeypatch):
    monkeypatch.setattr(C, "LEDGER_STALL_ROUNDS", 2)
    monkeypatch.setattr(C, "LEDGER_FORCE_ROUNDS", 4)
    still = L.Entry(1, False, False, "", "")
    moved = L.Entry(2, True, False, "", "")
    unsaid = L.Entry(3, None, None, "", "")
    assert L.dry_after(0, still) == 1
    assert L.dry_after(1, still) == 2
    assert L.dry_after(2, moved) == 0
    assert L.dry_after(2, unsaid) == 2
    assert L.dry_after(2, None) == 2
    assert [L.stalls(n) for n in range(6)] == [False, False, True, False, True, False]
    assert [L.forces(n) for n in range(6)] == [False, False, False, False, True, True]
    monkeypatch.setattr(C, "LEDGER_STALL_ROUNDS", 0)
    assert not L.stalls(4)


def test_the_digest_shows_the_question_the_ledger_and_the_round():
    text = L.digest("Rm von 752329?", [L.Entry(1, True, False, "Rp0,2", "S. 4 lesen")],
                    [{"tool": "search", "args": {"query": "Rm"}, "count": 2,
                      "result": "[Quelle 1] 752329.pdf S. 4: Rm 510 MPa"}], 1, "de")
    assert "Rm von 752329?" in text
    assert "Runde 1: fortschritt=ja, schleife=nein, fehlt=Rp0,2" in text
    assert "search({'query': 'Rm'}) → 2 Treffer" in text
    assert "Neue Quellen in dieser Runde: 1" in text


def test_the_note_names_the_rounds_and_what_is_missing():
    entry = L.Entry(4, False, True, "die Prüfnorm", "")
    plain = L.stall_note(entry, 2, "de", swarm=False)
    assert "letzten 2 Runden" in plain and "die Prüfnorm" in plain
    # Outside a swarm the person started, the ledger never suggests one
    # (2026-10-14, "A swarm starts only at the button").
    assert "delegate" not in plain and "Welle" not in plain
    assert "delegate" not in L.stall_note(entry, 2, "en", swarm=False)
    swarm = L.stall_note(entry, 2, "de", swarm=True)
    assert "delegate" in swarm and "Nutzer" not in swarm
    assert "(nicht gesagt)" in L.stall_note(L.Entry(4, False, True, "", ""), 2, "de", False)


def test_the_model_is_the_stands_unless_named_and_never_outside_the_house(monkeypatch):
    from backend.services.agentgraph import stand
    monkeypatch.setattr(C, "LEDGER_MODEL", "")
    monkeypatch.setattr(stand, "stand_model", lambda: "qwen3:8b")
    assert L.ledger_model() == "qwen3:8b"
    monkeypatch.setattr(C, "LEDGER_MODEL", "gpt-oss:120b-cloud")
    assert L.ledger_model() is None
    monkeypatch.setattr(C, "LEDGER_MODEL", "buch:7b")
    assert L.ledger_model() == "buch:7b"
    monkeypatch.setattr(C, "LEDGER", False)
    assert L.ledger_model() is None


# -- the node ---------------------------------------------------------------------------

def _state(dry: int, tier: str = C.TIER_SWARM, previous: list | None = None) -> dict:
    reg = sources.new()
    sources.register(reg, "752329.pdf", "S. 4", file_id=1, file_version=1,
                     item_type="mpa/page", item_id=41, locator={"page_no": 4})
    return {"messages": [SystemMessage(content="Du bist der Agent."),
                         HumanMessage(content="Rm und Rp0,2 von 752329?"),
                         AIMessage(content="", tool_calls=[
                             {"name": "search", "args": {"query": "Rp0,2"},
                              "id": "c1"}])],
            "sources": reg, "memory": [], "round": 3, "trace": [], "lang": "de",
            "model": "m", "think": False, "tier": tier,
            "dry_rounds": dry, "ledger": previous or []}


@pytest.fixture()
def node(monkeypatch):
    rig = {"events": [], "lines": [], "asked": []}
    monkeypatch.setattr(G, "_writer", lambda: rig["events"].append)
    monkeypatch.setattr(G, "current_request_class", lambda: "interactive")
    monkeypatch.setattr(L, "ledger_model", lambda: "small")
    monkeypatch.setattr(C, "LEDGER_STALL_ROUNDS", 2)
    monkeypatch.setattr(C, "LEDGER_FORCE_ROUNDS", 4)

    def dispatch(reg, mem, name, args, filters, lang, config_id, *a, **kw):
        # A page the round had not seen: a round without a new source is
        # settled without the model (2026-12-04, test_an_empty_round_needs_
        # no_judge.py), and this file is about the model's judgement.
        n = sources.register(reg, "752329.pdf", "S. 5", file_id=1, file_version=1,
                             item_type="mpa/page", item_id=42, locator={"page_no": 5})
        return f"[Quelle {n}] 752329.pdf S. 5: Rp0,2 355 MPa", 1, []

    monkeypatch.setattr(G, "dispatch_readonly", dispatch)

    def ask(model, question, previous, moves, new_sources, lang, first_call=False,
            group=None):
        rig["asked"].append({"question": question, "previous": list(previous),
                             "moves": list(moves), "new_sources": new_sources,
                             "first_call": first_call})
        line = rig["lines"].pop(0) if rig["lines"] else None
        return L.read(line) if line else None

    monkeypatch.setattr(L, "ask", ask)
    return rig


def test_a_round_that_stood_still_is_counted_and_the_lead_is_told(node):
    node["lines"][:] = ["BUCH: fortschritt=nein | schleife=ja | fehlt=Rp0,2 | nächstes=S. 5"]
    upd = G.tools_node(_state(dry=1))
    [ev] = [e for e in node["events"] if e.get("node") == "ledger"]
    assert ev == {**ev, "status": "done", "round": 3, "progress": False, "loop": True,
                  "missing": "Rp0,2", "next": "S. 5", "new_sources": 1, "calls": 1,
                  "model": "small", "dry": 2, "stalled": True, "forced": False}
    assert upd["dry_rounds"] == 2 and "review_wave" not in upd
    assert [e["round"] for e in upd["ledger"]] == [3]
    # The note stands after the tool results, as the machine's, and asks
    # for a new wave; the question of the turn stays the person's.
    note = upd["messages"][-1]
    assert isinstance(note, HumanMessage) and note.name == G.LEDGER_NOTE
    assert "letzten 2 Runden" in note.content and "delegate" in note.content
    assert G._asked_question(upd["messages"][:-1] + [note]) == ""
    assert G._asked_question(_state(1)["messages"] + upd["messages"]) == \
        "Rm und Rp0,2 von 752329?"
    assert [t["kind"] for t in upd["trace"]] == ["tool", "ledger"]
    assert upd["trace"][1]["stalled"] is True
    # What the ledger model was shown: the question, no previous entries
    # (the first call), the round's one move, and that it registered one
    # new source: new sources are no proof of progress, the model judges.
    [asked] = node["asked"]
    assert asked["question"] == "Rm und Rp0,2 von 752329?"
    assert asked["previous"] == [] and asked["first_call"] is True
    assert asked["moves"][0]["tool"] == "search" and asked["new_sources"] == 1


def test_outside_the_swarm_tier_the_note_asks_for_another_way(node):
    node["lines"][:] = ["BUCH: fortschritt=nein | schleife=nein"]
    upd = G.tools_node(_state(dry=1, tier=C.TIER_MANUAL))
    assert "anderen Weg" in upd["messages"][-1].content
    assert "finalize" not in upd


def test_a_round_that_moved_resets_the_count_and_a_silent_model_changes_nothing(node):
    node["lines"][:] = ["BUCH: fortschritt=ja | schleife=nein | fehlt=nichts"]
    upd = G.tools_node(_state(dry=3))
    assert upd["dry_rounds"] == 0
    assert all(isinstance(m, type(upd["messages"][0])) for m in upd["messages"])
    assert not any(getattr(m, "name", None) == G.LEDGER_NOTE for m in upd["messages"])
    node["lines"][:] = []     # the model did not answer
    node["events"].clear()
    upd = G.tools_node(_state(dry=3))
    assert "dry_rounds" not in upd and "ledger" not in upd
    assert not [e for e in node["events"] if e.get("node") == "ledger"]


def test_enough_dry_rounds_force_the_answer(node):
    node["lines"][:] = ["BUCH: fortschritt=nein | schleife=ja"]
    upd = G.tools_node(_state(dry=3))
    assert upd["dry_rounds"] == 4 and upd["finalize"] is True
    [ev] = [e for e in node["events"] if e.get("node") == "ledger"]
    assert ev["forced"] is True and ev["stalled"] is True


def test_the_ledger_keeps_its_history_and_shows_the_newest(node):
    previous = [L.Entry(r, True, False, "", "").as_dict() for r in range(1, 8)]
    node["lines"][:] = ["BUCH: fortschritt=ja | schleife=nein"]
    upd = G.tools_node(_state(dry=0, previous=previous))
    assert [e["round"] for e in upd["ledger"]] == [3, 4, 5, 6, 7, 3][-L.HISTORY:]
    [asked] = node["asked"]
    assert [e.round for e in asked["previous"]] == [1, 2, 3, 4, 5, 6, 7]
    assert asked["first_call"] is False


def test_nobody_reading_or_no_model_keeps_no_ledger(node, monkeypatch):
    node["lines"][:] = ["BUCH: fortschritt=nein | schleife=ja"]
    monkeypatch.setattr(G, "current_request_class", lambda: "eval")
    upd = G.tools_node(_state(dry=1))
    assert "ledger" not in upd and node["asked"] == []
    monkeypatch.setattr(G, "current_request_class", lambda: "interactive")
    monkeypatch.setattr(L, "ledger_model", lambda: None)
    upd = G.tools_node(_state(dry=1))
    assert "ledger" not in upd and node["asked"] == []
