"""In-process document-analysis worker — now a scheduler over the pipeline graph.

Three daemon threads, started by the host at process start:

  Index thread — discovery, and nothing else: the /api/import upload only stores
                a blob, so this thread finds stored blobs that no `files` row
                claims and puts them in the tree (one project holding that one
                file). It does not OPEN them. It used to open every PDF and
                write its pages, which made the engine the producer of the
                corpus's own subdivisions on a path no plugin could take. A file is divided by
                whoever claims its kind, through the graph, and so is
                everything that can be READ OUT OF it (attr.regex, attr.lookup,
                store.attributes).
  Reconcile thread — asks the opposite question to the index thread: not what
                has arrived, but whether what the corpus already holds is still
                what it was. It polls each file's storage provider for a
                content-derived revision and, when one has moved, begins a new
                generation of that file — which DROPS the derived data of the
                previous one (mpa_corpus.reconcile, mpa_corpus.retention).
                Paced, switchable on its own (EngineConfig.reconcile_enabled),
                and constitutionally unable to adopt a file it has never seen
                before.
  Pipeline thread — drains the graph. It replaces the former fixed OCR and
                VLM/metadata threads, whose order was hard-coded (metadata, then
                figures, then vectors). What runs now is whatever the scheduler
                picks, see below. Two brakes act on it: a pipeline of its own
                (`pipelines.paused`), and one global switch that holds every
                step SPENDING A MODEL (`models_paused`) so the GPU can be handed
                to the live chat. The second is expressed as a property of the
                kind — `NodeType.model_param` — and not as a list of names;
                there used to be a second switch beside it for the OCR step
                alone, which is the shape this file is meant not to have.
                And it gives way to a demand (`giving_way`): while a person
                waits on a computation for one thing, no slice starts and a
                running one takes no further item.

**Why a scheduler and not a graph walk.** Walking one item through the whole
graph would switch models per item. On a shared GPU that is not merely slow: a
runner load costs up to MPA_LLM_KALTSTART_BUDGET (300 s), the orchestrator can
REFUSE a start when the A100 is occupied, and a 262k-context runner does not fit
beside a second model at all. With four model nodes per
figure and thousands of figures, per-item switching is not a slow design, it is an
impossible one.

So the scheduler picks a STEP, not an item, and drains it in a slice:

    score = pending * (model loaded ? 4 : 1) * (primary pipeline ? 2 : 1) * priority

A step whose model is already resident wins against a bigger backlog on a cold
model; the primary pipeline is preferred so the live state stays current while a
second pipeline fills in behind it; and `min_batch` keeps a step out of the
running until it has enough work to be worth a cold start — otherwise a
300-second load gets paid for three items. A manual request bypasses that.

**Failure sorts before the score**, at both levels, and it is one rule said
twice: what keeps failing goes to the BACK of the list, never out of it.
A step whose slices throw is held (`STEP_BACKOFF_S`) and afterwards ranks
behind every healthy step (`_failure_streak`) — the score is the backlog, so
without that the step with the biggest pile of work it cannot do outranks
everyone who could do theirs, takes the slot the moment its hold lapses and
burns it, for ever. One level down `work.next_items` does the same to an ITEM
that has stumbled. Neither is a punishment: at the back the thing is offered
again as soon as nothing healthy is waiting, which is when a wasted slice costs
nobody anything, and an operator who fixes the model does not have to restart
the process to get it picked up.

Work is DERIVED, never queued (mpa_corpus.work): open is what has
no result row for the step. Idempotent, resumable, and a crash costs at most the
slice in flight.

Enabled by env MPA_ANALYSIS_WORKER (default 1); set 0 to run the analysis
elsewhere or in tests. Status is read by /api/admin/analysis-status.

Tracing: each slice is its own trace — the threads have no calling request, so a
span without an active parent legitimately opens a root.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Iterator

from mpa_corpus import blob_refs, runtime, tracing

_log = logging.getLogger("mpa_corpus.scheduler")

def _enabled() -> bool:
    """May this process schedule? Exactly one in a deployment may — open work is
    derived from the index, and the lease that keeps two slices off the same
    files lives in this process's memory (`backlog.claim`), so a second
    scheduler would hand the same page to a second model (mpa_corpus.config)."""
    return runtime.config().scheduler_enabled

# Poll cadences (seconds).
POLL_PAUSED = 5        # paused: re-check the toggle promptly
POLL_IDLE = 15         # nothing to do: re-scan
POLL_ERROR = 60        # after a failure (likely the LLM is down): back off
POLL_INDEX_IDLE = 20   # no un-indexed blobs: re-scan the BlobStore listing

#: How long a step that threw is held before it is offered again — by how many
#: times in a row it has thrown. The first entry is POLL_ERROR, so a service
#: that is merely restarting recovers exactly as promptly as it always did.
#:
#: The rest is for the case that is NOT restarting. A slice raises when three
#: items fail before any has succeeded (`runner.Guard.failed`), and it raises
#: deliberately: nothing is charged, because a GPU coming back up must not mark
#: a corpus of good items failed. But nothing charged also means
#: `max_attempts` never bites and no step result is written, so a PERMANENT
#: condition — a model this deployment does not serve, a parser URL that was
#: never configured — read as a transient one for ever. Sixty seconds apart,
#: rendering the same pages into the same 404, with the runs page showing
#: `0 done, N pending` and no reason at all.
STEP_BACKOFF_S = (POLL_ERROR, 300, 900, 1800)

#: How long a stumble keeps a step BEHIND the healthy ones (`_failure_streak`).
#: The hold above says when a step may be offered again; this says for how long
#: it is offered last, and the two are not the same clock.
#:
#: Without it the ranking deadlocks, and it did so on the deployed instance for
#: four and a half hours: one slice of `pdf:transcribe` threw while the backend
#: was rolling — the plugin fetched its file through a service that still
#: pointed at the terminating pod — and that put the step behind a healthy
#: `vision.describe` with ten thousand crops to get through. The streak is only
#: cleared by a slice of its OWN that gets through, the step never got a slot to
#: have one on, and eleven thousand pages waited on a failure that was over
#: before it was recorded. "Offered again as soon as nothing healthy is waiting"
#: is the right rule and reads as never on a corpus this size.
#:
#: A streak is an OBSERVATION, so it goes stale. Past this the step ranks by its
#: backlog again and gets one slice; if the condition is still there it is
#: charged at once and drops back, with the streak — which is kept, not reset —
#: buying the longer wait. The cost of being wrong is one slice per half hour,
#: which is the band the last backoff step already accepts.
STREAK_STALE_S = STEP_BACKOFF_S[-1]

#: The ladder for a throw that was the ENVIRONMENT's — a plugin that could not
#: be reached, a host that was restarting (`_is_the_steps_fault`). It climbs,
#: for the reason the long one does — a condition that does not clear must not
#: burn a slice a minute — and it stops at five minutes, because the ceiling is
#: the thing the two cases disagree about.
#:
#: What a step's own ladder is buying at half an hour is not asking a model a
#: question that has already been answered wrongly ten times. Retrying an
#: unreachable plugin buys nothing of the sort: it costs one refused TCP
#: connection, and the price of the long wait is paid AFTER the condition
#: clears — the plugin comes back and the branch behind it stays down for the
#: rest of the half hour it was already holding.
#:
#: Measured on 2026-09-08: the pdf-plugin flapped out of its Service under
#: load, three steps reached 1800s within the hour and stayed there, and every
#: recovery cost half an hour of an idle machine.
ENV_BACKOFF_S = (POLL_ERROR, 120, 300)

#: A step that is WAITING — offered work whose input is not published yet
#: (`runner.NotReady`) — is not failing at all, so its wait does not grow. Long
#: enough that a whole corpus of not-yet-ready reports cannot spin the worker,
#: short enough that the step starts the moment its input arrives.
WAIT_HOLD_S = POLL_ERROR


def _backoff_for(streak: int) -> int:
    return STEP_BACKOFF_S[min(streak, len(STEP_BACKOFF_S)) - 1]


def _env_backoff_for(streak: int) -> int:
    return ENV_BACKOFF_S[min(streak, len(ENV_BACKOFF_S)) - 1]

# Bonus factors of the scheduler score.
W_MODEL_LOADED = 4.0
W_PRIMARY = 2.0
CONTRIBUTED_MODEL_BATCH = 4

#: Where the planner stops counting a backlog. It counts every node of every
#: run before it dispatches anything, and a pending count only ranks: two
#: steps with more than this owed rank by their other weights. The exact
#: numbers on the pages come from the display counter, not from here.
PLAN_COUNT_CAP = 10_000

_stop = threading.Event()
_background_pause = threading.Event()


def set_background_paused(value: bool) -> None:
    if value:
        _background_pause.set()
    else:
        _background_pause.clear()


def background_paused() -> bool:
    return _background_pause.is_set()


#: Demands being served right now (`demand.serve`), and the lock that guards
#: the count. A demand has a person waiting on the other end; the background
#: has nobody, so while one runs the background gives way.
_giving_way = 0
_giving_way_lock = threading.Lock()
#: How many demands have begun since the process started. A slice notes it
#: when it starts (`_run_slice`), so one that delivered nothing can tell, when
#: it is collected, whether a demand held it — the demand may be over by then.
_demands_begun = 0


@contextmanager
def giving_way() -> Iterator[None]:
    """Hold the background for the block: no slice starts, and a running one
    takes no further item (`parallel.compute` stops feeding its pool).

    What is already at a model finishes. vLLM does not preempt a running
    request, so this is the only way a demand gets the engine's slots ahead of
    a backlog of thousands — stop sending more, and the demand's calls, sent
    at a better priority, are the next ones served. Nothing is lost: a slice
    cut short leaves its untouched items open, and they come back when the
    last demand is through (`wake`)."""
    global _giving_way, _demands_begun
    with _giving_way_lock:
        _giving_way += 1
        _demands_begun += 1
    try:
        yield
    finally:
        with _giving_way_lock:
            _giving_way -= 1
            last = _giving_way == 0
        if last:
            wake()


def yielding() -> bool:
    """Is a demand being served, so the background holds?"""
    return _giving_way > 0


def held_back() -> bool:
    """Either reason not to start or continue background work: the switch,
    or a demand in flight."""
    return background_paused() or yielding()


def _was_held(cand: dict) -> bool:
    """Did the background hold this slice — the switch, a demand now, or a
    demand that began and ended while it ran? Such a slice delivered nothing
    because it was told to stop, and is not charged for it."""
    return held_back() or cand.get("_demands_begun", _demands_begun) != _demands_begun


class _Hold:
    """`held_back` in the shape `parallel.pause_with` reads (`is_set`)."""

    def is_set(self) -> bool:
        return held_back()


_HOLD = _Hold()
_lock = threading.Lock()
_threads: list[threading.Thread] = []
_live_slices: dict[int, dict] = {}

_state: dict = {
    # Capability name -> is it here. Filled from `mpa_corpus.capabilities`, so
    # a kind that needs something installed appears without this file learning
    # its name (it used to hold a single `ocr_available`).
    "ready": {},
    "index": {"busy": False, "doc": None, "pending": 0, "last_error": None},
    # `step` names the node that is running — without it the display cannot tell
    # a vector backfill from an idle worker, because embeddings carry no name.
    # `model` is what that step spends; the embedding status line names it
    # (the items of an embed slice carry no single filename worth a headline).
    "worker": {"busy": False, "config": None, "step": None, "kind": None,
               "model": None, "doc": None, "place": "", "last_error": None},
    # What the reconciliation loop last found. `changed` is the one an operator
    # cares about: it counts files whose bytes moved and whose derived data was
    # therefore dropped and is being rebuilt.
    "reconcile": {"busy": False, "at": None, "checked": 0, "changed": 0,
                  "missing": 0, "unreachable": 0, "retired": 0,
                  "last_error": None},
    # Display state for the runs page, see "Batching, made visible" below.
    "schedule": {"at": None, "models_paused": False, "nodes": {}},
    "slice": None,
}


def _set(section: str, **kw) -> None:
    with _lock:
        _state[section].update(kw)


def status() -> dict:
    from mpa_corpus import backlog
    with _lock:
        out = {
            "enabled": _enabled(),
            "ready": dict(_state["ready"]),
            "index": dict(_state["index"]),
            "reconcile": dict(_state["reconcile"]),
            "worker": dict(_state["worker"]),
        }
    # Where the open work stands (`mpa_corpus.backlog`): how many steps are
    # swept, which are still being counted and how far their sweep got.
    out["backlog"] = backlog.status()
    return out


# --- Batching, made visible ---------------------------------------------------
#
# The scheduling is the part of this machine nobody can see from the outside:
# one step gets the slot, drains ONE slice of up to `batch_size` items, and the
# ranking is redone afterwards. Watching only the totals move leaves every
# "why is nothing happening at that step" to guesswork — and the answer is
# usually mechanical (cold model below its minimum batch, pipeline paused, a
# bigger backlog elsewhere), not mysterious.
#
# So the worker publishes three things, and the runs page draws them:
#   schedule — the ranking it just made, with a reason for every step it did
#              NOT pick;
#   slice    — the batch in flight, with the counter reading it started from;
#   slots    — the slices that have run, so the switching itself is visible.
#
# All of it is display state: nothing here is read back by the scheduler, and a
# reader that finds it stale loses nothing but a second of freshness.

#: The slot strip's memory, held by time and not by count. It was 500 slices,
#: which with twelve planner slots is ten minutes: the strip offered twelve
#: hours and showed the last ten. A slice that ended within SLOT_DETAIL_S stays
#: itself — the close zoom draws every one, and a step that gets the slot twice
#: a minute for two seconds is what the strip is there to show. An older one is
#: folded into the span of its step: a step holds one slice at a time, so a busy
#: step's slices sit end to end and twelve hours of them are a handful of spans
#: (at the widest zoom a pixel is forty seconds, and a gap of SPAN_GAP_S is not
#: one). A span ends at a longer gap, and a slice that threw is never folded —
#: it is the bar a person opens the strip to find.
SLOT_DETAIL_S = 900.0
SLOT_HISTORY_S = 12 * 3600.0
SPAN_GAP_S = 5.0
#: Safety caps, not the reach: a planner flooding the memory loses its oldest
#: detail into spans and its oldest spans, never the process.
_SLOT_CAP = 20_000
_SPAN_CAP = 5_000
_slots: deque = deque()                 # recent slices, in the order they ended
_spans: deque = deque()                 # folded history, oldest first
_last_span: dict[tuple, dict] = {}      # (run_id, node_id) -> its newest span
_slice_seq = 0

#: Steps whose last slice threw: `(run_id, node_id)` -> when it may be offered
#: again, how many times in a row it has thrown, how many of those were its own
#: fault, and what it said. Held in
#: memory on purpose — it is a statement about this process's last few minutes,
#: not a fact about the corpus, and a restart is exactly the event that should
#: clear it.
#:
#: Keyed by RUN and not by pipeline since 0059: two runs of the same pipeline
#: are two versions, they share node ids, and the one that throws is usually
#: the one whose parameters were just changed. Keyed by pipeline, the older
#: version would serve the newer one's punishment.
_failing: dict[tuple[int, str], dict] = {}


def _is_a_wait(exc: BaseException) -> bool:
    """Whether the slice was WAITING rather than failing.

    Its input is not published yet — `work.pending` settles a report when its
    parts have settled, and the text a document step reads is published a step
    further down the branch. In between, the step is offered work it can only
    look at. That is a normal minute in the life of a pipeline and it used to
    be spelled as three exceptions and a hold.

    Not merely "not the step's fault", which is what `_is_the_steps_fault`
    already says of an unreachable plugin: an unreachable plugin is a
    CONDITION, and backing off from it further and further is right. Waiting is
    not a condition to back off from. So it gets a flat short hold, no streak,
    no blame and no visible error — the runs page says the step is waiting,
    which is what an operator needs to read to go and look one step upstream.
    """
    from mpa_corpus.runner import NotReady
    return isinstance(exc, NotReady)


def _is_the_steps_fault(exc: BaseException) -> bool:
    """Whether a slice that threw says anything about the STEP.

    `PluginUnreachable` says the opposite: the plugin could not be asked, or it
    could not reach the host back. Its own docstring calls that "a
    scheduler-level condition, not an item failure", and the SDK's mirror image
    spells out what the host is meant to do — "hold the step, back off, charge
    nobody". The hold did happen and nobody was charged an attempt; the RANKING
    charged the step anyway, and that is the half that was missing.

    Measured three times in one morning, always one second after the process
    came up: the worker starts, hands the plugin a slice, the plugin fetches
    its file back through the host's service — and the service has no ready
    endpoint yet, because the pod that is doing the asking is the pod that is
    still starting. `Connection refused`, and the step that happened to be
    first went to the back of the ranking for it. Nothing about it was broken,
    and every other step would have hit the same wall in the same second.

    A step that is genuinely failing still goes to the back: a bad prompt, a
    model this deployment does not serve, a parser that answers nonsense — all
    of those arrive as something other than this.

    `NotReady` is the other thing that is not the step's fault, and for a
    stronger reason: nothing was wrong at all (`_is_a_wait`).
    """
    from mpa_corpus.executors.remote import PluginUnreachable
    return not isinstance(exc, PluginUnreachable) and not _is_a_wait(exc)


def _hold_after_failure(cand: dict, exc: BaseException) -> int:
    """Hold the STEP after a slice that threw, and say for how long.

    Attributed to the node rather than to the worker: the loop used to catch
    this centrally, wait POLL_ERROR and re-pick the highest-scoring candidate —
    which is the one that just threw, because throwing changes no score. One
    broken step therefore held the whole instance in a loop that recorded
    nothing, and every other pipeline waited behind it.

    Held either way; BLAMED only when the throw was the step's own
    (`_is_the_steps_fault`). How LONG depends on whose it was, which is the
    other half of the same distinction and was missing until 2026-09-08: the
    step's own ladder runs to half an hour, the environment's stops at five
    minutes (`ENV_BACKOFF_S`), and a step that is merely waiting for its input
    does not climb at all (`_is_a_wait`)."""
    key = (int(cand["run_id"]), str(cand["node"]["node_id"]))
    waiting = _is_a_wait(exc)
    ours = _is_the_steps_fault(exc)
    with _lock:
        was = _failing.get(key) or {}
        if _charged_since_admitted(cand, was):
            # A sibling slice of the step (`scheduler_step_slices`) already
            # charged a failure after this one was admitted: the same
            # condition, seen twice. Counted twice it would back the step off
            # a rung further than one slice failing does.
            return max(0, int(round(float(was["until"]) - time.time())))
        if waiting:
            # No streak: a wait is not a stumble, so the step neither ranks
            # behind the healthy ones nor waits longer the next time. The
            # streak it may already have from a real failure is kept — a step
            # that is both failing and early keeps its punishment.
            now = time.time()
            _failing[key] = {"until": now + WAIT_HOLD_S, "at": was.get("at"),
                             "since": was.get("since"),
                             "streak": int(was.get("streak") or 0),
                             "blamed": int(was.get("blamed") or 0),
                             "transient": True, "waiting": True,
                             "error": str(exc)[:200]}
            return WAIT_HOLD_S
        streak = int(was.get("streak") or 0) + 1
        wait = _backoff_for(streak) if ours else _env_backoff_for(streak)
        now = time.time()
        # Two counters, because the hold and the ranking ask different
        # questions. `streak` is how often this step has thrown in a row and
        # sets the WAIT — it counts every throw, so a condition that does not
        # clear cannot burn a slice a minute whoever is at fault. `blamed` is
        # how often the step ITSELF was at fault and sets its PLACE — an
        # environment failure leaves it alone, which is the same "charge
        # nobody" the item level has had all along.
        # `since` is when this run of throws began: the page says how long a
        # condition has lasted, which "temporarily" alone does not.
        _failing[key] = {"until": now + wait, "at": now, "streak": streak,
                         "since": was.get("since") or now,
                         "blamed": int(was.get("blamed") or 0) + (1 if ours else 0),
                         "transient": not ours, "waiting": False,
                         "error": str(exc)[:200]}
    return wait


def _charged_since_admitted(cand: dict, was: dict) -> bool:
    """Whether the step's last failure was charged after this slice was
    admitted — by another slice of it running beside this one. Under
    `_lock`."""
    admitted, at = cand.get("_admitted_at"), was.get("at")
    return admitted is not None and at is not None and float(at) >= admitted


def _clear_failure(cand: dict) -> None:
    """A slice that got through means the condition is gone — a service came
    back, an operator fixed a model name. The next stumble starts from the
    short wait again, or a step that fails one slice in ten would drift into
    the half-hour band and stay there. The public status must recover with it;
    otherwise a tooltip keeps repeating a connection error after work resumed."""
    key = (int(cand["run_id"]), str(cand["node"]["node_id"]))
    with _lock:
        if _charged_since_admitted(cand, _failing.get(key) or {}):
            # Begun before a sibling failed: it says nothing about whether
            # that condition is gone.
            return
        _failing.pop(key, None)
        _state["worker"]["last_error"] = None


def _held_until(run_id, node_id: str) -> dict | None:
    """The live hold on a step, or None once it has run out."""
    key = (int(run_id), str(node_id))
    with _lock:
        held = _failing.get(key)
        if held is None:
            return None
        if held["until"] <= time.time():
            # Expired: offer it again. Keep the streak — the next failure
            # should wait longer than the last, not start over, and until then
            # the step ranks behind the healthy ones (`_failure_streak`).
            return None
        return dict(held)


def _failure_streak(run_id, node_id: str) -> int:
    """How many slices in a row this step is ANSWERABLE for — kept after the
    hold has run out, which is what the ranking below reads. Zero once the last
    throw is `STREAK_STALE_S` old, and zero for a throw that was the
    environment's (`_is_the_steps_fault`).

    A hold that has expired says "try again", not "try again FIRST", and the
    score says nothing about health: it is the backlog, so the step with the
    biggest pile of work it cannot do outranks every step that could do
    theirs. A permanently broken step therefore took the slot the moment its
    hold lapsed, burned it, and was held again — every half hour, for ever,
    ahead of everyone.

    Going stale is the other half of that, and it is what keeps the rule from
    being a life sentence: a step only clears its streak by getting a slice
    through, and behind a healthy step with a five-figure backlog it never gets
    one to try. The count itself is NOT reset — the next stumble still waits as
    long as the last one earned.
    """
    key = (int(run_id), str(node_id))
    with _lock:
        failing = _failing.get(key)
        if failing is None:
            return 0
        at = failing.get("at")
        if at is not None and time.time() - float(at) > STREAK_STALE_S:
            return 0
        # `blamed`, not `streak`: what the step is answerable for, not how
        # often its slice has thrown (`_is_the_steps_fault`).
        return int(failing.get("blamed") or 0)


def _rank_key(cand: dict):
    """The order the slots are handed out in: health, then score.

    A step that keeps throwing goes to the BACK of the ranking and not out of
    it — the same treatment `work.next_items` gives an item that keeps failing,
    one level up, and for the same reason. The score is the BACKLOG, so without
    this the step with the biggest pile of work it cannot do outranks every
    step that could do theirs: it took the slot the moment its hold lapsed,
    burned it, was held again, and did that for ever while the rest of the
    graph got what was left.

    Fewest failures first among the failing ones, so a step on its first
    stumble is tried before one on its fourth. And still IN the list, so an
    operator who fixes the model does not have to restart the process — the
    step is offered again as soon as nothing healthy is waiting, which is
    exactly when a wasted slice costs nobody anything.
    """
    return (int(cand.get("failures") or 0), 0 if cand.get("priority_pending") else 1,
            -(cand["score"] or 0.0))


def _publish_schedule(entries: list[dict], models_paused: bool = False) -> None:
    """The ranking as it stands, keyed `<run_id>:<node_id>`. Runnable steps
    carry their rank (1 = next slot), the others the reason they are out.

    `models_paused` is the brake that belongs to no pipeline. It used to be
    published as `halted`, from a branch that only ran when BOTH brakes were on
    — the model one and one for the OCR step. There is one now, it stops
    exactly the steps that spend a model, and the page can say so."""
    ranked = sorted((e for e in entries if e["reason"] is None), key=_rank_key)
    for i, entry in enumerate(ranked, start=1):
        entry["rank"] = i
    with _lock:
        _state["schedule"] = {
            "at": time.time(),
            "models_paused": models_paused,
            "nodes": {f"{e['run_id']}:{e['node_id']}": e for e in entries},
        }


#: How often the planner says, in the log, what it is doing and why not more.
REPORT_S = 300.0
#: A slice running this long is named in the log, once.
SLICE_WARN_S = 1800.0
_last_report = 0.0
_warned: set[int] = set()


def _report(seen: list[dict] | None = None) -> None:
    """A line every `REPORT_S`: what is in flight, how many steps could run,
    why the others cannot, and where the backlog stands. 8040 sat for four
    and a half hours with an open run and nothing in flight, and the log had
    not a single line from the planner to say which of those it was."""
    global _last_report
    now = time.time()
    with _lock:
        flying = [(s["seq"], s.get("label") or s["node_id"],
                   now - s["started_at"], thread)
                  for thread, s in _live_slices.items()]
    for seq, label, age, thread in flying:
        if age > SLICE_WARN_S and seq not in _warned:
            _warned.add(seq)
            _log.warning("planner: slice %s of %s has been running for %.0f"
                         " min, at %s", seq, label, age / 60,
                         _standing_at(thread))
    flying = [(seq, label, age) for seq, label, age, _ in flying]
    if now - _last_report < REPORT_S:
        return
    _last_report = now
    from collections import Counter
    from mpa_corpus import backlog
    if seen is None:
        # Every slot busy: the ranking is the one last published.
        with _lock:
            seen = list(_state["schedule"].get("nodes", {}).values())
    reasons = Counter(e["reason"] or "runnable" for e in seen)
    b = backlog.status() if backlog.running() else None
    # Threads by name, without the number: a pool that is never shut down
    # shows as a prefix that only grows.
    threads = Counter(t.name.rstrip("0123456789_-") or "?"
                      for t in threading.enumerate())
    _log.info("planner: %d in flight [%s], %s; backlog: %s; %d threads (%s)",
              len(flying),
              ", ".join(f"{label} {age / 60:.0f}m" for _, label, age in flying),
              ", ".join(f"{n} {r}" for r, n in reasons.most_common()) or "no steps",
              "not running" if b is None else
              f"{b['entries']} steps, {b['complete']} swept,"
              f" {b['counting']} counting, {len(b['sweeping'])} sweeping",
              sum(threads.values()),
              ", ".join(f"{name} {n}" for name, n in threads.most_common()))


def _standing_at(thread: int, depth: int = 6) -> str:
    """Where a slice's thread is standing: its innermost frames, innermost
    first. A slice open for hours is waiting on something — a plugin's socket,
    a lock in the database, a lock in this process — and on 2026-12-20 the
    only way to tell which was to read `/proc` of the pod. The line that says
    a slice is long now says where."""
    import sys
    import traceback
    frame = sys._current_frames().get(thread)
    if frame is None:
        return "an ended thread"
    stack = traceback.extract_stack(frame)[-depth:]
    return " <- ".join(f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno} {f.name}"
                       for f in reversed(stack))


def _set_slice(value: dict | None) -> None:
    with _lock:
        thread = threading.get_ident()
        if value is None:
            _live_slices.pop(thread, None)
        else:
            _live_slices[thread] = value
        _state["slice"] = next(iter(_live_slices.values()), None)


def _set_item(entry: dict) -> None:
    """The item that just went into the model. Published on the slice, and on
    the worker block as well — the one-sentence "what is it doing right now"
    the status bar puts beside the step it picked."""
    now = time.time()
    with _lock:
        current = _live_slices.get(threading.get_ident(), _state["slice"])
        if current is not None:
            current["item"] = {**entry, "started_at": now}
        _state["worker"]["doc"] = entry.get("filename")
        # Where in the file, in the words its own type renders (2026-08-25).
        # It was a bare page number the core had read out of somebody else's
        # locator, which every surface then had to put "page" in front of.
        _state["worker"]["place"] = entry.get("place") or ""


def _record_slot(entry: dict) -> None:
    with _lock:
        _slots.append(entry)
        _age_slots(time.time())


def forget_slots() -> None:
    """Empty the strip's memory (tests: it is module state)."""
    with _lock:
        _slots.clear()
        _spans.clear()
        _last_span.clear()


