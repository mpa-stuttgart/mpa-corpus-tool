"""A stream the client left lets go of its run (2026-09-25).

"Answer now" and a course correction ABORT the research stream and continue
the thread at once. Two things went wrong at that moment, and during a swarm
both were bad:

  * closing a LangGraph stream waits for the node that runs. Starlette drops a
    disconnected stream on the event loop, so an abort during a delegate froze
    the whole backend — its health probe included — until the subagents were
    done. The close now runs on a thread of its own, and the run is ABANDONED:
    a swarm finishes after the current step of each worker, the agent hangs up
    on the model stream.
  * the continuation started from the last checkpoint, which is from BEFORE the
    tools node — so "answer now" during a swarm answered from nothing. The
    continuation now waits for the abandoned run to end and carries over what
    its tools node produced.

The graph runs for real on a checkpoint file of its own; the models are
scripts, and a worker blocks in its search until the test opens a gate.
"""
from __future__ import annotations

import json
import threading
import time

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import (AIMessage, AIMessageChunk,  # noqa: E402
                                     HumanMessage, ToolMessage)

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import engine as E  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402

COMPARE = "Vergleiche die Befunde der Berichte 752329 und 752466."
#: The lead's wave: one worker per report.
TASKS = ["Nur Bericht 752329: Befunde", "Nur Bericht 752466: Befunde"]


class Rig:
    def __init__(self):
        self.lead_calls: list[list] = []
        self.lead_rounds: list[list] = []
        self.gate = threading.Event()
        self.searching = threading.Event()
        self.lead_gate: threading.Event | None = None
        self.lead_streaming = threading.Event()


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    rig = Rig()

    class _Lead:
        def stream(self, messages):
            if (str(getattr(messages[-1], "content", "")).startswith(COMPARE)
                    and not any(isinstance(m, ToolMessage) for m in messages)):
                # Its first round: the lead sends the wave (subagents on).
                yield AIMessageChunk(content="", tool_call_chunks=[
                    {"name": "delegate", "args": json.dumps({"tasks": TASKS}),
                     "id": "d1", "index": 0}])
                return
            rig.lead_calls.append(list(messages))
            chunks = rig.lead_rounds[min(len(rig.lead_calls) - 1,
                                         len(rig.lead_rounds) - 1)]
            for i, chunk in enumerate(chunks):
                if i == 1 and rig.lead_gate is not None:
                    rig.lead_streaming.set()
                    rig.lead_gate.wait(5)
                yield chunk

    class _Worker:
        def invoke(self, messages, config=None):
            if not any(isinstance(m, AIMessage) for m in messages):
                return AIMessage(content="", tool_calls=[
                    {"name": "search", "args": {"query": str(messages[1].content)},
                     "id": "w1"}])
            return AIMessage(content="Ganzer Befund [Quelle 1]")

    def dispatch(reg, mem, name, args, filters, lang, config_id, run_id=None, as_if=None):
        query = str(args.get("query") or "")
        first = "752466" not in query.split(":", 1)[0]
        if first:
            rig.searching.set()
            assert rig.gate.wait(5), "the test never opened the gate"
        n = sources.register(reg, "a.pdf" if first else "b.pdf", "S. 3")
        return f"[Quelle {n}] {'a' if first else 'b'}.pdf S. 3: Fund", 1, []

    monkeypatch.setattr(G, "make_llm", lambda model=None, **kw: _Lead())
    monkeypatch.setattr(SA, "make_llm", lambda model=None, **kw: _Worker())
    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(E, "_prewarm_state", lambda run_id, config_id: None)
    monkeypatch.setattr(G, "CHECKPOINT_SQLITE", str(tmp_path / "checkpoints.db"))
    monkeypatch.setattr(G, "_GRAPH", None)
    monkeypatch.setattr(G, "_SAVER", None)
    SC.reset()
    yield rig
    rig.gate.set()
    if rig.lead_gate is not None:
        rig.lead_gate.set()
    SC.reset()


