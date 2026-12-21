"""A worker of live research takes stock (2026-09-27; nobody is asked since
2026-11-29, "The lead agent runs the subagents"): stuck, it answers from what it
has; far along, it states its Stand on the page and goes on from it; at its
ceiling it answers. Scripted model and tools."""
from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import AIMessage  # noqa: E402

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402
from backend.services.agentgraph.config import S  # noqa: E402

from test_a_swarm_tells_what_it_found import FINDS  # noqa: E402

CHECKIN_HEAD = S("subagent.checkin", "de", chars=600)[:30]
CHECKIN_REPLY = "BISHER: Rm = 510 MPa [Quelle 1]\nOFFEN: Streckgrenze\nWEITER: nichts"


class _Script:
    """Searches its queries in turn, then answers; replies to the stock-taking
    call and to the request for its answer, and notes what it saw."""

    def __init__(self, queries: list[str]):
        self.queries = queries
        self.saw_go_on = False

    def invoke(self, messages, config=None):
        last = str(getattr(messages[-1], "content", ""))
        if last.startswith(CHECKIN_HEAD):
            return AIMessage(content=CHECKIN_REPLY)
        if last == S("subagent.answer_now", "de"):
            return AIMessage(content="Ergebnis: Rm = 510 MPa [Quelle 1].")
        if any(str(getattr(m, "content", "")) == S("subagent.go_on", "de")
               for m in messages):
            self.saw_go_on = True
        done = sum(1 for m in messages
                   if isinstance(m, AIMessage) and m.tool_calls)
        if done < len(self.queries):
            return AIMessage(content="", tool_calls=[
                {"name": "search", "args": {"query": self.queries[done]},
                 "id": f"s{done}"}])
        return AIMessage(content="Fertig [Quelle 1].")


@pytest.fixture()
def rig(monkeypatch):
    def dispatch(reg, mem, name, args, filters, lang, config_id, run_id=None, as_if=None):
        query = str(args.get("query") or "")
        lines, rows = [], []
        for file, place, address in FINDS.get(query, []):
            n = sources.register(reg, file, place, matches=[query],
                                 **(address or {}))
            lines.append(f"[Quelle {n}] {file} {place or ''}")
            rows.append({"no": n, "file": file, "place": place,
                         **(address or {})})
        return "\n".join(lines) or "Keine Treffer.", len(rows), rows

    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    monkeypatch.setattr(SA, "subagent_tools", lambda conn=None: [])
    monkeypatch.setattr(C, "SWARM_STALL_STEPS", 2)
    monkeypatch.setattr(C, "SWARM_CHECKIN_STEPS", 0)
    # The fold after taking stock (2026-10-13) has a suite of its own; the
    # scripts here count the rounds of their conversation.
    monkeypatch.setattr(C, "SWARM_FOLD", False)
    SC.reset()
    yield
    SC.reset()


def _run(queries: list[str], *, budget: bool = False):
    """One worker of a swarm."""
    swarm = SC.Swarm("t-stock", 1, ["Teilaufgabe"])
    script = _Script(queries)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SA, "make_llm", lambda model=None, **kw: script)
        result = SA.run_subagent("Teilaufgabe", [], None, "de", "m",
                                 swarm=swarm, index=0, round_no=1,
                                 budget=budget, max_steps=8)
    return result, swarm.drain(), script


def _of(events: list[dict], status: str) -> list[dict]:
    return [e for e in events if e.get("status") == status]


def test_a_stuck_worker_answers_from_what_it_has(rig):
    result, events, _ = _run(["p41", "p41", "p41", "p41", "p41"])
    [stalled] = _of(events, "stalled")
    assert stalled["dry"] == 2 and stalled["step"] == 3
    # Nobody is asked, and nothing waits.
    assert _of(events, "checkin") == [] and _of(events, "resumed") == []
    assert result["stopped"] is False
    assert result["own_answer"] == "Ergebnis: Rm = 510 MPa [Quelle 1]."


def test_a_long_stretch_states_its_stand_and_goes_on(rig, monkeypatch):
    monkeypatch.setattr(C, "SWARM_STALL_STEPS", 0)
    monkeypatch.setattr(C, "SWARM_CHECKIN_STEPS", 2)
    result, events, script = _run(["p41", "p99", "p41+p47"])
    [stand] = _of(events, "stand")
    # What it has, open, next — readable, never with its numbers.
    assert "Rm = 510 MPa (752329.pdf, S. 4)" in stand["text"]
    assert "Quelle" not in stand["text"]
    assert stand["step"] == 2
    assert script.saw_go_on
    assert result["own_answer"] == "Fertig [Quelle 1]."


def test_at_its_ceiling_a_worker_answers(rig, monkeypatch):
    monkeypatch.setattr(C, "SWARM_STALL_STEPS", 0)
    monkeypatch.setattr(C, "SWARM_LIVE_MAX_STEPS", 2)
    result, events, _ = _run(["p41", "p99", "p41+p47", "p41"])
    [ceiling] = _of(events, "ceiling")
    assert ceiling["step"] == 2
    assert result["exhausted"] is False and result["stopped"] is False
    assert result["own_answer"] == "Ergebnis: Rm = 510 MPa [Quelle 1]."


def test_a_wave_with_a_budget_never_takes_stock(rig):
    result, events, _ = _run(["p41", "p41", "p41", "p41"], budget=True)
    assert _of(events, "stalled") == [] and _of(events, "stand") == []
    assert _of(events, "ceiling") == []


def test_when_it_takes_stock():
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(C, "SWARM_STALL_STEPS", 2)
        mp.setattr(C, "SWARM_CHECKIN_STEPS", 12)
        assert SA.checkin_due(3, 0, 2) == SA.STALL
        assert SA.checkin_due(3, 3, 5) is None       # never twice at one step
        assert SA.checkin_due(12, 0, 0) == SA.STRETCH
        assert SA.checkin_due(11, 0, 1) is None
        mp.setattr(C, "SWARM_STALL_STEPS", 0)
        mp.setattr(C, "SWARM_CHECKIN_STEPS", 0)
        assert SA.checkin_due(50, 0, 50) is None
