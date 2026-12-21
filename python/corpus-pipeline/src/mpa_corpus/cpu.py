"""CPU time per item for the steps the core computes itself
(`step_results.cpu_ms`).

One seam, not one per executor: every executor that settles an item writes
its row through `runner.Ctx.record`, and the row is charged with the CPU this
slice spent since the previous row — `time.thread_time()`, the kernel's clock
of the thread the slice runs on, which does not tick while a model or the
database is being waited for. A step that settles item after item is measured
item by item; what comes before the first row (reading the slice, preparing
it) goes to the first.

The model calls of a step run in a pool (`parallel.compute`), on threads with
clocks of their own. Each call measures its thread's CPU (encoding a picture,
decoding an answer) and hands it back with its result; the caller deposits it
here as it takes the result, so it goes to the row written for that result —
every pooled step that records rows computes one item per call.

What no row takes is not lost: a step whose results are rows of their own and
not a `step_results` row (`store.item` with its batched embeddings,
`text.chunk`, `text.compose`, `read.pair`, the document graph), and whatever
any step spends after its last row, is what the meter holds when the step
returns. `runner.run` hands it to the running slice (`usage.leftover`), which
the host splits over the slice's groups by items. Rows plus that remainder
are what the meter measured, nothing twice. A plugin step's row carries what
the plugin reported plus what the core spent applying the result
(`executors.remote`); where the plugin reported nothing the row says unknown
and the core's part goes to the slice as well.
"""
from __future__ import annotations

import contextlib
import contextvars
import threading
import time
from typing import Iterator


class Meter:
    """The CPU one slice spent since its last row, on the thread it runs on."""

    __slots__ = ("_thread", "_mark", "_pool")

    def __init__(self) -> None:
        self._thread = threading.get_ident()
        self._mark = time.thread_time()
        self._pool = 0.0

    def deposit(self, seconds: float) -> None:
        """CPU a pool thread spent for this slice. On the slice's thread."""
        if seconds > 0:
            self._pool += seconds

    def take(self) -> int | None:
        """Milliseconds since the last call, and start counting again. None
        on a thread other than the slice's own: its clock is another one."""
        if threading.get_ident() != self._thread:
            return None
        now = time.thread_time()
        spent = now - self._mark + self._pool
        self._mark, self._pool = now, 0.0
        return max(0, int(round(spent * 1000)))


_current: contextvars.ContextVar[Meter | None] = contextvars.ContextVar(
    "mpa_corpus_cpu_meter", default=None)


def current() -> Meter | None:
    return _current.get()


@contextlib.contextmanager
def metering(meter: Meter) -> Iterator[Meter]:
    """Make `meter` the one pool calls deposit into while the slice runs."""
    token = _current.set(meter)
    try:
        yield meter
    finally:
        _current.reset(token)


__all__ = ["Meter", "current", "metering"]
