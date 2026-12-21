"""A worker carries its Stand, not its log (2026-10-13).

IterResearch (arXiv 2511.07327) measured an evolving report as the only
memory of a search agent at +19 pp over an append-only log, as a prompt
pattern alone; Continuous Context Management (2609.35540) measured that
folding EVERY turn costs an untrained model. So a worker of live research
folds its conversation when it goes on after taking stock — the milestone
where it just wrote the three lines that ARE its Stand — and nowhere else:

  * the fold keeps the system message and the task, every note the board
    gave the worker, ONE message
    with its Stand under its own numbers, and the newest
    SWARM_FOLD_KEEP_ROUNDS rounds verbatim; the older rounds, the reports
    it kept and the notes that told it to go on are gone;
  * the registry is untouched; the transcript stays valid (a call never
    loses its results);
  * the page is told how much went (`subagent`/`folded`);
  * nothing is folded where there is nothing to fold, after "answer now",
    or with the switch off.

No model: the worker is scripted."""
from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import (AIMessage, HumanMessage,  # noqa: E402
                                     SystemMessage, ToolMessage)

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402
from backend.services.agentgraph.config import S  # noqa: E402

CHECKIN_HEAD = S("subagent.checkin", "de", chars=600)[:30]
STAND = "BISHER: Rm = 510 MPa [Quelle 1]\nOFFEN: Rp0,2\nWEITER: Tabelle 3 lesen"


def _round(i: int, note: str | None = None) -> list:
    out = [AIMessage(content="", tool_calls=[
        {"name": "search", "args": {"query": f"q{i}"}, "id": f"s{i}"}]),
        ToolMessage(content=f"[Quelle {i}] a.pdf S. {i}", tool_call_id=f"s{i}")]
    if note:
        out.append(HumanMessage(content=note, name=SA.NOTE_BOARD))
    return out


def _conversation() -> list:
    msgs = [SystemMessage(content="Du bist Subagent."), HumanMessage(content="Aufgabe")]
    msgs += _round(1)
    msgs += [HumanMessage(content="Worker 2: Tabelle 3", name=SA.NOTE_BOARD)]
    msgs += _round(2)
    msgs += [HumanMessage(content="Zwischenbericht …", name=SA.NOTE_REPORT),
             HumanMessage(content="Notiz der Tafel", name=SA.NOTE_BOARD),
             HumanMessage(content="Weiter!", name=SA.NOTE_GO_ON),
             HumanMessage(content="Alter Stand", name=SA.NOTE_STAND)]
    msgs += _round(3)
    msgs += [HumanMessage(content="Worker 3: S. 7", name=SA.NOTE_BOARD)]
    msgs += _round(4)
    return msgs


def test_the_fold_keeps_the_task_the_notes_the_stand_and_the_newest_rounds():
    folded, dropped = SA.fold_conversation(_conversation(), STAND, 9, "de",
                                           keep_rounds=2)
    assert [type(m).__name__ for m in folded] == [
        "SystemMessage", "HumanMessage", "HumanMessage", "HumanMessage",
        "HumanMessage", "AIMessage", "ToolMessage", "HumanMessage",
        "AIMessage", "ToolMessage"]
    assert [getattr(m, "name", None) for m in folded[2:5]] == [
        SA.NOTE_BOARD, SA.NOTE_BOARD, SA.NOTE_STAND]
    stand = folded[4]
    assert "Dein Stand nach Schritt 9" in stand.content and STAND in stand.content
    # Rounds 3 and 4 verbatim, with the note between them.
    assert folded[5].tool_calls[0]["id"] == "s3" and folded[8].tool_calls[0]["id"] == "s4"
    assert folded[7].name == SA.NOTE_BOARD
    # Rounds 1-2 (four messages), the report, the go-on and the old Stand went.
    assert dropped == 7
    # Every call keeps its result.
    for i, m in enumerate(folded):
        if isinstance(m, AIMessage):
            assert isinstance(folded[i + 1], ToolMessage)
            assert folded[i + 1].tool_call_id == m.tool_calls[0]["id"]


def test_nothing_to_fold_leaves_the_conversation_as_it_is():
    short = [SystemMessage(content="s"), HumanMessage(content="t")] + _round(1) + _round(2)
    assert SA.fold_conversation(short, STAND, 3, "de", keep_rounds=2) == (short, 0)
    # Nothing in front of the kept rounds but notes: nothing to drop.
    noted = ([SystemMessage(content="s"), HumanMessage(content="t"),
              HumanMessage(content="h", name=SA.NOTE_BOARD)] + _round(1) + _round(2)
             + _round(3))
    folded, dropped = SA.fold_conversation(noted, STAND, 3, "de", keep_rounds=2)
    assert dropped == 2 and folded[3].name == SA.NOTE_STAND
    # keep_rounds=0 drops every round.
    folded, dropped = SA.fold_conversation(_conversation(), STAND, 9, "de",
                                           keep_rounds=0)
    assert not any(isinstance(m, AIMessage) for m in folded)
    assert folded[-1].name == SA.NOTE_STAND


