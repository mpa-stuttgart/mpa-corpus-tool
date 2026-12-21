"""Tokens travel with the item (2026-12-16).

A plugin's call through the host's model door is answered by whichever
replica the request lands on, and only one of them runs the slice: found by
its step key in memory, the call counted as `other` on the others. And a
slice over files of two groups split its tokens by item count, not by who
spent them. So the door answers what a call spent (`usage`), the SDK charges
it to the item it was made for and says so (`X-Mpa-Accounted: item`, and the
door books nothing), and the item's result line carries the tokens back to
the replica running the slice, which books them for the group of the item's
own file — exactly. What a plugin's own service spent is charged the same
way, and what is only estimated is shown as such.

The world: groups A and B; document 1 is A's, document 2 is B's.
"""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from mpa_corpus import runtime, testing

SECRET = "s3cret-for-the-tokens"
PASSWORD = "lange-passphrase"


class _Req:
    query_params: dict = {}


class _Answer:
    ok, text, error, duration_s = True, "gelesen", None, 0.1


class _Spending:
    """A `ports.Chat` that counts its call where the real one does
    (`llm.spent`, beside every answer that carries a count)."""

    def __init__(self, fail: bool = False):
        self.fail = fail

    def chat(self, prompt, images=None, model=None, **kw):
        from backend.services import llm
        llm.spent(model, 100, 10)
        if self.fail:
            raise RuntimeError("the service went away mid-answer")
        return _Answer()


@pytest.fixture()
def door(db, monkeypatch):
    from backend.data.usage import record
    from backend.services import llm
    from backend.services.corpus import plugins as host_plugins

    testing.enable_pdf_plugin()
    monkeypatch.setattr(host_plugins.transport(), "secrets",
                        {"pdf": SECRET}, raising=False)
    monkeypatch.setattr(llm, "ensure_awake", lambda *a, **kw: None)
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {"vlm": "rag-deep"})
    record.forget()
    yield lambda port: monkeypatch.setattr(runtime, "chat", lambda: port)
    record.forget()


def _call(accounted=None):
    from backend.api.routes import plugins as route
    body = {"kind": "pdf:transcribe", "step_key": "abc", "prompt": "Lies",
            "model": "vlm"}
    return route.api_plugin_chat(body, _Req(), x_plugin_secret=SECRET,
                                 x_mpa_accounted=accounted)


def _booked() -> list:
    from backend.data.usage import record
    tokens, _, _ = record.take()
    return [(key[2], key[5], v[1], v[2], v[3]) for key, v in tokens.items()]


def test_the_door_says_what_a_call_spent(door):
    door(_Spending())
    out = _call("item")
    assert out["ok"]
    assert out["usage"] == [{"model": "vlm", "service": "rag-deep",
                             "prompt_tokens": 100, "completion_tokens": 10,
                             "calls": 1}]


def test_a_call_accounted_by_its_item_is_not_booked_by_the_door(door):
    door(_Spending())
    _call("item")
    assert _booked() == []


def test_a_call_without_the_mark_is_booked_by_the_door_as_before(door):
    door(_Spending())
    out = _call(None)
    assert out["usage"][0]["prompt_tokens"] == 100
    # No slice of step `abc` runs here: purpose `other`, as before.
    assert _booked() == [("other", "vlm", 100, 10, 1)]


def test_a_call_whose_answer_never_arrives_is_booked_by_the_door(door):
    """The plugin hears a 500, not the usage: nobody else will book it."""
    door(_Spending(fail=True))
    with pytest.raises(RuntimeError):
        _call("item")
    assert _booked() == [("other", "vlm", 100, 10, 1)]


def test_a_refused_call_is_still_refused_before_anything_is_spent(door):
    from backend.api.routes import plugins as route
    door(_Spending())
    with pytest.raises(HTTPException):
        route.api_plugin_chat({"kind": "pdf:figures", "prompt": "x"}, _Req(),
                              x_plugin_secret=SECRET, x_mpa_accounted="item")
    assert _booked() == []


# --- the replica running the slice books them per item ------------------------

