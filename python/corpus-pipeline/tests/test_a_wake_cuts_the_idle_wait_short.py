"""A file somebody is waiting for does not sit out the idle poll.

The scheduler re-derives its work every POLL_IDLE seconds. A person who has
just put a file into a chat is waiting for exactly that file, and the idle
wait was the whole delay they saw (2026-10-06)."""
from __future__ import annotations

import threading
import time

from mpa_corpus import scheduler


def test_a_wake_ends_the_idle_wait():
    # From a cleared nudge: a demand that ended before this test woke the
    # loop (`scheduler.giving_way`), and an early return here would leave the
    # timer below to fire into the next test's wait.
    scheduler._nudge.clear()
    threading.Timer(0.1, scheduler.wake).start()
    started = time.monotonic()
    scheduler._idle(10)
    assert time.monotonic() - started < 2


def test_without_a_wake_the_wait_is_kept():
    scheduler._nudge.clear()
    started = time.monotonic()
    scheduler._idle(0.3)
    assert time.monotonic() - started >= 0.3
