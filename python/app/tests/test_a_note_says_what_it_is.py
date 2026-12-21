"""A note on the board says what it is (2026-10-13).

Kosmos (arXiv 2511.02824) measured the statements of its agents at 85 %
accurate where they observed and 58 % where they interpreted; WebWeaver and
Co-STORM keep what their agents share STRUCTURED, not as a message bus. So a
note on the swarm's board carries its kind — a finding, a contradiction, an
open question — and what it rests on, the page's words or the writer's
conclusion:

  * `share` takes `kind` and `basis`; an unknown kind is a finding, no basis
    is "observed"; the event and the reader's note say both;
  * the lead reads every contradiction and every open question of the board
    under the workers' digests, with who wrote it and what it rests on,
    within a budget; findings are not repeated there.

No model: the workers are scripted."""
from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402

TID = "t-kinds"


def _swarm(n: int = 2) -> SC.Swarm:
    return SC.Swarm(TID, 1, [f"Aufgabe {i}" for i in range(n)])


def test_a_kind_and_a_basis_are_read_or_defaulted():
    assert SC.note_kind("contradiction") == SC.CONTRADICTION
    assert SC.note_kind(" Open ") == SC.OPEN
    assert SC.note_kind("rumour") == SC.FINDING
    assert SC.note_kind(None, default=SC.OPEN) == SC.OPEN
    # The person's hint is gone with the person's door (2026-11-29).
    assert SC.note_kind("hint") == SC.FINDING
    assert SC.note_basis("interpreted") == SC.INTERPRETED
    assert SC.note_basis("guess") is None and SC.note_basis(None) is None


def test_share_puts_kind_and_basis_on_the_note_and_the_event():
    swarm = _swarm()
    reg = sources.new()
    sources.register(reg, "a.pdf", "S. 1")
    SA._share(swarm, reg, 0, {"note": "S. 1 sagt 510, S. 3 sagt 490 [Quelle 1].",
                              "kind": "contradiction", "basis": "interpreted"},
              3, "de")
    SA._share(swarm, reg, 0, {"note": "Wer hat die Norm? [Quelle 1]", "kind": "open"},
              4, "de")
    SA._share(swarm, reg, 0, {"note": "Ohne Art [Quelle 1]", "kind": "unsinn",
                              "basis": "unsinn"}, 5, "de")
    events = [e for e in swarm.drain() if e.get("status") == "note"]
    assert [(e["kind"], e["basis"]) for e in events] == [
        (SC.CONTRADICTION, SC.INTERPRETED), (SC.OPEN, SC.OBSERVED),
        (SC.FINDING, SC.OBSERVED)]
    notes = swarm.board.notes()
    assert [n.kind for n in notes] == [SC.CONTRADICTION, SC.OPEN, SC.FINDING]
    assert [n.kind for n in swarm.board.of_kinds((SC.OPEN,))] == [SC.OPEN]
    assert "kind" in SA.SHARE_TOOL["function"]["parameters"]["required"]


def test_the_reader_is_told_what_a_note_is():
    reg = sources.new()
    note = SC.Note("n1", 0, None, "S. 1 gegen S. 3.", [], 2,
                   kind=SC.CONTRADICTION, basis=SC.INTERPRETED)
    told = SA._note_message(note, reg, set(), "de", 1)
    assert "— Widerspruch, Schlussfolgerung des Schreibers:" in told
    question = SC.Note("n2", 2, 1, "Gilt die Norm?", [], None, kind=SC.OPEN)
    told = SA._note_message(question, reg, set(), "de", 1)
    assert "Worker 3" in told and "(an dich)" in told


def test_the_lead_reads_the_contradictions_and_open_questions(monkeypatch):
    swarm = _swarm(3)
    swarm.board.post(0, None, "Fund auf S. 1.", [], 1, kind=SC.FINDING,
                     basis=SC.OBSERVED)
    swarm.board.post(1, None, "S. 1 sagt 510, S. 3 sagt 490.", [], 2,
                     kind=SC.CONTRADICTION, basis=SC.OBSERVED)
    swarm.board.post(2, 0, "Gilt die Norm von 2019?", [], 3, kind=SC.OPEN,
                     basis=SC.INTERPRETED)
    lines = SA._board_digest(swarm, "de")
    assert lines[0] == "" and lines[1] == C.S("delegate.board_head", "de")
    assert lines[2:] == [
        "- Widerspruch von Worker 2 (steht so auf der Seite): S. 1 sagt 510, S. 3 sagt 490.",
        "- Offene Frage von Worker 3 (Schlussfolgerung des Schreibers): Gilt die Norm von 2019?"]
    # Within the budget: the two lines fit, a third would not, and what
    # does not fit is counted.
    monkeypatch.setattr(C, "SWARM_BOARD_DIGEST_CHARS",
                        sum(len(line) + 1 for line in lines) + 20)
    swarm.board.post(1, None, "x" * 150, [], 4, kind=SC.OPEN, basis=SC.OBSERVED)
    lines = SA._board_digest(swarm, "de")
    assert len(lines) == 5
    assert lines[-1] == C.S("delegate.board_more", "de", n=1)
    # A swarm without such notes, or without a board, hands the lead nothing.
    assert SA._board_digest(_swarm(2), "de") == []
    one = _swarm(1)
    one.board.post(0, None, "allein", [], 1, kind=SC.OPEN)
    assert SA._board_digest(one, "de") == []