# -- in the worker --------------------------------------------------------------------

class _Script:
    """Searches until it takes stock, writes the Stand, then — gone on —
    searches once more and answers. Records every conversation."""

    def __init__(self):
        self.seen: list[list] = []
        self.after_checkin = False

    def invoke(self, messages, config=None):
        self.seen.append(list(messages))
        last = str(getattr(messages[-1], "content", ""))
        if last.startswith(CHECKIN_HEAD):
            return AIMessage(content=STAND)
        if last == S("subagent.go_on", "de"):
            self.after_checkin = True
        done = sum(1 for m in messages if isinstance(m, AIMessage) and m.tool_calls)
        if not self.after_checkin or done < 1:
            return AIMessage(content="", tool_calls=[
                {"name": "search", "args": {"query": "p41"}, "id": f"s{len(self.seen)}"}])
        return AIMessage(content="Fertig [Quelle 1].")


@pytest.fixture()
def rig(monkeypatch):
    def dispatch(reg, mem, name, args, filters, lang, config_id, run_id=None, as_if=None):
        n = sources.register(reg, "752329.pdf", "S. 4", matches=["p41"])
        return f"[Quelle {n}] 752329.pdf S. 4", 1, []

    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    monkeypatch.setattr(SA, "subagent_tools", lambda conn=None: [])
    monkeypatch.setattr(C, "SWARM_STALL_STEPS", 0)
    monkeypatch.setattr(C, "SWARM_CHECKIN_STEPS", 4)
    monkeypatch.setattr(C, "SWARM_FOLD", True)
    monkeypatch.setattr(C, "SWARM_FOLD_KEEP_ROUNDS", 2)
    SC.reset()
    yield
    SC.reset()


def _run(script: _Script, note: str | None = None) -> tuple[dict, list[dict], SC.Swarm]:
    swarm = SC.Swarm("t-fold", 2, ["Teilaufgabe", "Andere"])
    if note:
        swarm.note(1, 0, note, [])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SA, "make_llm", lambda model=None, **kw: script)
        res = SA.run_subagent("Teilaufgabe", [], None, "de", "m", swarm=swarm,
                              index=0, round_no=1, budget=False, report_every=0)
    return res, swarm.drain(), swarm


def test_after_taking_stock_the_worker_goes_on_from_its_stand(rig):
    script = _Script()
    res, events, _ = _run(script, note="Tabelle 3 ansehen")
    [stand] = [e for e in events if e.get("status") == "stand"]
    assert stand["step"] == 4 and "Rm = 510 MPa (752329.pdf, S. 4)" in stand["text"]
    [folded] = [e for e in events if e.get("status") == "folded"]
    # Two of four rounds went, each a call with its result.
    assert folded == {**folded, "step": 4, "kept": 2, "dropped": 4}
    # The conversation the worker went on with: task, the board's note, the Stand,
    # the newest two rounds, the go-on — four searches folded to two.
    after = next(seen for seen in script.seen
                 if str(seen[-1].content) == S("subagent.go_on", "de"))
    names = [getattr(m, "name", None) for m in after]
    assert names[:4] == [None, None, SA.NOTE_BOARD, SA.NOTE_STAND]
    assert sum(1 for m in after if isinstance(m, AIMessage)) == 2
    assert "Dein Stand nach Schritt 4" in str(after[3].content)
    assert "Rm = 510 MPa [Quelle 1]" in str(after[3].content)
    assert names[-1] == SA.NOTE_GO_ON
    assert res["own_answer"] == "Fertig [Quelle 1]."
    # The registry kept its one find.
    assert [s["file"] for s in sources.items(res["reg"])] == ["752329.pdf"]


def test_the_switch_keeps_the_log(rig, monkeypatch):
    monkeypatch.setattr(C, "SWARM_FOLD", False)
    script = _Script()
    _, events, _ = _run(script)
    assert not [e for e in events if e.get("status") == "folded"]
    after = next(seen for seen in script.seen
                 if str(seen[-1].content) == S("subagent.go_on", "de"))
    assert sum(1 for m in after if isinstance(m, AIMessage)) == 4
