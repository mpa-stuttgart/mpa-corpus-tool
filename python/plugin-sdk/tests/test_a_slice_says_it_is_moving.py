"""A slice says what it is doing while it does it.

The host gives a slice no total budget any more — it gives it a budget for
SILENCE, and every note a slice makes resets it (see
`python/app/tests/test_a_slice_that_says_so_may_take_its_time.py` for the
host's half against a real socket). That only works if there is something to
say, so this is the plugin's half: what a slice reports without being asked,
and the one gap a handler cannot report across on its own.

Two kinds of note, and the difference is worth keeping straight:

  * the slice MOVED — it started, it got through an item. Said by the SDK,
    for every handler, whether the item came out or errored: a step that fails
    every page quickly is exactly the case a silence budget must not mistake
    for a hung one.
  * the slice is WAITING at one of the host's own doors — `fetch`, `chat`,
    `wake_model`, `put_rendition`. Nothing here says the work is going well.
    It says which door this thread is standing at, and that is worth the
    host's patience for the same reason a step is not charged for
    `HostUnreachable`: a model taking eleven minutes is the host's own service
    taking eleven minutes.

Work whose single item is longer than the budget and does not touch the host —
a two-hundred-page scan under one `pdf:searchable` — is the plugin author's to
report, with `step.progress`. That is the whole of the API.
"""
from __future__ import annotations

import json
import urllib.error

import pytest

from mpa_plugin_sdk import Made, Plugin
from mpa_plugin_sdk import plugin as sdk
from mpa_plugin_sdk import step as sdk_step


def _plugin(handler=None):
    plugin = Plugin(id="t", version="2026-09-08.1")
    plugin.content_type(id="page", parent="mpa/file", locator={"page_no": "int"})

    @plugin.node(kind="extract", input_type="mpa/file", output_type="t/page",
                 outputs=("out", "error"))
    def extract(step, item):
        if handler is not None:
            return handler(step, item)
        return [Made(text="a page", locator={"page_no": 1})]

    return plugin


def _run(plugin, notes, items=(1, 2, 3)):
    return plugin.run({"kind": "extract", "step_key": "k",
                       "input_type": "mpa/file", "output_type": "t/page",
                       "items": [{"id": i} for i in items]},
                      host="http://host.invalid", secret="s",
                      report=notes.append)


def test_a_slice_says_that_it_started():
    """Before any work, so a plugin that then goes quiet is quiet about work it
    accepted rather than about a request that never arrived."""
    notes: list[dict] = []
    _run(_plugin(), notes)
    assert notes[0] == {"note": "slice", "done": 0, "total": 3}


def test_every_item_is_a_note(monkeypatch):
    """One a piece, counting up to the size of the slice. Serially here, so the
    numbers are also the order."""
    monkeypatch.setattr(sdk, "PARALLEL", 1)
    notes: list[dict] = []
    _run(_plugin(), notes)
    assert [(n["done"], n["total"]) for n in notes if n["note"] == "item"] \
        == [(1, 3), (2, 3), (3, 3)]


def test_an_item_that_failed_is_progress_too(monkeypatch):
    """The slice moved. A step erroring its way through sixty-four pages in
    four seconds must not read as one that has stopped."""
    monkeypatch.setattr(sdk, "PARALLEL", 1)
    notes: list[dict] = []

    def fails(step, item):        # noqa: ARG001
        raise ValueError("not a page")

    _run(_plugin(fails), notes)
    assert len([n for n in notes if n["note"] == "item"]) == 3


def test_four_abreast_still_counts_to_the_size_of_the_slice(monkeypatch):
    """The parallel path settles items on four threads; the counter is under a
    lock, so what arrives is 1..n and not four copies of 1."""
    monkeypatch.setattr(sdk, "PARALLEL", 4)
    notes: list[dict] = []
    _run(_plugin(), notes, items=range(1, 9))
    done = sorted(n["done"] for n in notes if n["note"] == "item")
    assert done == list(range(1, 9))


def test_a_wait_on_the_host_says_so_while_it_lasts(monkeypatch):
    """The gap a handler cannot report across: it is blocked inside `chat`, so
    no line of its own code is running to say anything. The SDK says it for it,
    and names the door."""
    monkeypatch.setattr(sdk_step, "PROGRESS_S", 0.05)

    def slow_open(req, timeout=None):        # noqa: ARG001 -- urlopen's shape
        import time
        time.sleep(0.3)
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(sdk.urllib.request, "urlopen", slow_open)

    notes: list[dict] = []

    def asks_the_model(step, item):        # noqa: ARG001
        answer = step.chat("what is on this page?")
        assert not answer.ok
        return None

    _run(_plugin(asks_the_model), notes, items=(1,))
    waiting = [n for n in notes if n["note"] == "waiting on the host's model"]
    assert waiting, [n["note"] for n in notes]
    # And it says how long it has been waiting, which is the number an operator
    # reads to decide whether the model or the plugin is the slow one.
    assert waiting[-1]["waited_s"] >= waiting[0]["waited_s"]


def test_nobody_listening_is_not_a_thing_to_guard_at_every_call_site():
    """A plugin mounted in a third party's own framework, or a handler called
    straight from a test, has nowhere to put the notes. `progress` is then a
    no-op rather than a crash or a check every caller has to write."""
    answer = _plugin().run(
        {"kind": "extract", "step_key": "k", "input_type": "mpa/file",
         "output_type": "t/page", "items": [{"id": 1}]},
        host="http://host.invalid", secret="s")
    assert answer["results"][0]["outcome"] == "out"


def test_the_service_answers_in_lines_ending_in_the_answer():
    """What the host actually reads: `application/x-ndjson`, the notes as they
    are made, the answer last."""
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from mpa_plugin_sdk import asgi_app

    client = TestClient(asgi_app(_plugin(), host="http://host.invalid",
                                 secret=""))
    answer = client.post("/run", json={
        "kind": "extract", "step_key": "k", "input_type": "mpa/file",
        "output_type": "t/page", "items": [{"id": 1}, {"id": 2}]})
    assert answer.headers["content-type"].startswith("application/x-ndjson")
    lines = [json.loads(line) for line in answer.text.splitlines() if line.strip()]
    assert all("progress" in line for line in lines[:-1])
    assert [r["item_id"] for r in lines[-1]["results"]] == [1, 2]
