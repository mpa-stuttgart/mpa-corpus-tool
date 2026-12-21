"""CPU time per item: what one item cost the plugin, wherever it ran.

The host attributes compute to the group whose holdings an item belongs to
(`step_results.cpu_ms`). A container's metrics cannot do that — one plugin
serves every group — so the plugin measures it itself, per item, and says it on
the item's result line (`cpu_ms`, beside the wall-clock `ms`).

**The item's own thread** is measured with `time.thread_time()`, the kernel's
CPU clock of that thread: exact inside the run loop's thread pool, and blind to
waiting (on the host, on a model, on a lock), which is not compute.

**A process an item starts** is not on that clock. Whoever starts one reads
the child's CPU from the kernel when it is reaped (`finish`, `os.wait4`) and
charges it to the item (`charge_cpu`). A helper does it for the program it
isolates and answers the sum in `HEADER`, which `helpers.call` charges.

**Work shared by several items** is charged to the item during which it
happened: the first item of a file pays for fetching it (`Step.fetch`), the
item that makes a whole-file form pays for making it (`Step.derived`). The sum
over a file is right; the split between its items is the order they ran in.

**Threads a handler starts itself** are not measured unless it charges them:
their clocks are their own. `charge_cpu` from such a thread reaches the item
only when the thread runs in a copy of the item's context
(`contextvars.copy_context().run`); otherwise it is a no-op.
"""
from __future__ import annotations

import contextlib
import contextvars
import os
import threading
import time
from dataclasses import dataclass
from typing import Callable, Iterator

from mpa_plugin_sdk import tokens

#: The response header a helper reports the CPU of one call in, milliseconds.
HEADER = "X-Mpa-Cpu-Ms"

#: How long the output of a program killed for its time is still read.
_AFTER_KILL_S = 5


class Meter:
    """What was charged to one item besides its own thread's clock."""

    __slots__ = ("_charged", "_lock")

    def __init__(self) -> None:
        self._charged = 0.0
        # Charged from the item's thread, or from a thread it fanned out to:
        # rare (once per process started), so a lock costs nothing here.
        self._lock = threading.Lock()

    def charge(self, ms: float) -> None:
        with self._lock:
            self._charged += ms

    @property
    def charged_ms(self) -> float:
        return self._charged


@dataclass
class Spent:
    """What one item cost: CPU and wall clock, in milliseconds, and the model
    tokens charged to it (`tokens.py`). `None` while the measurement is still
    running."""
    cpu_ms: int | None = None
    ms: int | None = None
    tokens: list | None = None


_meter: contextvars.ContextVar[Meter | None] = contextvars.ContextVar(
    "mpa_cpu_meter", default=None)


def charge_cpu(ms: float) -> None:
    """Charge `ms` of CPU spent outside this thread (a child process, a
    helper) to the item being worked on. A no-op outside an item."""
    meter = _meter.get()
    if meter is not None and ms and ms > 0:
        meter.charge(float(ms))


@contextlib.contextmanager
def metered() -> Iterator[Spent]:
    """Measure the block: this thread's CPU, plus whatever was charged to it
    (`charge_cpu`), its wall clock, and the model tokens charged to it
    (`tokens.charge_tokens`). The result is filled in on exit, also when the
    block raises."""
    spent = Spent()
    meter = Meter()
    tally = tokens.Tally()
    token = _meter.set(meter)
    began_cpu, began = time.thread_time(), time.monotonic()
    try:
        with tokens.counting(tally):
            yield spent
    finally:
        _meter.reset(token)
        own = (time.thread_time() - began_cpu) * 1000
        spent.cpu_ms = int(round(own + meter.charged_ms))
        spent.ms = int(round((time.monotonic() - began) * 1000))
        spent.tokens = tally.lines()


@dataclass
class Finished:
    """A child process run to its end, and the CPU it took (user + system,
    including its own children it waited for)."""
    returncode: int
    stdout: bytes | str
    stderr: bytes | str
    timed_out: bool
    cpu_ms: float


def finish(process, data: bytes | None, timeout: float,
           kill: Callable[[int], None]) -> Finished:
    """Feed `data` to a started `subprocess.Popen` (pipes on stdin, stdout,
    stderr — stdin may be DEVNULL), read what it writes, and reap it with
    `os.wait4`, which hands back its resource usage. After `timeout` seconds
    `kill(pid)` is called; the call still returns, with `timed_out`.

    Not `communicate`: it reaps the child with `waitpid`, and the CPU a child
    used is only to be had from the call that reaps it. Until this reaps it,
    the pid cannot be taken by another process, so `kill` is safe to call."""
    got: dict[str, bytes | str] = {}
    readers = [_drain(process.stdout, "stdout", got),
               _drain(process.stderr, "stderr", got)]
    if process.stdin is not None:
        readers.append(_feed(process.stdin, data))
    fired = threading.Event()

    def on_time() -> None:
        fired.set()
        with contextlib.suppress(ProcessLookupError):
            kill(process.pid)

    timer = threading.Timer(timeout, on_time)
    timer.daemon = True
    timer.start()
    try:
        _, status, usage = os.wait4(process.pid, 0)
    finally:
        timer.cancel()
    code = os.waitstatus_to_exitcode(status)
    # Reaped here, so `Popen` must not try: it would find no child.
    process.returncode = code
    for reader in readers:
        # A killed program's descendant may still hold a pipe open; what it
        # would write is not waited for.
        reader.join(_AFTER_KILL_S if fired.is_set() else None)
    return Finished(code, got.get("stdout", b""), got.get("stderr", b""),
                    fired.is_set(), (usage.ru_utime + usage.ru_stime) * 1000)


def _drain(pipe, name: str, into: dict) -> threading.Thread:
    def read() -> None:
        try:
            into[name] = pipe.read() if pipe is not None else b""
        finally:
            if pipe is not None:
                pipe.close()
    reader = threading.Thread(target=read, daemon=True, name=f"mpa-{name}")
    reader.start()
    return reader


def _feed(pipe, data) -> threading.Thread:
    def write() -> None:
        # A child that exits without reading all of its input is its own
        # business; its exit code says what went wrong, not the pipe.
        with contextlib.suppress(BrokenPipeError, OSError):
            if data:
                pipe.write(data)
        with contextlib.suppress(BrokenPipeError, OSError):
            pipe.close()
    writer = threading.Thread(target=write, daemon=True, name="mpa-stdin")
    writer.start()
    return writer


__all__ = ["HEADER", "Finished", "Meter", "Spent", "charge_cpu", "finish",
           "metered"]
