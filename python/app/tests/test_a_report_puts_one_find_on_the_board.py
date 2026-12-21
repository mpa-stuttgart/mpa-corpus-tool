"""A worker's report puts one find on the board (2026-10-15).

Seen live on the shared vLLM services: in two swarms of eight workers, no
worker ever called `share` — the board only ever carried what the person
wrote. A worker in a swarm with a board reports every few steps anyway, in a
call of its own without tools; that report now ends with one line for the
board (`TAFEL: …`, `subagent.report_board`), which the code posts as the
worker's note — for all, or for the worker "an N:" names. "keine" posts
nothing, the line never shows in the report, and the same note never goes up
twice.

No model: the worker's model is scripted.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import AIMessage  # noqa: E402

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402
from backend.services.agentgraph.config import S  # noqa: E402

from test_a_worker_takes_stock import rig  # noqa: E402,F401

REPORT_HEAD = S("subagent.report", "de", chars=600)[:30]


class _Reports:
    """Searches its queries, reports with the given board line, answers."""

    def __init__(self, queries: list[str], board_line: str):
        self.queries = queries
        self.board_line = board_line
        self.asked: list[str] = []

    def invoke(self, messages, config=None):
        last = str(getattr(messages[-1], "content", ""))
        if last.startswith(REPORT_HEAD):
            self.asked.append(last)
            return AIMessage(content="Bisher: Rm = 510 MPa [Quelle 1]\n"
                                     "Offen: Streckgrenze\n" + self.board_line)
        done = sum(1 for m in messages
                   if isinstance(m, AIMessage) and m.tool_calls)
        if done < len(self.queries):
            return AIMessage(content="", tool_calls=[
                {"name": "search", "args": {"query": self.queries[done]},
                 "id": f"s{done}"}])
        return AIMessage(content="Ergebnis: Rm = 510 MPa [Quelle 1].")


def _run(script, workers: int = 2):
    swarm = SC.Swarm("t-report-board", workers,
                     [f"Teilaufgabe {i + 1}" for i in range(workers)])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SA, "make_llm", lambda model=None, **kw: script)
        mp.setattr(C, "SWARM_STALL_STEPS", 0)
        result = SA.run_subagent("Teilaufgabe 1", [], None, "de", "m",
                                 swarm=swarm, index=0, round_no=1,
                                 budget=False, max_steps=8, report_every=2)
    return swarm, result, swarm.drain()


def test_the_report_asks_for_a_line_for_the_board(rig):  # noqa: F811
    script = _Reports(["p41", "p41", "p41"], "TAFEL: keine")
    _run(script)
    assert script.asked and all(
        a.endswith(S("subagent.report_board", "de")) for a in script.asked)


def test_the_line_goes_on_the_board_for_whom_it_names(rig):  # noqa: F811
    script = _Reports(["p41", "p41", "p41", "p41", "p41"],
                      "TAFEL: an 2: Rm = 510 MPa steht im Bericht [Quelle 1]")
    swarm, _, events = _run(script)
    [note] = swarm.board.notes()
    assert (note.sender, note.to, note.kind) == (0, 1, SC.FINDING)
    # As the page reads it: the worker's number turned into report and place.
    assert "Quelle" not in note.text and "Rm = 510 MPa" in note.text
    assert note.finds, "the note carries the find it cites"
    # Two reports said the same; it went up once.
    reports = [e for e in events if e.get("status") == "report"]
    assert len(reports) >= 2
    assert all("TAFEL" not in e["text"] for e in reports)


def test_keine_puts_nothing_up(rig):  # noqa: F811
    swarm, _, _ = _run(_Reports(["p41", "p41", "p41"], "**TAFEL:** keine"))
    assert swarm.board.notes() == []


def test_a_single_worker_is_not_asked(rig):  # noqa: F811
    script = _Reports(["p41", "p41", "p41"], "TAFEL: an 2: x [Quelle 1]")
    _run(script, workers=1)
    assert script.asked and not any(
        a.endswith(S("subagent.report_board", "de")) for a in script.asked)


class _Rewords(_Reports):
    """Says the same find to the same worker in new words every report."""

    def invoke(self, messages, config=None):
        last = str(getattr(messages[-1], "content", ""))
        if last.startswith(REPORT_HEAD):
            self.board_line = (f"TAFEL: an 2: Fassung {len(self.asked) + 1}:"
                               " Rm = 510 MPa [Quelle 1]")
        return super().invoke(messages, config)


def test_the_same_find_for_the_same_worker_goes_up_once(rig):  # noqa: F811
    # Live, 2026-10-15: a worker told another the same parameters three
    # times, reworded each report.
    script = _Rewords(["p41"] * 7, "")
    swarm, _, _ = _run(script)
    assert len(script.asked) >= 2
    assert len(swarm.board.notes()) == 1
