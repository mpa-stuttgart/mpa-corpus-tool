"""The page reads the staged agent's stream as the backend sends it (2026-09-25).

Two suites held the two halves of one contract: the backend's tests assert
the events it emits (test_a_swarm_runs_its_workers and its neighbours), the
frontend's tests feed the reducer events written by hand
(js/app/src/lib/stagedAgentStream.test.ts). Each half can drift without the
other going red — and on the day it happened, the backend said `waiting`
(a swarm queued for a place), and the page read it as "merged".

So the seam is recorded. This module drives the real code — the whole graph
for a turn, `run_delegate` on the tools node's thread for a swarm —
with scripted models, and holds what it emits against the recording the page
is tested with (`js/app/src/lib/stagedStreamRecording.json`, replayed by
`stagedStreamRecording.test.ts`). What is compared is the SHAPE of every
event (type, node, status and its keys), not the order of two workers or a
millisecond: the order of parallel workers is the scheduler's, and the page
keys every row by its index. A turn goes through the real SSE response
(`deps._sse_response`) and is read back off the wire, so the recording is
what the page receives — the `session` event without the run token the
server keeps, for one.

When the backend's events change on purpose, write the recording anew and
let the page's test say whether it still reads it:

    RECORD_STAGED_STREAM=1 uv run pytest python/app/tests/test_the_page_reads_the_stream_it_is_sent.py
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import AIMessage, AIMessageChunk  # noqa: E402

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import engine as E  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402

RECORDING = (Path(__file__).resolve().parents[3]
             / "js/app/src/lib/stagedStreamRecording.json")

LOOKUP = "Welche Bewertungsgruppe hat Bericht 752329?"
COMPARE = "Vergleiche die Befunde der Berichte 752329 und 752466."
LEAD = "qwen3.8-27b-int4"
TID = "t-seam"

#: Values that differ on every run. Kept as keys (they are part of the shape)
#: with a fixed value, so a re-recorded file differs only where the shape did.
VOLATILE = {
    "ms": 1200, "elapsed_ms": 800, "duration_s": 1.5, "waited_s": 20,
    "session_id": TID, "thread_id": TID,
}


# -- scripted models --------------------------------------------------------------

def _answer(text: str) -> list:
    return [AIMessageChunk(content=text)]


class _Lead:
    def __init__(self, rounds: list, calls: list):
        self.rounds, self.calls = rounds, calls

    def stream(self, messages):
        self.calls.append(1)
        yield from self.rounds[min(len(self.calls) - 1, len(self.rounds) - 1)]


class _Worker:
    """A worker: one search — with a word on why, which the page shows as
    its reasoning (2026-10-15) — then an answer citing its find. A worker
    whose task names a held index blocks in its search until the gate
    opens."""

    def invoke(self, messages, config=None):
        task = str(messages[1].content)
        if not any(isinstance(m, AIMessage) for m in messages):
            return AIMessage(content="Erst die Befunde suchen.", tool_calls=[
                {"name": "search", "args": {"query": task}, "id": "w1"}])
        return AIMessage(content=f"Befund [Quelle 1] zu {task.split(':', 1)[0][-6:]}")


class _Gates:
    def __init__(self):
        self.hold: set[int] = set()
        self.open: dict[int, threading.Event] = {}
        self.searching: dict[int, threading.Event] = {}

    def gate(self, i: int) -> threading.Event:
        return self.open.setdefault(i, threading.Event())

    def in_search(self, i: int) -> threading.Event:
        return self.searching.setdefault(i, threading.Event())


def _index(query: str) -> int | None:
    return int(query.split("#")[1].split()[0]) if "#" in query else None


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    rig = {"rounds": [], "calls": [], "gates": _Gates()}
    monkeypatch.setattr(G, "make_llm", lambda model=None, **kw:
                        _Lead(rig["rounds"], rig["calls"]))
    monkeypatch.setattr(SA, "make_llm", lambda model=None, **kw: _Worker())

    def dispatch(reg, mem, name, args, filters, lang, config_id, *a, **kw):
        query = str(args.get("query") or "")
        i = _index(query)
        if i is not None:
            gates = rig["gates"]
            gates.in_search(i).set()
            if i in gates.hold:
                assert gates.gate(i).wait(5), "the scene never opened the gate"
        file = f"bericht-{i}.pdf" if i is not None else (
            "b.pdf" if "752466" in query.split(":", 1)[0] else "a.pdf")
        n = sources.register(reg, file, "S. 1")
        return f"[Quelle {n}] {file} S. 1: Fundstelle", 1, []

    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(E, "_prewarm_state", lambda run_id, config_id: None)
    monkeypatch.setattr(E, "AGENT_MODEL", LEAD)
    monkeypatch.setattr(G, "CHECKPOINT_SQLITE", str(tmp_path / "checkpoints.db"))
    monkeypatch.setattr(G, "_GRAPH", None)
    monkeypatch.setattr(G, "_SAVER", None)
    SC.reset()
    yield rig
    for gate in rig["gates"].open.values():
        gate.set()
    SC.reset()


# -- the scenes -------------------------------------------------------------------

def _wire(events) -> list[dict]:
    """The events as the page receives them: through the SSE response the
    route returns, off the wire, parsed back the way the page parses them."""
    from backend.api.deps import _sse_response

    async def drain() -> list[str]:
        body = _sse_response(events).body_iterator
        return [chunk async for chunk in body]

    out = []
    for chunk in asyncio.run(drain()):
        text = chunk.decode() if isinstance(chunk, bytes) else chunk
        payload = "\n".join(line[5:].strip() for line in text.split("\n")
                             if line.startswith("data:"))
        if payload and payload != "[DONE]":
            out.append(json.loads(payload))
    return out


def scene_swarm_turn(rig) -> list[dict]:
    """A swarm the lead runs (subagents on, 2026-11-29): its first round
    sends the wave, two workers in the house, the lead's synthesis, the
    result."""
    rig["rounds"][:] = [
        [AIMessageChunk(content="", tool_call_chunks=[
            {"name": "delegate", "index": 0, "id": "d1", "args": json.dumps(
                {"tasks": ["Nur Bericht 752329: Befunde",
                           "Nur Bericht 752466: Befunde"]})}])],
        _answer("Vergleich: [Quelle 1] gegen [Quelle 2].")]
    return _wire(E.run_turn_events(COMPARE, model=LEAD, lang="de",
                                   thread_id="t-swarm", subagents=True,
                                   user={"id": "u-lead", "username": "berta"}))


def _delegate(monkeypatch, n: int, *, concurrency: int, round_no: int = 3,
              max_steps: int | None = 8):
    """`run_delegate` on the tools node's own thread, registered under TID,
    recording what it emits."""
    events: list[dict] = []
    run = SC.start_run(TID)
    # The node's run is what the registry finds the swarm by.
    monkeypatch.setattr(SC, "current_run", lambda: run)
    monkeypatch.setattr(SC, "current_thread_id", lambda: TID)
    profile = SA.FanoutProfile(worker_model="m", worker_think=False,
                               max_steps=max_steps, concurrency=concurrency,
                               request_class="swarm")
    tasks = [f"Teilaufgabe #{i} prüfen" for i in range(n)]

    def node() -> None:
        SA.run_delegate(sources.new(), [], {"tasks": tasks}, None, "de", "m",
                        emit=events.append, round_no=round_no, profile=profile)
        SC.end_run(run)

    thread = threading.Thread(target=node, name="tools-node")
    return events, thread


def _json(events: list[dict]) -> list[dict]:
    """A tools node's events on their way to the wire (JSON and back)."""
    return [json.loads(json.dumps(ev, ensure_ascii=False)) for ev in events]


