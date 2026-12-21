"""Where the workers of a swarm are heading, told by a small model (2026-09-25).

A swarm is up to nine agents working at once, and the rows it had said WHAT
each of them called — a search with its query, a page — but not where the
worker was going with it, nor whether it was getting anywhere. The person
watching had to read six tool calls a second to know which way the research
was running, and that is exactly the moment somebody decides to stop a worker
or send it elsewhere. So a small model reads each worker's newest steps and
says it in one line:

    RICHTUNG: Kerbschlagarbeit bei MAG-Schweißen | STAND: 8 Quellen, Tabelle 4 in 945122 nennt 146 J

and, every SWARM_NARRATOR_OVERVIEW_S seconds while something changed, where
the swarm as a whole stands (`LAGE: …`).

**Built like the research's own progress line** (progress.py), for the same
reasons, measured there: the line is ASKED for in a short call of its own, the
start of the answer is PREFILLED so the model cannot misspell the marker or
introduce itself, and the answer ends at the first line break (`stop`) —
qwen3:8b asked for one line writes on after it, 60 tokens where 25 were the
answer.

**An aside, and treated like one.** The narrator runs on one thread of its own
per swarm. A worker hands it its step and goes on — it never waits for a
sentence about itself — and the thread tells one worker at a time, the one
told longest ago first, so a fast worker cannot starve a slow one and at most
one call per swarm is ever in flight. Every failure in it is swallowed; after
MAX_FAILURES in a row it stops asking, because a model that is not there does
not become there by being asked sixty times in a swarm. A swarm never ends, or
waits, because its narrator fell over.

**Which model.** MPA_SWARM_NARRATOR_MODEL, qwen3:8b by default: half a second
per line on the Ollama pod (measured 2026-09-25, 342 prompt tokens), which
sits on the second card — the one a swarm on the vLLM engine leaves idle. A
model outside the house is never taken (the workers read confidential
reports, and so does this). Empty switches the narrator off.

**Transparent.** Every line carries the model that wrote it and how long it
took, and the page shows both: a summary is a model's reading, not the
worker's own words, and it has to say so.

The events travel like every other swarm event: posted into the swarm's queue
from this thread, drained by the tools node's own thread (subagents.run_delegate).
"""
from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, field

from backend.data.usage import record as usage
from backend.i18n import t
from backend.services.agentgraph import research_prompts

_log = logging.getLogger(__name__)

#: The start of each answer, handed to the model (see the module doc).
WORKER_PREFILL = "RICHTUNG: "
OVERVIEW_PREFILL = "LAGE: "
#: One line, and nothing after it.
STOP = ["\n"]

#: Budgets. A worker line is ~25 tokens, an overview two sentences.
WORKER_TOKENS = 72
OVERVIEW_TOKENS = 140

#: The first call may have to load the model; the rest are asides.
FIRST_TIMEOUT_S = 90
TIMEOUT_S = 20

#: What a digest carries of one worker: its newest moves, the head of each
#: result — enough to say where it is heading and whether it found anything.
MOVES = 3
RESULT_CHARS = 280
ARGS_CHARS = 160

#: What a line may be, whatever the model wrote.
DIRECTION_CHARS = 90
TEXT_CHARS = 260
OVERVIEW_CHARS = 420

#: How long the thread sleeps when nothing is left to tell.
IDLE_S = 0.25

#: Consecutive failures after which the narrator stops asking.
MAX_FAILURES = 3

#: Worker states as the digest names them (keys of agent.swarm.narrate.state_*).
RUNNING, DONE, STOPPED, ERROR = "running", "done", "stopped", "error"

_TAGS = re.compile(r"</?think>", re.IGNORECASE)
#: Source numbers the small model writes although it is told not to — "(Quelle
#: 10)", "[Quelle 1]", "(Quellen 1 und 2)". They are the WORKER's own numbers,
#: renumbered when the swarm merges, so on the page they would point at the
#: wrong find (measured 2026-09-25: one line in seven carried one).
_SOURCE_REFS = re.compile(
    r"\s*[\(\[]\s*quellen?\s*\d+(?:\s*(?:,|und|and|–|-)\s*\d+)*\s*[\)\]]",
    re.IGNORECASE)
