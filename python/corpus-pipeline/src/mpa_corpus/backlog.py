"""What every step still owes, per file — the scheduler's backlog.

The scheduler ranked its steps by counting each one's open work over the whole
corpus on every pass, and handed out nothing until the last count was in. On
8040 (2026-10-27) a pass took longer than the slices it was planning: Postgres
on three cores, the host idle, nine results a minute. Every fix to the SQL
only shrank the constant in front of corpus × steps × passes.

This keeps the answer instead of asking it again. Per (run, step), per file:
the items it owes, how many of those stumbled, and how many it is responsible
for at all (`work.open_by_file`, `work.scope_by_file` — the derivation
narrowed to some files). Three ways it moves:

* A SWEEP asks it of every file, newest first, in chunks of a file-id range.
  A chunk starts at `SWEEP_START` files and doubles while one stays under
  `SWEEP_TARGET_S`, so a corpus of 168k files is a few dozen queries per step
  and the newest files are known after the first. A new entry is swept; so is
  every entry again after `AUDIT_S` — the backstop for a change the feed
  never reported. Sweeps run on threads of their own
  (`EngineConfig.backlog_sweep_threads`).
* A DELTA asks it again of the files that changed (`mpa_corpus.changes`, the
  feed the database fills). The steady state: a slice writes, its files come
  back through the feed, every entry asks about those files only. The feed
  has its own thread and never waits behind a sweep.
* A SETTLE is a slice finding nothing in the files it was offered
  (`files_for`): those files owe nothing, written down at once.

A slice CLAIMS the files it takes its work from (`claim`, `release`): a lease
per file, per fingerprint, so that two slices of one step can run beside each
other on disjoint files (`scheduler_step_slices`). Without it two slices were
offered the same newest-first files and selected the same items, and the
scheduler stood in for the missing lease with "one writer per fingerprint" —
measured on 2026-12-17, one slice per step and never two, with free slots and
plugin pods idle beside them. Per file and not per item: a plugin caches a
parsed document and its bytes per process, and a file whose parts went to two
slices would be fetched and parsed twice.

Every value carries the tick of the feed it was computed after (`_Entry.put`):
an answer computed before a change was taken never replaces one computed after
it. A write is taken from the feed only once it is committed, and taking it
moves the tick, so whatever missed it is followed by a delta that did not.

The scheduler only reads counts (`read`, `files_for`): its pass is memory, and
a count that takes minutes holds up nothing but its own step. A run is complete
only when every entry of it has been swept end to end — `runs.reconcile`
closes a run on zero, and zero from half a sweep is not zero. Entries live as
long as the planner reads them (`retain`), however long its slots are busy.

What the numbers are doing is said, not inferred (`status`, a heartbeat line
every `HEARTBEAT_S`, a line per finished sweep): on 8040 a sweep that would
have taken a day sat behind a run that neither dispatched nor closed, and
nothing in the log said so.

A FINISHED run (the adopted one, `done` or `stopped`, which the planner reads
so that a file arriving after it is noticed) needs no sweep to answer that: it
was swept to nothing, and every change since comes through the feed. What
says so is the one thing stored here (`backlog_clean`): per step of a finished
run that is complete with nothing open, the digest of its statement and when
its last sweep ended. A restart restores such a step (`_restore`) instead of
sweeping the corpus for it; one without a mark, with another statement or with
a sweep older than `AUDIT_S` is swept as before, after every step of a running
run. On the house installation (2026-12-18) the finished run's steps were half
of every recount, the two slowest statements of the pass among them, and seven
rollouts a day paid it seven times. It holds because nothing is forgotten
unseen: a change is acknowledged only after it was applied (`changes.ack`),
the marks are rewritten before every acknowledgement (`_sync_marks`), so a
step that gained open work, was dropped or changed its statement loses its
mark first, and the feed takes nothing until the planner's first pass has
registered its steps (`retain`). Every other count lives in memory, and a
restart sweeps it again, newest files first.
"""
from __future__ import annotations

import logging
import threading
import time
from array import array
from dataclasses import dataclass, field

_log = logging.getLogger(__name__)