def _active() -> SC.Swarm:
    deadline = time.time() + 5
    while (swarm := SC.active_swarm(TID)) is None:
        if time.time() > deadline:
            raise AssertionError("never: the swarm registered")
        time.sleep(0.01)
    return swarm


def _until(check, what: str) -> None:
    deadline = time.time() + 5
    while not check():
        if time.time() > deadline:
            raise AssertionError(f"never: {what}")
        time.sleep(0.01)


def scene_finished(rig, monkeypatch) -> list[dict]:
    """Two workers side by side and one queued; the swarm is finished
    ("answer now", a course correction): the running ones end after their
    step with what they found, the queued one never starts."""
    gates = rig["gates"]
    gates.hold |= {0, 1, 2}
    events, node = _delegate(monkeypatch, 3, concurrency=2)
    node.start()
    _until(lambda: gates.in_search(0).is_set() and gates.in_search(1).is_set(),
           "both workers searching")
    assert _active().finish()
    for i in (0, 1, 2):
        gates.gate(i).set()
    node.join(10)
    assert not node.is_alive()
    return _json(events)


def scene_narrated(rig, monkeypatch) -> list[dict]:
    """A narrated swarm (2026-09-25): the narrator tells each worker and the
    swarm as a whole."""
    from backend.services import llm
    from backend.services.agentgraph import narrator as N

    monkeypatch.setattr(C, "SWARM_NARRATOR_MODEL", "qwen3:8b")
    monkeypatch.setattr(C, "SWARM_NARRATOR_OVERVIEW_S", 0)
    monkeypatch.setattr(llm, "is_external", lambda model: False)

    def narrate(messages, **kw):
        if messages[-1]["content"] == N.OVERVIEW_PREFILL:
            return {"content": "Zwei Richtungen laufen, eine hat schon Funde."}
        return {"content": "Proben ab 2019 | STAND: eine Fundstelle"}

    monkeypatch.setattr(llm, "chat_raw", narrate)
    # Gates of its own: the scene before left worker 0's "searching" set.
    rig["gates"] = gates = _Gates()
    gates.hold |= {0}
    events, node = _delegate(monkeypatch, 2, concurrency=2)
    node.start()
    _until(lambda: gates.in_search(0).is_set(), "worker 0 searching")
    _until(lambda: any(e.get("node") == "subagent" and e.get("status") == "narration"
                       and e.get("index") == 1 for e in events), "worker 1 told")
    _until(lambda: any(e.get("node") == "swarm" and e.get("status") == "narration"
                       for e in events), "the swarm told")
    gates.gate(0).set()
    node.join(10)
    assert not node.is_alive()
    return _json(events)


