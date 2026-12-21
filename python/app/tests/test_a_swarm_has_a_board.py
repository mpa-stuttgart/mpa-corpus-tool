"""A swarm has a board (2026-09-26).

The workers of a wave knew nothing of each other: each had its own registry
and its own copy of the memory, and the only reader of all of them was the
lead, after the merge. Now a swarm of two or more workers in the house has a
BOARD (`swarm_control.Board`):

  * a worker writes on it with `share` — for every worker, or for the one
    `to` names — and the stream is told (`swarm`/`note`: who, for whom, the
    text as the page reads it, the finds it cites with key and address);
  * every worker takes what is new for it before its next model call, and
    the stream says who read what (`subagent`/`read`);
  * the finds a note names are registered in the READER's registry under
    numbers of its own, named in the note so it can cite them — and they are
    not told as the reader's finds, the page knows them from their writer;
  * the merge folds them by their key: one parent number for the find,
    whichever worker cites it;
  * a note for one worker never reaches a third; a branch out of the house
    neither reads nor is addressed; a worker that starts late reads what came
    before its start;
  * only workers write on it: the page shows the board, and the person's
    door to it is gone (2026-11-29, "The lead agent runs the subagents");
  * a single worker has no board and no `share`; the switch turns both off;
  * `share` says what it did, or why nothing was written;
  * every event reaches the stream from the tools node's own thread.

No model: the workers are scripted and block on gates the test opens.
"""
from __future__ import annotations

import threading
import time

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402

TID = "t-board"


class Rig:
    """Scripted workers. Each one searches once (the search blocks on the
    worker's gate while `hold` names it), then plays the extra calls its
    script names (`share` calls), then answers citing its find."""

    def __init__(self):
        self.events: list[dict] = []
        self.emit_threads: set[str] = set()
        self.seen: dict[int, list] = {}
        self.hold: set[int] = set()
        self.gates: dict[int, threading.Event] = {}
        self.searching: dict[int, threading.Event] = {}
        #: index -> the `share` calls the worker makes after its search.
        self.shares: dict[int, list[dict]] = {}
        self.result: tuple | None = None
        self.reg = sources.new()
        self.memory: list[str] = []
        self.results: dict[int, dict] = {}

    def gate(self, i: int) -> threading.Event:
        return self.gates.setdefault(i, threading.Event())

    def in_search(self, i: int) -> threading.Event:
        return self.searching.setdefault(i, threading.Event())

    def emit(self, ev: dict) -> None:
        self.emit_threads.add(threading.current_thread().name)
        self.events.append(ev)

    def of(self, node: str, status: str | None = None,
           index: int | None = None) -> list[dict]:
        return [e for e in self.events if e.get("node") == node
                and (status is None or e.get("status") == status)
                and (index is None or e.get("index") == index)]

    def until(self, check, what: str) -> None:
        deadline = time.time() + 5
        while not check():
            if time.time() > deadline:
                raise AssertionError(f"never: {what}")
            time.sleep(0.01)


def _index(task: str) -> int:
    return int(task.split("#")[1].split()[0])


@pytest.fixture()
def rig(monkeypatch):
    rig = Rig()
    SC.reset()
    run = SC.start_run(TID)
    monkeypatch.setattr(SC, "current_run", lambda: run)
    monkeypatch.setattr(SC, "current_thread_id", lambda: TID)

    class _Worker:
        def invoke(self, messages, config=None):
            task = str(messages[1].content)
            i = _index(task)
            rig.seen.setdefault(i, []).append(list(messages))
            done = sum(1 for m in messages if isinstance(m, AIMessage))
            if done == 0:
                return AIMessage(content="", tool_calls=[
                    {"name": "search", "args": {"query": task}, "id": f"s{i}"}])
            shares = rig.shares.get(i, [])
            if done - 1 < len(shares):
                return AIMessage(content="", tool_calls=[
                    {"name": "share", "args": shares[done - 1], "id": f"n{i}{done}"}])
            return AIMessage(content=f"Ergebnis {i} [Quelle 1]")

    monkeypatch.setattr(SA, "make_llm", lambda model=None, **kw: _Worker())
    # The catalog of tools opens the store for the live filters; two workers
    # opening a fresh scratch database at once lock each other out. The
    # catalog is not what is tested here.
    monkeypatch.setattr(SA, "subagent_tools", lambda conn=None: [
        {"type": "function", "function": {"name": "search", "parameters": {}}}])

    def dispatch(reg, mem, name, args, filters, lang, config_id, run_id=None, as_if=None):
        i = _index(str(args.get("query")))
        rig.in_search(i).set()
        if i in rig.hold:
            assert rig.gate(i).wait(5), "the test never opened the gate"
        n = sources.register(reg, f"bericht-{i}.pdf", "S. 2",
                             matches=[f"fund{i}"], file_id=i, file_version=1,
                             item_type="mpa/page", item_id=100 + i,
                             locator={"page_no": 2})
        return f"[Quelle {n}] bericht-{i}.pdf S. 2: Fund {i}", 1, []

    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    yield rig
    for gate in rig.gates.values():
        gate.set()
    SC.reset()


