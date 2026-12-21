"""The registry of a running research and its swarms (2026-09-25).

A research turn is one graph run, driven by one SSE stream. "Answer now" and
a course correction ABORT the stream and start a continuation on the same
thread (engine._resume_stream). A swarm's workers run for minutes inside ONE
tools node, so what the stream sees of them travels through this registry:
the workers post their events into the swarm's queue, the tools node's
thread drains it.

Since 2026-11-29 a swarm is the lead agent's alone ("The lead agent runs the
subagents"): the person switches subagents on for a question, and the lead
decides whether to delegate, in how many directions and how often. Nobody
stops, hints, redirects or answers a worker from outside, nobody adds a
direction or reviews a wave — the page only watches. What is left here:

  * **finish** the swarm — every worker ends after its current step and the
    partial results are merged; done when the stream is left ("answer now",
    a course correction, a cancelled turn);
  * **note** — a line on the swarm's BOARD (2026-09-26, `Board`): what one
    worker tells the others while they run. A worker reads what is new for
    it before its next model call; the finds a note names get numbers in
    the reader's own registry (subagents.run_subagent).

**Where the registry lives.** In this process, keyed by thread id. The routes
(`POST /api/agent/{thread}/workers/{i}`, `…/swarm`) reach it only when they
land in the process that runs the stream — which on the live deploy is the
only one there is (one replica, uvicorn without `--workers`, checked
2026-09-25). Steering through a checkpoint, the way a course correction does,
cannot work here: the swarm's state is not in a checkpoint until the tools
node returns, and that is exactly what the controls are for. A deploy that
ever runs several backend processes needs sticky routing per thread for these
routes, or they answer 404 from the wrong process.

**Runs.** Every graph run a stream drives is registered here too, by a token
carried in the run's config. When a client leaves a stream — to steer, to
answer now, or to cancel — the run is ABANDONED: its nodes stop at their next
check (agent_node hangs up on the model stream, tools_node answers the
remaining calls with a stub, a swarm finishes), and the stream is closed on a
background thread. The close used to happen on the event loop, and LangGraph's
close waits for the running node: aborting during a three-minute delegate
froze the whole backend — health probe included — for the rest of it. The
continuation that follows waits for the abandoned run to end (bounded) and
takes over what its tools node produced, so "answer now" during a swarm
answers from the swarm's partial results rather than from nothing.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Callable, Iterator

from backend.services.agentgraph import config as C

_log = logging.getLogger(__name__)

#: Worker states. `pending` = queued in the pool, not started.
PENDING, RUNNING, DONE, STOPPED, ERROR = (
    "pending", "running", "done", "stopped", "error")
FINISHED = frozenset((DONE, STOPPED, ERROR))

#: Why a worker stopped early: the swarm was finished ("answer now", a
#: course correction, an abandoned stream).
BY_FINISH = "finish"

#: The configurable key a run's token travels under (RunnableConfig).
RUN_KEY = "mpa_run"


class WorkerControl:
    """The handle of one worker: its task, its state and its last record."""

    def __init__(self, index: int, task: str):
        self.index = index
        self.task = task
        self.status = PENDING
        self._lock = threading.Lock()
        #: The terminal record, for a continuation that replays the outcome.
        self.outcome: dict | None = None

    @property
    def finished(self) -> bool:
        return self.status in FINISHED

    def settle(self, status: str) -> None:
        """Set the terminal `status`."""
        with self._lock:
            self.status = status


#: What a note on the board is (2026-10-13): a finding with its place, a
#: contradiction between two places, an open question for another worker.
#: And what it rests on: the
#: page says so (observed), or the writer concluded it (interpreted) — Kosmos
#: measured the two at 85 % and 58 % accurate, and a reader has to know which.
FINDING, CONTRADICTION, OPEN = "finding", "contradiction", "open"
NOTE_KINDS = (FINDING, CONTRADICTION, OPEN)
OBSERVED, INTERPRETED = "observed", "interpreted"
NOTE_BASES = (OBSERVED, INTERPRETED)


def note_kind(value, default: str = FINDING) -> str:
    """A kind as written, or `default` for one this board does not know."""
    word = str(value or "").strip().lower()
    return word if word in NOTE_KINDS else default


def note_basis(value) -> str | None:
    """A basis as written, or None for one this board does not know."""
    word = str(value or "").strip().lower()
    return word if word in NOTE_BASES else None


class Note:
    """One line on a swarm's board: who wrote it (a worker's index), whom
    it is for (an index, or None for every worker),
    the text as the page reads it (a worker's own [Quelle N] already turned
    into report and place), the finds it names (each as the `found` event
    carries a find: key, address, terms), what it is (`kind`) and what it
    rests on (`basis`, 2026-10-13), and who has read it."""

    __slots__ = ("id", "sender", "to", "text", "finds", "step", "read_by",
                 "kind", "basis")

    def __init__(self, ident: str, sender: int | None, to: int | None,
                 text: str, finds: list[dict], step: int | None,
                 kind: str = FINDING, basis: str | None = None):
        self.id = ident
        self.sender = sender
        self.to = to
        self.text = text
        self.finds = finds
        self.step = step
        self.kind = kind
        self.basis = basis
        self.read_by: list[int] = []

    def is_for(self, index: int) -> bool:
        return self.sender != index and (self.to is None or self.to == index)

    def event(self, round_no: int) -> dict:
        """The note as the stream tells it (`swarm`/`note`)."""
        return {"type": "phase", "node": "swarm", "status": "note",
                "round": round_no, "id": self.id, "from": self.sender,
                "to": self.to, "text": self.text,
                "finds": [dict(f) for f in self.finds], "step": self.step,
                "kind": self.kind, "basis": self.basis}


class Board:
    """The board of one swarm (2026-09-26): an append-only list of notes,
    written from the pool threads, read by every worker
    at its own pace. A worker keeps a cursor (how many notes it has looked
    at) and takes what came since and is for it; the board remembers who
    read a note, for the page."""

    def __init__(self):
        self._notes: list[Note] = []
        self._lock = threading.Lock()

    def post(self, sender: int | None, to: int | None, text: str,
             finds: list[dict], step: int | None, kind: str = FINDING,
             basis: str | None = None) -> Note:
        note = Note(uuid.uuid4().hex[:10], sender, to, text, list(finds), step,
                    kind=kind, basis=basis)
        with self._lock:
            self._notes.append(note)
        return note

    def of_kinds(self, kinds: tuple[str, ...]) -> list[Note]:
        """The notes of these kinds, in the order they were written."""
        with self._lock:
            return [n for n in self._notes if n.kind in kinds]

    def unread(self, index: int, cursor: int) -> tuple[list[Note], int]:
        """The notes after `cursor` that worker `index` has not read and that
        are for it, and the new cursor."""
        with self._lock:
            fresh = [n for n in self._notes[cursor:] if n.is_for(index)]
            return fresh, len(self._notes)

    def mark_read(self, index: int, notes: list[Note]) -> None:
        with self._lock:
            for note in notes:
                if index not in note.read_by:
                    note.read_by.append(index)

    def notes(self) -> list[Note]:
        with self._lock:
            return list(self._notes)

    def __len__(self) -> int:
        with self._lock:
            return len(self._notes)


class Swarm:
    """One fan-out: its workers, the finish flag, and the queue their events
    travel through.

    The events are produced on the pool threads and must reach the stream
    writer of the tools node, which may only be called from the node's own
    thread (LangGraph binds the writer to the node's context). So a worker
    posts, and the node's thread drains (`subagents.run_delegate`)."""

    def __init__(self, thread_id: str | None, round_no: int,
                 tasks: list[str]):
        self.thread_id = thread_id
        self.round = round_no
        self.workers = [WorkerControl(i, task) for i, task in enumerate(tasks)]
        #: The narrator telling the page where the workers are heading
        #: (agentgraph/narrator.py), if one runs.
        self.narrator = None
        self.finishing = threading.Event()
        self.finish_cause: str | None = None
        self.events: queue.Queue = queue.Queue()
        self.started = time.monotonic()
        #: The swarm's own "done" record (workers, ms, sources), once it ends.
        self.summary: dict | None = None
        #: A continuation has taken this swarm's record (take_abandoned_swarm)
        #: — after replaying it, or, where the page shows no replay (a new
        #: question), at once. A later abandon of the same run (the late
        #: disconnect hook, the old generator closed by the GC) must not put
        #: it back: the next turn would show it a second time.
        self.taken = False
        self._lock = threading.Lock()
        #: What the workers tell each other (2026-09-26).
        self.board = Board()

    @property
    def board_open(self) -> bool:
        """Whether this swarm has a board: switched on, and two or more
        workers to exchange anything."""
        if not C.SWARM_BOARD:
            return False
        return len(self.workers) >= 2

    def note(self, sender: int, to: int | None, text: str,
             finds: list[dict], step: int | None = None,
             kind: str = FINDING, basis: str | None = None) -> Note:
        """Put a note on the board and tell the stream."""
        note = self.board.post(sender, to, text, finds, step, kind=kind,
                               basis=basis)
        self.post(note.event(self.round))
        return note

    def worker(self, index: int) -> WorkerControl | None:
        if 0 <= index < len(self.workers):
            return self.workers[index]
        return None

    def should_stop(self, index: int) -> bool:
        return self.finishing.is_set()

    def post(self, ev: dict) -> None:
        """Called from any thread; the node's thread drains."""
        self.events.put(ev)

    def drain(self) -> list[dict]:
        out = []
        while True:
            try:
                out.append(self.events.get_nowait())
            except queue.Empty:
                return out

    def finish(self, cause: str = BY_FINISH) -> bool:
        """Every worker ends after its current step. True the first time."""
        with self._lock:
            if self.finishing.is_set():
                return False
            self.finish_cause = cause
            self.finishing.set()
        self.post({"type": "phase", "node": "swarm", "status": "finishing",
                   "round": self.round})
        return True

    @property
    def done(self) -> bool:
        return self.summary is not None

    def replay(self) -> list[dict]:
        """The terminal events of this swarm, for a stream that did not see
        them: the continuation after an abandoned run."""
        out = []
        for w in self.workers:
            if w.outcome is not None:
                out.append(dict(w.outcome))
        if self.summary is not None:
            out.append(dict(self.summary))
        return out


class RunHandle:
    """One graph run driven by a stream."""

    def __init__(self, thread_id: str, token: str):
        self.thread_id = thread_id
        self.token = token
        self.abandoned = threading.Event()
        self.ended = threading.Event()
        self.swarm: Swarm | None = None
        #: The last swarm this run started — kept after it ended, so a
        #: continuation can replay its outcome.
        self.last_swarm: Swarm | None = None
        #: The run's LangGraph stream (a generator), to be closed once the
        #: run is abandoned — see close_when_idle.
        self.stream = None
        self.closer_started = False


_LOCK = threading.Lock()
_RUNS: dict[str, RunHandle] = {}                  # token -> run
_BY_THREAD: dict[str, list[RunHandle]] = {}       # thread id -> live runs
#: thread id -> (monotonic time, swarm) of a swarm whose stream went away
#: while it ran — taken once by the next continuation, which replays its
#: outcome when it carries on the same research ("answer now", a course
#: correction), never into a new question (engine._settle).
_ABANDONED: dict[str, tuple[float, "Swarm"]] = {}
#: How long such a record waits for a continuation that may never come.
ABANDONED_KEEP_S = 900.0


# -- runs --------------------------------------------------------------------

def start_run(thread_id: str) -> RunHandle:
    """Register a run the moment its stream starts."""
    run = RunHandle(thread_id, uuid.uuid4().hex)
    with _LOCK:
        _RUNS[run.token] = run
        _BY_THREAD.setdefault(thread_id, []).append(run)
    return run


def end_run(run: RunHandle) -> None:
    """The run is over — normally, or its stream was closed. Idempotent."""
    with _LOCK:
        _RUNS.pop(run.token, None)
        live = _BY_THREAD.get(run.thread_id) or []
        if run in live:
            live.remove(run)
        if not live:
            _BY_THREAD.pop(run.thread_id, None)
    run.ended.set()


def live_runs(thread_id: str) -> list[RunHandle]:
    with _LOCK:
        return list(_BY_THREAD.get(thread_id) or [])


def abandon(run: RunHandle, cause: str = "abandoned") -> None:
    """The run's stream is gone: every node stops at its next check, and a
    running swarm finishes with what it has — and is remembered, so the
    continuation can show how it ended.

    Called more than once for the same run as a rule: by the continuation
    (`abandon_thread`), by the SSE layer's disconnect hook (`let_go`) and by
    the old generator's close. The last two often come AFTER the
    continuation took the record — while the workers still end their current
    step — so a swarm a continuation has taken is never remembered again."""
    run.abandoned.set()
    swarm = run.swarm
    if swarm is not None:
        swarm.finish(cause)
        now = time.monotonic()
        with _LOCK:
            _prune(now)
            if not swarm.taken:
                _ABANDONED[run.thread_id] = (now, swarm)


def _prune(now: float) -> None:
    """Drop the records no continuation came for. Holds _LOCK."""
    for tid in [t for t, (at, _) in _ABANDONED.items()
                if now - at > ABANDONED_KEEP_S]:
        del _ABANDONED[tid]


def peek_abandoned_swarm(thread_id: str) -> Swarm | None:
    """The swarm this thread's last stream left running, WITHOUT taking it —
    for a continuation that replays it and only then takes it.

    Taken before the replay, the record was gone for good when the page
    aborted that continuation while it still waited for the swarm (a second
    course correction typed during the wait): the next continuation found
    nothing to replay, and the page showed a swarm that had merged as
    "interrupted"."""
    now = time.monotonic()
    with _LOCK:
        _prune(now)
        entry = _ABANDONED.get(thread_id)
    return entry[1] if entry is not None else None


def take_abandoned_swarm(thread_id: str, swarm: Swarm | None = None
                         ) -> Swarm | None:
    """The swarm this thread's last stream left running — once, and only
    within ABANDONED_KEEP_S of its abandonment. Taking it marks it, so the
    same swarm is never handed to a second continuation. With `swarm`, it is
    that swarm which is taken (after its replay): marked, and dropped from
    the record unless a newer swarm has taken its place there."""
    now = time.monotonic()
    with _LOCK:
        if swarm is not None:
            swarm.taken = True
            entry = _ABANDONED.get(thread_id)
            if entry is not None and entry[1] is swarm:
                del _ABANDONED[thread_id]
            _prune(now)
            return swarm
        entry = _ABANDONED.pop(thread_id, None)
        if entry is None:
            return None
        at, swarm = entry
        swarm.taken = True
        _prune(now)
    if now - at > ABANDONED_KEEP_S:
        return None
    return swarm


# -- course corrections on their way -------------------------------------------
#
# A course correction reaches the thread only when its continuation's graph
# run takes the input — after `engine._settle` has ended what still ran,
# which can take as long as the slowest worker's step. A page that aborts
# that continuation meanwhile (a second correction, "answer now") used to
# lose the first one without a trace: its text was nowhere but in the
# aborted generator, and both rows stayed in the timeline. So a correction is
# HELD here from the moment it arrives, under an id its trace entry carries;
# the next continuation of the thread sends every held one the thread's
# trace does not show, and forgets the ones it does.

#: thread id -> [(monotonic time, id, text)]
_HELD: dict[str, list[tuple[float, str, str]]] = {}


def hold_interjection(thread_id: str, text: str) -> str:
    """Hold a course correction until the thread shows it; returns its id."""
    ident = uuid.uuid4().hex[:12]
    now = time.monotonic()
    with _LOCK:
        _prune_held(now)
        _HELD.setdefault(thread_id, []).append((now, ident, text))
    return ident


def held_interjections(thread_id: str) -> list[tuple[str, str]]:
    """The corrections held for this thread, oldest first: (id, text)."""
    with _LOCK:
        _prune_held(time.monotonic())
        return [(ident, text) for _, ident, text in _HELD.get(thread_id) or []]


def forget_interjections(thread_id: str, idents=None) -> None:
    """Drop these held corrections (all of the thread's without `idents`)."""
    with _LOCK:
        if idents is None:
            _HELD.pop(thread_id, None)
            return
        drop = set(idents)
        kept = [e for e in _HELD.get(thread_id) or [] if e[1] not in drop]
        if kept:
            _HELD[thread_id] = kept
        else:
            _HELD.pop(thread_id, None)


def _prune_held(now: float) -> None:
    """Held corrections no continuation came for. Holds _LOCK."""
    for tid in list(_HELD):
        kept = [e for e in _HELD[tid] if now - e[0] <= ABANDONED_KEEP_S]
        if kept:
            _HELD[tid] = kept
        else:
            del _HELD[tid]


def abandon_thread(thread_id: str, cause: str = "abandoned") -> list[RunHandle]:
    """Abandon every live run of a thread — what a continuation does first,
    because the stream it replaces may not have noticed its client left."""
    runs = live_runs(thread_id)
    for run in runs:
        abandon(run, cause)
    return runs


#: How often the closer tries again while the stream is busy in its
#: consumer's thread.
CLOSE_POLL_S = 0.2


def close_when_idle(run: RunHandle) -> None:
    """Close an abandoned run's graph stream, off the caller's thread, as soon
    as nobody is inside it. Once per run.

    Two things make this necessary. Closing a LangGraph stream waits for the
    node that is running, and Starlette drops a disconnected stream on the
    event loop — so the wait froze the backend for as long as the node took.
    And Starlette does not reliably close it at all: a response task
    cancelled while its thread waits in `next()` leaves the generator
    suspended until garbage collection, and the run neither ends nor lets go
    of its thread. So the close is tried here, again and again while the
    generator is executing in its consumer's `next()` (Python refuses the
    close then), until it succeeds or the run ends on its own."""
    with _LOCK:
        if run.closer_started:
            return
        run.closer_started = True

    def _close() -> None:
        try:
            while not run.ended.is_set():
                stream = run.stream
                if stream is None:
                    return
                try:
                    stream.close()
                except ValueError:          # executing in its consumer's thread
                    time.sleep(CLOSE_POLL_S)
                    continue
                except Exception:   # noqa: BLE001 -- a close must never raise into a log storm
                    _log.warning("closing an abandoned graph run failed",
                                 exc_info=True)
                return
        finally:
            end_run(run)

    try:
        threading.Thread(target=_close, name=f"close-run-{run.thread_id}",
                         daemon=True).start()
    except RuntimeError:
        # Interpreter shutdown: no new threads, and nobody left to wait for.
        pass


def let_go(token: str, cause: str = "disconnected") -> bool:
    """The client of this run's stream has gone: abandon the run and close
    it as soon as it can be. Keyed by the run's own token, never by the
    thread — a continuation may already run on the same thread, and it must
    not be caught by the stream it replaced. False when the run is over."""
    with _LOCK:
        run = _RUNS.get(token)
    if run is None or run.ended.is_set():
        return False
    _log.info("thread %s: the client left the stream — letting the run go",
              run.thread_id)
    abandon(run, cause)
    close_when_idle(run)
    return True


def close_in_background(run: RunHandle, stream) -> None:
    """Close a run's graph stream off the caller's thread (the stream's
    consumer left — see close_when_idle)."""
    run.stream = stream
    close_when_idle(run)


def current_token() -> str | None:
    """The token of the graph run the calling node belongs to, or None
    outside a graph run (a node called directly, a test)."""
    try:
        from langgraph.config import get_config
        return (get_config().get("configurable") or {}).get(RUN_KEY)
    except Exception:   # noqa: BLE001 -- not inside a runnable context
        return None


def current_thread_id() -> str | None:
    try:
        from langgraph.config import get_config
        return (get_config().get("configurable") or {}).get("thread_id")
    except Exception:   # noqa: BLE001
        return None


def current_run() -> RunHandle | None:
    token = current_token()
    if not token:
        return None
    with _LOCK:
        return _RUNS.get(token)


def abandoned() -> bool:
    """Whether the run the calling node belongs to was abandoned."""
    run = current_run()
    return bool(run and run.abandoned.is_set())


# -- swarms --------------------------------------------------------------------

@contextmanager
def running(swarm: Swarm) -> Iterator[Swarm]:
    """Make a swarm reachable for the routes while it runs.

    Attached to the run of the calling tools node; a swarm outside a graph
    run (a direct call, a test) runs uncontrolled, as before. A swarm started
    in a run that is already abandoned is finished at once."""
    run = current_run()
    if run is not None:
        run.swarm = swarm
        run.last_swarm = swarm
        if run.abandoned.is_set():
            swarm.finish("abandoned")
    try:
        yield swarm
    finally:
        if run is not None and run.swarm is swarm:
            run.swarm = None


def active_swarm(thread_id: str) -> Swarm | None:
    """The swarm running right now on this thread, if any."""
    for run in reversed(live_runs(thread_id)):
        swarm = run.swarm
        if swarm is not None and not swarm.done:
            return swarm
    return None


# -- the backend-wide cap on live swarms ---------------------------------------

_SLOTS = threading.Condition()
_ACTIVE = 0


def active_swarms() -> int:
    with _SLOTS:
        return _ACTIVE


def acquire_slot(cancelled: Callable[[], bool],
                 on_wait: Callable[[int, int], None] | None = None,
                 poll_s: float = 0.5) -> bool:
    """Take one of the SWARM_MAX_ACTIVE places. Blocks while all are taken,
    telling `on_wait(active, cap)` once; False when `cancelled()` turns true
    while waiting (the swarm was finished before it started)."""
    global _ACTIVE
    told = False
    while True:
        with _SLOTS:
            cap = max(1, int(C.SWARM_MAX_ACTIVE))
            if _ACTIVE < cap:
                _ACTIVE += 1
                return True
            active = _ACTIVE
            if cancelled():
                return False
            if told:
                _SLOTS.wait(poll_s)
                continue
        told = True
        if on_wait is not None:
            on_wait(active, cap)


def release_slot() -> None:
    global _ACTIVE
    with _SLOTS:
        _ACTIVE = max(0, _ACTIVE - 1)
        _SLOTS.notify_all()


def reset() -> None:
    """Forget every run and swarm — for tests."""
    global _ACTIVE
    with _LOCK:
        _RUNS.clear()
        _BY_THREAD.clear()
        _ABANDONED.clear()
        _HELD.clear()
    with _SLOTS:
        _ACTIVE = 0
        _SLOTS.notify_all()