def scene_exhausted(rig, monkeypatch) -> list[dict]:
    """A worker on a budget of one step (2026-09-26): it searches, tells its
    find, runs out of steps before it can answer, and settles done saying
    so — what it found is merged and numbered like any other."""
    rig["gates"] = _Gates()
    events, node = _delegate(monkeypatch, 1, concurrency=1, round_no=4,
                             max_steps=1)
    node.start()
    node.join(10)
    assert not node.is_alive()
    return _json(events)


def scene_shared(rig, monkeypatch) -> list[dict]:
    """The workers talk to each other (2026-09-26): worker 0 writes a note
    on the board for worker 1 after its search, and worker 1 reads it
    before its next call — the find it names under a number of its own."""
    class _Sharing(_Worker):
        def invoke(self, messages, config=None):
            task = str(messages[1].content)
            done = sum(1 for m in messages if isinstance(m, AIMessage))
            if done == 1 and "#0" in task:
                # A note says what it is (2026-10-13): a contradiction the
                # writer concluded, for worker 2.
                return AIMessage(content="", tool_calls=[
                    {"name": "share", "id": "n1",
                     "args": {"note": "Die Tabelle steht auf [Quelle 1].", "to": 2,
                              "kind": "contradiction", "basis": "interpreted"}}])
            return super().invoke(messages, config)

    monkeypatch.setattr(SA, "make_llm", lambda model=None, **kw: _Sharing())
    rig["gates"] = gates = _Gates()
    gates.hold |= {0, 1}
    events, node = _delegate(monkeypatch, 2, concurrency=2, round_no=5)
    node.start()
    _until(lambda: gates.in_search(0).is_set() and gates.in_search(1).is_set(),
           "both workers searching")
    gates.gate(0).set()
    _until(lambda: sum(1 for e in events if e.get("status") == "note") == 1,
           "the note posted")
    gates.gate(1).set()
    node.join(10)
    assert not node.is_alive()
    return _json(events)


def scene_queued(rig, monkeypatch) -> list[dict]:
    """A swarm over the cap of live swarms waits for a place, and is merged
    before it ever starts."""
    monkeypatch.setattr(C, "SWARM_MAX_ACTIVE", 1)
    assert SC.acquire_slot(lambda: False)
    events, node = _delegate(monkeypatch, 2, concurrency=1, round_no=2)
    node.start()
    _until(lambda: any(e.get("status") == "waiting" for e in events),
           "the swarm waiting")
    assert _active().finish()
    node.join(10)
    SC.release_slot()
    return _json(events)


CHECKIN_LINES = "BISHER: Befund [Quelle 1]\nOFFEN: die Prüfnorm\nWEITER: nichts"