def _start(rig: Rig, n: int, *, concurrency: int = 2) -> threading.Thread:
    profile = SA.FanoutProfile(worker_model="m",
                               worker_think=False, max_steps=None,
                               concurrency=concurrency, request_class="swarm")
    tasks = [f"Teilaufgabe #{i} prüfen" for i in range(n)]

    def run() -> None:
        rig.result = SA.run_delegate(rig.reg, rig.memory, {"tasks": tasks},
                                     None, "de", "m", emit=rig.emit,
                                     round_no=3, profile=profile)

    worker = threading.Thread(target=run, name="tools-node")
    worker.start()
    return worker


def _notes_read_by(rig: Rig, index: int) -> list[HumanMessage]:
    """The board notes worker `index` had in its conversation at its last
    model call."""
    calls = rig.seen.get(index) or []
    if not calls:
        return []
    return [m for m in calls[-1] if isinstance(m, HumanMessage)
            and "Tafel des Schwarms" in str(m.content)]


# -- a worker writes, another reads ----------------------------------------------------

def test_a_note_reaches_the_other_worker_before_its_next_call(rig):
    rig.shares[0] = [{"note": "Die Tabelle steht auf [Quelle 1].", "to": 2}]
    # Both held in their first search, so the note is written while the
    # reader is between its first call and its second — the order this test
    # is about; the pool's scheduling would otherwise pick one of two.
    rig.hold |= {0, 1}
    node = _start(rig, 2)
    assert rig.in_search(0).wait(5) and rig.in_search(1).wait(5)
    rig.gate(0).set()
    rig.until(lambda: rig.of("swarm", "note"), "the note posted")
    rig.gate(1).set()
    node.join(10)
    assert not node.is_alive()

    [note] = rig.of("swarm", "note")
    assert note["from"] == 0 and note["to"] == 1 and note["round"] == 3
    # The writer's second model call (its first was the search).
    assert note["step"] == 2
    # The text as the page reads it: the writer's number became the place.
    assert note["text"] == "Die Tabelle steht auf (bericht-0.pdf, S. 2)."
    [find] = note["finds"]
    assert find["key"] == "0:mpa/page:100" and find["file"] == "bericht-0.pdf"
    assert set(sources.ADDRESS_KEYS) <= set(find) and "no" not in find
    assert find["matches"] == ["fund0"]
    assert isinstance(note["id"], str) and note["id"]

    # The reader took it before its second call, and the stream says so.
    [read] = rig.of("subagent", "read")
    assert read["index"] == 1 and read["notes"] == [note["id"]]
    assert read["step"] == 2
    [told] = _notes_read_by(rig, 1)
    assert "Notiz von Worker 1 auf der Tafel des Schwarms (an dich)" in told.content
    assert "Die Tabelle steht auf (bericht-0.pdf, S. 2)." in told.content
    # Under the READER's number: its own find is 1, the handed one is 2.
    assert "[Quelle 2] bericht-0.pdf, S. 2" in told.content
    # The writer read nothing: its own note is not for it.
    assert _notes_read_by(rig, 0) == []
    # The handed find is not told as the reader's own.
    keys_1 = [f["key"] for ev in rig.of("subagent", "found", 1) for f in ev["finds"]]
    assert keys_1 == ["1:mpa/page:101"]
    # `share` was a step of the writer like any tool.
    assert [ev["tool"] for ev in rig.of("subagent", "progress", 0)
            if ev.get("tool")] == ["search", "share"]
    # The writer was told whom it reached.
    told_back = [m for m in rig.seen[0][-1]
                 if getattr(m, "tool_call_id", "") == "n01"]
    assert told_back and "an Worker 2" in told_back[0].content


