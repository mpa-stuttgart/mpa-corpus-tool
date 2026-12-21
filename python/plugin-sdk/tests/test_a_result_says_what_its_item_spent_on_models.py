"""Every result line says what its item spent on models: `tokens`.

The host's model door is answered by any replica, and only one of them runs
the slice; the item knows it made the call. So the tokens travel with the
item: the door answers what a call spent (`usage`), the SDK charges it to the
item being worked on and tells the door so (`X-Mpa-Accounted: item`), and the
item's result line carries the sum — a failed item's too.
"""
from __future__ import annotations

import json
import threading
import urllib.request
from unittest import mock

from mpa_plugin_sdk import charge_tokens, tokens
from mpa_plugin_sdk import plugin as P
from mpa_plugin_sdk.plugin import Plugin, Result


def _plugin(handler, monkeypatch, parallel=1) -> Plugin:
    monkeypatch.setattr(P, "PARALLEL", parallel)
    p = Plugin(id="t", version="2026-12-16.1")
    p.node(kind="work", input_type="mpa/page", output_type="mpa/page",
           outputs=("out", "error"), model_param="model",
           params={"model": {"type": "vision_model", "default": "vlm"}}
           )(handler)
    return p


def _slice(n: int) -> dict:
    return {"kind": "work", "step_key": "k", "params": {},
            "input_type": "mpa/page", "output_type": "mpa/page",
            "items": [{"id": i, "file_id": 1} for i in range(1, n + 1)]}


def _door(answer: dict, seen: list):
    """A host model door that answers `answer` plus what the call spent."""
    lock = threading.Lock()

    def urlopen(req, timeout=None):
        with lock:
            seen.append(dict(req.headers))
        body = json.dumps({**answer, "usage": [
            {"model": "vlm", "service": "rag-ocr", "prompt_tokens": 100,
             "completion_tokens": 7, "calls": 1}]}).encode()

        class _Res:
            def read(self): return body
            def __enter__(self): return self
            def __exit__(self, *a): return False
        return _Res()
    return urlopen


def test_a_model_call_is_charged_to_its_item_and_the_door_told(monkeypatch):
    seen: list = []

    def handler(step, item):
        for _ in range(item["id"]):
            step.chat("Lies das")
        return Result(text="x")

    with mock.patch.object(urllib.request, "urlopen",
                           _door({"ok": True, "text": "t"}, seen)):
        lines = _plugin(handler, monkeypatch, parallel=3).run(
            _slice(3), host="http://h", secret="s")["results"]
    spent = {r["item_id"]: r["tokens"] for r in lines}
    assert spent[1] == [{"model": "vlm", "service": "rag-ocr",
                         "prompt_tokens": 100, "completion_tokens": 7,
                         "calls": 1}]
    assert spent[3][0]["prompt_tokens"] == 300
    assert spent[3][0]["calls"] == 3
    assert all(h.get("X-mpa-accounted") == "item" for h in seen)


def test_a_failed_item_says_what_it_spent_too(monkeypatch):
    seen: list = []

    def handler(step, item):
        answer = step.chat("Lies das")
        raise ValueError(answer.error or "unreadable")

    with mock.patch.object(urllib.request, "urlopen",
                           _door({"ok": False, "error": "loop"}, seen)):
        [line] = _plugin(handler, monkeypatch).run(
            _slice(1), host="http://h", secret="s")["results"]
    assert line["outcome"] == "error"
    assert line["tokens"][0]["prompt_tokens"] == 100


def test_an_estimate_says_it_is_one(monkeypatch):
    def handler(step, item):
        charge_tokens("paddleocr-vl", "", 1200, 40, estimated=True, calls=3)
        charge_tokens("paddleocr-vl", "", 10, 2)
        return "x"

    [line] = _plugin(handler, monkeypatch).run(_slice(1))["results"]
    by = {bool(t.get("estimated")): t for t in line["tokens"]}
    assert by[True] == {"model": "paddleocr-vl", "service": "",
                        "prompt_tokens": 1200, "completion_tokens": 40,
                        "calls": 3, "estimated": True}
    assert "estimated" not in by[False]


def test_an_item_that_spent_nothing_carries_no_tokens(monkeypatch):
    [line] = _plugin(lambda step, item: "x", monkeypatch).run(
        _slice(1))["results"]
    assert "tokens" not in line


def test_a_slice_handlers_tokens_are_shared_out(monkeypatch):
    def handler(step, items):
        charge_tokens("m", "s", 10, 5, calls=2)
        return {i["id"]: Result(text="x") for i in items}

    lines = _plugin(handler, monkeypatch).run(
        _slice(3))["results"]
    got = [r.get("tokens", []) for r in lines]
    assert sum(t[0]["prompt_tokens"] for t in got if t) == 10
    assert sum(t[0]["completion_tokens"] for t in got if t) == 5
    assert sum(t[0]["calls"] for t in got if t) == 2


def test_outside_an_item_nothing_is_charged_and_the_door_books_it():
    """A call no item is open for (a thread the handler started without the
    item's context) is not marked: the door books it, as before."""
    seen: list = []
    step = P.Step(kind="work", step_key="k", params={}, input_type="mpa/page",
                  output_type="mpa/page", host="http://h", secret="s")
    with mock.patch.object(urllib.request, "urlopen",
                           _door({"ok": True, "text": "t"}, seen)):
        assert step.chat("x").ok
    assert "X-mpa-accounted" not in seen[0]
    assert not tokens.active()


def test_charging_never_fails_a_call():
    with tokens.counting() as tally:
        charge_tokens("m", "s", "many", None)
        charge_tokens(None, None, -5, 3)
        tokens.charge_answer({"not": "a list"})
        tokens.charge_answer([None, {"model": "m", "prompt_tokens": "x"}])
    assert all(line["prompt_tokens"] >= 0 for line in tally.lines())
