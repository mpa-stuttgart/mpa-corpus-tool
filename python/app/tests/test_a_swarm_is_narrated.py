"""A small model tells the person watching where each worker is heading
(2026-09-25, agentgraph/narrator.py).

  * a worker line is read forgivingly — the continuation of the prefill, a
    full line from a service that ignored it, tags and brackets around it —
    and a line without a direction is no line;
  * every line reaches the page as an event with the model that wrote it and
    how long that took;
  * every few seconds, when something changed, the swarm as a whole is told;
  * a narrator that fails stops asking and never takes the swarm down;
  * it runs only where somebody watches, on a model inside the house;
  * in a real (scripted) swarm its lines reach the stream from the tools
    node's own thread, like every other swarm event.

No model: `llm.chat_raw` is scripted.
"""
from __future__ import annotations

import threading
import time

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import AIMessage  # noqa: E402

from backend.services import llm  # noqa: E402
from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import narrator as N  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402


# -- reading a line ------------------------------------------------------------------

@pytest.mark.parametrize("answer, direction, text", [
    # The continuation of the prefill, with what qwen3:8b wrote after it.
    ("Kerbschlagarbeit MAG-Schweißen | STAND: 8 Quellen, Mittelwert 146 J\n"
     "</think>\n\nRICHTUNG: Kerbschlag",
     "Kerbschlagarbeit MAG-Schweißen", "8 Quellen, Mittelwert 146 J"),
    # A service that ignored the prefill answers with the whole line.
    ("RICHTUNG: Zugfestigkeit Laser | STAND: noch nichts Brauchbares",
     "Zugfestigkeit Laser", "noch nichts Brauchbares"),
    # The slots of the instruction, handed back around the answer.
    ("<Härteprofil WEZ> | STAND: <liest Bericht 9011670000>",
     "Härteprofil WEZ", "liest Bericht 9011670000"),
    # Only a direction.
    ("Normen der Zugversuche", "Normen der Zugversuche", ""),
])
def test_a_worker_line_is_read_forgivingly(answer, direction, text):
    assert N.parse_worker(answer) == {"direction": direction, "text": text}


def test_a_line_drops_the_workers_own_source_numbers():
    """They are renumbered when the swarm merges; on the page they would point
    at the wrong find."""
    said = N.parse_worker("1.4571 Kerbschlag | STAND: 86 J bei -30 °C (Quelle 10), "
                          "Reibrühr [Quelle 1] und WIG (Quellen 1 und 2) gefunden")
    assert said == {"direction": "1.4571 Kerbschlag",
                    "text": "86 J bei -30 °C, Reibrühr und WIG gefunden"}


def test_a_line_without_a_direction_is_no_line():
    assert N.parse_worker("") is None
    assert N.parse_worker("   | STAND: irgendwas") is None


def test_a_field_is_capped_whatever_the_model_wrote():
    said = N.parse_worker("x" * 500 + " | STAND: " + "y" * 900)
    assert len(said["direction"]) == N.DIRECTION_CHARS
    assert len(said["text"]) == N.TEXT_CHARS
    assert said["text"].endswith("…")


def test_an_overview_is_read_after_its_marker():
    assert N.parse_overview("Zwei Agenten haben Werte gefunden.\n</think>") \
        == "Zwei Agenten haben Werte gefunden."
    assert N.parse_overview("LAGE: Alle suchen noch.") == "Alle suchen noch."


# -- the narrator ----------------------------------------------------------------------

class Script:
    """A scripted chat_raw: records every call, answers by what it is asked."""

    def __init__(self, worker="Kerbschlagarbeit MAG | STAND: 8 Quellen",
                 overview="Zwei Richtungen tragen schon.", fail=False):
        self.calls: list[dict] = []
        self.worker, self.overview, self.fail = worker, overview, fail
        self.threads: set[str] = set()

    def __call__(self, messages, model=None, **kw):
        self.threads.add(threading.current_thread().name)
        self.calls.append({"messages": messages, "model": model, **kw})
        if self.fail:
            raise RuntimeError("model gone")
        prefill = messages[-1]["content"]
        return {"content": self.overview if prefill == N.OVERVIEW_PREFILL
                else self.worker}