def test_the_merge_numbers_a_handed_find_once(rig):
    """Two registries hold the same page (found by one, handed to the
    other): the parent has it once, and `numbers` names one number for it."""
    rig.shares[0] = [{"note": "Siehe [Quelle 1]."}]
    rig.hold |= {0, 1}
    node = _start(rig, 2)
    assert rig.in_search(0).wait(5) and rig.in_search(1).wait(5)
    rig.gate(0).set()
    rig.until(lambda: rig.of("swarm", "note"), "the note posted")
    rig.gate(1).set()
    node.join(10)
    assert [s["file"] for s in sources.items(rig.reg)] == [
        "bericht-0.pdf", "bericht-1.pdf"]
    [done] = rig.of("swarm", "done")
    assert done["numbers"] == {"0:mpa/page:100": 1, "1:mpa/page:101": 2}
    assert done["sources"] == 2


def test_a_note_for_one_worker_never_reaches_a_third(rig):
    rig.shares[0] = [{"note": "Nur für dich: [Quelle 1].", "to": 2}]
    rig.hold |= {0, 1, 2}
    node = _start(rig, 3, concurrency=3)
    assert rig.in_search(0).wait(5) and rig.in_search(1).wait(5) and rig.in_search(2).wait(5)
    rig.gate(0).set()
    rig.until(lambda: rig.of("swarm", "note"), "the note posted")
    rig.gate(1).set()
    rig.gate(2).set()
    node.join(10)
    assert [ev["index"] for ev in rig.of("subagent", "read")] == [1]
    assert _notes_read_by(rig, 2) == []


def test_a_note_for_all_reaches_every_other_worker(rig):
    rig.shares[0] = [{"note": "Für alle: [Quelle 1]."}]
    rig.hold |= {0, 1, 2}
    node = _start(rig, 3, concurrency=3)
    assert rig.in_search(0).wait(5) and rig.in_search(1).wait(5) and rig.in_search(2).wait(5)
    rig.gate(0).set()
    rig.until(lambda: rig.of("swarm", "note"), "the note posted")
    rig.gate(1).set()
    rig.gate(2).set()
    node.join(10)
    assert sorted(ev["index"] for ev in rig.of("subagent", "read")) == [1, 2]
    [note] = rig.of("swarm", "note")
    assert note["to"] is None
    for i in (1, 2):
        [told] = _notes_read_by(rig, i)
        assert "(an dich)" not in told.content
        assert "Notiz von Worker 1 auf der Tafel des Schwarms — Fund, steht so auf der Seite:" in told.content


def test_a_late_worker_reads_what_came_before_its_start(rig):
    """One place in the pool: worker 1 starts after worker 0 has written."""
    rig.shares[0] = [{"note": "Vorab: [Quelle 1]."}]
    node = _start(rig, 2, concurrency=1)
    node.join(10)
    [note] = rig.of("swarm", "note")
    [read] = rig.of("subagent", "read")
    assert read["index"] == 1 and read["step"] == 1
    assert read["notes"] == [note["id"]]
    # Before its first model call, after the task.
    first_call = rig.seen[1][0]
    assert isinstance(first_call[-1], HumanMessage)
    assert "Tafel des Schwarms" in first_call[-1].content


def test_every_event_comes_off_the_tools_thread(rig):
    rig.shares[0] = [{"note": "[Quelle 1] gilt."}]
    node = _start(rig, 2)
    node.join(10)
    assert rig.of("swarm", "note") and rig.emit_threads == {"tools-node"}


def test_a_single_worker_has_no_board(rig):
    node = _start(rig, 1)
    rig.until(lambda: rig.of("subagent", "progress", 0), "worker 0 started")
    swarm = SC.active_swarm(TID)
    if swarm is not None:
        assert swarm.board_open is False
    node.join(10)
    system = str(rig.seen[0][0][0].content)
    assert "TAFEL" not in system