def _fold(entry: dict) -> None:
    """Add one finished slice to the span history of its step."""
    key = (entry.get("run_id"), entry["node_id"])
    last = _last_span.get(key)
    if (last is not None and not last["error"] and not entry["error"]
            and entry["started_at"] - last["finished_at"] <= SPAN_GAP_S):
        last["finished_at"] = max(last["finished_at"], entry["finished_at"])
        last["dur_s"] = last["finished_at"] - last["started_at"]
        last["items"] += entry["items"]
        last["done"] += entry["done"]
        last["slices"] += 1
        return
    span = {**entry, "slices": 1}
    _spans.append(span)
    _last_span[key] = span


def _age_slots(now: float) -> None:
    """Fold what has left the detail window, drop what has left the history.
    Under `_lock`."""
    while _slots and (len(_slots) > _SLOT_CAP
                      or now - _slots[0]["finished_at"] > SLOT_DETAIL_S):
        _fold(_slots.popleft())
    while _spans and (len(_spans) > _SPAN_CAP
                      or now - _spans[0]["finished_at"] > SLOT_HISTORY_S):
        gone = _spans.popleft()
        key = (gone.get("run_id"), gone["node_id"])
        if _last_span.get(key) is gone:
            del _last_span[key]


def batching(window_s: float = 3600.0) -> dict:
    """What the scheduler decided, what is in flight, and which slots ran in the
    window (default: the last hour). Ages are relative seconds, not stamps — the
    strip they draw must not shift with the clock skew of a viewer's browser."""
    now = time.time()
    with _lock:
        schedule = {
            "at": _state["schedule"].get("at"),
            "models_paused": bool(_state["schedule"].get("models_paused")),
            "nodes": {k: dict(v) for k, v in
                      _state["schedule"].get("nodes", {}).items()},
        }
        # Every slice in flight, one per planner slot that is busy, oldest
        # first. `slice` is the first of them, for the readers that only ask
        # whether the machine is in a pipeline at all.
        active = sorted(({**s, "item": dict(s["item"]) if s.get("item") else None}
                         for s in _live_slices.values()),
                        key=lambda s: s.get("seq", 0))
        _age_slots(now)
        slots = [dict(s) for s in (*_spans, *_slots)
                 if now - s["finished_at"] <= window_s]
    for slot in slots:
        slot.setdefault("slices", 1)
        slot["started_ago_s"] = round(now - slot.pop("started_at"), 1)
        slot["dur_s"] = round(slot["dur_s"], 2)
        slot.pop("finished_at", None)
    for current in active:
        current["started_ago_s"] = round(now - current.pop("started_at"), 1)
        item = current.get("item")
        if item:
            # How long this ONE item has been in the model. A number that grows
            # past the step's own pace is the answer to "where is it hanging".
            item["since_s"] = round(now - item.pop("started_at"), 1)
    return {"schedule": schedule, "slice": active[0] if active else None,
            "slices": active, "slots": slots, "window_s": window_s}