_WORKER_LINE = re.compile(
    r"richtung\s*:\s*(?P<dir>[^|\n]*?)\s*(?:\|\s*(?:stand|jetzt|status|now)\s*:\s*"
    r"(?P<text>[^\n]*))?\s*$", re.IGNORECASE | re.MULTILINE)
_OVERVIEW_LINE = re.compile(r"lage\s*:\s*(?P<text>[^\n]*)", re.IGNORECASE)


def _clean(value: str, limit: int) -> str:
    """One field as the page shows it: no tags, no brackets the prompt put
    around its slots, no quotes, no closing full stop run on, capped."""
    value = _SOURCE_REFS.sub("", _TAGS.sub("", value or ""))
    value = value.strip().strip('"').strip("'").strip()
    if value.startswith("<") and value.endswith(">"):
        value = value[1:-1].strip()
    value = " ".join(value.split())
    if len(value) > limit:
        value = value[:limit - 1].rstrip() + "…"
    return value


def _first_line(text: str) -> str:
    """The answer's first non-empty line. Only that one: a model that wrote
    on past its line (qwen3:8b, before the stop string) repeats the start of
    the format further down, and a search over the whole answer found that
    stub instead of the line."""
    for line in _TAGS.sub("", text or "").splitlines():
        if line.strip():
            return line
    return ""


def parse_worker(text: str) -> dict | None:
    """`{direction, text}` from a worker line — the line as written first,
    the prefill glued on second (a service that ignored the prefill answers
    with the full line, and gluing the prefix onto THAT would read `RICHTUNG:
    RICHTUNG`). None when there is no direction in it."""
    line = _first_line(text)
    for candidate in (line, WORKER_PREFILL + line):
        hit = _WORKER_LINE.search(candidate)
        if hit:
            direction = _clean(hit.group("dir"), DIRECTION_CHARS)
            if direction:
                return {"direction": direction,
                        "text": _clean(hit.group("text") or "", TEXT_CHARS)}
    return None


def parse_overview(text: str) -> str:
    """The overview sentence(s), or "" when there is none."""
    line = _first_line(text)
    for candidate in (line, OVERVIEW_PREFILL + line):
        hit = _OVERVIEW_LINE.search(candidate)
        if hit:
            return _clean(hit.group("text"), OVERVIEW_CHARS)
    return ""


@dataclass
class _Worker:
    """What the narrator knows of one worker."""
    task: str
    moves: list[tuple[str, str, str]] = field(default_factory=list)
    steps: int = 0
    sources: int = 0
    status: str = RUNNING
    #: A step (or a settlement) the page has not been told about yet.
    dirty: bool = False
    told_at: float = 0.0
    line: dict | None = None


