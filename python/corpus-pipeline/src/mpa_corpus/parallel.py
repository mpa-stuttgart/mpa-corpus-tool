"""Bounded computation with preparation and persistence on the caller thread."""
from __future__ import annotations

import contextvars
import time
from contextlib import contextmanager
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass

from mpa_corpus import cpu, runtime

_pause = contextvars.ContextVar("background_pause", default=None)


@contextmanager
def pause_with(event):
    token = _pause.set(event)
    try:
        yield
    finally:
        _pause.reset(token)


def paused() -> bool:
    event = _pause.get()
    return event is not None and event.is_set()


def workers_for(kind: str) -> int:
    configured = dict(runtime.config().step_parallelism)
    return max(1, int(configured.get(kind, configured.get("*", 1))))


@dataclass
class Computed:
    source: object
    value: object = None
    error: Exception | None = None
    ms: int = 0
    #: CPU seconds the call spent on a pool thread (`mpa_corpus.cpu`); 0 when
    #: it ran on the caller's thread, whose own clock already counts it.
    cpu_s: float = 0.0


def compute(sources, operation, workers: int, *, buffer: int | None = None):
    """Only operation runs off-thread; source iteration and writes stay local.

    A buffer larger than the worker count prepares the next input while the
    previous operation runs. Even one worker then overlaps with the writer.
    At most buffer (otherwise workers) inputs are prepared. Closing cancels
    queued work and waits for started calls before another slice can claim it.
    """
    def one(source):
        started = time.monotonic()
        try:
            return Computed(source, value=operation(source),
                            ms=int((time.monotonic() - started) * 1000))
        except Exception as exc:
            return Computed(source, error=exc,
                            ms=int((time.monotonic() - started) * 1000))

    def pooled(source):
        began = time.thread_time()
        done = one(source)
        done.cpu_s = time.thread_time() - began
        return done

    capacity = max(1, workers, buffer or 0)
    if workers <= 1 and capacity == 1:
        for source in sources:
            if paused():
                break
            yield one(source)
        return
    iterator = iter(sources)
    with ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="corpus") as pool:
        pending = set()
        exhausted = False
        try:
            while pending or not exhausted:
                if paused():
                    exhausted = True
                while not exhausted and len(pending) < capacity:
                    if paused():
                        exhausted = True
                        break
                    try:
                        source = next(iterator)
                    except StopIteration:
                        exhausted = True
                        break
                    pending.add(pool.submit(contextvars.copy_context().run,
                                            pooled, source))
                if not pending:
                    break
                finished, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in finished:
                    pending.remove(future)
                    done = future.result()
                    # Charged to the row the caller writes for this result.
                    if (meter := cpu.current()) is not None:
                        meter.deposit(done.cpu_s)
                    yield done
        finally:
            for future in pending:
                future.cancel()