def test_the_switch_turns_the_board_off(rig, monkeypatch):
    monkeypatch.setattr(C, "SWARM_BOARD", False)
    rig.shares[0] = [{"note": "[Quelle 1]"}]
    node = _start(rig, 2)
    node.join(10)
    # Without the tool the scripted `share` call is an unknown tool; nothing
    # goes on the board, nobody reads.
    assert rig.of("swarm", "note") == [] and rig.of("subagent", "read") == []
    assert "TAFEL" not in str(rig.seen[0][0][0].content)


def test_the_prompt_lists_the_others_and_offers_share(rig):
    node = _start(rig, 3, concurrency=3)
    node.join(10)
    system = str(rig.seen[1][0][0].content)
    assert "Du bist Worker 2 von 3" in system
    assert "1: Teilaufgabe #0 prüfen" in system and "3: Teilaufgabe #2 prüfen" in system
    assert "2: Teilaufgabe #1" not in system


# -- what share answers -----------------------------------------------------------------

def _swarm_of(n: int) -> SC.Swarm:
    return SC.Swarm(TID, 1, [f"Aufgabe {i}" for i in range(n)])


def test_share_says_why_nothing_was_written():
    swarm = _swarm_of(3)
    reg = sources.new()
    sources.register(reg, "a.pdf", "S. 1")
    assert SA._share(swarm, reg, 0, {"note": "   "}, 1, "de") == C.S("board.empty", "de")
    assert SA._share(swarm, reg, 0, {"note": "x", "to": 9}, 1, "de") == C.S(
        "board.no_such", "de", n=9)
    assert SA._share(swarm, reg, 0, {"note": "x", "to": "zwei"}, 1, "de") == C.S(
        "board.no_such", "de", n="zwei")
    assert SA._share(swarm, reg, 0, {"note": "x", "to": 1}, 1, "de") == C.S(
        "board.self", "de")
    swarm.workers[1].settle(SC.DONE)
    assert SA._share(swarm, reg, 0, {"note": "x", "to": 2}, 1, "de") == C.S(
        "board.finished", "de", n=2)
    assert swarm.drain() == [] and len(swarm.board) == 0


def test_share_cites_once_and_cuts_to_its_length(monkeypatch):
    monkeypatch.setattr(C, "SWARM_NOTE_CHARS", 40)
    swarm = _swarm_of(2)
    reg = sources.new()
    sources.register(reg, "a.pdf", "S. 1")
    sources.register(reg, "a.pdf", "S. 2")
    answer = SA._share(swarm, reg, 0, {"note": "Siehe [Quelle 1-2] und [Quelle 1] "
                                               + "x" * 100}, 4, "de")
    assert answer == C.S("board.shared", "de", to=C.S("board.all", "de"))
    [ev] = swarm.drain()
    assert ev["node"] == "swarm" and ev["status"] == "note"
    assert [f["key"] for f in ev["finds"]] == ["a.pdf|S. 1", "a.pdf|S. 2"]
    assert len(ev["text"]) <= 40 + 60      # the readable form grows a little
    [note] = swarm.board.notes()
    assert note.step == 4 and note.sender == 0 and note.to is None


def test_the_board_hands_each_reader_what_is_new_for_it():
    board = SC.Board()
    a = board.post(0, None, "an alle", [], 1)
    b = board.post(0, 2, "an drei", [], 2)
    c = board.post(3, None, "von vier", [], None)
    fresh, cursor = board.unread(1, 0)
    assert [n.id for n in fresh] == [a.id, c.id] and cursor == 3
    fresh, cursor = board.unread(2, 0)
    assert [n.id for n in fresh] == [a.id, b.id, c.id]
    # The writer reads nothing of its own; a cursor moves past what it saw.
    assert board.unread(0, 0) == ([c], 3)
    assert board.unread(1, 3) == ([], 3)
    board.mark_read(1, [a, c])
    board.mark_read(1, [a])
    assert a.read_by == [1] and b.read_by == []
    assert a.is_for(1) and not a.is_for(0) and b.is_for(2) and not b.is_for(1)
