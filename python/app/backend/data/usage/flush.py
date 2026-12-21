"""The flusher: what `record` gathered, added to the database.

Every process gathers its own calls and adds them (`ON CONFLICT ... DO
UPDATE SET x = x + excluded.x`), so two replicas never overwrite each other.
Intervals are merged in memory per pipeline and group first, then with the
rows they touch — the table stays a handful of rows per busy day; the reader
takes the union anyway, so a merge two processes raced on costs rows, not
correctness.

Once a day the process that schedules (`MPA_ANALYSIS_WORKER`) forgets what is
older than the retention and takes the storage snapshot.
"""
from __future__ import annotations

import logging
import threading
import time

from backend.data.usage import record

_log = logging.getLogger(__name__)

_TOKEN_COLUMNS = ("prompt_tokens", "completion_tokens", "calls",
                  "estimated_prompt_tokens", "estimated_completion_tokens")
_TOKENS_SQL = (
    "INSERT INTO usage_tokens (hour, group_id, purpose, detail, pipeline_id,"
    " model, service, " + ", ".join(_TOKEN_COLUMNS) + ") VALUES ("
    + ",".join("?" * 12) + ")"
    " ON CONFLICT (hour, group_id, purpose, detail, pipeline_id, model)"
    " DO UPDATE SET service = excluded.service, "
    + ", ".join(f"{c} = usage_tokens.{c} + excluded.{c}"
                for c in _TOKEN_COLUMNS))

_STEP_COLUMNS = ("slices", "slice_ms", "items", "item_ms", "ms_items",
                 "cpu_ms", "cpu_items")
_STEPS_SQL = (
    "INSERT INTO usage_steps (hour, group_id, pipeline_id, kind, demand, "
    + ", ".join(_STEP_COLUMNS) + ") VALUES (" + ",".join("?" * 12) + ")"
    " ON CONFLICT (hour, group_id, pipeline_id, kind, demand) DO UPDATE SET "
    + ", ".join(f"{c} = usage_steps.{c} + excluded.{c}" for c in _STEP_COLUMNS))

_DAY_S = 86400.0
_stop = threading.Event()
_thread: threading.Thread | None = None
_last_daily = 0.0


def merged(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """The union of `intervals` as disjoint intervals, in order."""
    out: list[list[float]] = []
    for start, end in sorted(intervals):
        if end < start:
            continue
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return [(a, b) for a, b in out]


def _write_spans(conn, spans: list) -> None:
    keys: dict[tuple[int, int], list] = {}
    for pipeline, group, start, end in spans:
        keys.setdefault((pipeline, group), []).append((start, end))
    for (pipeline, group), intervals in keys.items():
        for start, end in merged(intervals):
            _merge_span(conn, pipeline, group, start, end)


def _merge_span(conn, pipeline: int, group: int, start: float,
                end: float) -> None:
    touching = conn.execute(
        "SELECT id, started_at, finished_at FROM usage_spans"
        " WHERE group_id = ? AND pipeline_id = ? AND finished_at >= ?"
        " AND started_at <= ?", (group, pipeline, start, end)).fetchall()
    for row in touching:
        start = min(start, float(row["started_at"]))
        end = max(end, float(row["finished_at"]))
        conn.execute("DELETE FROM usage_spans WHERE id = ?", (row["id"],))
    conn.execute("INSERT INTO usage_spans (pipeline_id, group_id, started_at,"
                 " finished_at) VALUES (?,?,?,?)", (pipeline, group, start, end))


def write(conn, tokens: dict, steps: dict, spans: list) -> None:
    """Add one batch, in one transaction."""
    for key, (service, *counts) in tokens.items():
        conn.execute(_TOKENS_SQL, (*key, service, *counts))
    for key, values in steps.items():
        conn.execute(_STEPS_SQL, (*key, *values))
    _write_spans(conn, spans)
    conn.commit()


def flush(conn=None) -> None:
    """Add what is in memory to the database now. Never raises."""
    tokens, steps, spans = record.take()
    if not (tokens or steps or spans):
        return
    from backend.data import connect
    own = conn is None
    try:
        conn = connect() if own else conn
        try:
            write(conn, tokens, steps, spans)
        finally:
            if own:
                conn.close()
    except Exception as exc:                                    # noqa: BLE001
        _log.warning("usage not written, kept for the next flush: %s", exc)
        record.give_back(tokens, steps, spans)


def forget_old(conn, now: float | None = None) -> None:
    """Drop what is older than the retention."""
    cutoff = (now or time.time()) - record.RETENTION_DAYS * _DAY_S
    hour = record.hour_of(cutoff)
    conn.execute("DELETE FROM usage_tokens WHERE hour < ?", (hour,))
    conn.execute("DELETE FROM usage_steps WHERE hour < ?", (hour,))
    conn.execute("DELETE FROM usage_spans WHERE finished_at < ?", (cutoff,))
    conn.execute("DELETE FROM usage_storage WHERE taken_at < ?", (hour,))
    conn.commit()


def _daily() -> None:
    global _last_daily
    if time.time() - _last_daily < _DAY_S:
        return
    _last_daily = time.time()
    from backend.data import connect
    from backend.data.usage import storage
    conn = connect()
    try:
        forget_old(conn)
    finally:
        conn.close()
    storage.recount_in_background(only_if_stale=True)


def _loop(scheduling: bool) -> None:
    while not _stop.wait(record.FLUSH_S):
        flush()
        if scheduling:
            try:
                _daily()
            except Exception as exc:                            # noqa: BLE001
                _log.warning("usage housekeeping failed: %s", exc)


def start(scheduling: bool) -> None:
    """The flusher thread; with `scheduling` also the daily housekeeping."""
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(scheduling,),
                               name="usage-flush", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
    flush()
