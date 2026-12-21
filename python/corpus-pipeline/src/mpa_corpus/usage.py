"""What a slice spent, handed to the host (2026-12-16).

A group sees what it uses: how long the pipeline ran, on which steps, how
many items it computed and how many tokens its models read and wrote. The
engine knows the first three and is the only one that knows them per slice;
it does not know which group a file belongs to (`projects.group_id` is the
host's) and it keeps no accounting tables. So it measures and hands over:

  * `slice_of` brackets one slice — of the scheduler, or a step a demand runs
    (`demand.serve`) — and makes it the CURRENT slice of the context. A model
    call made while it runs, on the slice's thread or a pool thread that
    copied the context (`parallel.compute`), adds its tokens to it (`add`);
    a plugin's call through the host's model door finds it by its step key
    (`for_step`), since an HTTP request carries no context — unless the call
    was made for an item and its tokens come back on the item's result line
    (`add_for_file`, from `executors.remote`): those are the item's file's,
    exactly, whichever replica answered the call.
  * `report` hands the finished slice to the host's `usage` port with what it
    did per FILE: items, the milliseconds and CPU milliseconds `step_results`
    holds for them, the tokens it spent, and the tokens its items said they
    spent, per file (`file_tokens`). The host turns files into groups.
  * `leftover` takes what the slice's CPU meter measured and charged to no
    row (`runner.run`, `mpa_corpus.cpu`): the whole of a step that writes no
    `step_results` row (`store.item`, `text.chunk`, `text.compose`,
    `read.pair`, the document graph) and whatever any step spends after its
    last row. It goes to the slice as a whole (`cpu_rest_ms`), and the host
    splits it over the slice's groups by items, as it splits the tokens.
    Rows plus remainder are what the meter measured, nothing twice.

Never in the way: a host without the port gets nothing, and a report that
fails is a log line, never a failed slice.
"""
from __future__ import annotations

import contextvars
import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator

_log = logging.getLogger(__name__)


@dataclass
class Slice:
    """One slice while it runs, and what its model calls spent."""

    pipeline_id: int
    run_id: int | None
    node_id: str
    kind: str
    step_key: str
    resource: str = ""
    demand: bool = False
    started: float = field(default_factory=time.time)
    #: (model, service) -> [prompt tokens, completion tokens, calls]
    tokens: dict = field(default_factory=dict)
    #: CPU milliseconds the meter measured and charged to no row (`leftover`).
    cpu_rest_ms: int = 0
    #: The core's meter saw every bit of CPU the step spent on this slice: a
    #: step of the core's own, not a plugin's (whose part only its rows know).
    metered: bool = False
    #: What items said they spent, per file: (file, model, service) ->
    #: [prompt, completion, calls, estimated prompt, estimated completion]
    item_tokens: dict = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, model: str, service: str, prompt: int,
            completion: int) -> None:
        with self._lock:
            got = self.tokens.setdefault((model or "", service or ""),
                                         [0, 0, 0])
            got[0] += int(prompt or 0)
            got[1] += int(completion or 0)
            got[2] += 1

    def charge_rest(self, ms: int | None, *, whole: bool) -> None:
        with self._lock:
            self.cpu_rest_ms += max(0, int(ms or 0))
            self.metered = self.metered or whole

    def spent(self) -> list[dict]:
        with self._lock:
            return [{"model": m, "service": s, "prompt": v[0],
                     "completion": v[1], "calls": v[2]}
                    for (m, s), v in self.tokens.items()]

    def add_for_file(self, file_id: int | None, model: str, service: str,
                     prompt: int, completion: int, calls: int,
                     estimated: bool = False) -> None:
        """Tokens an item's result line carried, for the item's file."""
        key = (None if file_id is None else int(file_id), model or "",
               service or "")
        with self._lock:
            got = self.item_tokens.setdefault(key, [0, 0, 0, 0, 0])
            got[0] += int(prompt)
            got[1] += int(completion)
            got[2] += int(calls)
            if estimated:
                got[3] += int(prompt)
                got[4] += int(completion)

    def spent_by_file(self) -> list[dict]:
        with self._lock:
            return [{"file_id": f, "model": m, "service": s, "prompt": v[0],
                     "completion": v[1], "calls": v[2],
                     "estimated_prompt": v[3], "estimated_completion": v[4]}
                    for (f, m, s), v in self.item_tokens.items()]


_current: contextvars.ContextVar[Slice | None] = contextvars.ContextVar(
    "usage_slice", default=None)
_live: dict[str, list[Slice]] = {}
_live_lock = threading.Lock()


def current() -> Slice | None:
    """The slice the calls of this context are made for, if any."""
    return _current.get()