class Narrator:
    """The narrator of one swarm. Fed by the workers (any thread, cheap),
    told by its own thread, into `post` (the swarm's queue)."""

    def __init__(self, post, lang: str, model: str, round_no: int,
                 tasks: list[str], question: str = "",
                 group: int | None = None):
        self.post = post
        self.lang = lang
        self.group = group
        self.model = model
        self.round = round_no
        self.question = (question or "").strip()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._closed = threading.Event()
        self._workers: dict[int, _Worker] = {
            i: _Worker(task=str(task)) for i, task in enumerate(tasks)}
        #: Worker lines told since the last overview, and when that was — the
        #: start counts as one, so the first overview comes a full
        #: SWARM_NARRATOR_OVERVIEW_S in, when there is something to sum up.
        self._fresh = 0
        self._overview_at = time.monotonic()
        self._calls = 0
        self._failures = 0
        self._thread: threading.Thread | None = None

    # -- fed by the workers ------------------------------------------------

    def _worker(self, index: int) -> _Worker:
        """Holds _lock."""
        worker = self._workers.get(index)
        if worker is None:
            worker = self._workers[index] = _Worker(task="")
        return worker

    def stepped(self, index: int, tool: str, args: dict, result: str,
                sources: int, steps: int) -> None:
        """A worker's tool call came back."""
        args_text = ", ".join(f"{k}={v}" for k, v in (args or {}).items())
        head = " ".join(str(result or "").split())[:RESULT_CHARS]
        with self._lock:
            worker = self._worker(index)
            worker.moves.append((tool or "?", args_text[:ARGS_CHARS], head))
            del worker.moves[:-MOVES]
            worker.sources, worker.steps = int(sources), int(steps)
            worker.dirty = True
        self._wake.set()

    def settled(self, index: int, status: str, steps: int | None = None,
                sources: int | None = None) -> None:
        """The worker ended. Told once more when it has anything the last
        line did not say — "fertig: …" is where it got to."""
        with self._lock:
            worker = self._worker(index)
            worker.status = status
            if steps is not None:
                worker.steps = int(steps)
            if sources is not None:
                worker.sources = int(sources)
            worker.dirty = bool(worker.moves)
        self._wake.set()

    # -- the thread ----------------------------------------------------------

    def start(self) -> "Narrator":
        # In the scope of the turn that started it (a comparison's narration
        # is the comparison's, `usage.carried`).
        self._thread = threading.Thread(target=usage.carried(self._run),
                                        name="swarm-narrator", daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        """Stop after the call in flight. Whatever it says after this lands in
        a queue nobody drains any more, which is where it belongs."""
        self._closed.set()
        self._wake.set()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    def _run(self) -> None:
        try:
            while not self._closed.is_set():
                picked = self._next_worker()
                if picked is not None:
                    self._tell_worker(*picked)
                    continue
                if self._overview_due():
                    self._tell_overview()
                    continue
                self._wake.wait(IDLE_S)
                self._wake.clear()
        except Exception:   # noqa: BLE001 -- the narrator may never take a swarm down
            _log.warning("swarm narrator stopped", exc_info=True)

    def _next_worker(self) -> tuple[int, _Worker] | None:
        """The worker with an untold step that was told longest ago — a
        snapshot, taken under the lock, so the call runs without it."""
        with self._lock:
            waiting = [(w.told_at, i) for i, w in self._workers.items() if w.dirty]
            if not waiting:
                return None
            _, index = min(waiting)
            worker = self._workers[index]
            worker.dirty = False
            worker.told_at = time.monotonic()
            snap = _Worker(task=worker.task, moves=list(worker.moves),
                           steps=worker.steps, sources=worker.sources,
                           status=worker.status)
        return index, snap

    def _overview_due(self) -> bool:
        from backend.services.agentgraph import config as C

        with self._lock:
            if self._fresh == 0:
                return False
            return time.monotonic() - self._overview_at >= float(
                C.SWARM_NARRATOR_OVERVIEW_S)

    def _ask(self, system: str, user: str, prefill: str,
             tokens: int) -> tuple[str, int] | None:
        """One aside to the narrator model: (answer, ms), or None."""
        from backend.services import llm

        timeout = FIRST_TIMEOUT_S if self._calls == 0 else TIMEOUT_S
        self._calls += 1
        started = time.monotonic()
        try:
            # As the workers' own class: on a compat engine a narration must
            # not overtake the lead's rounds (Ollama has no priority at all).
            with llm.request_class("swarm"), \
                    usage.spending(usage.NARRATOR, self.group):
                message = llm.chat_raw(
                    [{"role": "system", "content": system},
                     {"role": "user", "content": user},
                     {"role": "assistant", "content": prefill}],
                    model=self.model, max_tokens=tokens, think=False,
                    timeout=timeout, lang=self.lang, stop=STOP)
        except Exception:   # noqa: BLE001 -- an aside may not cost the swarm
            self._failures += 1
            _log.warning("swarm narrator: %s did not answer (%d in a row)",
                         self.model, self._failures, exc_info=True)
            if self._failures >= MAX_FAILURES:
                _log.warning("swarm narrator: %s failed %d times — this swarm"
                             " goes on untold", self.model, self._failures)
                self._closed.set()
            return None
        self._failures = 0
        return (str(message.get("content") or ""),
                int((time.monotonic() - started) * 1000))

    def _state_word(self, status: str) -> str:
        return t(f"agent.swarm.narrate.state_{status}", self.lang)

    def worker_digest(self, index: int, worker: _Worker) -> str:
        lines = [t("agent.swarm.narrate.task", self.lang, n=index + 1,
                   task=" ".join(worker.task.split()))]
        lines.append(t("agent.swarm.narrate.state", self.lang,
                       state=self._state_word(worker.status),
                       steps=worker.steps, sources=worker.sources))
        if worker.moves:
            lines.append(t("agent.swarm.narrate.moves", self.lang))
        for tool, args, head in worker.moves:
            lines.append(t("agent.swarm.narrate.move", self.lang, tool=tool,
                           args=args, result=head))
        return "\n".join(lines)

    def _tell_worker(self, index: int, worker: _Worker) -> None:
        answer = self._ask(research_prompts.text(
                               "agent.swarm.narrate_worker_prompt", self.lang,
                               self.group),
                           self.worker_digest(index, worker), WORKER_PREFILL,
                           WORKER_TOKENS)
        if answer is None:
            return
        text, ms = answer
        said = parse_worker(text)
        if said is None:
            _log.info("swarm narrator: no line for worker %d in %r", index,
                      text[:120])
            return
        with self._lock:
            self._workers[index].line = said
            self._fresh += 1
        self.post({"type": "phase", "node": "subagent", "status": "narration",
                   "round": self.round, "index": index, **said,
                   "model": self.model, "ms": ms})

    def overview_digest(self) -> str:
        with self._lock:
            workers = sorted(self._workers.items())
            rows = [(i, w.status, w.steps, w.sources, w.task,
                     dict(w.line) if w.line else None)
                    for i, w in workers]
        lines = []
        if self.question:
            lines.append(t("agent.swarm.narrate.question", self.lang,
                           question=" ".join(self.question.split())[:600]))
        lines.append(t("agent.swarm.narrate.workers", self.lang))
        for i, status, steps, sources, task, line in rows:
            said = (f"{line['direction']} — {line['text']}".rstrip(" —")
                    if line else " ".join(task.split())[:200])
            lines.append(t("agent.swarm.narrate.worker_row", self.lang,
                           n=i + 1, state=self._state_word(status),
                           steps=steps, sources=sources, said=said))
        return "\n".join(lines)

    def _tell_overview(self) -> None:
        with self._lock:
            self._fresh = 0
            self._overview_at = time.monotonic()
        answer = self._ask(research_prompts.text(
                               "agent.swarm.narrate_overview_prompt", self.lang,
                               self.group),
                           self.overview_digest(), OVERVIEW_PREFILL,
                           OVERVIEW_TOKENS)
        if answer is None:
            return
        text, ms = answer
        said = parse_overview(text)
        if not said:
            return
        self.post({"type": "phase", "node": "swarm", "status": "narration",
                   "round": self.round, "text": said, "model": self.model,
                   "ms": ms})


def narrator_model() -> str | None:
    """The model the narrator runs on, or None when it is off — switched off
    (empty), or named outside the house."""
    from backend.services.agentgraph import config as C
    from backend.services.llm import is_external

    model = (C.SWARM_NARRATOR_MODEL or "").strip()
    if not model:
        return None
    if is_external(model):
        _log.warning("swarm narrator %s is a model outside the house — the"
                     " swarm runs untold", model)
        return None
    return model


def for_swarm(post, lang: str, round_no: int, tasks: list[str],
              request_class: str, question: str = "",
              group: int | None = None) -> Narrator | None:
    """A started narrator for a swarm somebody is watching, or None: nobody
    watches an eval's fan-out or a batch, and there is no narrator model."""
    if request_class not in ("interactive", "swarm"):
        return None
    model = narrator_model()
    if model is None:
        return None
    return Narrator(post, lang, model, round_no, tasks, question,
                    group).start()