# --- Index thread ------------------------------------------------------------

def _unindexed_keys(conn, blobs,
                    claims: blob_refs.Claims | None = None) -> list[str]:
    """Blob keys that no file in the tree claims and that SOMEBODY can read.

    The tree is the truth about what exists — a `files` row with a
    `storage_ref` IS a file of this corpus, and a blob nothing points at is
    not. Until the upload route builds that row itself, the bulk import still
    drops loose PDFs into the store, so this scan stays; the question it asks
    is what changed. It used to be "which key has no row of the same FILE
    NAME", which made two reports both called `Bericht.pdf` one document — the
    exact assumption a file tree exists to remove. It is now "which key is
    claimed by no row", by key.

    Derived blobs are skipped: they belong to a file that is already in the
    tree, and indexing a scan's searchable variant would double every scanned
    report. Which keys those are is asked of `file_renditions`, the table that
    knows — not of a prefix, which only ever named the two the engine itself
    produces and could say nothing about a plugin's.

    "Somebody can read it" used to be spelled `.pdf`, which meant a picture
    uploaded through the import door became a blob nothing pointed at — stored,
    paid for, and invisible. Then it was "a PDF, which the host reads itself,
    or a media type a plugin claims", which was the same sentence with the
    exception still in it. It is now one question with one answer: does an
    enabled plugin claim this kind of file (`plugins.claimant_of`). A blob
    nobody claims is skipped, because a `files` row for a file no pipeline can
    open is a row that only ever reports work nobody will do."""
    from mpa_corpus import plugins as contract
    from mpa_corpus.executors import ingest

    # Whether a plugin reads a kind of key is asked once per kind a pass,
    # since every key listed is asked now, not only the unclaimed ones.
    reads: dict[tuple[str, str], bool] = {}
    readable = []
    for k in blobs.iter_keys():
        media = ingest.media_type_of(k)
        suffix = "." + k.rsplit(".", 1)[-1].lower() if "." in k else ""
        kind = (media, suffix)
        if kind not in reads:
            reads[kind] = bool(contract.claimant_of(media, suffix))
        if reads[kind]:
            readable.append(k)
    # Claimed by a file, a rendition, or an item's own bytes — a crop, a
    # rendered frame, whatever a plugin extracted. Asked of `items.blob_ref`
    # and not of a table named after a format: a scan that did not recognise a
    # plugin's derived blobs would offer them back to the index as files to
    # import. Asked per key, by index, of the keys not already known
    # (`blob_refs`): reading the three columns whole was 5.7 % of the house
    # database's time (2026-12-18).
    todo = (claims or blob_refs.Claims()).unclaimed(conn, readable)
    return todo