#: Files in a sweep's first chunk — what makes the newest files known fast.
SWEEP_START = 500
#: A chunk grows (doubles) while one takes less than half of this, and halves
#: when one takes more than twice.
SWEEP_TARGET_S = 15.0
SWEEP_MAX = 100_000
#: A chunk slower than this is logged with its statement, once per step, so
#: the plan can be asked for (`EXPLAIN`) without rebuilding the query by hand.
SLOW_CHUNK_S = 60.0
#: Changed files one delta query asks about.
DELTA_FILES = 500
#: A take naming at least this many files is swept again rather than asked
#: about file by file (`_absorb`). A sweep reads ranges of file ids, a delta
#: an IN list per `DELTA_FILES`; on the house installation (2026-12-18) a full
#: pass of 86 steps took 221 s, while the deltas of a 12,128-file recompute
#: ramped the fleet for twenty minutes, one step after another on one thread.
RESWEEP_FILES = 5_000
#: How long a swept entry is trusted before it is swept again. The feed is
#: the mechanism, this is the backstop: a write the triggers do not see is
#: corrected within this long. A sweep of a large corpus is not free, so not
#: often.
AUDIT_S = 24 * 3600.0
#: How long a thread rests when it has nothing to do.
IDLE_S = 1.0
#: How often the feed thread says how things stand.
HEARTBEAT_S = 300.0
#: A slice is offered files until their untouched items fill its batch this
#: many times over (`files_for`), and never more than `OFFER_MAX` files.
OFFER_FACTOR = 4
OFFER_MAX = 2000
#: How long a lease holds without its slice releasing it. Every slice releases
#: its lease when it ends, failed or not (`scheduler._run_slice`); this is the
#: backstop for one that never does, so its files are not stranded for the
#: life of the run. Longer than any slice: a lease that ran out under a slice
#: still working would let a second slice take the same items.
LEASE_S = 6 * 3600.0


@dataclass(frozen=True)
class Reading:
    """What one step owes, as far as the backlog knows. `complete` is false
    while its sweep has not reached every file yet: `pending` is then what
    has been found so far, enough to dispatch on and not enough to close."""
    pending: int
    complete: bool


@dataclass(frozen=True)
class Lease:
    """The files a slice took its work from, held for it until it ends.
    `files` None: the backlog knew nothing about the step, and the slice holds
    the WHOLE step — it asks the corpus, which any other slice would too."""
    step_key: str
    token: int
    files: tuple[int, ...] | None


#: File ids per block of `_Counts.owing`.
BLOCK = 1024