@pytest.fixture()
def groups(db, sign_in):
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.data import connect
    from backend.data.usage import record

    record.forget()
    with TestClient(app) as client:
        sign_in(client, "root", admin=True)
        a = client.post("/api/groups", json={"name": "A"}).json()["id"]
        b = client.post("/api/groups", json={"name": "B"}).json()["id"]
        conn = connect()
        try:
            for doc, group in ((1, a), (2, b)):
                testing.seed_document(conn, doc_id=doc, pages=2)
                conn.execute("UPDATE projects SET group_id = ? WHERE id = ?",
                             (group, doc))
            conn.commit()
        finally:
            conn.close()
        yield {"client": client, "a": a, "b": b}
    record.forget()


def _line(prompt, completion, estimated=False, service="rag-ocr"):
    entry = {"model": "paddleocr-vl", "service": service,
             "prompt_tokens": prompt, "completion_tokens": completion,
             "calls": 1}
    if estimated:
        entry["estimated"] = True
    return entry


def _run_slice(conn, lines: dict[int, list]) -> None:
    """One slice of `pdf:blocks_vlm` whose items' result lines say `lines`."""
    from mpa_corpus import content, usage
    from mpa_corpus.executors import remote

    ctx = SimpleNamespace(conn=conn, type=SimpleNamespace(
        input_type=content.PAGE))
    node = {"node_id": "vlm", "kind": "pdf:blocks_vlm", "step_key": "kv"}
    with usage.slice_of({"id": 7, "run_id": 3}, node) as found:
        for item_id, tokens in lines.items():
            remote._charge_tokens(ctx, item_id, {"tokens": tokens})
    usage.report(conn, found, list(lines), content.PAGE)


def _tokens(conn, group):
    from backend.data.usage import report
    now = time.time()
    return report.tokens(conn, now - 3600, now + 60, group)


def test_two_items_of_two_groups_are_booked_each_for_its_own(groups):
    from backend.data import connect
    from backend.data.usage import flush

    conn = connect()
    try:
        # A's page spent ten times what B's did: no split by item count.
        _run_slice(conn, {101: [_line(1000, 100)], 201: [_line(100, 10)]})
        flush.flush(conn)
        mine, theirs = _tokens(conn, groups["a"]), _tokens(conn, groups["b"])
    finally:
        conn.close()
    assert [(t["purpose"], t["detail"], t["model"], t["service"], t["prompt"],
             t["completion"], t["calls"]) for t in mine] == [
        ("pipeline", "pdf:blocks_vlm", "paddleocr-vl", "rag-ocr", 1000, 100,
         1)]
    assert [(t["prompt"], t["completion"]) for t in theirs] == [(100, 10)]
    assert mine[0]["estimated_prompt"] == 0


def test_an_estimate_is_booked_as_one_and_shown_as_one(groups,
                                                       monkeypatch):
    from backend.data import connect
    from backend.data.usage import flush, report
    from backend.services import llm

    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS",
                        {"paddleocr-vl": "rag-ocr"})
    conn = connect()
    try:
        # The plugin did not know the service: named from the model.
        _run_slice(conn, {101: [_line(800, 40, estimated=True, service=""),
                                _line(200, 10)]})
        flush.flush(conn)
        [mine] = _tokens(conn, groups["a"])
        now = time.time()
        everyone = report.installation_report(conn, now - 3600, now + 60)
    finally:
        conn.close()
    assert mine["service"] == "rag-ocr"
    assert (mine["prompt"], mine["completion"]) == (1000, 50)
    assert (mine["estimated_prompt"], mine["estimated_completion"]) == (800, 40)
    [row] = [g for g in everyone["groups"] if g["id"] == groups["a"]]
    assert row["estimated"] == 840


def test_a_line_that_says_nonsense_costs_nothing(groups):
    from backend.data import connect
    from backend.data.usage import flush

    conn = connect()
    try:
        _run_slice(conn, {101: "lots", 102: [None, {"prompt_tokens": -3}]})
        flush.flush(conn)
        mine = _tokens(conn, groups["a"])
    finally:
        conn.close()
    assert mine == []