def _index_loop() -> None:
    from mpa_corpus.runtime import connect, get_blobs
    from mpa_corpus.executors import ingest

    claims = blob_refs.Claims()
    while not _stop.is_set():
        conn = None
        try:
            conn = connect()
            blobs = get_blobs()
            todo = _unindexed_keys(conn, blobs, claims)
            _set("index", pending=len(todo))
            if not todo:
                conn.close()
                _set("index", busy=False, doc=None)
                _stop.wait(POLL_INDEX_IDLE)
                continue
            for key in todo:
                if _stop.is_set():
                    break
                _set("index", busy=True, doc=key.rsplit("/", 1)[-1])
                with tracing.span("ingest.register_file", tracing.CHAIN) as span:
                    tracing.set_inputs(span, {"key": key})
                    data = blobs.read(key)
                    media = ingest.media_type_of(key)
                    # REGISTERED, never read. This thread's whole job is to put
                    # a file in the tree — with its size and its type — and a
                    # file is divided later, by whoever claims it, through a
                    # pipeline. It used to open every PDF here and write its
                    # pages, which is why `graph.validate` could not see the
                    # producer of the corpus's own reports and why the PDF
                    # plugin could not divide a single one of them.
                    result = ingest.register_file(conn, key, data, media)
                    conn.commit()
                    tracing.set_outputs(span, {"status": result})
                if result.startswith("fehler:"):
                    _set("index", last_error=f"{key}: {result[7:]}")
                    _log.warning("index: %s not readable — %s", key, result[7:])
                else:
                    _log.info("Index: %s -> %s", key, result)
            _set("index", busy=False, doc=None,
                 pending=len(_unindexed_keys(conn, blobs, claims)))
            conn.close()
        except Exception as exc:   # noqa: BLE001
            _set("index", busy=False, last_error=str(exc))
            if conn is not None:
                try:
                    conn.close()
                except Exception:   # noqa: BLE001
                    pass
            _log.exception("index worker error")
            _stop.wait(POLL_ERROR)


def _reconcile_loop() -> None:
    """Beside the index loop, and asking the opposite question.

    The index loop asks what has ARRIVED that the corpus does not know about.
    This one asks whether what the corpus already knows about is still what it
    was. Both are cheap, both are derived, and neither holds a lease — which is
    why both ride on the one-scheduler rule.

    Paced rather than continuous: `reconcile_batch` files per pass and
    `reconcile_interval_s` between passes, so a corpus is walked round-robin
    (least recently checked first) instead of being asked about all at once.
    A file that changes is picked up within one cycle."""
    from mpa_corpus import reconcile
    from mpa_corpus.runtime import connect, config

    while not _stop.is_set():
        cfg = config()
        if not cfg.reconcile_enabled:
            # Switchable on its own because adoption DELETES derived data; an
            # operator reorganising a share turns it off and nothing is adopted
            # meanwhile. Re-read every pass so the switch takes effect without
            # a restart in a host that reconfigures.
            _stop.wait(POLL_IDLE)
            continue
        conn = None
        try:
            conn = connect()
            _set("reconcile", busy=True)
            report = reconcile.sweep(conn, limit=max(1, cfg.reconcile_batch))
            counts = report["checked"]
            _set("reconcile", busy=False, at=time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                           time.gmtime()),
                 checked=sum(counts.values()),
                 changed=counts.get(reconcile.CHANGED, 0),
                 missing=counts.get(reconcile.MISSING, 0),
                 unreachable=counts.get(reconcile.UNREACHABLE, 0),
                 retired=report["retired"]["files"])
            conn.close()
            _stop.wait(max(30, cfg.reconcile_interval_s))
        except Exception as exc:   # noqa: BLE001
            _set("reconcile", busy=False, last_error=str(exc))
            if conn is not None:
                try:
                    conn.close()
                except Exception:   # noqa: BLE001
                    pass
            _log.exception("reconcile worker error")
            _stop.wait(POLL_ERROR)


# --- Scheduling --------------------------------------------------------------

def _loaded_models() -> set[str]:
    """Models currently resident on the GPU. A failure here is not an error —
    without the information every step simply scores as cold."""
    from mpa_corpus import llm
    try:
        return set(llm.loaded_models())
    except Exception:      # noqa: BLE001
        return set()


def _candidates(conn, loaded: set[str],
                models_paused: bool) -> tuple[list[dict], list[dict]]:
    """Every runnable step of every RUNNING run with its score, plus the ledger
    the reconcile works from: pending per run counted BEFORE any pause filter,
    because a paused pipeline still has its work and its run must not close.

    A run and not a pipeline since 0059. The graph a step is scheduled out of
    is the one its run was started on, so an edit to the draft moves nothing
    here — and two versions of the same pipeline may compute side by side,
    which is what a comparison needs. The adopted run is in the list whatever
    its status: that is how a file that arrived after it finished is noticed at
    all (`runs.reconcile` reopens it).

    On the way it publishes the whole ranking for the runs page — including the
    steps it rejects and why. That is a side effect on display state only; the
    scheduling itself reads nothing back."""
    from mpa_corpus import backlog
    from mpa_corpus import runs as run_ledger

    out = []
    seen: list[dict] = []
    ledger: list[dict] = []
    kept: list[tuple[int, str]] = []
    for run in run_ledger.schedulable(conn):
        pipeline = run_ledger.as_pipeline(conn, run)
        if pipeline is None:
            continue
        entry, is_live = _ledger_entry(conn, run, pipeline)
        ledger.append(entry)
        for node in pipeline["nodes"]:
            candidate = _node_candidate(conn, entry, node, is_live, loaded,
                                        models_paused, seen, kept)
            if candidate is not None:
                out.append(candidate)
    out.sort(key=_rank_key)
    if backlog.running():
        backlog.retain(kept)
    _publish_schedule(seen, models_paused)
    _report(seen)
    return out, ledger


