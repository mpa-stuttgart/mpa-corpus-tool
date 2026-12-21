"""One slice, several items at a time (2026-09-01).

A handler waits — for the host's bytes, for the host's model, for Tesseract —
and sixty-four waits in a row is a slice that takes an hour while the GPU
idles between calls. Running them at once is safe by the contract rather than
by luck: a handler holds no database connection and is given ONE item.

What must not change with it: the ORDER of the results, the "silence means
pending" reading, the per-item error port, and `HostUnreachable` taking the
whole slice back rather than settling its items.
"""
from __future__ import annotations

import threading
import time

import pytest

from mpa_plugin_sdk import plugin as P
from mpa_plugin_sdk.plugin import HostUnreachable, Plugin, Result


def _plugin(handler, *, outputs=("out",), monkeypatch=None, parallel=4):
    if monkeypatch is not None:
        monkeypatch.setattr(P, "PARALLEL", parallel)
    p = Plugin(id="t", version="2026-09-01.1")
    p.node(kind="work", input_type="mpa/page", output_type="mpa/page",
           outputs=tuple(outputs))(handler)
    return p


def _slice(n: int) -> dict:
    return {"kind": "work", "step_key": "k", "params": {},
            "input_type": "mpa/page", "output_type": "mpa/page",
            "items": [{"id": i, "file_id": 1} for i in range(1, n + 1)]}


def test_the_items_of_a_slice_overlap(monkeypatch):
    """Eight items that each sleep 100 ms take about two rounds at four at a
    time, not eight — and the wall clock is the only way to say so."""
    seen_together: list[int] = []
    live = 0
    lock = threading.Lock()

    def handler(step, item):
        nonlocal live
        with lock:
            live += 1
            seen_together.append(live)
        time.sleep(0.1)
        with lock:
            live -= 1
        return Result(text=f"item {item['id']}")

    p = _plugin(handler, monkeypatch=monkeypatch, parallel=4)
    t0 = time.monotonic()
    out = p.run(_slice(8))
    took = time.monotonic() - t0

    assert len(out["results"]) == 8
    assert max(seen_together) > 1, "the items never overlapped"
    # Serial would be 0.8 s; four at a time is ~0.2 s. The bound is generous
    # so a loaded machine does not fail the suite, and still far below serial.
    assert took < 0.6, f"the slice did not overlap (took {took:.2f}s)"


def test_the_results_keep_the_input_order(monkeypatch):
    """Whoever finishes first must not decide what the host reads first: the
    fastest item here is the last one."""
    def handler(step, item):
        time.sleep(0.05 * (5 - item["id"]))     # item 1 slowest, item 4 fastest
        return Result(text=str(item["id"]))

    p = _plugin(handler, monkeypatch=monkeypatch)
    out = p.run(_slice(4))
    assert [r["item_id"] for r in out["results"]] == [1, 2, 3, 4]
    assert [r["text"] for r in out["results"]] == ["1", "2", "3", "4"]


def test_one_item_failing_still_fails_only_itself(monkeypatch):
    def handler(step, item):
        if item["id"] == 2:
            raise ValueError("kaputt")
        return Result(text="ok")

    p = _plugin(handler, outputs=("out", "error"), monkeypatch=monkeypatch)
    out = p.run(_slice(3))
    by_id = {r["item_id"]: r for r in out["results"]}
    assert by_id[1]["outcome"] == "out"
    assert by_id[2]["outcome"] == "error"
    assert "kaputt" in by_id[2]["detail"]["error"]
    assert by_id[3]["outcome"] == "out"


def test_an_undeclared_error_port_still_raises(monkeypatch):
    """A node without an `error` port must not silently swallow the failure —
    the slice goes back to the host, exactly as it did serially."""
    def handler(step, item):
        raise ValueError("kaputt")

    p = _plugin(handler, monkeypatch=monkeypatch)
    with pytest.raises(ValueError):
        p.run(_slice(3))


def test_the_host_being_away_takes_the_whole_slice_back(monkeypatch):
    """Not this item's failure and not the next one's: nothing may be settled
    as errored when the host is unreachable."""
    def handler(step, item):
        if item["id"] == 2:
            raise HostUnreachable("host away")
        return Result(text="ok")

    p = _plugin(handler, outputs=("out", "error"), monkeypatch=monkeypatch)
    with pytest.raises(HostUnreachable):
        p.run(_slice(4))


def test_silence_still_means_pending(monkeypatch):
    def handler(step, item):
        return None if item["id"] == 2 else Result(text="ok")

    p = _plugin(handler, monkeypatch=monkeypatch)
    out = p.run(_slice(3))
    assert [r["item_id"] for r in out["results"]] == [1, 3]


def test_parallel_one_is_the_old_serial_path(monkeypatch):
    """The switch really switches: with PARALLEL=1 the items run one after
    another, on this thread."""
    threads: set[int] = set()

    def handler(step, item):
        threads.add(threading.get_ident())
        return Result(text="ok")

    p = _plugin(handler, monkeypatch=monkeypatch, parallel=1)
    out = p.run(_slice(4))
    assert len(out["results"]) == 4
    assert threads == {threading.get_ident()}
