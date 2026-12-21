"""Where a research stands — asked of the model, not hoped for.

The first build of this put the rule in the standing instruction: write one
marker line before you work, and the round peeled it back out of the token
stream. Measured against the live model (qwen3.6:35b-a3b, 2026-09-07) the line
never arrived — a research round produces a tool call and NO content at all,
and its reasoning is about search terms, not about status. An instruction
addressed to an output channel the round does not use is a hope.

So the question is put to the model directly, in its own short call, at the one
moment it can answer it: the searches have come back and the next round has not
started. What this pins down is the two halves that can go wrong quietly — the
reading of the answer (a model that wraps its line in a sentence, or fills the
verdict with something that is not a verdict) and the promise that the aside
can fail without costing the research.
"""
from __future__ import annotations

import pytest

from backend.services.agentgraph import progress
# The real one, bound before conftest's `_no_progress_aside` can replace it:
# these tests are about `ask` itself, not about a turn that uses it.
from backend.services.agentgraph.progress import ask as real_ask


def test_the_line_is_read_wherever_it_stands():
    """A model asked for one line will now and then wrap it in one."""
    said = progress.read(
        "Hier ist der Status:\n"
        "FORTSCHRITT: fund=nein | jetzt=Volltextsuche Kerbschlag"
        " | nächstes=Bericht 2019-045 lesen\n")
    assert said == {"found": False, "doing": "Volltextsuche Kerbschlag",
                    "next": "Bericht 2019-045 lesen", "stage": None}


def test_an_answer_without_the_line_says_nothing():
    assert progress.read("Ich suche gerade weiter.") is None
    assert progress.read("") is None


def test_the_verdict_stays_unsaid_when_the_model_does_not_say_it():
    """Three-valued on purpose: only a plain `nein` is a statement, and only a
    statement may put the "ask outside the house" offer on somebody's screen."""
    assert progress.parse("FORTSCHRITT: jetzt=suchen")["found"] is None
    assert progress.parse("FORTSCHRITT: fund=vielleicht")["found"] is None
    assert progress.parse("FORTSCHRITT: fund=ja")["found"] is True
    assert progress.parse("FORTSCHRITT: fund=NEIN")["found"] is False


def test_how_near_the_answer_is_reads_as_one_of_three_words():
    """The remaining way, as only the model can judge it (2026-09-27): three
    words, either language, anything else unsaid — the page shows words and a
    meter for it, never a clock."""
    line = "FORTSCHRITT: fund=ja | jetzt=Seite lesen | nächstes=Antwort | nähe="
    assert progress.parse(line + "anfang")["stage"] == "start"
    assert progress.parse(line + "Mitte")["stage"] == "middle"
    assert progress.parse(line + "fast")["stage"] == "near"
    assert progress.parse(line + "fast fertig")["stage"] == "near"
    assert progress.parse(line + "near")["stage"] == "near"
    assert progress.parse(line + "irgendwann")["stage"] is None
    # The English key and an unsaid field.
    assert progress.parse("FORTSCHRITT: fund=ja | stage=middle")["stage"] == "middle"
    assert progress.parse("FORTSCHRITT: fund=ja | jetzt=suchen")["stage"] is None
    assert progress.STAGES == ("start", "middle", "near")


def test_a_field_cannot_become_a_paragraph():
    line = "FORTSCHRITT: fund=nein | jetzt=" + "wort " * 200
    assert len(progress.parse(line)["doing"]) <= progress.FIELD_CHARS


def test_the_digest_carries_the_question_and_what_was_tried():
    """Deliberately not the transcript: re-sending the whole conversation rides
    on a prefix cache where there is one and costs a full prompt evaluation
    where there is not — for a line of status."""
    text = progress.digest("Rührreibschweißen 1.4301?", [
        {"tool": "search", "args": "query=Rührreibschweißen", "count": 0,
         "result": "Keine Treffer"},
        {"tool": "filter_reports", "args": "process=Reibschweißen", "count": 3,
         "result": "x" * 5000},
    ], "de")
    assert "Rührreibschweißen 1.4301?" in text
    assert "search(query=Rührreibschweißen) → 0 Treffer: Keine Treffer" in text
    # A fat tool result is a status input, not the status: only its head goes.
    assert len(text) < 2000


def test_the_line_is_prefilled_so_it_cannot_be_misspelled(monkeypatch):
    """Asked for the line cold, qwen3.6 wrote "FORTSCHRIFT:" — one keystroke
    from the word we match on — and the round before it spent its whole budget
    introducing itself. Handed the start of its own answer, the model has
    nothing left to do but fill in the fields."""
    from backend.services import llm

    sent: list[list[dict]] = []

    def fake(messages, **kw):
        sent.append(messages)
        # What a continuation looks like: the marker is OURS, not the model's.
        return {"content": "nein | jetzt=Volltextsuche | nächstes=Bericht lesen"
                           " | nähe=anfang"}

    monkeypatch.setattr(llm, "chat_raw", fake)
    said = real_ask("m", "Frage", [{"tool": "search", "count": 0,
                                        "result": "nichts"}], "de")
    assert said == {"found": False, "doing": "Volltextsuche",
                    "next": "Bericht lesen", "stage": "start"}
    assert sent[0][-1] == {"role": "assistant", "content": progress.PREFILL}


def test_a_service_that_ignores_the_prefill_is_still_read(monkeypatch):
    """An OpenAI-compatible service may answer the whole line instead of
    continuing ours. Gluing the prefix onto THAT would parse
    `fund=FORTSCHRITT`, so the plain answer is tried first."""
    from backend.services import llm

    monkeypatch.setattr(llm, "chat_raw", lambda messages, **kw: {
        "content": "FORTSCHRIFT: fund=ja | jetzt=Seite 12 lesen"})
    said = real_ask("m", "Frage", [{"tool": "search", "count": 1,
                                        "result": "ein Treffer"}], "de")
    assert said == {"found": True, "doing": "Seite 12 lesen", "next": "",
                    "stage": None}