def _ledger_entry(conn, run: dict, pipeline: dict) -> tuple[dict, bool]:
    """A run's line in the ledger the reconcile works from, and whether the run
    writes the live projection."""
    from mpa_corpus import domains
    from mpa_corpus import graph as pipelines
    from mpa_corpus import runs as run_ledger

    run_id = int(run["id"])
    # Who writes the LIVE projection — the unclaimed rows and the columns
    # on `files` every read that names no data state sees. It was "the
    # primary pipeline"; it is the adopted RUN now, which is the same
    # answer said properly: `activate` moves the two together, and a
    # pipeline has more than one version of itself since 0059.
    # Per domain (`mpa_corpus.domains`): each holds a data state of its
    # own, and its adopted run is live for the projects it holds.
    domain = domains.of_graph(pipeline)
    adopted = run_ledger.used_id(conn, domain)
    is_live = (run_id == adopted if adopted is not None
               else int(pipeline["id"]) == pipelines.primary_id(conn, domain))
    # `complete` is false while the backlog has not swept a step of this
    # run end to end: its `pending` is then a floor, which may reopen a
    # run but must never close one.
    entry = {"pipeline": pipeline, "run": run, "pending": 0,
             "adopted": run_id == adopted, "complete": True}
    return entry, is_live


def _node_candidate(conn, entry: dict, node: dict, is_live: bool,
                    loaded: set[str], models_paused: bool,
                    seen: list[dict], kept: list[tuple[int, str]]) -> dict | None:
    """One node of a run, ranked: its candidate, or None with the reason it is
    not one written into its line of `seen`."""
    from mpa_corpus import nodes as node_types

    pipeline, run = entry["pipeline"], entry["run"]
    run_id = int(run["id"])
    try:
        nt = node_types.get(node["kind"])
    except KeyError:
        # A kind nobody registered — a plugin that is disabled or gone,
        # or a graph saved before a kind was renamed. ONE such node used
        # to raise out of this whole function, which the worker loop
        # catches and retries: no pipeline ran at all, and the only
        # trace was a log line. A stale step is a reason like any other
        # (`paused`, `not_ready`), so it is reported per node and the
        # rest of the graph keeps going.
        seen.append({"pipeline_id": int(pipeline["id"]),
                     "run_id": run_id,
                     "node_id": node["node_id"], "pending": 0,
                     "model": None, "warm": True, "batch": 0,
                     "min_batch": 1, "priority": 0.0,
                     "max_attempts": 0, "score": None, "rank": None,
                     "reason": "unknown_kind", "kind": node["kind"]})
        return None
    if nt.completion in (node_types.C_NONE,):
        return None
    params = node_types.effective_params(node["kind"], node["params"])
    info = _step_info(pipeline, run_id, node, nt, params, loaded)
    model, warm, min_batch = info["model"], info["warm"], info["min_batch"]
    seen.append(info)
    counted = _pending_of(conn, entry, node, info, is_live, kept)
    if counted is None:
        return None
    pending, tracked = counted
    info["pending"] = pending
    entry["pending"] += pending
    if not pending:
        info["reason"] = "idle"
        return None
    if _gated(info, run, pipeline, node, nt, model, models_paused):
        return None
    if _held(info, run_id, node):
        return None
    # Below its minimum a cold model step waits — paying a cold start
    # for a handful of items is the thing this exists to prevent. A warm
    # model has no such cost, so it may drain the remainder.
    if model and not warm and pending < min_batch:
        info["reason"] = "cold_below_min_batch"
        return None
    candidate = _scored(conn, pipeline, node, info, params, tracked, is_live)
    # Only where the backlog keeps the step per file: the lease is per file.
    # Published too: whether a step may have more than one slice is otherwise
    # a question nobody outside this process can answer.
    candidate["item_wise"] = info["item_wise"] = bool(nt.item_wise and tracked)
    return candidate


def _scored(conn, pipeline: dict, node: dict, info: dict, params: dict,
            tracked: bool, is_live: bool) -> dict:
    """A runnable node's score, written into its `info`, and its candidate."""
    from mpa_corpus import backlog, work

    run_id, pending = info["run_id"], info["pending"]
    model, warm = info["model"], info["warm"]
    score = (pending
             * (W_MODEL_LOADED if warm else 1.0)
             * (W_PRIMARY if is_live else 1.0)
             * float(params.get("priority") or 1.0))
    score *= dict(runtime.config().step_priorities).get(node["kind"], 1.0)
    info["score"] = score
    priority_pending = (backlog.has_priority(run_id, node["node_id"])
                        if tracked else
                        work.has_priority_pending(conn, pipeline, node,
                                                  active=is_live))
    info["priority_pending"] = priority_pending
    return {"pipeline": pipeline, "run_id": run_id, "node": node,
            "priority_pending": priority_pending,
            "pending": pending, "model": model, "warm": warm,
            "score": score, "batch": info["batch"],
            "active": is_live, "failures": info["failures"],
            "max_attempts": info["max_attempts"]}


def _step_info(pipeline: dict, run_id: int, node: dict, nt, params: dict,
               loaded: set[str]) -> dict:
    """A node's line in the published ranking, before it is counted."""
    from mpa_corpus import nodes as node_types

    # Of the NODE and not of the kind: what a step spends can depend
    # on a parameter (`store.item` with its vector half off spends
    # nothing), and both readers of this are about cost.
    model = node_types.spends_model(node["kind"], node["params"])
    warm = (model in loaded) if model else True
    min_batch = int(params.get("min_batch") or 1)
    configured_batch = dict(runtime.config().step_batch_sizes).get(
        node["kind"], params.get("batch_size"))
    if configured_batch is None:
        configured_batch = (CONTRIBUTED_MODEL_BATCH
                            if nt.plugin and model else 32)
    return {"pipeline_id": int(pipeline["id"]), "run_id": run_id,
            "node_id": node["node_id"],
            "pending": 0, "model": model, "warm": warm,
            "batch": int(configured_batch),
            "min_batch": min_batch,
            "priority": float(params.get("priority") or 1.0),
            "max_attempts": int(params.get("max_attempts") or 3),
            "score": None, "rank": None, "reason": None}


def _pending_of(conn, entry: dict, node: dict, info: dict, is_live: bool,
                kept: list[tuple[int, str]]) -> tuple[int, bool] | None:
    """How many items a node owes and whether the backlog tracks it; None
    while the backlog is still counting it."""
    from mpa_corpus import backlog, work

    pipeline = entry["pipeline"]
    run_id = int(entry["run"]["id"])
    # Out of the backlog (`mpa_corpus.backlog`), which a thread of its
    # own keeps current from the change feed: this pass reads memory
    # and counts nothing. Counted here only where there is no backlog
    # — a caller without the worker's threads, a type that does not
    # say which file its items belong to.
    tracked = backlog.running() and backlog.tracks(pipeline, node)
    if tracked:
        kept.append((run_id, node["node_id"]))
        # A finished run (the adopted one, read for a file arriving after
        # it) is restored from its mark or swept last (`backlog`).
        from mpa_corpus import runs as run_ledger
        reading = backlog.read(run_id, pipeline, node, is_live,
                               finished=entry["run"]["status"]
                               != run_ledger.OPEN)
        if reading is None:
            info["reason"] = "counting"
            entry["complete"] = False
            return None
        pending = reading.pending
        if not reading.complete:
            entry["complete"] = False
    else:
        pending = work.pending_count(conn, pipeline, node,
                                     active=is_live,
                                     cap=max(PLAN_COUNT_CAP, info["min_batch"]))
    return pending, tracked


def _gated(info: dict, run: dict, pipeline: dict, node: dict, nt,
           model: str | None, models_paused: bool) -> bool:
    """Whether a node with work is held back by a brake, a missing install or
    an unreachable plugin; the reason goes into its `info`."""
    from mpa_corpus import capabilities
    from mpa_corpus import runs as run_ledger
    from mpa_corpus.executors import remote

    if run["status"] != run_ledger.OPEN:
        # The adopted run, finished, being counted so that a file which
        # arrived since is seen. It is reopened by the reconcile below,
        # not scheduled out of a status it is not in yet.
        info["reason"] = "not_started"
        return True
    if pipeline.get("paused") or background_paused():
        info["reason"] = "paused"
        return True        # in the ledger, but not scheduled
    if yielding():
        # A demand is being served; this comes back when it is through.
        info["reason"] = "giving_way"
        return True
    # What the kind needs installed HERE. A name, asked of the
    # capability registry — this used to be one kind spelled out with
    # a probe of its own in the loop below.
    if nt.requires and not capabilities.available(nt.requires):
        info["reason"] = "not_ready"
        info["requires"] = nt.requires
        return True
    if model and models_paused:
        info["reason"] = "models_paused"
        return True
    configured_models = runtime.config().scheduler_models
    if model and configured_models and model not in configured_models:
        info["reason"] = "models_paused"
        return True
    # A step whose plugin cannot be reached is not scheduled at all.
    # Scheduling it would fail item by item, and a slice guard that
    # sees three failures in a row raises anyway — the difference is
    # that this way the runs page can SAY which plugin is missing
    # instead of showing a step that keeps erroring for no visible
    # reason.
    if remote.is_remote(node["kind"]):
        transport = runtime.plugins()
        plugin_id = remote.plugin_of(node["kind"])
        if transport is None or not transport.available(plugin_id):
            info["reason"] = "plugin_unreachable"
            info["plugin"] = plugin_id
            return True
    return False