class _Counts:
    """Per file id: open, stumbling, scope and the tick that set them. Arrays
    indexed by file id — a dict of tuples per step was hundreds of megabytes
    for a corpus of 168k files.

    `owing` counts per block of `BLOCK` file ids how many owe something, so
    the files that do are walked newest first without walking every id
    (`owing_newest_first`): `_choose` did that, under the lock, on every
    offer, over 400,000 ids on the house installation (2026-12-18)."""

    def __init__(self) -> None:
        self.open = array("I")
        self.stumbling = array("I")
        self.scope = array("I")
        self.stamp = array("q")
        self.owing = array("I")
        self.open_total = 0
        self.scope_total = 0

    def _fit(self, file_id: int) -> None:
        size = len(self.open)
        if file_id < size:
            return
        grow = max(file_id + 1, size * 2, BLOCK) - size
        grow += -(size + grow) % BLOCK          # whole blocks
        self.open.extend(array("I", [0]) * grow)
        self.stumbling.extend(array("I", [0]) * grow)
        self.scope.extend(array("I", [0]) * grow)
        self.stamp.extend(array("q", [-1]) * grow)
        self.owing.extend(array("I", [0]) * (len(self.open) // BLOCK
                                             - len(self.owing)))

    def owing_newest_first(self):
        """The file ids that owe something, highest first."""
        for block in range(len(self.owing) - 1, -1, -1):
            if not self.owing[block]:
                continue
            for file_id in range((block + 1) * BLOCK - 1, block * BLOCK - 1, -1):
                if self.open[file_id]:
                    yield file_id

    def put(self, file_id: int, open_: int, stumbling: int, scope: int,
            at: int) -> None:
        self._fit(file_id)
        if self.stamp[file_id] > at:
            return          # answered after a later change already
        self.stamp[file_id] = at
        self.open_total += open_ - self.open[file_id]
        self.scope_total += scope - self.scope[file_id]
        if bool(open_) != bool(self.open[file_id]):
            self.owing[file_id // BLOCK] += 1 if open_ else -1
        self.open[file_id] = open_
        self.stumbling[file_id] = stumbling
        self.scope[file_id] = scope

    def owes(self, file_id: int) -> int:
        return self.open[file_id] if file_id < len(self.open) else 0


@dataclass
class _Entry:
    key: tuple[int, str]
    pipeline: dict
    node: dict
    active: bool
    signature: tuple
    counts: _Counts = field(default_factory=_Counts)
    finished: bool = False          # its run is not computing (done, stopped)
    digest: str = ""                # of the signature, what a mark names
    todo: set[int] = field(default_factory=set)
    below: int | None = None        # the sweep has the files with ids < this left
    chunk: int = 0                  # files the next chunk asks about
    resweep: bool = True
    complete: bool = False
    sweeping: bool = False          # a sweep thread holds it
    swept_at: float = 0.0
    chunk_at: float = 0.0
    started: float = 0.0
    chunks: int = 0
    last_chunk_s: float = 0.0
    told_slow: bool = False
    swept_wall: float = 0.0         # wall clock of the last full sweep
    restart: bool = False           # sweep again from the top once the
                                    # chunk a thread is asking is recorded
    restoring: bool = False         # waits for `_restore` to read its mark
    restored: bool = False          # complete by its mark, not by a sweep:
                                    # open is exact, scope is not known

    @property
    def label(self) -> str:
        return f"{self.node.get('label') or self.node['node_id']} (run {self.key[0]})"


_lock = threading.Lock()
_entries: dict[tuple[int, str], _Entry] = {}
_tick = 0
#: Per fingerprint: leased file id -> (lease token, monotonic expiry). Keyed
#: by the step key and not by (run, node): two runs that share a fingerprint
#: write the same rows.
_leases: dict[str, dict[int, tuple[int, float]]] = {}
#: Per fingerprint: the lease that holds the whole step, (token, expiry).
_whole: dict[str, tuple[int, float]] = {}
_lease_seq = 0
_threads: list[threading.Thread] = []
_stop = threading.Event()
_feed_wake = threading.Event()
_sweep_wake = threading.Event()
#: The marks a restart found (`backlog_clean`), until a step claims its own;
#: None until read. A mark no registered step claimed before the first change
#: was acknowledged is trusted no more (`_sync_marks`).
_stored: dict[tuple[int, str], tuple[str, float]] | None = None
#: What the table holds as far as this process wrote it.
_synced: dict[tuple[int, str], tuple[str, float]] | None = None
#: The planner has read every step once (`retain`): the feed may take.
_registered = False
_stats = {"taken": 0, "deltas": 0, "delta_s": 0.0, "last_take_at": None,
          "chunks": 0, "chunk_s": 0.0, "slowest_chunk_s": 0.0,
          "errors": 0, "last_error": None}


def running() -> bool:
    return any(t.is_alive() for t in _threads)


def tracks(pipeline: dict, node: dict) -> bool:
    """Whether this step's work can be kept per file: its items say which
    file they belong to. Every type does today; one that does not is counted
    the old way, whole (`scheduler._candidates`)."""
    from mpa_corpus import work
    try:
        return work.file_column(work.item_type(pipeline, node)) is not None
    except Exception:      # noqa: BLE001 -- an unresolvable node is counted whole
        return False


def _digest(signature: tuple) -> str:
    import hashlib
    return hashlib.blake2b(repr(signature).encode(), digest_size=16).hexdigest()


def _signature(pipeline: dict, node: dict, active: bool) -> tuple | None:
    """The derivation itself. A changed graph, gate, domain or live flag is a
    different statement, and an answer to the old one is not kept."""
    from mpa_corpus import work
    built = work.pending_sql(pipeline, node, active=active)
    if built is None:
        return None
    sql, params = built
    return (sql, tuple(params))


def read(run_id: int, pipeline: dict, node: dict, active: bool,
         finished: bool = False) -> Reading | None:
    """What a step owes, None while nothing is known yet. Registers the step
    on the first read; the threads sweep it from then on. `finished`: its run
    is not computing — restored from its mark where it has one, otherwise
    swept after every step of a running run."""
    signature = _signature(pipeline, node, active)
    if signature is None:
        return Reading(0, True)
    key = (int(run_id), node["node_id"])
    with _lock:
        entry = _entries.get(key)
        if entry is None or entry.signature != signature:
            if entry is not None and _stored is not None:
                _stored.pop(key, None)      # a mark of the old statement
            entry = _entries[key] = _Entry(key, pipeline, node, active,
                                           signature, finished=finished,
                                           digest=_digest(signature))
            if finished:
                entry.resweep, entry.restoring = False, True
                _feed_wake.set()
            else:
                _sweep_wake.set()
        elif entry.finished != finished:
            entry.finished = finished
            if not finished and entry.restored:
                # Reopened: what it owes is exact, its scope is not, and the
                # run page reads that from here.
                entry.resweep = True
                _sweep_wake.set()
        entry.pipeline, entry.node = pipeline, node
        total = entry.counts.open_total
        if not entry.complete and not total:
            return None
        return Reading(total, entry.complete)


def retain(keys) -> None:
    """Keep exactly these entries — the ones the planner read on its last
    full pass. An entry of a run that closed or went is dropped here, and
    only here: not after a time, because a planner whose slots are all busy
    does not read for as long as they are."""
    global _registered
    keep = {(int(r), n) for r, n in keys}
    with _lock:
        for key in [k for k in _entries if k not in keep]:
            del _entries[key]
            if _stored is not None:
                _stored.pop(key, None)
        _registered = True


def progress(pipeline: dict, node: dict, active: bool) -> dict | None:
    """done/total/pending for a step over the whole corpus, as `work.progress`
    counts them — from any swept entry asking the same thing, None where
    there is none. What the run page and a closing run read instead of
    counting the corpus again."""
    try:
        signature = _signature(pipeline, node, active)
    except Exception:      # noqa: BLE001 -- not answerable here, count it
        return None
    if signature is None:
        return None
    with _lock:
        for entry in _entries.values():
            if entry.complete and not entry.restored \
                    and entry.signature == signature:
                counts = entry.counts
                return {"total": counts.scope_total,
                        "done": max(0, counts.scope_total - counts.open_total),
                        "pending": counts.open_total}
    return None


def files_for(run_id: int, node_id: str, batch: int) -> list[int] | None:
    """The files a slice of `batch` items takes its work from — newest first,
    until their untouched items fill the batch `OFFER_FACTOR` times over, and
    the priority files first. None when the backlog knows nothing about the
    step (the slice then asks the corpus, as it did before). Claims nothing:
    a slice takes its files through `claim`."""
    with _lock:
        entry = _known(run_id, node_id)
        if entry is None:
            return None
        return _choose(entry.counts, batch, ())


def _known(run_id: int, node_id: str) -> "_Entry | None":
    """The entry of a step whose counts can be handed out. Under `_lock`."""
    entry = _entries.get((int(run_id), node_id))
    if entry is None or (not entry.complete and not entry.counts.open_total):
        return None
    return entry


def _choose(counts: _Counts, batch: int, skip) -> list[int]:
    """`files_for`'s choice, passing over the files in `skip`. Under `_lock`."""
    from mpa_corpus import runtime
    priority = [f for f in runtime.config().priority_file_ids
                if counts.owes(f) and f not in skip]
    chosen = list(priority)
    untouched = sum(counts.open[f] - counts.stumbling[f] for f in priority)
    for file_id in counts.owing_newest_first():
        if untouched >= batch * OFFER_FACTOR or len(chosen) >= OFFER_MAX:
            break
        if file_id in priority or file_id in skip:
            continue
        chosen.append(file_id)
        untouched += counts.open[file_id] - counts.stumbling[file_id]
    return chosen


def _held_files(step_key: str, now: float) -> dict[int, tuple[int, float]]:
    """The live file leases of a fingerprint, expired ones dropped (and said).
    Under `_lock`."""
    held = _leases.get(step_key)
    if not held:
        return {}
    lapsed = [f for f, (_, until) in held.items() if until <= now]
    for file_id in lapsed:
        del held[file_id]
    if lapsed:
        _log.warning("backlog: %d leased files of step %s lapsed unreleased",
                     len(lapsed), step_key)
    if not held:
        _leases.pop(step_key, None)
    return held


def _whole_held(step_key: str, now: float) -> bool:
    """Whether a lease holds the whole step. Under `_lock`."""
    whole = _whole.get(step_key)
    if whole is not None and whole[1] <= now:
        _log.warning("backlog: the lease on all of step %s lapsed unreleased",
                     step_key)
        del _whole[step_key]
        whole = None
    return whole is not None


def claim(run_id: int, node_id: str, step_key: str,
          batch: int) -> Lease | None:
    """Choose the files a slice takes its work from, as `files_for` does,
    passing over the files another slice of the same fingerprint holds, and
    hold them for this one until `release`.

    None: nothing for this slice — another holds the whole step, or holds
    files of a step the backlog knows nothing about (the corpus would hand
    both the same items), or holds everything that is owed. A lease with
    `files` None holds the whole step; one with no files is a step that owes
    nothing as far as the backlog knows."""
    global _lease_seq
    now = time.monotonic()
    with _lock:
        if _whole_held(step_key, now):
            return None
        held = _held_files(step_key, now)
        _lease_seq += 1
        token = _lease_seq
        entry = _known(run_id, node_id) if running() else None
        if entry is None:
            if held:
                return None
            _whole[step_key] = (token, now + LEASE_S)
            return Lease(step_key, token, None)
        chosen = _choose(entry.counts, batch, held)
        if not chosen and held:
            return None
        mine = _leases.setdefault(step_key, {}) if chosen else held
        for file_id in chosen:
            mine[file_id] = (token, now + LEASE_S)
        return Lease(step_key, token, tuple(chosen))


def narrow(lease: Lease | None, keep) -> Lease | None:
    """Hold only the files of `lease` in `keep` — the files a slice took its
    items from — and give the rest back at once. A slice is offered several
    batches' worth (`OFFER_FACTOR`) so that one whose first files turn out
    done still fills its batch; held until it ended, the files it never
    touched counted as held work, and `spare` refused a further slice with
    453 open items in 70 files and 32 slices allowed (2026-12-18)."""
    if lease is None or lease.files is None:
        return lease
    keep = {int(f) for f in keep}
    let_go = [f for f in lease.files if f not in keep]
    if not let_go:
        return lease
    release(Lease(lease.step_key, lease.token, tuple(let_go)))
    return Lease(lease.step_key, lease.token,
                 tuple(f for f in lease.files if f in keep))


def release(lease: Lease | None) -> None:
    """Give back what a slice held — when it ends, however it ends."""
    if lease is None:
        return
    with _lock:
        if lease.files is None:
            if _whole.get(lease.step_key, (None,))[0] == lease.token:
                del _whole[lease.step_key]
            return
        held = _leases.get(lease.step_key)
        if not held:
            return
        for file_id in lease.files:
            if held.get(file_id, (None,))[0] == lease.token:
                del held[file_id]
        if not held:
            _leases.pop(lease.step_key, None)


def spare(run_id: int, node_id: str, step_key: str) -> bool:
    """Whether a further slice of this step would find work no running slice
    holds — what the scheduler asks before it adds one. Only for a step the
    backlog knows: of one it does not, a second slice would be handed the
    first one's items."""
    now = time.monotonic()
    with _lock:
        entry = _known(run_id, node_id) if running() else None
        if entry is None or _whole_held(step_key, now):
            return False
        counts = entry.counts
        held = _held_files(step_key, now)
        return counts.open_total > sum(counts.owes(f) for f in held)


def lease_state(run_id: int, node_id: str, step_key: str) -> dict:
    """What decides `spare`, said: whether the backlog knows the step, what it
    owes, what the slices of its fingerprint hold. For the schedule's line of
    a step that is refused a further slice."""
    now = time.monotonic()
    with _lock:
        entry = _entries.get((int(run_id), node_id))
        whole = _whole_held(step_key, now)
        held = _held_files(step_key, now)
        counts = entry.counts if entry is not None else None
        return {"running": running(),
                "known": entry is not None,
                "complete": bool(entry and entry.complete),
                "open": counts.open_total if counts else 0,
                "whole": whole,
                "leased_files": len(held),
                "held_open": sum(counts.owes(f) for f in held) if counts else 0}


def leased(step_key: str) -> int:
    """How many files are held for slices of this fingerprint now."""
    with _lock:
        return len(_leases.get(step_key) or ())


def has_priority(run_id: int, node_id: str) -> bool:
    """Whether a priority file (`priority_file_ids`) owes this step anything."""
    from mpa_corpus import runtime
    ids = runtime.config().priority_file_ids
    if not ids:
        return False
    with _lock:
        entry = _entries.get((int(run_id), node_id))
        return entry is not None and any(entry.counts.owes(f) for f in ids)


def tick() -> int:
    """The feed's tick now — taken before a query whose answer goes to
    `settle`."""
    with _lock:
        return _tick


def settle(run_id: int, node_id: str, files: list[int], at: int) -> None:
    """A slice offered these files found nothing in them (asked at tick
    `at`): they owe this step nothing. Their scope is not known from that,
    so it stays."""
    with _lock:
        entry = _entries.get((int(run_id), node_id))
        if entry is None:
            return
        counts = entry.counts
        for file_id in files:
            counts._fit(file_id)
            counts.put(file_id, 0, 0, counts.scope[file_id], at)


def status() -> dict:
    """How the backlog stands — for the scheduler's status and the log."""
    now = time.monotonic()
    with _lock:
        entries = list(_entries.values())
        stats = dict(_stats)
        sweeping = [{"step": e.label, "files_below": e.below,
                     "chunk": e.chunk, "chunks": e.chunks,
                     "for_s": round(now - e.started, 1),
                     "last_chunk_s": round(e.last_chunk_s, 1),
                     "open_so_far": e.counts.open_total}
                    for e in entries if e.below is not None]
        leased_files = sum(len(held) for held in _leases.values())
        whole_leases = len(_whole)
    taken = stats.pop("last_take_at")
    return {"threads": sum(t.is_alive() for t in _threads),
            "entries": len(entries),
            "complete": sum(e.complete for e in entries),
            "counting": sum(not e.complete and not e.counts.open_total
                            for e in entries),
            "finished": sum(e.finished for e in entries),
            "restored": sum(e.restored for e in entries),
            "sweeping": sweeping,
            "leased_files": leased_files, "whole_leases": whole_leases,
            "feed_age_s": None if taken is None else round(now - taken, 1),
            **stats}


# --- the threads -------------------------------------------------------------

def _sweep_threads() -> int:
    from mpa_corpus import runtime
    return max(1, int(runtime.config().backlog_sweep_threads))


def start() -> None:
    """The feed thread and `backlog_sweep_threads` sweep threads. Starts what
    is not running — also what died, which the scheduler asks for on every
    pass."""
    sweepers = _sweep_threads()
    if len(_threads) == 1 + sweepers and all(t.is_alive() for t in _threads):
        return
    if _threads and not all(t.is_alive() for t in _threads):
        _log.error("backlog: a thread had stopped, starting them again")
    stop(timeout=1.0)
    _stop.clear()
    _threads.append(threading.Thread(target=_loop, args=(_feed_turn, _feed_wake),
                                     name="backlog-feed", daemon=True))
    for i in range(sweepers):
        _threads.append(threading.Thread(target=_loop,
                                         args=(_sweep_once, _sweep_wake),
                                         name=f"backlog-sweep-{i}", daemon=True))
    for thread in _threads:
        thread.start()


def stop(timeout: float = 3.0) -> None:
    _stop.set()
    _feed_wake.set()
    _sweep_wake.set()
    for thread in _threads:
        thread.join(timeout)
    _threads.clear()


def reset() -> None:
    """Forget everything, as a restart does (tests)."""
    global _tick, _stored, _synced, _registered
    with _lock:
        _entries.clear()
        _stored = _synced = None
        _registered = False
        _leases.clear()
        _whole.clear()
        _tick = 0
        _stats.update(taken=0, deltas=0, delta_s=0.0, last_take_at=None,
                      chunks=0, chunk_s=0.0, slowest_chunk_s=0.0, errors=0,
                      last_error=None)


def _loop(turn, wake: threading.Event) -> None:
    from mpa_corpus import runtime
    conn = None
    while not _stop.is_set():
        try:
            if conn is None:
                conn = runtime.connect()
            if not turn(conn):
                wake.wait(IDLE_S)
                wake.clear()
        except Exception as exc:      # noqa: BLE001 -- the thread outlives a bad query
            _log.exception("backlog: %s failed", threading.current_thread().name)
            with _lock:
                _stats["errors"] += 1
                _stats["last_error"] = str(exc)[:300]
            if conn is not None:
                try:
                    conn.close()
                except Exception:      # noqa: BLE001
                    pass
            conn = None
            _stop.wait(5.0)
    if conn is not None:
        conn.close()


def step(conn) -> bool:
    """The feed, then one sweep chunk, on the caller's thread. True if it did
    anything. What a test drives instead of the threads; it takes from the
    feed without waiting for the planner's first pass."""
    took = _restore(conn)
    took = _absorb(conn) or took
    swept = _sweep_once(conn)
    return took or swept


_last_heartbeat = 0.0


def _feed_turn(conn) -> bool:
    global _last_heartbeat
    busy = _restore(conn)
    with _lock:
        registered = _registered
    # Nothing is taken before the planner read every step once: a change
    # taken then would reach no step of a finished run, and its mark would
    # still say it owes nothing.
    if registered:
        busy = _absorb(conn) or busy
    now = time.monotonic()
    if now - _last_heartbeat >= HEARTBEAT_S:
        _last_heartbeat = now
        _heartbeat()
    return busy


def _heartbeat() -> None:
    s = status()
    sweeping = "; ".join(
        f"{w['step']} below file {w['files_below']}, {w['chunks']} chunks"
        f" in {w['for_s']:.0f}s, last {w['last_chunk_s']:.0f}s"
        for w in s["sweeping"]) or "none"
    _log.info("backlog: %d steps (%d swept, %d counting, %d of finished runs,"
              " %d of them restored), feed took %d files,"
              " %d deltas in %.0fs, %d chunks in %.0fs (slowest %.0fs),"
              " %d errors; sweeping: %s",
              s["entries"], s["complete"], s["counting"], s["finished"],
              s["restored"], s["taken"],
              s["deltas"], s["delta_s"], s["chunks"], s["chunk_s"],
              s["slowest_chunk_s"], s["errors"], sweeping)
    with _lock:
        _stats.update(taken=0, deltas=0, delta_s=0.0, chunks=0, chunk_s=0.0,
                      slowest_chunk_s=0.0)


def _absorb(conn) -> bool:
    from mpa_corpus import changes, work
    global _tick
    ids, changed = changes.look(conn)
    with _lock:
        _tick += 1
        _stats["last_take_at"] = time.monotonic()
        _stats["taken"] += len(changed - {changes.EVERYTHING})
        if changes.EVERYTHING in changed:
            # Swept again, and not complete until it is: a project that just
            # came into a domain reads as owing nothing until the sweep gets
            # to its files, and a run must not close on that.
            changed.discard(changes.EVERYTHING)
            for entry in _entries.values():
                entry.resweep = True
                entry.complete = False
                entry.restoring = False     # its mark is no answer to this
                if _stored is not None:
                    _stored.pop(entry.key, None)
            _sweep_wake.set()
        if len(changed) >= RESWEEP_FILES:
            for entry in _entries.values():
                _sweep_again(entry)
            _log.info("backlog: %d files changed at once — %d steps swept"
                      " again instead of asked about each file",
                      len(changed), len(_entries))
            changed = set()
            _sweep_wake.set()
        for entry in _entries.values():
            entry.todo |= changed
        handed = set(_entries)      # the steps this turn's changes reached
        owed = [e for e in _entries.values() if e.todo]
    began = time.monotonic()
    for entry in owed:
        with _lock:
            files, entry.todo = sorted(entry.todo), set()
            at = _tick
        for start in range(0, len(files), DELTA_FILES):
            chunk = files[start:start + DELTA_FILES]
            _put(entry, _ask(conn, entry, work.Within(files=tuple(chunk))),
                 chunk, at)
    if owed:
        with _lock:
            _stats["deltas"] += len(owed)
            _stats["delta_s"] += time.monotonic() - began
    # Applied: the marks say so before the feed forgets what was applied.
    _sync_marks(conn, handed)
    if ids:
        changes.ack(conn, ids)
    return bool(changed) or bool(owed)


def _sweep_again(entry: _Entry) -> None:
    """Sweep this entry again from its newest file, and not complete until
    that pass is through — a stale zero must not close a run. What it knows
    stays and is dispatched on meanwhile; a pass that began before the change
    could have passed a changed file already, so one in progress starts over
    (after the chunk a thread is asking right now). Under `_lock`."""
    entry.complete = False
    entry.restoring = False         # its mark is no answer to this
    entry.todo = set()
    if _stored is not None:
        _stored.pop(entry.key, None)
    if entry.sweeping:
        entry.restart = True
    else:
        entry.below, entry.resweep = None, True


def _restore(conn) -> bool:
    """Read the marks once, and decide every step of a finished run waiting
    for its own: restored where the mark names its statement and is younger
    than `AUDIT_S`, swept otherwise. True if one was decided."""
    global _stored, _synced
    with _lock:
        loaded = _stored is not None
    if not loaded:
        rows = conn.execute("SELECT run_id, node_id, signature, swept_at"
                            " FROM backlog_clean").fetchall()
        conn.commit()
        marks = {(int(r[0]), str(r[1])): (str(r[2]), float(r[3]))
                 for r in rows}
        with _lock:
            _stored, _synced = dict(marks), dict(marks)
    now, wall = time.monotonic(), time.time()
    restored, swept = [], []
    with _lock:
        for entry in [e for e in _entries.values() if e.restoring]:
            entry.restoring = False
            mark = _stored.pop(entry.key, None)
            if entry.finished and mark is not None \
                    and mark[0] == entry.digest \
                    and 0 <= wall - mark[1] < AUDIT_S:
                entry.complete = entry.restored = True
                entry.swept_wall = mark[1]
                entry.swept_at = now - (wall - mark[1])
                restored.append(entry.label)
            else:
                entry.resweep = True
                swept.append(entry.label)
        if swept:
            _sweep_wake.set()
    if restored or swept:
        _log.info("backlog: %d steps of a finished run restored from their"
                  " mark, %d to sweep (no mark, another statement or older"
                  " than %.0fh)%s", len(restored), len(swept), AUDIT_S / 3600,
                  f": {', '.join(swept)}" if swept else "")
    return bool(restored or swept)


def _sync_marks(conn, handed: set) -> None:
    """Write the marks as they stand: every step of a finished run that is
    complete with nothing open, and the mark of one still waiting to read
    it, if the changes about to be acknowledged reached it (`handed`).
    Called before every acknowledgement, so a step that gained open work,
    was dropped or changed its statement has no mark by the time the change
    that did it is forgotten."""
    global _stored, _synced
    with _lock:
        waiting = {e.key for e in _entries.values()
                   if e.restoring and e.key in handed}
        desired = {key: mark for key, mark in (_stored or {}).items()
                   if key in waiting}
        for entry in _entries.values():
            if entry.finished and entry.complete and not entry.restoring \
                    and not entry.counts.open_total and entry.swept_wall:
                desired[entry.key] = (entry.digest, entry.swept_wall)
        # A mark nobody claimed before this acknowledgement missed it.
        if _stored is not None:
            _stored = {key: mark for key, mark in _stored.items()
                       if key in waiting}
        if desired == _synced:
            return
    conn.execute("DELETE FROM backlog_clean")
    if desired:
        conn.executemany(
            "INSERT INTO backlog_clean (run_id, node_id, signature, swept_at)"
            " VALUES (?, ?, ?, ?)",
            [(run_id, node_id, digest, at)
             for (run_id, node_id), (digest, at) in sorted(desired.items())])
    conn.commit()
    with _lock:
        _synced = desired


def _sweep_once(conn) -> bool:
    """One chunk of the sweep most behind. True if there was one."""
    from mpa_corpus import work
    entry = _claim_due_sweep(time.monotonic())
    if entry is None:
        return False
    try:
        low, high = _next_chunk(conn, entry)
        with _lock:
            at = _tick
        began = time.monotonic()
        found = _ask(conn, entry, work.Within(file_range=(low, high)))
        took = time.monotonic() - began
        if took > SLOW_CHUNK_S and not entry.told_slow:
            entry.told_slow = True
            _tell_slow(entry, work.Within(file_range=(low, high)), took)
        _put(entry, found, range(low, high + 1), at)
        if _record_chunk(entry, low, took):
            counts = entry.counts
            _log.info("backlog: %s swept in %d chunks, %.0fs: %d open, %d in"
                      " scope", entry.label, entry.chunks,
                      time.monotonic() - entry.started, counts.open_total,
                      counts.scope_total)
    finally:
        with _lock:
            entry.sweeping = False
    return True


def _claim_due_sweep(now: float) -> _Entry | None:
    """Mark the entry most behind as sweeping and return it, if any is due."""
    with _lock:
        for entry in _entries.values():
            if entry.complete and now - entry.swept_at > AUDIT_S:
                entry.resweep = True
        due = [e for e in _entries.values() if not e.sweeping
               and not e.restoring and (e.below is not None or e.resweep)]
        if not due:
            return None
        # A running run's step before a finished one's: the planner waits for
        # those, a finished run only for a file it has not seen. Then an
        # entry nobody has an answer for before an audit, and among equals
        # the one that waited longest — every step gets its newest files
        # asked before any step gets its oldest.
        entry = min(due, key=lambda e: (e.finished, e.complete, e.chunk_at))
        entry.sweeping = True
        if entry.below is None:
            # Every sweep starts small: the newest files are known first.
            entry.resweep = False
            entry.started, entry.chunks, entry.chunk = now, 0, SWEEP_START
    return entry


def _next_chunk(conn, entry: _Entry) -> tuple[int, int]:
    """The file-id range (low, high) of the entry's next chunk."""
    if entry.below is None:
        top = conn.execute("SELECT MAX(id) FROM files").fetchone()[0]
        conn.commit()
        entry.below = int(top or 0) + 1
    row = conn.execute(
        "SELECT id FROM files WHERE id < ? ORDER BY id DESC"
        " LIMIT 1 OFFSET ?", (entry.below, entry.chunk - 1)).fetchone()
    conn.commit()
    low = int(row[0]) if row else 0
    return low, entry.below - 1


def _record_chunk(entry: _Entry, low: int, took: float) -> bool:
    """Account for one swept chunk and size the next. True when finished."""
    with _lock:
        entry.chunks += 1
        entry.last_chunk_s = took
        entry.chunk_at = time.monotonic()
        _stats["chunks"] += 1
        _stats["chunk_s"] += took
        _stats["slowest_chunk_s"] = max(_stats["slowest_chunk_s"], took)
        if took < SWEEP_TARGET_S / 2:
            entry.chunk = min(entry.chunk * 2, SWEEP_MAX)
        elif took > SWEEP_TARGET_S * 2:
            entry.chunk = max(entry.chunk // 2, SWEEP_START)
        entry.below = low if low > 0 else None
        if entry.restart:
            # A change too large to ask about came while this chunk was
            # asked: the pass starts over (`_sweep_again`).
            entry.restart, entry.below, entry.resweep = False, None, True
            return False
        finished = entry.below is None
        if finished:
            entry.complete = True
            entry.restored = False
            entry.swept_at = entry.chunk_at
            entry.swept_wall = time.time()
    return finished


def _tell_slow(entry: _Entry, within, took: float) -> None:
    from mpa_corpus import work
    built = work.pending_sql(entry.pipeline, entry.node, active=entry.active,
                             within=within)
    sql, params = built if built else ("", [])
    _log.warning("backlog: a chunk of %s took %.0fs (files %s..%s). The open"
                 " half, to EXPLAIN: %s -- params %s", entry.label, took,
                 *within.file_range, sql, params)


def _ask(conn, entry: _Entry, within) -> dict:
    """{file: (open, stumbling, scope)} — the two halves of one answer."""
    from mpa_corpus import work
    try:
        opened = work.open_by_file(conn, entry.pipeline, entry.node, within,
                                   active=entry.active)
        scoped = work.scope_by_file(conn, entry.pipeline, entry.node, within,
                                    active=entry.active)
    finally:
        # A read leaves no transaction open: an open one holds its snapshot,
        # and a lock that keeps the next start's schema from applying.
        conn.commit()
    return {f: (*opened.get(f, (0, 0)), scoped.get(f, 0))
            for f in opened.keys() | scoped.keys()}


def _put(entry: _Entry, found: dict, files, at: int) -> None:
    with _lock:
        if _entries.get(entry.key) is not entry:
            return          # replaced by a new statement meanwhile
        counts = entry.counts
        for file_id in files:
            value = found.get(file_id)
            if value is None:
                if file_id >= len(counts.open) or (
                        not counts.open[file_id] and not counts.scope[file_id]):
                    continue        # nothing there, nothing to clear
                value = (0, 0, 0)
            counts.put(file_id, value[0], value[1], value[2], at)


__all__ = ["AUDIT_S", "Reading", "files_for", "has_priority", "narrow", "progress",
           "read", "retain", "running", "settle", "start", "status", "step",
           "stop", "tick", "tracks"]