def scene_stalled(rig, monkeypatch) -> list[dict]:
    """A worker that finds nothing new writes its answer (2026-09-27; nobody
    is asked since 2026-11-29): three searches that bring the same place,
    `stalled`, its answer from what it has, and the wave merges as always.
    No narrator: its lines would come and go with its thread."""
    answer_now = C.S("subagent.answer_now", "de")

    class _Stuck(_Worker):
        def invoke(self, messages, config=None):
            last = str(getattr(messages[-1], "content", ""))
            if last == answer_now:
                return AIMessage(content="Befund [Quelle 1], die Prüfnorm bleibt offen.")
            task = str(messages[1].content)
            searched = sum(1 for m in messages
                           if isinstance(m, AIMessage) and m.tool_calls)
            if searched < 3:
                return AIMessage(content="", tool_calls=[
                    {"name": "search", "args": {"query": task}, "id": f"w{searched}"}])
            return AIMessage(content="Befund [Quelle 1]")

    monkeypatch.setattr(SA, "make_llm", lambda model=None, **kw: _Stuck())
    monkeypatch.setattr(C, "SWARM_NARRATOR_MODEL", "")
    monkeypatch.setattr(C, "SWARM_STALL_STEPS", 2)
    monkeypatch.setattr(C, "SWARM_CHECKIN_STEPS", 0)
    rig["gates"] = _Gates()
    events, node = _delegate(monkeypatch, 1, concurrency=1, round_no=6,
                             max_steps=None)
    node.start()
    node.join(10)
    assert not node.is_alive()
    return _json(events)


def scene_ceiling(rig, monkeypatch) -> list[dict]:
    """A worker of live research at its ceiling (2026-11-29) writes its
    answer from what it has."""
    monkeypatch.setattr(C, "SWARM_NARRATOR_MODEL", "")
    monkeypatch.setattr(C, "SWARM_STALL_STEPS", 0)
    monkeypatch.setattr(C, "SWARM_CHECKIN_STEPS", 0)
    monkeypatch.setattr(C, "SWARM_LIVE_MAX_STEPS", 1)
    rig["gates"] = _Gates()
    events, node = _delegate(monkeypatch, 1, concurrency=1, round_no=7,
                             max_steps=None)
    node.start()
    node.join(10)
    assert not node.is_alive()
    return _json(events)


CHECKIN_LINES = "BISHER: Befund [Quelle 1]\nOFFEN: die Prüfnorm\nWEITER: nichts"


# -- normalizing and comparing ------------------------------------------------------

STAND_TEXT = ("Welche Bewertungsgruppe hat Bericht 752329?\n"
              "ERKENNTNISSE:\n- Bericht 752329 ist in Gruppe B eingestuft [Quelle 1].\n"
              "BELEGE:\n- [Quelle 1] bericht-752329.pdf S. 1: Bewertungsgruppe B.\n"
              "OFFEN:\n- Die Prüfnorm nennen.\n"
              "HINWEISE DER PERSON:\n- keine\n"
              "NICHT GEFUNDEN:\n- nichts")


def _search(r: int) -> list:
    return [AIMessageChunk(content="", tool_call_chunks=[
        {"name": "search", "args": json.dumps({"query": f"Bewertungsgruppe {r}"}),
         "id": f"c{r}", "index": 0}])]


def scene_compacted(rig, monkeypatch) -> list[dict]:
    """A research whose transcript outgrows a small window (2026-09-26): four
    rounds of one fat page each (~780 tokens), a window of 4,800 (trigger
    3,360, target 2,400, the standing instruction ~1,230). Before round 4
    the Stand a scripted small model keeps replaces round 1, round 2's
    result is stubbed, and the lead answers from what is left."""
    from backend.services import llm
    from backend.services.agentgraph import stand as ST

    monkeypatch.setattr(C, "STAND_MODEL", "qwen3:8b")
    monkeypatch.setattr(C, "STAND_WAIT_S", 5.0)
    # The Stand's model would keep the ledger too (2026-10-13), and the
    # scripted small model answers with a Stand: this scene is about the
    # compaction, the ledger has a scene of its own.
    monkeypatch.setattr(C, "LEDGER", False)
    monkeypatch.setattr(llm, "chat_raw", lambda messages, **kw: {"content": STAND_TEXT})
    monkeypatch.setattr(llm, "OPENAI_COMPAT_NUM_CTX", {})
    monkeypatch.setattr(llm, "OLLAMA_NUM_CTX", 4800)
    fat = "Zugfestigkeit gemessen und nach Norm bewertet. " * 65

    def dispatch(reg, mem, name, args, filters, lang, config_id, *a, **kw):
        page = len(reg["info"]) + 1
        n = sources.register(reg, "bericht-752329.pdf", f"S. {page}")
        return f"[Quelle {n}] bericht-752329.pdf S. {page}: {fat}", 1, []

    monkeypatch.setattr(G, "dispatch_readonly", dispatch)
    ST.reset()
    rig["rounds"][:] = [_search(r) for r in range(4)] + [_answer("Gruppe B [Quelle 1].")]
    try:
        return _wire(E.run_turn_events(LOOKUP, model=LEAD, lang="de",
                                       thread_id="t-compact"))
    finally:
        ST.reset()