def _held(info: dict, run_id: int, node: dict) -> bool:
    """Whether a node is held after its last slice threw; either way its
    failure streak goes into its `info`."""
    from mpa_corpus.executors import remote

    # The same argument one layer along: a step whose last slice threw
    # is not offered again immediately. Without this the loop below
    # re-picks it at once — throwing changes no score — and a condition
    # that will not clear on its own becomes a permanent spin that
    # records nothing and starves every other pipeline.
    held = _held_until(run_id, node["node_id"])
    if held is not None:
        transient = bool(held.get("transient"))
        info["reason"] = ("waiting_for_input" if held.get("waiting")
                          else "service_restarting" if transient
                          else "step_failing")
        if not transient:
            info["error"] = held["error"]
        elif not held.get("waiting"):
            # Not `error`: that is the step's own fault and paints the
            # card as broken. A plugin that broke off mid-slice is a
            # condition, held here in memory and written nowhere — no
            # item is charged — so the page says what it was, since
            # when, and that it is the planner's and not a record.
            info["cause"] = held["error"]
            info["since"] = held.get("since")
            if remote.is_remote(node["kind"]):
                info["plugin"] = remote.plugin_of(node["kind"])
        info["retry_at"] = held["until"]
        info["failures"] = held["streak"]
        return True
    # Out of the hold but not off the record: the streak survives it
    # and puts the step behind every healthy one in the sort below.
    # Published either way, so the page can say "runnable, and it has
    # thrown three times" rather than only ever showing the hold.
    info["failures"] = _failure_streak(run_id, node["node_id"])
    return False


def _run_slice(conn, cand: dict) -> int:
    """Run one step on up to `batch` items. Returns how many were processed."""
    from mpa_corpus import backlog

    cand["_demands_begun"] = _demands_begun
    if held_back():
        return 0

    pipeline, node = cand["pipeline"], cand["node"]
    # From the files the backlog knows to owe something, not from the corpus:
    # ordering a whole open set to take a batch off its head was the second
    # statement on 8040 that took minutes. CLAIMED, not only read: a second
    # slice of the same step is handed other files (`backlog.claim`).
    lease = backlog.claim(cand["run_id"], node["node_id"], _step_key_of(cand),
                          cand["batch"])
    if lease is None:
        # Another slice of this step holds what there is. Not a failure, and
        # nothing to settle: the work is being done, by the other one.
        cand["_crowded"] = True
        return 0
    held = [lease]
    try:
        return _run_leased(conn, cand, held)
    finally:
        backlog.release(held[0])


def _step_key_of(cand: dict) -> str:
    """The fingerprint a slice writes under — what its lease is held for."""
    node = cand["node"]
    return str(node.get("step_key") or f"{cand['run_id']}:{node['node_id']}")


def _run_leased(conn, cand: dict, held: list) -> int:
    """`_run_slice` on the files its lease (`held[0]`) holds; the lease is
    narrowed to the files its items came from once they are chosen."""
    from mpa_corpus import backlog, work

    pipeline, node = cand["pipeline"], cand["node"]
    lease = held[0]
    files = None if lease.files is None else list(lease.files)
    asked_at = backlog.tick()
    items = work.next_items(conn, pipeline, node, cand["batch"],
                            active=bool(cand.get("active")), files=files)
    if not items:
        if files is not None:
            # Nothing in the files it was offered: the backlog was behind,
            # and this is the answer it was missing. Not a failure of the
            # step — it has done nothing wrong and is not held for it.
            backlog.settle(cand["run_id"], node["node_id"], files, asked_at)
            cand["_empty"] = True
        return 0
    if files is not None:
        taken = work.files_of(conn, work.item_type(pipeline, node), items)
        conn.commit()
        if taken is not None:
            held[0] = backlog.narrow(lease, taken)
    label = node.get("label") or node["node_id"]
    started = _begin_slice(cand, label, items)
    processed, failed = 0, False
    try:
        processed = _compute_slice(conn, cand, label, items)
        return processed
    except BaseException as exc:
        # A slice the scheduler had to back off from is the interesting one on
        # the strip — it must not vanish from the history just because it threw.
        # What it settled before it was given up on still counts as done
        # (`PluginUnreachable.settled`).
        failed = True
        processed = int(getattr(exc, "settled", 0) or 0)
        raise
    finally:
        finished = time.time()
        _record_slot({"pipeline_id": int(pipeline["id"]),
                      "run_id": int(cand["run_id"]),
                      "node_id": node["node_id"], "label": label,
                      "kind": node["kind"], "model": cand["model"],
                      "warm": bool(cand["warm"]), "items": len(items),
                      "done": processed, "error": failed,
                      "started_at": started, "finished_at": finished,
                      "dur_s": finished - started})
        _set_slice(None)


def _begin_slice(cand: dict, label: str, items: list) -> float:
    """Say that a slice runs, on the worker line and the slot strip; returns
    when it started."""
    global _slice_seq
    pipeline, node = cand["pipeline"], cand["node"]
    # The STEP names the work, not a phase word. `_phase_of` mapped node kinds
    # to five labels the pre-graph header showed (meta | figures | embeddings |
    # text | ocr) — a map that could only ever describe the pipeline it was
    # written for, and had nothing to say about a step a plugin contributes.
    _set("worker", busy=True, config=pipeline["name"], step=label,
         kind=node["kind"], model=cand["model"], doc=None, page=None)
    with _lock:
        _slice_seq += 1
        sequence = _slice_seq
    started = time.time()
    _set_slice({"seq": sequence, "pipeline_id": int(pipeline["id"]),
                "run_id": int(cand["run_id"]),
                "node_id": node["node_id"], "label": label,
                "kind": node["kind"], "model": cand["model"],
                "warm": bool(cand["warm"]), "size": len(items),
                # The slice's own items: the runs page asks how many of them
                # are still owed (`work.open_among`) — progress inside the
                # slice, so a step that commits per item visibly fills up and
                # one that commits at the end is a block. It was the corpus
                # counter read at the start, two full counts per slice.
                "batch": cand["batch"], "item_ids": list(items),
                "max_attempts": cand["max_attempts"], "started_at": started,
                "item": None})
    return started


def _compute_slice(conn, cand: dict, label: str, items: list) -> int:
    """The slice itself, accounted (`mpa_corpus.usage`): its interval, its
    items per file and the tokens its model calls spent go to the host when
    it ends, failed or not. Returns how many were processed."""
    from mpa_corpus import usage, work

    pipeline, node = cand["pipeline"], cand["node"]
    with usage.slice_of(pipeline, node, resource=_resource_named(cand)) as spent:
        failed = True
        try:
            processed = _traced_slice(conn, cand, label, items)
            failed = False
            return processed
        finally:
            # A failed slice's connection may be in an aborted transaction:
            # the report reads on one of its own then.
            usage.report(None if failed else conn, spent, list(items),
                         work.item_type(pipeline, node), failed=failed)


def _resource_named(cand: dict) -> str:
    try:
        return _resource_of(cand)
    except Exception:                                           # noqa: BLE001
        return ""


def _traced_slice(conn, cand: dict, label: str, items: list) -> int:
    """The step on its items, traced. Returns how many were processed."""
    from mpa_corpus import demand, runner

    pipeline, node = cand["pipeline"], cand["node"]
    with tracing.span(f"pipeline.{node['kind']}", tracing.CHAIN) as span:
        tracing.set_inputs(span, {"pipeline": pipeline["name"], "node": label,
                                  "kind": node["kind"], "model": cand["model"],
                                  "items": len(items), "warm": cand["warm"]})
        began = time.monotonic()
        from mpa_corpus.parallel import pause_with
        with pause_with(_HOLD):
            done = runner.run(conn, pipeline, node, items, on_item=_set_item)
        # What a request computed and this run has now computed again is
        # the run's answer (`demand.release`).
        demand.release(conn, pipeline, node, list(done))
        processed = len(done)
        tracing.set_outputs(span, {"processed": processed,
                                   "ms": int((time.monotonic() - began) * 1000)})
    if done:
        _log.info("%s [%s]: %d Objekte (%s)", node["kind"], pipeline["name"],
                  processed, cand["model"] or "lokal")
    return processed


#: How often the loop looks for orphaned results. Not every tick: the sweep
#: reads two DISTINCT scans, and what it is waiting for takes a day.
_SWEEP_EVERY_S = 600
_last_sweep = 0.0


def _sweep_orphans(conn) -> None:
    """Collect the results of steps no pipeline has had for a day.

    Here because exactly one process may schedule (`MPA_ANALYSIS_WORKER`) and
    this is that process — a second one collecting while the first is writing
    would be two hands on the same rows. The operator's button does the same
    thing without the day.

    Never raises. A cleanup that cannot run is a full disk later; a cleanup
    that takes the worker down with it is an idle corpus now.
    """
    global _last_sweep
    now = time.time()
    if now - _last_sweep < _SWEEP_EVERY_S:
        return
    _last_sweep = now
    try:
        from mpa_corpus import graph
        removed = graph.sweep_retired(conn)
    except Exception:      # noqa: BLE001 -- see the docstring
        _log.exception("cleanup of orphaned results failed")
        return
    if removed:
        _log.info("cleanup: %s", ", ".join(f"{k}={v}" for k, v in removed.items()))


#: Set by `wake`: work has just appeared that the next idle wait should not
#: sit out.
_nudge = threading.Event()


def wake() -> None:
    """Cut the current idle wait short.

    The loop re-derives its work every POLL_IDLE seconds, and that is right
    for a corpus that changes by itself. A person who has just put a file into
    a chat is waiting for exactly that file, and fifteen seconds of nothing is
    the whole delay they see (the chat's paperclip, `uploads.attach`)."""
    _nudge.set()


def _idle(seconds: float) -> None:
    """The idle wait, ended early by `stop` or by `wake`."""
    deadline = time.monotonic() + seconds
    while not _stop.is_set():
        left = deadline - time.monotonic()
        if left <= 0:
            return
        if _nudge.wait(min(left, 0.5)):
            _nudge.clear()
            return


