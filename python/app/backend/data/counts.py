"""The counts the pages show, counted in one thread and served from memory.

Every number on a card of the editor or the runs page is a COUNT over the
corpus: per node, what it is responsible for and what it still owes
(`work.scope_sql`, `work.pending_sql`). On a full corpus one of them is a pass
over every item of a type with a correlated lookup per row, and a graph has
dozens. They used to be counted inline, by every request that drew a graph:
the editor's listing, its live stream, the runs page every five seconds, the
run a person clicked — each its own pass, side by side with the scheduler's,
on the same database. A page opened when the slowest of them was done.

So the counting is separated from the drawing:

  * A request asks for a count and gets the last one there is. A stale one is
    answered at once and queued to be counted again; a missing one is waited
    for until the request's `deadline`, then answered `None` — "not counted
    yet" — and the page draws the card without its number. The poll or the
    stream that follows brings it.
  * One thread counts, one statement at a time. However many pages are open,
    the database sees one display count, never a pile of them.
  * A count stays fresh for `FRESH_S`, or for `COST_FACTOR` times what it cost,
    whichever is longer: a statement that takes two seconds is not repeated
    every five, which bounds what watching a page costs the machine.
  * What nobody has asked for in `IDLE_S` is forgotten and not counted again.

The key is the statement itself, text and parameters. That is the exact
identity of a count: a draft and the run of it share their step keys and so
their counts, the stream and the runs page share theirs, and nothing has to be
invalidated by hand — a graph that changes asks different statements.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

_log = logging.getLogger("backend.counts")

#: How long a count is served without being counted again, at least.
FRESH_S = 5.0
#: ... and in multiples of what it cost, when that is longer.
COST_FACTOR = 5.0
#: A count nobody asked for in this long is dropped.
IDLE_S = 300.0
#: How long a request waits for counts it has never seen, by default.
WAIT_S = 1.5
#: Count on the caller's connection, now, every time — no thread, no memory.
#: For tests, which write a row and read the number in the next line.
INLINE = False


class CountFailed(RuntimeError):
    """The statement raised when the counter ran it; the message is its error."""


@dataclass
class _Entry:
    sql: str
    params: tuple
    value: int | None = None
    error: str = ""
    at: float = 0.0          # when it was last counted; 0 = never
    took: float = 0.0        # what that cost
    asked: float = 0.0       # when somebody last wanted it

    def counted(self) -> bool:
        return self.at > 0.0

    def fresh(self, now: float) -> bool:
        # A count that began before the last `expire` saw the old rows.
        return (self.counted() and self.at - self.took >= _expired_at
                and now - self.at < max(FRESH_S, COST_FACTOR * self.took))


_cond = threading.Condition()
_entries: dict[tuple, _Entry] = {}
_queue: dict[tuple, None] = {}        # insertion-ordered set of keys
_worker: threading.Thread | None = None
_expired_at = 0.0
_running: tuple | None = None         # the key being counted, and since when
_running_since = 0.0


def deadline(wait_s: float | None = None) -> float:
    """Until when a request waits for counts it has never seen."""
    return time.monotonic() + (WAIT_S if wait_s is None else wait_s)


def count(conn, sql: str, params, until: float) -> int | None:
    """`SELECT COUNT(*) …` as last counted, `None` while it never has been.

    `sql` is the whole counting statement. `conn` is used only under `INLINE`;
    the counter has its own connection."""
    if INLINE:
        return int(conn.execute(sql, list(params)).fetchone()[0])
    key = (sql, tuple(params))
    with _cond:
        now = time.monotonic()
        entry = _entries.get(key)
        if entry is None:
            entry = _entries[key] = _Entry(sql, key[1])
        entry.asked = now
        # A count under way is the answer to come, unless it began before the
        # last `expire` and so reads the rows as they were.
        in_flight = _running == key and _running_since >= _expired_at
        if not entry.fresh(now) and key not in _queue and not in_flight:
            _queue[key] = None
            _start_worker()
            _cond.notify_all()
        while not entry.counted():
            left = until - time.monotonic()
            if left <= 0:
                break
            _cond.wait(left)
        if entry.error:
            raise CountFailed(entry.error)
        return entry.value


def expire() -> None:
    """Something a person did moved the numbers (a retry, a recompute, a run
    started): every count is asked again on its next read. The old value is
    still what that read gets — the new one follows with the next poll."""
    global _expired_at
    with _cond:
        _expired_at = time.monotonic()


def reset() -> None:
    """Forget every count (tests). A count under way finishes into nothing."""
    with _cond:
        _entries.clear()
        _queue.clear()


def _start_worker() -> None:
    global _worker
    if _worker is None:
        _worker = threading.Thread(target=_run, name="display-counts",
                                   daemon=True)
        _worker.start()


def _next_key() -> tuple | None:
    """Never counted first — a page is waiting for those — then oldest asked."""
    now = time.monotonic()
    for key in [k for k, e in _entries.items() if now - e.asked > IDLE_S]:
        _entries.pop(key, None)
        _queue.pop(key, None)
    for key in _queue:
        if not _entries[key].counted():
            return key
    return next(iter(_queue), None)


def _run() -> None:
    """The counter: one statement at a time until nothing is queued."""
    global _worker, _running, _running_since
    conn = None
    try:
        while True:
            with _cond:
                key = _next_key()
                if key is None:
                    _worker = None
                    return
                del _queue[key]
                entry = _entries[key]
                started = time.monotonic()
                _running, _running_since = key, started
            value, error = None, ""
            try:
                if conn is None:
                    conn = _connect()
                value = int(conn.execute(entry.sql,
                                         list(entry.params)).fetchone()[0])
            except Exception as exc:      # noqa: BLE001 -- the card shows it
                error = str(exc)[:300] or exc.__class__.__name__
                _log.warning("display count failed: %s", error)
                _close(conn)
                conn = None
            else:
                _end_read(conn)
            with _cond:
                entry.value, entry.error = value, error
                entry.at = time.monotonic()
                entry.took = entry.at - started
                _running = None
                _cond.notify_all()
    finally:
        _close(conn)
        with _cond:
            _running = None
            if _worker is threading.current_thread():
                _worker = None


def _connect():
    """The counter's own connection."""
    from backend.data import connect
    return connect()