def _until(events, predicate) -> list[dict]:
    """Consume a turn's events until one matches; return what was seen."""
    seen = []
    for ev in events:
        seen.append(ev)
        if predicate(ev):
            return seen
    raise AssertionError("the stream ended before the awaited event")


def _in_the_swarm(tid: str):
    events = E.run_turn_events(COMPARE, model="m", lang="de", thread_id=tid,
                               subagents=True)
    _until(events, lambda ev: ev.get("node") == "subagent"
           and ev.get("status") == "progress" and ev.get("index") == 0)
    return events


def _ended(tid: str, timeout: float = 5.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not SC.live_runs(tid):
            return True
        time.sleep(0.02)
    return False


def test_closing_the_stream_mid_swarm_does_not_wait_for_it(rig):
    events = _in_the_swarm("t-close")
    assert rig.searching.wait(5)
    started = time.perf_counter()
    events.close()
    # The worker is still blocked in its search — the close did not wait.
    assert time.perf_counter() - started < 1.0
    live = SC.live_runs("t-close")
    assert len(live) == 1 and live[0].abandoned.is_set()
    assert live[0].swarm is not None and live[0].swarm.finishing.is_set()
    rig.gate.set()
    assert _ended("t-close")


def test_answer_now_during_a_swarm_answers_from_its_partial_results(rig):
    rig.lead_rounds[:] = [[AIMessageChunk(content="Aus dem Teilergebnis:"
                                                  " [Quelle 1].")]]
    events = _in_the_swarm("t-now")
    assert rig.searching.wait(5)
    events.close()
    # The continuation arrives while the worker is still in its search; the
    # gate opens a moment later, as a model call would return.
    threading.Timer(0.3, rig.gate.set).start()
    resumed = list(E.resume_turn_events("t-now", "", finalize=True))
    kinds = [(ev.get("node"), ev.get("status")) for ev in resumed
             if ev.get("type") == "phase"]
    # The swarm is shown ending: finishing, each worker's end, the swarm done.
    assert kinds[0] == ("swarm", "finishing")
    ends = [ev for ev in resumed if ev.get("node") == "subagent"]
    assert sorted((e["index"], e["status"]) for e in ends) == [
        (0, "stopped"), (1, "stopped")]
    assert ("swarm", "done") in kinds
    # The answering round saw what the swarm found, not a stub.
    answering = rig.lead_calls[-1]
    tool_msgs = [m for m in answering if isinstance(m, ToolMessage)]
    assert len(tool_msgs) == 1
    assert C.S("delegate.head", "de", n=2) in tool_msgs[0].content
    assert "a.pdf S. 3" in tool_msgs[0].content
    assert C.S("finalize.aborted_tool", "de") not in tool_msgs[0].content
    assert isinstance(answering[-1], HumanMessage)      # the finalize nudge
    result = resumed[-1]
    assert result["type"] == "result" and result["status"] == "done"
    assert [s["file"] for s in result["sources"]] == ["a.pdf"]
    assert result["answer"] == "Aus dem Teilergebnis: [Quelle 1]."
    # The committed thread holds the swarm's result and the answer — once.
    state = E.get_graph().get_state(
        {"configurable": {"thread_id": "t-now"}}).values
    assert sum(isinstance(m, ToolMessage) for m in state["messages"]) == 1


def test_answer_now_after_the_run_ended_still_carries_the_swarm_over(rig):
    rig.lead_rounds[:] = [[AIMessageChunk(content="Antwort [Quelle 1].")]]
    events = _in_the_swarm("t-late")
    assert rig.searching.wait(5)
    events.close()
    rig.gate.set()
    assert _ended("t-late")            # nothing runs any more
    resumed = list(E.resume_turn_events("t-late", "", finalize=True))
    tool_msgs = [m for m in rig.lead_calls[-1] if isinstance(m, ToolMessage)]
    assert len(tool_msgs) == 1 and "a.pdf S. 3" in tool_msgs[0].content
    assert [s["file"] for s in resumed[-1]["sources"]] == ["a.pdf"]
    # The swarm's end is replayed even though its run was over.
    assert any(ev.get("node") == "swarm" and ev.get("status") == "done"
               for ev in resumed)


def test_a_course_correction_during_a_swarm_keeps_what_it_found(rig):
    rig.lead_rounds[:] = [[AIMessageChunk(content="Neu ausgerichtet.")]]
    events = _in_the_swarm("t-steer")
    assert rig.searching.wait(5)
    events.close()
    threading.Timer(0.2, rig.gate.set).start()
    list(E.resume_turn_events("t-steer", "nur Kehlnähte", steer=True))
    seen = rig.lead_calls[-1]
    assert isinstance(seen[-1], HumanMessage)
    assert "nur Kehlnähte" in seen[-1].content
    tool_msgs = [m for m in seen if isinstance(m, ToolMessage)]
    # The swarm's result, not the "aborted" stub.
    assert len(tool_msgs) == 1
    assert C.S("steer.aborted_tool", "de") != tool_msgs[0].content
    assert "a.pdf S. 3" in tool_msgs[0].content


def _swarm_rows(events) -> list[tuple]:
    return [(ev.get("node"), ev.get("status"), ev.get("round")) for ev in events
            if ev.get("type") == "phase" and ev.get("node") in ("swarm", "subagent")]


def test_a_new_question_after_a_cancelled_swarm_shows_no_old_swarm(rig):
    """Cancel during a swarm, then ask the next question on the thread: the
    old swarm's end belongs to the message it ran in. Replayed into the new
    question it was a phantom panel of stopped workers, with the old round
    number colliding with round 1 of the new turn."""
    rig.lead_rounds[:] = [[AIMessageChunk(content="Neue Antwort.")]]
    events = _in_the_swarm("t-follow")
    assert rig.searching.wait(5)
    events.close()                       # the person pressed "cancel"
    rig.gate.set()
    assert _ended("t-follow")
    follow = list(E.resume_turn_events("t-follow", "Neue Frage?"))
    assert _swarm_rows(follow) == []
    assert follow[-1]["type"] == "result"
    assert follow[-1]["answer"] == "Neue Antwort."
    # Taken, not left for a later turn either.
    assert "t-follow" not in SC._ABANDONED


def test_a_late_disconnect_does_not_bring_a_taken_swarm_back(rig):
    """"Answer now": the page aborts and sends the finalize at once. The
    continuation takes the swarm's record; the old stream's disconnect hook
    and its close come AFTER that, while the workers still end their step.
    Neither may put the record back — the next question would show the same
    swarm a second time."""
    rig.lead_rounds[:] = [[AIMessageChunk(content="Aus dem Teilergebnis:"
                                                  " [Quelle 1].")],
                          [AIMessageChunk(content="Zweite Antwort.")]]
    events = _in_the_swarm("t-twice")
    assert rig.searching.wait(5)
    run = SC.live_runs("t-twice")[0]
    swarm = run.swarm
    resumed = E.resume_turn_events("t-twice", "", finalize=True)
    first = next(resumed)
    assert (first.get("node"), first.get("status")) == ("swarm", "finishing")
    # The hook of the old stream arrives only now. The record is the
    # continuation's until it has replayed it — the same swarm, not a second.
    assert SC.let_go(run.token) is True
    events.close()
    assert [s for _, s in SC._ABANDONED.values()] in ([], [swarm])
    rig.gate.set()
    rest = list(resumed)
    assert rest[-1]["status"] == "done"
    # Shown once, in the message it ran in ...
    assert ("swarm", "done", 1) in _swarm_rows(rest)
    assert "t-twice" not in SC._ABANDONED
    # ... and never again.
    follow = list(E.resume_turn_events("t-twice", "Und noch eine Frage?"))
    assert _swarm_rows(follow) == []
    assert follow[-1]["answer"] == "Zweite Antwort."


def _last_steer(rig) -> str:
    seen = rig.lead_calls[-1]
    notes = [m.content for m in seen if isinstance(m, HumanMessage)
             and "Zwischenruf" in str(m.content)]
    assert notes, "the lead never saw a course correction"
    return notes[-1]


def test_a_second_correction_during_the_wait_keeps_the_first(rig):
    """A course correction waits in `_settle` while the swarm's workers end
    their step. The page lets the person type a second one meanwhile and
    aborts the first continuation for it. The first correction was then gone
    without a trace (its text lived only in the aborted generator), and the
    swarm's record with it: the page showed a swarm that had merged as
    "interrupted"."""
    rig.lead_rounds[:] = [[AIMessageChunk(content="Neu ausgerichtet.")]]
    events = _in_the_swarm("t-twice-steer")
    assert rig.searching.wait(5)
    events.close()
    first = E.resume_turn_events("t-twice-steer", "nur Kehlnähte", steer=True)
    ev = next(first)                     # it waits in _settle for the swarm
    assert (ev.get("node"), ev.get("status")) == ("swarm", "finishing")
    first.close()                        # the page aborts it for the second
    threading.Timer(0.3, rig.gate.set).start()
    second = list(E.resume_turn_events("t-twice-steer", "und nur ab 2015",
                                       steer=True))
    # Both corrections reach the lead, in the order they were typed.
    note = _last_steer(rig)
    assert note.index("nur Kehlnähte") < note.index("und nur ab 2015")
    # The swarm's end is replayed by the continuation that ran.
    assert ("swarm", "done", 1) in _swarm_rows(second)
    assert sorted(ev["index"] for ev in second if ev.get("node") == "subagent"
                  and ev.get("status") == "stopped") == [0, 1]
    # The thread's trace holds both, and nothing is held any more.
    state = E.get_graph().get_state(
        {"configurable": {"thread_id": "t-twice-steer"}}).values
    steers = [e["text"] for e in state["trace"] if e.get("kind") == "steer"]
    assert steers == ["nur Kehlnähte", "und nur ab 2015"]
    follow = list(E.resume_turn_events("t-twice-steer", "noch etwas",
                                       steer=True))
    assert follow[-1]["type"] == "result"
    assert "nur Kehlnähte" not in _last_steer(rig)
    assert SC.held_interjections("t-twice-steer") == []


def test_answer_now_after_an_aborted_correction_follows_it(rig):
    rig.lead_rounds[:] = [[AIMessageChunk(content="Nur Kehlnähte: [Quelle 1].")]]
    events = _in_the_swarm("t-steer-now")
    assert rig.searching.wait(5)
    events.close()
    steer = E.resume_turn_events("t-steer-now", "nur Kehlnähte", steer=True)
    next(steer)
    steer.close()
    threading.Timer(0.3, rig.gate.set).start()
    now = list(E.resume_turn_events("t-steer-now", "", finalize=True))
    assert now[-1]["status"] == "done"
    assert "nur Kehlnähte" in _last_steer(rig)
    answering = rig.lead_calls[-1]
    # The transcript stays valid: the swarm's result, the note, the nudge.
    assert sum(isinstance(m, ToolMessage) for m in answering) == 1
    assert ("swarm", "done", 1) in _swarm_rows(now)


def test_a_correction_the_thread_already_shows_is_not_sent_twice(rig):
    rig.lead_rounds[:] = [[AIMessageChunk(content="Erste.")],
                          [AIMessageChunk(content="Zweite.")]]
    list(E.run_turn_events("Frage ohne Plan", model="qwen3:32b", lang="de",
                           thread_id="t-once"))
    list(E.resume_turn_events("t-once", "nur Kehlnähte", steer=True))
    list(E.resume_turn_events("t-once", "und nur ab 2015", steer=True))
    assert "nur Kehlnähte" not in _last_steer(rig)
    assert SC.held_interjections("t-once") == []


def test_a_held_correction_does_not_reach_a_new_question(rig):
    rig.lead_rounds[:] = [[AIMessageChunk(content="Antwort.")]]
    list(E.run_turn_events("Frage ohne Plan", model="qwen3:32b", lang="de",
                           thread_id="t-new"))
    SC.hold_interjection("t-new", "nur Kehlnähte")   # an aborted correction
    list(E.resume_turn_events("t-new", "Ganz andere Frage?"))
    assert not any("nur Kehlnähte" in str(m.content)
                   for m in rig.lead_calls[-1])
    assert SC.held_interjections("t-new") == []


def test_an_abandoned_swarm_is_forgotten_after_its_keep_time():
    SC.reset()
    swarm = SC.Swarm("t-old", 1, ["a"])
    SC._ABANDONED["t-old"] = (time.monotonic() - SC.ABANDONED_KEEP_S - 1, swarm)
    assert SC.take_abandoned_swarm("t-old") is None
    assert "t-old" not in SC._ABANDONED
    # Taken is taken: a later abandon of its run does not remember it again.
    run = SC.start_run("t-old")
    run.swarm = swarm
    SC.abandon(run)
    assert "t-old" not in SC._ABANDONED
    SC.reset()


def test_the_sse_layer_lets_exactly_its_own_run_go():
    """Starlette notices a client that left but does not close a sync stream
    waiting in the threadpool — measured over real HTTP, the swarm of a
    cancelled research ran on to its end for nobody. The SSE layer lets the
    stream's own run go on disconnect, and only that one: a continuation on
    the same thread may already be running."""
    import asyncio

    from backend.api import deps

    SC.reset()
    own, other = SC.start_run("t-sse"), SC.start_run("t-sse")

    def events():
        yield {"type": "session", "session_id": "t-sse", "run": own.token}
        yield {"type": "phase", "node": "llm", "status": "active"}

    response = deps._sse_response(events())

    async def drain():
        return [chunk async for chunk in response.body_iterator]

    chunks = asyncio.run(drain())
    assert chunks[0] == 'data: {"type": "session", "session_id": "t-sse"}\n\n'

    async def leave():
        return {"type": "http.disconnect"}

    asyncio.run(response.listen_for_disconnect(leave))
    assert own.abandoned.is_set() and not other.abandoned.is_set()
    assert own.ended.wait(2)
    SC.reset()


def test_a_run_busy_in_its_consumer_is_closed_once_it_pauses():
    """Python refuses to close a generator that is executing; the closer asks
    again until the consumer's `next()` has returned."""
    SC.reset()
    gate, closed = threading.Event(), threading.Event()

    def stream():
        try:
            gate.wait(5)
            yield 1
            yield 2
        finally:
            closed.set()

    running = stream()
    run = SC.start_run("t-busy")
    run.stream = running
    consumer = threading.Thread(target=lambda: next(running))
    consumer.start()
    time.sleep(0.1)                      # the consumer is inside next()
    SC.close_when_idle(run)
    time.sleep(0.5)
    assert not run.ended.is_set() and not closed.is_set()
    gate.set()
    consumer.join(2)
    assert run.ended.wait(2) and closed.is_set()
    SC.reset()


def test_leaving_mid_round_hangs_up_on_the_model(rig):
    rig.lead_gate = threading.Event()
    rig.lead_rounds[:] = [[AIMessageChunk(content="Erster Teil"),
                           AIMessageChunk(content=" zweiter Teil"),
                           AIMessageChunk(content=" dritter Teil")],
                          [AIMessageChunk(content="Die Antwort.")]]
    events = E.run_turn_events("Frage ohne Plan", model="qwen3:32b", lang="de",
                               thread_id="t-round")
    _until(events, lambda ev: ev.get("node") == "answer"
           and ev.get("status") == "delta")
    assert rig.lead_streaming.wait(5)
    started = time.perf_counter()
    events.close()
    assert time.perf_counter() - started < 1.0
    rig.lead_gate.set()
    assert _ended("t-round")
    # The abandoned round wrote nothing; "answer now" answers cleanly.
    rig.lead_gate = None
    resumed = list(E.resume_turn_events("t-round", "", finalize=True))
    assert resumed[-1]["answer"] == "Die Antwort."
    state = E.get_graph().get_state(
        {"configurable": {"thread_id": "t-round"}}).values
    assert [type(m).__name__ for m in state["messages"]] == [
        "SystemMessage", "HumanMessage", "AIMessage"]