def _pipeline_loop() -> None:
    if runtime.config().scheduler_workers > 1:
        _parallel_pipeline_loop()
        return
    from mpa_corpus import settings as app_settings
    from mpa_corpus.runtime import connect

    ready: dict[str, bool] = {}
    while not _stop.is_set():
        conn = None
        try:
            ready = _refresh_readiness(ready)
            conn = connect()
            _sweep_orphans(conn)
            settings = app_settings.get_settings(conn)
            models_paused = settings.get("models_paused") == "1"
            cands, ledger = _candidates(conn, _loaded_models(), models_paused)
            reopened = _reconcile_runs(conn, ledger)
            if not cands and reopened:
                # The candidates were ranked while the run was still closed,
                # so its new work is not among them. Look again now rather
                # than after the idle wait: a reopen means a file arrived.
                conn.close()
                continue
            if not cands:
                _set("worker", busy=False, config=None, step=None, kind=None,
                     model=None, doc=None, page=None)
                # Nothing runnable, and the ranking `_candidates` just
                # published is what says WHY — a reason per step ("paused",
                # "not_ready", "step_failing", "idle", …), so the runs page can
                # tell a brake from an empty queue.
                #
                # It used to republish an EMPTY map here, which threw away
                # exactly that and left every node with no `sched` at all. The
                # comment promising the reasons has been sitting above the call
                # destroying them; it mattered little while "nothing runnable"
                # mostly meant "nothing to do", and it matters now that a held
                # step is a common reason for it. Seen on the deployed instance
                # as `step_failing` flickering in and out between polls.
                conn.close()
                _idle(POLL_IDLE if not models_paused else POLL_PAUSED)
                continue
            wait = _serve_one(conn, cands[0])
            conn.close()
            conn = None
            if wait is not None:
                _stop.wait(min(wait, POLL_ERROR))
        except Exception as exc:   # noqa: BLE001
            _set("worker", busy=False, last_error=str(exc))
            if conn is not None:
                try:
                    conn.close()
                except Exception:   # noqa: BLE001
                    pass
            _log.exception("pipeline worker error")
            _stop.wait(POLL_ERROR)


def _refresh_readiness(ready: dict[str, bool]) -> dict[str, bool]:
    """Ask the plugins and the capability registry what can run now; returns
    the snapshot, published when it changed."""
    from mpa_corpus import capabilities, plugins as contract

    # What each plugin can do right now, at most every `READY_TTL`.
    # Asked here and not only by the status route, because a step whose
    # plugin has just lost the binary it needs is one this loop must
    # not hand work to — a report nobody fetches holds nothing back.
    contract.refresh_readiness()
    # What is installed here, for the display. The SCHEDULING asks the
    # registry per node (`NodeType.requires`); this only publishes the
    # answers, and says so in the log when one changes.
    now = capabilities.snapshot()
    if now != ready:
        for name, there in now.items():
            if ready.get(name) is not there:
                _log.info("capability %s: %s", name,
                          "available" if there else "not available")
        ready = now
        with _lock:
            _state["ready"] = dict(now)
    return ready


def _reconcile_runs(conn, ledger: list[dict]) -> bool:
    """Open or close every run of the ledger by its count; whether one was
    reopened."""
    from mpa_corpus import runs

    reopened = False
    for entry in ledger:
        if not (entry["complete"] or entry["pending"]):
            continue        # zero from half a sweep is not zero
        moved = runs.reconcile(conn, entry["pipeline"], entry["run"],
                               entry["pending"], adopted=entry["adopted"])
        reopened = reopened or moved == "reopened"
    return reopened


def _serve_one(conn, chosen: dict) -> float | None:
    """Run the chosen slice and charge its outcome to its step; returns how
    long the loop waits when the slice threw."""
    try:
        processed = _run_slice(conn, chosen)
    except Exception as exc:   # noqa: BLE001
        return _slice_threw(chosen, exc)
    if not processed and (_was_held(chosen) or _found_nothing_owed(chosen)):
        _set("worker", busy=False)
    elif not processed:
        _slice_did_nothing(chosen)
    else:
        _clear_failure(chosen)
    return None


def _found_nothing_owed(chosen: dict) -> bool:
    """A slice that did nothing because there was nothing for it: the backlog
    was behind (`settle` corrected it), or another slice of the step holds
    the work (`backlog.claim`). Neither is the step's failure."""
    return bool(chosen.get("_empty") or chosen.get("_crowded"))


def _slice_threw(chosen: dict, exc: Exception) -> float:
    """Hold the step whose slice threw; returns how long."""
    # Charged to the STEP, not to the worker. The loop is otherwise
    # guaranteed to pick this same candidate again — throwing
    # changes no score — so a condition that does not clear on its
    # own spins here for ever, records nothing, and holds up every
    # other pipeline in the deployment.
    wait = _hold_after_failure(chosen, exc)
    visible_error = str(exc) if _is_the_steps_fault(exc) else None
    _set("worker", busy=False, last_error=visible_error)
    _log.warning("step %s [%s] failed, held for %ds: %s",
                 chosen["node"]["node_id"],
                 chosen["pipeline"]["name"], wait, exc)
    return wait


def _slice_did_nothing(chosen: dict) -> None:
    """Hold the step whose slice claimed work and delivered none."""
    # The step claimed work and delivered none. Two ways to get
    # here and both want the same answer: every item it was handed
    # failed UNCHARGED (the guard's "nothing has succeeded yet"
    # arm, below the three in a row that raise), or the items were
    # gone by the time it looked.
    #
    # Charged to the STEP, like a slice that threw, for the reason
    # a throw is: a slice that did nothing changes no score, so
    # this same candidate is picked again immediately. And NOT
    # slept off here — the wait punished the whole worker for one
    # degenerate step, fifteen seconds of idle GPU with a dozen
    # runnable steps behind it. Held, re-ranked, next candidate.
    # If it was the only one, the ranking says so on the next pass
    # and the loop waits there, where waiting is right.
    wait = _hold_after_failure(
        chosen, RuntimeError("slice produced nothing"))
    _set("worker", busy=False)
    _log.info("step %s [%s] produced nothing, held for %ds",
              chosen["node"]["node_id"], chosen["pipeline"]["name"],
              wait)


# --- lifecycle ---------------------------------------------------------------


def _resource_of(candidate: dict) -> str:
    """What a slice occupies while it runs.

    A model step occupies its service (or the GPU group that service shares).
    A step without a model occupies the machine that does the work: a plugin's
    kind its plugin, which is a service of its own with its own threads, and an
    engine kind this host's CPU. Plugin steps used to count against the host's
    `scheduler_cpu_slots` as well, so one long `pdf:figures` slice held off the
    splitting of every Word document — two machines queued behind one counter."""
    from mpa_corpus import plugins as contract
    model = candidate.get("model")
    if not model:
        kind = str(candidate["node"].get("kind") or "")
        if contract.KIND_SEP in kind:
            return "plugin:" + kind.split(contract.KIND_SEP, 1)[0]
        return "cpu"
    group = dict(runtime.config().scheduler_resource_groups).get(model)
    if group:
        return "gpu:" + group
    return runtime.chat().service_of(model) or model


def _is_cpu_bound(resource: str) -> bool:
    """A resource that takes `scheduler_cpu_slots` slices at once."""
    return resource == "cpu" or resource.startswith("plugin:")


def _capacity(resource: str, cpu_slots: int) -> int:
    """How many slices a resource takes at once.

    A model service takes one unless the deployment names it in
    `scheduler_service_slices`, by service or by GPU group. One is right for a
    generative service, where a single slice's calls already fill the engine.
    It is wrong for a pooling one: an embedding engine with continuous batching
    sat idle in 42 % of its ten-second windows on the house installation
    (2026-12-18), between the slices of four projections taking turns at its
    one slot — the gaps a second requester fills."""
    if _is_cpu_bound(resource):
        return cpu_slots
    named = dict(runtime.config().scheduler_service_slices)
    return max(1, int(named.get(resource.removeprefix("gpu:"), 1)))


def _can_dispatch(candidate: dict, active: list[dict], cpu_slots: int,
                  step_slices: int = 1) -> bool:
    if held_back():
        return False
    # Planning may overlap the completion of a failed slice. Honour the hold
    # that collecting that slice installed after the candidate was selected.
    if candidate.get("run_id") is not None and _held_until(
            candidate["run_id"], candidate["node"]["node_id"]):
        return False
    # A fingerprint is shared across runs: its slices write the same rows.
    # More than one at once only for a kind that works item by item, up to
    # `step_slices`, and only while the backlog has work none of them holds
    # (`backlog.claim`); every other kind keeps one writer.
    key = candidate["node"]["step_key"]
    beside = sum(c["node"]["step_key"] == key for c in active)
    if beside and not _may_add_slice(candidate, _slices_of(candidate, active),
                                     step_slices):
        return False
    resource = _resource_of(candidate)
    occupied = sum(_resource_of(c) == resource for c in active)
    return occupied < _capacity(resource, cpu_slots)


def _slices_of(candidate: dict, active: list[dict]) -> int:
    """How many slices the candidate's own step has running: its fingerprint
    IN ITS RUN.

    The ceiling (`MPA_SCHEDULER_STEP_SLICES`) is a budget per step, and two
    pipelines that share a node — every divider, since the rebuild keeps their
    fingerprints — are two steps with work of their own, in different groups'
    files. Counted per fingerprint, as until 2026-12-20, the run that started
    first took the ceiling and the other waited behind it. What IS shared per
    fingerprint stays so: the leases (`backlog.claim`), since one fingerprint
    has one result per file, and one writer for a kind that is not item-wise
    (`_can_dispatch`)."""
    key, run = candidate["node"]["step_key"], candidate.get("run_id")
    return sum(c["node"]["step_key"] == key and c.get("run_id") == run
               for c in active)


def _may_add_slice(candidate: dict, beside: int, step_slices: int) -> bool:
    """Whether a step that has `beside` slices running may have one more."""
    from mpa_corpus import backlog
    if not candidate.get("item_wise") or beside >= step_slices:
        return False
    return backlog.spare(candidate["run_id"], candidate["node"]["node_id"],
                         _step_key_of(candidate))