def _wait(predicate, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture()
def posted():
    return []


def test_a_step_is_told_with_its_model_and_its_time(monkeypatch, posted):
    script = Script()
    monkeypatch.setattr(llm, "chat_raw", script)
    monkeypatch.setattr(C, "SWARM_NARRATOR_OVERVIEW_S", 3600)
    teller = N.Narrator(posted.append, "de", "qwen3:8b", 2,
                        ["Kerbschlagarbeit für MAG-Schweißen"]).start()
    try:
        teller.stepped(0, "search", {"query": "Kerbschlagarbeit MAG"},
                       "[Quelle 1] Prüfzeugnis_945122.pdf S. 1: KV 146 J", 8, 1)
        assert _wait(lambda: posted)
    finally:
        teller.close()
    event = posted[0]
    assert {k: event[k] for k in ("type", "node", "status", "round", "index",
                                  "direction", "text", "model")} == {
        "type": "phase", "node": "subagent", "status": "narration", "round": 2,
        "index": 0, "direction": "Kerbschlagarbeit MAG", "text": "8 Quellen",
        "model": "qwen3:8b"}
    assert isinstance(event["ms"], int) and event["ms"] >= 0
    call = script.calls[0]
    # One line, no reasoning, prefilled, stopped at the line break.
    assert call["think"] is False and call["stop"] == N.STOP
    assert call["messages"][-1] == {"role": "assistant",
                                    "content": N.WORKER_PREFILL}
    digest = call["messages"][1]["content"]
    assert "Kerbschlagarbeit für MAG-Schweißen" in digest
    assert "Prüfzeugnis_945122.pdf" in digest
    # The narrator runs on its own thread, never in a worker's.
    assert script.threads == {"swarm-narrator"}


def test_the_worker_told_longest_ago_goes_first(monkeypatch, posted):
    """One call in flight per swarm; a busy worker cannot starve a quiet one."""
    gate = threading.Event()
    order: list[int] = []

    def slow(messages, **kw):
        if messages[-1]["content"] == N.OVERVIEW_PREFILL:
            return {"content": "alles gut"}
        digest = messages[1]["content"]
        order.append(0 if "Worker 1" in digest else 1)
        gate.wait(5)
        return {"content": "x | STAND: y"}

    monkeypatch.setattr(llm, "chat_raw", slow)
    monkeypatch.setattr(C, "SWARM_NARRATOR_OVERVIEW_S", 3600)
    teller = N.Narrator(posted.append, "de", "m", 0, ["a", "b"]).start()
    try:
        teller.stepped(0, "search", {}, "r", 1, 1)
        assert _wait(lambda: order == [0])          # worker 0 is being told
        teller.stepped(0, "search", {}, "r", 2, 2)  # … and steps again
        teller.stepped(1, "search", {}, "r", 1, 1)
        gate.set()
        assert _wait(lambda: len(order) == 3)
    finally:
        teller.close()
    assert order == [0, 1, 0]


def test_the_swarm_as_a_whole_is_told_when_something_changed(monkeypatch,
                                                              posted):
    script = Script()
    monkeypatch.setattr(llm, "chat_raw", script)
    monkeypatch.setattr(C, "SWARM_NARRATOR_OVERVIEW_S", 0)
    teller = N.Narrator(posted.append, "de", "qwen3:8b", 1, ["a", "b"],
                        question="Welche Kerbschlagwerte gibt es?").start()
    try:
        teller.stepped(1, "search", {}, "r", 3, 1)
        assert _wait(lambda: any(e["node"] == "swarm" for e in posted))
    finally:
        teller.close()
    overview = [e for e in posted if e["node"] == "swarm"][0]
    assert (overview["status"], overview["text"], overview["model"]) == (
        "narration", "Zwei Richtungen tragen schon.", "qwen3:8b")
    digest = [c for c in script.calls
              if c["messages"][-1]["content"] == N.OVERVIEW_PREFILL][0][
        "messages"][1]["content"]
    assert "Welche Kerbschlagwerte gibt es?" in digest
    assert "Worker 2" in digest and "Kerbschlagarbeit MAG" in digest
    # Nothing new since: no second overview.
    count = len([e for e in posted if e["node"] == "swarm"])
    time.sleep(0.4)
    assert len([e for e in posted if e["node"] == "swarm"]) == count


def test_a_failing_narrator_stops_asking_and_raises_nothing(monkeypatch,
                                                            posted):
    script = Script(fail=True)
    monkeypatch.setattr(llm, "chat_raw", script)
    teller = N.Narrator(posted.append, "de", "m", 0, ["a"]).start()
    try:
        for step in range(1, 6):
            teller.stepped(0, "search", {}, "r", step, step)
            time.sleep(0.05)
        assert _wait(lambda: teller.closed)
    finally:
        teller.close()
    assert len(script.calls) == N.MAX_FAILURES
    assert posted == []


@pytest.mark.parametrize("klass, model, external, runs", [
    ("swarm", "qwen3:8b", False, True),
    ("interactive", "qwen3:8b", False, True),
    ("eval", "qwen3:8b", False, False),        # nobody watches an eval
    ("batch", "qwen3:8b", False, False),
    ("swarm", "", False, False),               # switched off
    ("swarm", "gpt-oss:120b-cloud", True, False),   # outside the house
])
def test_the_narrator_runs_only_where_somebody_watches(monkeypatch, klass,
                                                       model, external, runs):
    monkeypatch.setattr(C, "SWARM_NARRATOR_MODEL", model)
    monkeypatch.setattr(llm, "is_external", lambda m: external)
    monkeypatch.setattr(llm, "chat_raw", Script())
    teller = N.for_swarm(lambda ev: None, "de", 0, ["a"], klass)
    try:
        assert (teller is not None) is runs
    finally:
        if teller is not None:
            teller.close()


# -- in a swarm ---------------------------------------------------------------------------

TID = "t-narrated"


def test_a_swarm_is_narrated_from_the_tools_node_thread(monkeypatch):
    """Worker 1 finishes while worker 0 is held: its line is told meanwhile
    and reaches the stream through the swarm's queue — from the tools node's
    thread, like every other event. The head names the narrator's model."""
    SC.reset()
    run = SC.start_run(TID)
    monkeypatch.setattr(SC, "current_run", lambda: run)
    monkeypatch.setattr(SC, "current_thread_id", lambda: TID)
    monkeypatch.setattr(C, "SWARM_NARRATOR_MODEL", "qwen3:8b")
    monkeypatch.setattr(C, "SWARM_NARRATOR_OVERVIEW_S", 3600)
    monkeypatch.setattr(llm, "is_external", lambda m: False)
    monkeypatch.setattr(llm, "chat_raw", Script())
    gate, searching = threading.Event(), threading.Event()
    events: list[dict] = []
    emit_threads: set[str] = set()

    class _Worker:
        def invoke(self, messages, config=None):
            i = int(str(messages[1].content).split("#")[1].split()[0])
            if not any(isinstance(m, AIMessage) for m in messages):
                return AIMessage(content="", tool_calls=[
                    {"name": "search", "args": {"query": f"q #{i}"},
                     "id": f"s{i}"}])
            return AIMessage(content=f"Ergebnis {i} [Quelle 1]")

    def dispatch(reg, mem, name, args, filters, lang, config_id, run_id=None, as_if=None):
        i = int(str(args.get("query")).split("#")[1])
        if i == 0:
            searching.set()
            assert gate.wait(5)
        n = sources.register(reg, f"bericht-{i}.pdf", "S. 2")
        return f"[Quelle {n}] bericht-{i}.pdf S. 2: Fund {i}", 1, []

    monkeypatch.setattr(SA, "make_llm", lambda model=None, **kw: _Worker())
    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    # The tool schema reads the declared fields from the database; two
    # workers starting at once on a fresh scratch SQLite lock each other out
    # ("database is locked"), which has nothing to do with narration — and
    # the scripted model does not read the schema anyway.
    monkeypatch.setattr(SA, "subagent_tools", lambda: [])

    def emit(ev):
        emit_threads.add(threading.current_thread().name)
        events.append(ev)

    profile = SA.FanoutProfile(worker_model="m", worker_think=False,
                               max_steps=8, concurrency=2,
                               request_class="swarm")
    result: dict = {}

    def node():
        result["out"] = SA.run_delegate(
            sources.new(), [], {"tasks": ["Teilaufgabe #0", "Teilaufgabe #1"]},
            None, "de", "m", emit=emit, round_no=4, profile=profile,
            question="Kerbschlagwerte?")

    thread = threading.Thread(target=node, name="tools-node")
    thread.start()
    try:
        assert searching.wait(5)
        assert _wait(lambda: any(e.get("status") == "narration"
                                 and e.get("index") == 1 for e in events))
    finally:
        gate.set()
        thread.join(10)
        SC.reset()
    assert emit_threads == {"tools-node"}
    head = [e for e in events if e["node"] == "swarm"
            and e["status"] == "active"][0]
    assert head["narrator"] == "qwen3:8b"
    told = [e for e in events if e.get("status") == "narration"][0]
    assert (told["round"], told["model"]) == (4, "qwen3:8b")