def scene_verified(rig, monkeypatch) -> list[dict]:
    """An answer is checked against its pages (2026-10-13): the lead's
    answer cites one page with a wrong group, the scripted verifier says
    the page does not carry it, the sentence is corrected where it stands
    (2026-11-06: `verify`/`mending`, `answer`/`patch`) and checked again —
    supported."""
    from backend.services.agentgraph import verify as V

    page = "Bericht 752329: Bewertungsgruppe B nach DIN EN ISO 5817."
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(V, "verify_model", lambda: "qwen3:8b")
    monkeypatch.setattr(V, "_default_fetch", lambda: (
        lambda info: (page, "") if info.get("item_type") else (None, V.NO_ADDRESS)))

    def ask(claim, excerpt, file, place):
        if "Gruppe C" in claim.prose:
            return V.UNSUPPORTED, "Bewertungsgruppe B nach DIN EN ISO 5817"
        return V.SUPPORTED, "Bewertungsgruppe B nach DIN EN ISO 5817"

    monkeypatch.setattr(V, "ask_model", lambda model, lang, timeout, group=None: ask)
    monkeypatch.setattr(V, "rewrite_model", lambda model, lang, timeout, group=None: (
        lambda sentence, said: "Bericht 752329 ist in Gruppe B eingestuft [Quelle 1]."))

    def dispatch(reg, mem, name, args, filters, lang, config_id, *a, **kw):
        n = sources.register(reg, "bericht-752329.pdf", "S. 1", file_id=1,
                             file_version=1, item_type="mpa/page", item_id=11,
                             locator={"page_no": 1})
        return f"[Quelle {n}] bericht-752329.pdf S. 1: {page}", 1, []

    monkeypatch.setattr(G, "dispatch_readonly", dispatch)
    rig["rounds"][:] = [
        _search(1),
        _answer("Bericht 752329 ist in Gruppe C eingestuft [Quelle 1].")]
    return _wire(E.run_turn_events(LOOKUP, model=LEAD, lang="de",
                                   thread_id="t-verified"))


def scene_ledgered(rig, monkeypatch) -> list[dict]:
    """The lead keeps a progress ledger (2026-10-13): three rounds of
    searching, the scripted ledger judges the first, the second and the
    third find no new source and are settled without it (2026-12-04,
    `mechanical`), the note goes in front of the lead, and it answers."""
    from backend.services.agentgraph import ledger as L

    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(L, "ledger_model", lambda: "qwen3:8b")
    monkeypatch.setattr(C, "LEDGER", True)
    monkeypatch.setattr(C, "LEDGER_STALL_ROUNDS", 2)
    lines = iter([
        "BUCH: fortschritt=ja | schleife=nein | fehlt=die Prüfnorm | nächstes=S. 2 lesen"])
    monkeypatch.setattr(L, "ask", lambda model, question, previous, moves,
                        new_sources, lang, first_call=False, group=None:
                        L.read(next(lines, "")))
    rig["rounds"][:] = [_search(1), _search(2), _search(3),
                        _answer("Gruppe B [Quelle 1]; die Prüfnorm bleibt offen.")]
    return _wire(E.run_turn_events(LOOKUP, model=LEAD, lang="de",
                                   thread_id="t-ledgered"))


def scene_folded(rig, monkeypatch) -> list[dict]:
    """A worker carries its Stand (2026-10-13): it takes stock after a
    stretch, the page is told its Stand, it goes on from it, and the page is
    told how much of its log went."""
    head = C.S("subagent.checkin", "de", chars=int(C.SWARM_CHECKIN_CHARS))[:30]

    class _Walking(_Worker):
        def invoke(self, messages, config=None):
            last = str(getattr(messages[-1], "content", ""))
            if last.startswith(head):
                return AIMessage(content=CHECKIN_LINES)
            if last == C.S("subagent.go_on", "de"):
                return AIMessage(content="Befund [Quelle 1]")
            task = str(messages[1].content)
            return AIMessage(content="", tool_calls=[
                {"name": "search", "args": {"query": task}, "id": f"w{len(messages)}"}])

    monkeypatch.setattr(SA, "make_llm", lambda model=None, **kw: _Walking())
    monkeypatch.setattr(C, "SWARM_NARRATOR_MODEL", "")
    monkeypatch.setattr(C, "SWARM_REPORT_EVERY", 0)
    monkeypatch.setattr(C, "SWARM_STALL_STEPS", 0)
    monkeypatch.setattr(C, "SWARM_CHECKIN_STEPS", 3)
    monkeypatch.setattr(C, "SWARM_LIVE_MAX_STEPS", 24)
    monkeypatch.setattr(C, "SWARM_FOLD", True)
    monkeypatch.setattr(C, "SWARM_FOLD_KEEP_ROUNDS", 1)
    rig["gates"] = _Gates()
    events, node = _delegate(monkeypatch, 1, concurrency=1, round_no=9,
                             max_steps=None)
    node.start()
    node.join(10)
    assert not node.is_alive()
    return _json(events)