def _fair_candidates(candidates: list[dict], last_served: dict[str, float],
                     now: float, fairness_s: float) -> list[dict]:
    """Give waiting model steps a turn at the next slice boundary."""
    if fairness_s <= 0:
        return candidates
    live = {c['node']['step_key'] for c in candidates if c.get('model')}
    for key in list(last_served):
        if key not in live:
            del last_served[key]
    for key in live:
        last_served.setdefault(key, now)
    overdue = [c for c in candidates if c.get('model')
               and not c.get('failures')
               and now - last_served[c['node']['step_key']] >= fairness_s]
    overdue.sort(key=lambda c: last_served[c['node']['step_key']])
    selected = {id(c) for c in overdue}
    return overdue + [c for c in candidates if id(c) not in selected]


def _parallel_pipeline_loop() -> None:
    """One planner, independent connections, bounded work per resident model."""
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

    cfg = runtime.config()
    active: dict = {}
    last_served: dict[str, float] = {}

    with ThreadPoolExecutor(max_workers=cfg.scheduler_workers,
                            thread_name_prefix="pipeline") as pool:
        while not _stop.is_set():
            _collect_slices(active)
            if len(active) >= cfg.scheduler_workers:
                # Every slot busy, no planning pass — and still a line in the
                # log, or a planner held up by its own slices is silent.
                _report()
                wait(active, timeout=1, return_when=FIRST_COMPLETED)
                continue
            conn = None
            try:
                _parallel_readiness()
                conn = runtime.connect()
                candidates, paused = _plan_parallel(conn, active)
                conn.close()
                conn = None
                # A slice may finish while the planner counts other steps.
                # Release its slot now; waiting for another full planning pass
                # leaves a resident model without work despite a ready queue.
                _collect_slices(active)
                _dispatch_slices(pool, active, candidates, last_served, cfg)
                _set("worker", busy=bool(active))
                if active:
                    wait(active, timeout=2, return_when=FIRST_COMPLETED)
                else:
                    # `_idle` and not a plain wait: the end of a demand
                    # (`giving_way`) and a chat upload (`wake`) cut it short.
                    _idle(POLL_PAUSED if paused else POLL_IDLE)
            except Exception as exc:
                if conn is not None:
                    conn.close()
                _set("worker", last_error=str(exc))
                _log.exception("parallel pipeline planning failed")
                _stop.wait(POLL_ERROR)
        # No new work after stop. Finish all admitted slices before releasing
        # their fingerprints so a subsequent start cannot duplicate a writer.
        for future in active:
            future.cancel()
    _collect_slices(active)


def _execute_slice(candidate: dict) -> int:
    """One slice of the parallel planner, on a connection of its own."""
    conn = runtime.connect()
    try:
        return _run_slice(conn, candidate)
    finally:
        conn.close()


def _collect_slices(active: dict) -> None:
    """Take the finished slices out of `active` and charge each outcome to
    its step."""
    for future, candidate in list(active.items()):
        if not future.done():
            continue
        del active[future]
        try:
            processed = future.result()
            if processed:
                _clear_failure(candidate)
            elif _found_nothing_owed(candidate):
                pass        # the backlog was behind, or another slice has it
            elif not _was_held(candidate):
                _hold_after_failure(candidate, RuntimeError("slice produced nothing"))
        except Exception as exc:
            held = _hold_after_failure(candidate, exc)
            _log.warning("step %s [%s] held for %ds: %s",
                         candidate["node"]["node_id"],
                         candidate["pipeline"]["name"], held, exc)
            if _is_the_steps_fault(exc):
                _set("worker", last_error=str(exc))
    _set("worker", busy=bool(active))


def _parallel_readiness() -> None:
    """What can run now, asked before each planning pass."""
    from mpa_corpus import backlog, capabilities, plugins as contract

    contract.refresh_readiness()
    # A backlog thread that died is started again (and says so),
    # rather than leaving every step `counting` for good.
    backlog.start()
    with _lock:
        _state["ready"] = capabilities.snapshot()


def _plan_parallel(conn, active: dict) -> tuple[list[dict], bool]:
    """One planning pass of the parallel planner: the ranked candidates, and
    whether the models are paused. Reconciles every run no slice is in."""
    from mpa_corpus import runs
    from mpa_corpus import settings as app_settings

    # A retired step is collected only when no slice can still
    # publish it. Pausing dispatch does not interrupt a writer.
    if not active:
        _sweep_orphans(conn)
    paused = app_settings.get_settings(conn).get("models_paused") == "1"
    candidates, ledger = _candidates(conn, _loaded_models(), paused)
    active_runs = {c["run_id"] for c in active.values()}
    for entry in ledger:
        if int(entry["run"]["id"]) not in active_runs \
                and (entry["complete"] or entry["pending"]):
            runs.reconcile(conn, entry["pipeline"], entry["run"],
                           entry["pending"], adopted=entry["adopted"])
    return candidates, paused


def _dispatch_slices(pool, active: dict, candidates: list[dict],
                     last_served: dict[str, float], cfg) -> None:
    """Admit candidates into the free slots, fairly: every step its first
    slice before any step a second, a second before a third
    (`scheduler_step_slices`), so a step at the head of the ranking does not
    take every slot of its resource while the next one waits for its first."""
    from mpa_corpus.parallel import workers_for

    fair = _fair_candidates(candidates, last_served, time.monotonic(),
                            cfg.scheduler_fairness_s)
    for turn in range(max(1, cfg.scheduler_step_slices)):
        for candidate in fair:
            if len(active) >= cfg.scheduler_workers:
                return
            if turn and not candidate.get("item_wise"):
                continue
            if not _can_dispatch(candidate, list(active.values()),
                                 cfg.scheduler_cpu_slots,
                                 cfg.scheduler_step_slices):
                continue
            candidate = dict(candidate)
            candidate["batch"] = max(candidate["batch"],
                                     2 * workers_for(candidate["node"]["kind"]))
            # When it was admitted: a failure a sibling slice charged after
            # this is the same condition, not a second one (`_hold_after_failure`).
            candidate["_admitted_at"] = time.time()
            if candidate.get('model'):
                last_served[candidate['node']['step_key']] = time.monotonic()
            active[pool.submit(_execute_slice, candidate)] = candidate
    _say_why_no_more(fair, active, cfg)


#: Per step (run and fingerprint), the last reason it was refused a further
#: slice — so the log says it when it changes and not on every pass.
_no_more_told: dict[str, str | None] = {}


def _why_no_more(candidate: dict, active: list[dict], cfg) -> str | None:
    """Why an item-wise step has no further slice after this pass; None if
    nothing stopped it (the pass ended first)."""
    from mpa_corpus import backlog
    key = candidate["node"]["step_key"]
    beside = sum(c["node"]["step_key"] == key for c in active)
    if _slices_of(candidate, active) >= cfg.scheduler_step_slices:
        return "ceiling"
    if beside and not backlog.spare(candidate["run_id"],
                                    candidate["node"]["node_id"],
                                    _step_key_of(candidate)):
        return "no_spare_work"
    if len(active) >= cfg.scheduler_workers:
        return "workers_full"
    resource = _resource_of(candidate)
    occupied = sum(_resource_of(c) == resource for c in active)
    if occupied >= _capacity(resource, cfg.scheduler_cpu_slots):
        return "resource_full"
    if candidate.get("run_id") is not None and _held_until(
            candidate["run_id"], candidate["node"]["node_id"]):
        return "held"
    return None


def _say_why_no_more(fair: list[dict], active: dict, cfg) -> None:
    """Put on each item-wise step's schedule line how many slices it has and
    why not more (`step_slices`), and log the reason when it changes."""
    from mpa_corpus import backlog
    if cfg.scheduler_step_slices <= 1:
        return          # one writer per step: nothing to explain
    running = list(active.values())
    lines = []
    for candidate in fair:
        if not candidate.get("item_wise"):
            continue
        key = candidate["node"]["step_key"]
        reason = _why_no_more(candidate, running, cfg)
        line = {"running": _slices_of(candidate, running),
                "ceiling": cfg.scheduler_step_slices, "refused": reason}
        if reason == "no_spare_work":
            line["lease"] = backlog.lease_state(
                candidate["run_id"], candidate["node"]["node_id"],
                _step_key_of(candidate))
        lines.append((candidate, line))
        told = f"{candidate.get('run_id')}:{key}"
        if _no_more_told.get(told, "") != reason:
            _no_more_told[told] = reason
            _log.info("planner: %s has %d of %d slices%s%s",
                      candidate["node"].get("label") or candidate["node"]["node_id"],
                      line["running"], line["ceiling"],
                      f", no more: {reason}" if reason else "",
                      f" {line['lease']}" if "lease" in line else "")
    with _lock:
        nodes = _state["schedule"].get("nodes", {})
        for candidate, line in lines:
            entry = nodes.get(f"{candidate['run_id']}:{candidate['node']['node_id']}")
            if entry is not None:
                entry["step_slices"] = line


def start() -> None:
    """Start the worker threads (idempotent). No-op if disabled by env."""
    if not _enabled():
        _log.info("analysis worker disabled (MPA_ANALYSIS_WORKER=0)")
        return
    _threads[:] = [th for th in _threads if th.is_alive()]
    if _threads:
        return
    from mpa_corpus import backlog, settings
    set_background_paused(settings.get_setting("background_paused") == "1")
    _stop.clear()
    backlog.start()
    from mpa_corpus import result_files
    for name, target in (("index", _index_loop), ("pipeline", _pipeline_loop),
                         ("reconcile", _reconcile_loop),
                         # Once per start: the file of every result row
                         # written before the column existed.
                         ("result-files",
                          lambda: result_files.backfill_in_background(_stop))):
        th = threading.Thread(target=target, name=f"analysis-{name}", daemon=True)
        th.start()
        _threads.append(th)
    _log.info("analysis worker started (index + pipeline scheduler + reconcile)")


def stop(timeout: float = 3.0) -> None:
    """Signal the threads to stop and wait briefly (they are daemon threads, so
    a stuck LLM call cannot block shutdown)."""
    from mpa_corpus import backlog
    _stop.set()
    backlog.stop(timeout)
    for th in _threads:
        th.join(timeout=timeout)
    _threads[:] = [th for th in _threads if th.is_alive()]