def _end_read(conn) -> None:
    """Close the read's transaction, so a long-lived connection does not hold
    one snapshot open between counts."""
    try:
        conn.rollback()
    except Exception:      # noqa: BLE001
        pass


def _close(conn) -> None:
    if conn is None:
        return
    try:
        conn.close()
    except Exception:      # noqa: BLE001
        pass


# --- The counts a graph shows ---------------------------------------------------

def progress(conn, pipeline: dict, node: dict, active: bool,
             until: float) -> dict | None:
    """done/total/pending for one node, as `work.progress` counts them — or
    `None` while either half has not been counted yet.

    Out of the scheduler's backlog where it has swept the step
    (`mpa_corpus.backlog`): the same numbers, kept current, with nothing to
    count. On 8040 these counts took minutes, the counter waited `WAIT_S` for
    each and the run page showed no progress while 20 000 results an hour
    were written."""
    from mpa_corpus import backlog, work
    kept = backlog.progress(pipeline, node, active)
    if kept is not None:
        return kept
    total = _of(conn, work.scope_sql(pipeline, node, active=active),
                "scope_items", until)
    pending = _of(conn, work.pending_sql(pipeline, node, active=active),
                  "open_items", until)
    if total is None or pending is None:
        return None
    return {"total": total, "done": max(0, total - pending), "pending": pending}


def pending(conn, pipeline: dict, node: dict, active: bool,
            until: float) -> int | None:
    """What one node still owes, as `work.pending_count` counts it."""
    from mpa_corpus import backlog, work
    kept = backlog.progress(pipeline, node, active)
    if kept is not None:
        return kept["pending"]
    return _of(conn, work.pending_sql(pipeline, node, active=active),
               "open_items", until)


def pending_total(conn, pipeline: dict, active: bool,
                  until: float) -> int | None:
    """What a whole graph still owes (`work.pending_total`), `None` until every
    node of it has been counted."""
    from mpa_corpus import nodes as node_types
    total = 0
    for node in pipeline.get("nodes") or []:
        try:
            nt = node_types.get(node["kind"])
        except KeyError:
            continue
        if nt.completion == node_types.C_NONE:
            continue
        owed = pending(conn, pipeline, node, active, until)
        if owed is None:
            return None
        total += owed
    return total


def counts_now(conn, pipeline: dict, until: float,
               active: bool = False) -> dict:
    """`runs.counts_now` off the counter: the nodes counted so far."""
    from mpa_corpus import nodes as node_types
    out = []
    for node in pipeline["nodes"]:
        try:
            nt = node_types.get(node["kind"])
        except KeyError:
            continue
        if nt.completion == node_types.C_NONE:
            continue
        try:
            p = progress(conn, pipeline, node, active, until)
        except Exception:      # noqa: BLE001 -- one node costs its own row
            continue
        if p is None:
            continue
        out.append({"node_id": node["node_id"],
                    "label": node.get("label") or node["node_id"],
                    "kind": node["kind"],
                    "done": p["done"], "total": p["total"]})
    return {"captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "nodes": out}


def _of(conn, built, alias: str, until: float) -> int | None:
    if built is None:
        return 0
    sql, params = built
    # The alias is not decoration: Postgres rejects a derived table without one.
    return count(conn, f"SELECT COUNT(*) FROM ({sql}) {alias}", params, until)