def test_the_aside_may_fail_without_costing_the_round(monkeypatch):
    """The model service being slow, unreachable or in a mood must not end a
    research that is otherwise working. The composer has its own clock for
    exactly this case."""
    from backend.services import llm

    def boom(*args, **kwargs):
        raise RuntimeError("the model service is down")

    monkeypatch.setattr(llm, "chat_raw", boom)
    assert real_ask("m", "Frage", [{"tool": "search", "count": 0,
                                        "result": "nichts"}], "de") is None


# --- the whole round, with a scripted model ------------------------------


def _run(monkeypatch, tmp_path, rounds, thread: str, said: str | None,
         klass: str | None = None):
    """One scripted turn; every event it emitted. `said` is what the status
    aside answers (None = the aside is never reached); `klass` the request
    class the turn runs under (None = the default, a person's research)."""
    import contextlib

    import backend.services.agentgraph.engine as E
    import backend.services.agentgraph.graph as G
    from backend.services import llm
    from test_agent_empty_round import _install

    _install(monkeypatch, tmp_path, rounds)
    asked: list[dict] = []

    def fake_ask(model, question, moves, lang=None, group=None):
        asked.append({"question": question, "moves": moves,
                      "class": llm.current_request_class()})
        return progress.read(said) if said else None

    monkeypatch.setattr(G.progress, "ask", fake_ask)
    scope = llm.request_class(klass) if klass else contextlib.nullcontext()
    with scope:
        events = list(E.run_turn_events("Welche Berichte gibt es zu 1.4301?",
                                        thread_id=thread, lang="de"))
    return events, asked


def test_the_status_arrives_when_the_searches_come_back(tmp_path, monkeypatch):
    """The one moment the question can be answered: the results are in and the
    next round — the long one somebody waits through — has not started."""
    from test_agent_empty_round import _answer, _tool_call

    events, asked = _run(
        monkeypatch, tmp_path,
        [_tool_call("memory_write", '{"text":"Merkposten"}'),
         _answer("Die Antwort.")],
        "t-progress-live",
        "FORTSCHRITT: fund=nein | jetzt=Volltextsuche | nächstes=Bericht lesen"
        " | nähe=mitte")

    said = [e for e in events if e.get("node") == "progress"]
    assert len(said) == 1
    assert said[0]["found"] is False
    assert said[0]["doing"] == "Volltextsuche"
    assert said[0]["next"] == "Bericht lesen"
    # How near the answer is travels with the line (2026-09-27); the round's
    # own event says how many rounds the turn may take at most.
    assert said[0]["stage"] == "middle"
    rounds = [e for e in events if e.get("node") == "llm" and e.get("status") == "active"]
    assert rounds and all(isinstance(e["round_budget"], int) and e["round_budget"] > 0
                          for e in rounds)

    # It is asked about THIS turn, and shown what the round just did.
    assert asked[0]["question"] == "Welche Berichte gibt es zu 1.4301?"
    assert asked[0]["moves"][0]["tool"] == "memory_write"

    # And it lands between the tools and the round that follows them.
    order = [(e.get("node"), e.get("status")) for e in events
             if e["type"] == "phase"]
    assert order.index(("progress", None)) > order.index(("tool", "done"))
    # Asked as the turn asks, although on a thread of its own.
    assert asked[0]["class"] == "interactive"


def test_a_turn_nobody_watches_asks_no_aside(tmp_path, monkeypatch):
    """An eval pass runs as class `eval` (priority 5, batch lanes). Its aside
    went out on a fresh thread as `interactive` — priority 0, level with a
    person's research, past every lane — to write a row its collector drops.
    A turn of any class but a person's asks none."""
    from test_agent_empty_round import _answer, _tool_call

    events, asked = _run(
        monkeypatch, tmp_path,
        [_tool_call("memory_write", '{"text":"Merkposten"}'),
         _answer("Die Antwort.")],
        "t-progress-eval", "FORTSCHRITT: fund=ja", klass="eval")
    assert asked == []
    assert not [e for e in events if e.get("node") == "progress"]
    assert [e for e in events if e["type"] == "result"][-1]["answer"] == "Die Antwort."


def test_a_turn_without_tools_says_nothing(tmp_path, monkeypatch):
    """A round that answers straight away never reaches the tools node, and
    there is nothing to report about a research that did not search."""
    from test_agent_empty_round import _answer

    events, asked = _run(monkeypatch, tmp_path, [_answer("Direkt beantwortet.")],
                         "t-progress-notools", "FORTSCHRITT: fund=ja")
    assert not [e for e in events if e.get("node") == "progress"]
    assert asked == []


def test_a_silent_model_stops_nothing(tmp_path, monkeypatch):
    """No line, no event — and the turn ends exactly as it would have."""
    from test_agent_empty_round import _answer, _tool_call

    events, _ = _run(monkeypatch, tmp_path,
                     [_tool_call("memory_write", '{"text":"x"}'),
                      _answer("Die Antwort.")],
                     "t-progress-silent", None)
    assert not [e for e in events if e.get("node") == "progress"]
    result = [e for e in events if e["type"] == "result"][-1]
    assert result["answer"] == "Die Antwort."


def test_the_standing_instruction_is_not_where_this_lives(tmp_path):
    """The paragraph that did not work is gone, and must not come back on the
    quiet: two mechanisms for one line is how they drift apart."""
    from backend.services.agentgraph.engine import _system

    assert "FORTSCHRITT" not in _system("de")