def for_step(step_key: str | None) -> Slice | None:
    """A running slice of this step — for a call that came back over HTTP
    (the plugin model door). Two slices of one step at once are the same
    pipeline and step; the first is as good an answer as the second."""
    if not step_key:
        return None
    with _live_lock:
        running = _live.get(str(step_key))
        return running[0] if running else None


def leftover(ms: int | None, *, whole: bool) -> None:
    """CPU milliseconds a step measured and charged to no row, for the
    current slice (`runner.run`). `whole`: the meter saw all the step spent —
    a step of the core's own. Nothing outside a slice."""
    found = _current.get()
    if found is not None:
        found.charge_rest(ms, whole=whole)


@contextmanager
def attached(found: Slice | None) -> Iterator[Slice | None]:
    """Make `found` the current slice for the block (the model door)."""
    token = _current.set(found)
    try:
        yield found
    finally:
        _current.reset(token)


@contextmanager
def slice_of(pipeline: dict, node: dict, *, resource: str = "",
             demand: bool = False) -> Iterator[Slice]:
    """Run the block as one slice of `node` in `pipeline`."""
    run_id = pipeline.get("run_id")
    found = Slice(pipeline_id=int(pipeline.get("id") or 0),
                  run_id=int(run_id) if run_id is not None else None,
                  node_id=str(node.get("node_id") or ""),
                  kind=str(node.get("kind") or ""),
                  step_key=str(node.get("step_key") or ""),
                  resource=resource, demand=demand)
    with _live_lock:
        _live.setdefault(found.step_key, []).append(found)
    token = _current.set(found)
    try:
        yield found
    finally:
        _current.reset(token)
        with _live_lock:
            running = _live.get(found.step_key) or []
            if found in running:
                running.remove(found)
            if not running:
                _live.pop(found.step_key, None)


def _port():
    from mpa_corpus import runtime
    if not runtime.configured():
        return None
    return getattr(runtime.current(), "usage", None)


def report(conn, found: Slice, items: list[int], item_type: str,
           failed: bool = False) -> None:
    """Hand the finished slice to the host. Never raises. `conn` None reads
    on a connection of its own (a failed slice's may be aborted)."""
    port = _port()
    if port is None or not items:
        return
    finished = time.time()
    try:
        files = _per_file_on(conn, found, items, item_type)
        port.slice_done({
            "pipeline_id": found.pipeline_id, "run_id": found.run_id,
            "node_id": found.node_id, "kind": found.kind,
            "step_key": found.step_key, "resource": found.resource,
            "demand": found.demand, "started": found.started,
            "finished": finished, "items": len(items), "failed": failed,
            "files": files, "tokens": found.spent(),
            "cpu_rest_ms": found.cpu_rest_ms, "metered": found.metered,
             "file_tokens": found.spent_by_file()})
    except Exception as exc:                                    # noqa: BLE001
        _log.warning("usage of a %s slice not recorded: %s", found.kind, exc)


def _per_file_on(conn, found: Slice, items: list[int], item_type: str
                 ) -> list[dict]:
    """`per_file` on `conn`, or on a connection of its own for None."""
    if conn is not None:
        return per_file(conn, found, items, item_type)
    from mpa_corpus import runtime
    own = runtime.connect()
    try:
        return per_file(own, found, items, item_type)
    finally:
        own.close()


def per_file(conn, found: Slice, items: list[int], item_type: str
             ) -> list[dict]:
    """Per file of the slice's items: how many, and the wall and CPU
    milliseconds `step_results` holds for them (NULL = not measured)."""
    from mpa_corpus import content
    store = content.storage(item_type)
    file_expr = ("u." + store.id_column if store.table == "files"
                 else ("u." + store.file_column if store.file_column
                       else "NULL"))
    marks = ",".join("?" * len(items))
    rows = conn.execute(
        f"SELECT {file_expr} AS file_id, COUNT(*) AS n,"
        " SUM(r.ms) AS ms, COUNT(r.ms) AS ms_n,"
        " SUM(r.cpu_ms) AS cpu, COUNT(r.cpu_ms) AS cpu_n"
        f" FROM {store.table} u LEFT JOIN step_results r"
        " ON r.step_key = ? AND r.target_kind = ?"
        f" AND r.target_id = u.{store.id_column}"
        f" WHERE u.{store.id_column} IN ({marks}) GROUP BY {file_expr}",
        [found.step_key, content.target_kind(item_type),
         *[int(i) for i in items]]).fetchall()
    return [{"file_id": None if r["file_id"] is None else int(r["file_id"]),
             "items": int(r["n"] or 0), "ms": int(r["ms"] or 0),
             "ms_items": int(r["ms_n"] or 0), "cpu_ms": int(r["cpu"] or 0),
             "cpu_items": int(r["cpu_n"] or 0)} for r in rows]
