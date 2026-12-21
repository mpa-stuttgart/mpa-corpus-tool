"""An item's result leaves the moment the item is done, and an item that is
computing says so.

Two halves of one failure (2026-12-17, `office:slides` at 232 of 3,166): one
deck kept every thread of a slice inside its own parse, nothing was said for
the silence budget, the host gave the slice up, and the thirty-one items that
had finished went down with it — to come back with the same deck in the next
slice, for ever.

  * A host that asks (`stream_results`) gets each item's result line as the
    item is done; the answer holds only the rest. A slice given up on then
    costs only the items not yet done (the host's half:
    `python/app/tests/test_a_delivered_result_outlives_its_slice.py`).
  * An item whose thread is computing is named in a `computing` note every
    `PROGRESS_S`, read off that thread's CPU clock. A thread that is blocked
    spends no CPU and says nothing, so a plugin that has genuinely hung is
    still given up on.
"""
from __future__ import annotations

import json
import threading
import time

import pytest

from mpa_plugin_sdk import Made, Plugin, Result
from mpa_plugin_sdk import plugin as sdk


def _plugin(handler, outputs=("out", "error")):
    plugin = Plugin(id="t", version="2026-12-17.1")
    plugin.content_type(id="page", parent="mpa/file", locator={"page_no": "int"})

    @plugin.node(kind="extract", input_type="mpa/file", output_type="t/page",
                 outputs=outputs)
    def extract(step, item):
        return handler(step, item)

    return plugin


def _request(items=(1, 2, 3), **extra):
    return {"kind": "extract", "step_key": "k", "input_type": "mpa/file",
            "output_type": "t/page", "items": [{"id": i} for i in items],
            **extra}


def _page(step, item):
    return [Made(text=f"page of {item['id']}", locator={"page_no": 1})]


@pytest.mark.parametrize("parallel", [1, 3])
def test_each_result_is_delivered_once_and_the_answer_holds_the_rest(parallel):
    delivered: list[dict] = []
    answer = _plugin(_page).run(_request(parallel=parallel),
                                deliver=delivered.append)

    assert sorted(r["item_id"] for r in delivered) == [1, 2, 3]
    assert answer["results"] == []
    assert all("cpu_ms" in r for r in delivered)


def test_a_failure_with_an_error_port_is_delivered_too():
    def handler(step, item):
        if item["id"] == 2:
            raise ValueError("not a deck")
        return _page(step, item)

    delivered: list[dict] = []
    _plugin(handler).run(_request(), deliver=delivered.append)

    outcomes = {r["item_id"]: r["outcome"] for r in delivered}
    assert outcomes == {1: "out", 2: "error", 3: "out"}


def test_a_failure_without_an_error_port_still_fails_the_slice():
    """Not delivered: it fails the slice at the end, as it always did — and
    what was delivered before it stays delivered."""
    def handler(step, item):
        if item["id"] == 2:
            raise ValueError("not a deck")
        return Result(outcome="out")

    delivered: list[dict] = []
    with pytest.raises(ValueError, match="not a deck"):
        _plugin(handler, outputs=("out",)).run(_request(),
                                               deliver=delivered.append)
    assert sorted(r["item_id"] for r in delivered) == [1, 3]


def test_without_deliver_the_answer_holds_everything():
    """A host that does not read the lines — or a plugin mounted in a third
    party's framework — gets the answer it always got."""
    answer = _plugin(_page).run(_request())
    assert [r["item_id"] for r in answer["results"]] == [1, 2, 3]


def test_the_service_streams_results_only_when_asked():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from mpa_plugin_sdk import asgi_app

    client = TestClient(asgi_app(_plugin(_page), host="http://host.invalid",
                                 secret=""))

    def lines(**extra):
        answer = client.post("/run", json=_request(**extra))
        return [json.loads(x) for x in answer.text.splitlines() if x.strip()]

    asked = lines(stream_results=True)
    assert sorted(x["result"]["item_id"] for x in asked if "result" in x) \
        == [1, 2, 3]
    assert asked[-1] == {"results": []}

    unasked = lines()
    assert not any("result" in x for x in unasked)
    assert [r["item_id"] for r in unasked[-1]["results"]] == [1, 2, 3]


# --- computing -----------------------------------------------------------------

needs_clock = pytest.mark.skipif(not hasattr(time, "pthread_getcpuclockid"),
                                 reason="no per-thread CPU clock here")


def _notes_while(handler, monkeypatch) -> list[dict]:
    monkeypatch.setattr(sdk._step_module, "PROGRESS_S", 0.1)
    notes: list[dict] = []
    lock = threading.Lock()

    def report(note):
        with lock:
            notes.append(note)

    _plugin(handler).run(_request(items=(7,)), report=report)
    return [n for n in notes if n.get("note") == "computing"]


@needs_clock
def test_an_item_that_computes_says_so(monkeypatch):
    """Half a second of parsing nobody can report from inside."""
    def spinning(step, item):
        until = time.thread_time() + 0.6
        while time.thread_time() < until:
            pass
        return Result(outcome="out")

    computing = _notes_while(spinning, monkeypatch)
    assert computing, "a computing item said nothing"
    assert all(n["items"] == [7] for n in computing)


@needs_clock
def test_an_item_that_is_blocked_says_nothing(monkeypatch):
    """A thread stuck where the SDK cannot see spends no CPU: silence, so the
    host's budget still finds a plugin that has hung."""
    def blocked(step, item):
        threading.Event().wait(0.6)
        return Result(outcome="out")

    assert _notes_while(blocked, monkeypatch) == []


# --- a host that has left ------------------------------------------------------

@pytest.mark.parametrize("parallel", [1, 2])
def test_an_item_is_not_started_once_the_host_has_left(parallel):
    """2026-12-20: the host gives up on a slice that does not move, but the
    plugin went on with the slice's remaining items for nobody. Once the
    server says the host has left (`gone`), an item not yet started is not."""
    gone = threading.Event()
    started: list[int] = []

    def handler(step, item):
        started.append(item["id"])
        gone.set()                    # the host hangs up during the first
        assert step.gone
        return _page(step, item)

    answer = _plugin(handler).run(_request(items=(1, 2, 3, 4),
                                           parallel=parallel), gone=gone)
    # Only what was already under way: at most one per thread, and never the
    # four of the slice.
    assert 1 <= len(started) <= parallel
    assert len(answer["results"]) == len(started)


def test_a_step_without_a_server_is_never_gone():
    assert not sdk.Step(kind="k", step_key="k", params={}, input_type="a",
                        output_type="b").gone