def _steady(value):
    if isinstance(value, dict):
        return {k: (VOLATILE[k] if k in VOLATILE else _steady(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [_steady(v) for v in value]
    return value


def _stream(events: list[dict]) -> list[dict]:
    """What reaches the page: every event but the keepalives, which carry
    nothing it draws."""
    return [_steady(ev) for ev in events if ev.get("type") != "keepalive"]


def _shape(ev: dict) -> tuple:
    return (ev.get("type"), ev.get("node"), ev.get("status"),
            tuple(sorted(ev)))


def _shapes(scenes: dict[str, list[dict]]) -> dict[str, set]:
    return {name: {_shape(ev) for ev in evs} for name, evs in scenes.items()}


def _record(rig, monkeypatch) -> dict[str, list[dict]]:
    scenes = {}
    for name, play in (("swarm_turn", lambda: scene_swarm_turn(rig)),
                       # Before the swarm scenes: those pin the run the
                       # controls find (`SC.current_run`) for the rest of
                       # this test, and a whole turn through the graph must
                       # run under its own.
                       ("compacted", lambda: scene_compacted(rig, monkeypatch)),
                       # Two more whole turns (2026-10-13): the check of an
                       # answer, the ledger of the lead.
                       ("verified", lambda: scene_verified(rig, monkeypatch)),
                       ("ledgered", lambda: scene_ledgered(rig, monkeypatch)),
                       ("finished", lambda: scene_finished(rig, monkeypatch)),
                       ("narrated", lambda: scene_narrated(rig, monkeypatch)),
                       ("exhausted", lambda: scene_exhausted(rig, monkeypatch)),
                       ("shared", lambda: scene_shared(rig, monkeypatch)),
                       ("queued", lambda: scene_queued(rig, monkeypatch)),
                       # These switch the narrator off.
                       ("stalled", lambda: scene_stalled(rig, monkeypatch)),
                       ("ceiling", lambda: scene_ceiling(rig, monkeypatch)),
                       ("folded", lambda: scene_folded(rig, monkeypatch))):
        rig["calls"].clear()
        scenes[name] = _stream(play())
        SC.reset()
    return scenes


def test_every_event_the_backend_sends_is_one_the_page_is_tested_with(
        rig, monkeypatch):
    scenes = _record(rig, monkeypatch)
    if os.environ.get("RECORD_STAGED_STREAM") == "1":
        RECORDING.write_text(json.dumps(
            {"about": "Recorded by python/app/tests/"
                      "test_the_page_reads_the_stream_it_is_sent.py — "
                      "replayed by stagedStreamRecording.test.ts.",
             "scenes": scenes}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    recorded = json.loads(RECORDING.read_text(encoding="utf-8"))["scenes"]
    assert set(recorded) == set(scenes)
    sent, read = _shapes(scenes), _shapes(recorded)
    for name in scenes:
        assert sent[name] == read[name], (
            f"scene {name!r}: the backend's events changed shape — "
            f"sent but not recorded: {sorted(sent[name] - read[name])}; "
            f"recorded but no longer sent: {sorted(read[name] - sent[name])}. "
            "Re-record (see the module docstring) and let the page's test "
            "say whether it still reads them.")


def _assert_every_contract_pair_is_recorded(recorded):
    pairs = {(ev.get("node"), ev.get("status"))
             for evs in recorded.values() for ev in evs
             if ev.get("type") == "phase"}
    contract = {("swarm", "active"), ("swarm", "finishing"), ("swarm", "done"),
                ("subagent", "active"), ("subagent", "progress"),
                ("subagent", "done"), ("subagent", "stopped")}
    beyond = {("swarm", "waiting"),
              # A narrated swarm (2026-09-25).
              ("subagent", "narration"), ("swarm", "narration"),
              # A swarm tells what it found while it runs (2026-09-26).
              ("subagent", "found"),
              # The transcript has a Stand (2026-09-26).
              ("compact", "done"),
              # A swarm has a board (2026-09-26): a note written, a note read.
              ("swarm", "note"), ("subagent", "read"),
              # A worker's step says what it brought (2026-09-27).
              ("subagent", "outcome"),
              # A worker takes stock (2026-09-27; nobody asked, 2026-11-29):
              # stuck it answers, far along it states its Stand, at its
              # ceiling it answers.
              ("subagent", "stalled"), ("subagent", "stand"),
              ("subagent", "ceiling"),
              # An answer is checked against its pages (2026-10-13).
              ("verify", "active"), ("verify", "claim"), ("verify", "done"),
              # An unsupported sentence corrected where it stands (2026-11-06).
              ("verify", "mending"), ("answer", "patch"),
              # The lead keeps a ledger.
              ("ledger", "done"),
              # A worker goes on from its Stand.
              ("subagent", "folded")}
    assert contract | beyond <= pairs, sorted((contract | beyond) - pairs)


def _assert_the_check_mends_in_place(recorded):
    # The check (2026-10-13): one pass finds the wrong group, the sentence
    # is corrected where it stands and checked again (2026-11-06) — the
    # answer is never withdrawn.
    verified = recorded["verified"]
    [done] = [ev for ev in verified if ev.get("node") == "verify" and ev.get("status") == "done"]
    assert (done["unsupported"], done["supported"], done["repair"]) == (0, 1, True)
    claims = [ev for ev in verified if ev.get("node") == "verify" and ev.get("status") == "claim"]
    assert claims and all(c["no"] == 1 and c["file"] == "bericht-752329.pdf" for c in claims)
    assert [ev["status"] for ev in verified if ev.get("node") == "answer"].count("discard") == 0
    [patch] = [ev for ev in verified if ev.get("node") == "answer" and ev.get("status") == "patch"]
    assert patch["answer"] == "Bericht 752329 ist in Gruppe B eingestuft [Quelle 1]."
    [result] = [ev for ev in verified if ev.get("type") == "result"]
    assert result["answer"].startswith("Bericht 752329 ist in Gruppe B")


def _assert_ledger_stall_and_fold(recorded):
    # The ledger: one entry per round of calls, the third stalled.
    ledgered = [ev for ev in recorded["ledgered"] if ev.get("node") == "ledger"]
    assert [(ev["progress"], ev["dry"], ev["stalled"]) for ev in ledgered] == [
        (True, 0, False), (False, 1, False), (False, 2, True)]
    # Stuck, a worker answers; nothing waits for anybody.
    stalled = recorded["stalled"]
    [stuck] = [ev for ev in stalled if ev.get("status") == "stalled"]
    assert stuck["dry"] == 2
    [done] = [ev for ev in stalled if ev.get("node") == "subagent"
              and ev.get("status") == "done"]
    assert "Prüfnorm bleibt offen" in done["answer"]
    # At its ceiling, a worker answers.
    assert [ev for ev in recorded["ceiling"] if ev.get("status") == "ceiling"]
    # The fold: after it took stock, its Stand on the page, the log went.
    [stand] = [ev for ev in recorded["folded"] if ev.get("status") == "stand"]
    assert "Befund (bericht-" in stand["text"] or "Befund" in stand["text"]
    [folded] = [ev for ev in recorded["folded"] if ev.get("status") == "folded"]
    assert folded["dropped"] >= 2 and folded["kept"] == 1
    for name in recorded:
        assert not any(ev.get("status") in ("checkin", "resumed", "review",
                                            "reviewed", "hint", "redirect")
                       for ev in recorded[name]), name


def _assert_the_board_carries_notes_and_finds(recorded):
    # The workers talk to each other: worker 0's note for worker 1 reads as
    # the page reads it (report and place, never the worker's number) and
    # names its find by key and address; worker 1 reads it before its next
    # call. Only workers write on the board (2026-11-29).
    shared = recorded["shared"]
    notes = [ev for ev in shared if ev.get("node") == "swarm" and ev.get("status") == "note"]
    assert [(n["from"], n["to"]) for n in notes] == [(0, 1)]
    [by_worker] = notes
    assert by_worker["text"] == "Die Tabelle steht auf (bericht-0.pdf, S. 1)."
    assert [f["key"] for f in by_worker["finds"]] == ["bericht-0.pdf|S. 1"]
    assert all("key" in f and "no" not in f and set(sources.ADDRESS_KEYS) <= set(f)
               for n in notes for f in n["finds"])
    # A note says what it is (2026-10-13): a contradiction it concluded.
    assert by_worker["kind"] == "contradiction" and by_worker["basis"] == "interpreted"
    reads = [ev for ev in shared if ev.get("node") == "subagent" and ev.get("status") == "read"]
    assert reads and all(ev["index"] in (0, 1) and ev["notes"] for ev in reads)
    assert {ident for ev in reads if ev["index"] == 1 for ident in ev["notes"]} == {
        n["id"] for n in notes}
    # The find it names is numbered once after the merge, whoever cited it.
    [done] = [ev for ev in shared if ev.get("node") == "swarm" and ev.get("status") == "done"]
    assert "bericht-0.pdf|S. 1" in done["numbers"]


def _assert_the_compaction_says_what_it_did(recorded):
    # The compaction says what it did, both ways: the Stand with its text,
    # the model and the tokens, the stubs with theirs — between the third
    # round and the fourth, which it made room for; the answer still cites.
    seq = recorded["compacted"]
    compacted = [ev for ev in seq if ev.get("node") == "compact"]
    assert [ev["kind"] for ev in compacted] == ["stand", "stub"]
    standing, stubbing = compacted
    assert standing["text"].startswith("FRAGE: ") and standing["through_round"] == 1
    assert standing["model"] == "qwen3:8b" and standing["count"] == 2
    assert standing["before_tokens"] > standing["after_tokens"] > stubbing["after_tokens"]
    assert stubbing["count"] == 1 and stubbing["before_tokens"] == standing["after_tokens"]
    assert "model" not in stubbing and "text" not in stubbing
    at = seq.index(standing)
    started = [ev["round"] for ev in seq if ev.get("node") == "llm"
               and ev.get("status") == "active"]
    assert started == [1, 2, 3, 4, 5]
    assert [ev["round"] for ev in seq[:at] if ev.get("node") == "llm"
            and ev.get("status") == "active"] == [1, 2, 3]
    [result] = [ev for ev in seq if ev.get("type") == "result"]
    assert result["answer"] == "Gruppe B [Quelle 1]."


def _assert_the_swarm_turn_tells_its_finds(recorded):
    # What a worker found is told with its key and address, never with the
    # worker's number; the merge names the number under the same key.
    turn = recorded["swarm_turn"]
    finds = [f for ev in turn if ev.get("status") == "found" for ev_finds in [ev["finds"]]
             for f in ev_finds]
    assert finds and all("key" in f and "no" not in f
                         and set(sources.ADDRESS_KEYS) <= set(f) for f in finds)
    [done] = [ev for ev in turn if ev.get("node") == "swarm" and ev.get("status") == "done"]
    assert set(done["numbers"]) == {f["key"] for f in finds}
    assert sorted(done["numbers"].values()) == [1, 2]
    # A worker out of steps settles done and says so.
    [exhausted] = [ev for ev in recorded["exhausted"] if ev.get("node") == "subagent"
                   and ev.get("status") == "done"]
    assert exhausted["exhausted"] is True
    # A swarm the lead runs: nothing sorted it (no triage, no tier row), no
    # plan was placed in front of it — its own first round sent the wave —
    # and no worker of it says it left the house.
    assert not any(ev.get("node") in ("triage", "tier", "fallback") for ev in turn)
    assert not any("Dein Plan" in str(ev.get("text", "")) for ev in turn)
    [sent] = [ev for ev in turn if ev.get("node") == "tool"
              and ev.get("status") == "active" and ev.get("tool") == "delegate"]
    assert sent["round"] == 1 and "planned" not in sent
    assert not any("external" in ev for ev in turn)


def test_the_recording_holds_every_event_the_contract_names(rig, monkeypatch):
    """Not only what happens to be sent today: every (node, status) pair of
    the contract of 2026-09-25 is in the recording, so the page's test
    replays each of them at least once."""
    recorded = json.loads(RECORDING.read_text(encoding="utf-8"))["scenes"]
    _assert_every_contract_pair_is_recorded(recorded)
    _assert_the_check_mends_in_place(recorded)
    _assert_ledger_stall_and_fold(recorded)
    _assert_the_board_carries_notes_and_finds(recorded)
    _assert_the_compaction_says_what_it_did(recorded)
    _assert_the_swarm_turn_tells_its_finds(recorded)
