"""A batch waits for its lane (2026-09-25).

Priority alone does not keep the engine usable: vLLM does not pre-empt a
running request when its sequence slots are full, so sixteen page
transcriptions in flight are sixteen slots a person's research cannot have.
A batch lane bounds how many requests of priority >= 5 (eval, batch) one
process sends to one OpenAI-compat service at a time — two by day, what the
deploy allows by night — and it BLOCKS rather than refusing, because a refusal
is what the pipeline's failure streak would count against the step.

Configured by `MPA_BATCH_LANES="service=day|night;…"` and
`MPA_BATCH_NIGHT_HOURS` (Berlin wall clock, default 20-6). Without the first
there is no lane at all, which is how the tool behaved before.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from backend.services import llm

MODEL = "qwen3.8-27b-int4"
SERVICE = "qwen38-chat-server"
UTC = timezone.utc


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {MODEL: SERVICE})
    monkeypatch.setattr(llm, "BATCH_LANES", {})
    monkeypatch.setattr(llm, "BATCH_NIGHT", (20 * 60, 6 * 60))
    llm.reset_lanes()
    yield
    llm.reset_lanes()


def _lanes(monkeypatch, **spec):
    monkeypatch.setattr(llm, "BATCH_LANES", {SERVICE: (spec.get("day", 1),
                                                       spec.get("night", 1))})
    llm.reset_lanes()
    return llm._lane_for(SERVICE)


def _until(check, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return check()


# --- configuration -------------------------------------------------------------

def test_the_lane_setting_is_read_per_service():
    assert llm._parse_lanes("qwen38-chat-server=2|8; glm52-hybrid=3") == {
        "qwen38-chat-server": (2, 8), "glm52-hybrid": (3, 3)}
    # Comma-separated like the other model maps of this module, too.
    assert llm._parse_lanes("a=1|2,b=4") == {"a": (1, 2), "b": (4, 4)}


def test_an_unreadable_lane_is_left_out_and_an_empty_one_raised():
    """Read at import time, so nothing here may raise; and a lane that
    admits nothing would hold a slice until the plugin's own timeout turned
    the wait into an item error."""
    assert llm._parse_lanes("bad=x|y, half=, =3, zero=0|2") == {"zero": (1, 2)}
    assert llm._parse_lanes("") == {}


def test_the_night_window_setting():
    assert llm._parse_night("20-6") == (1200, 360)
    assert llm._parse_night(" 20:30 - 6:15 ") == (1230, 375)
    assert llm._parse_night("24-6") == (0, 360)
    assert llm._parse_night("") is None
    assert llm._parse_night("6-6") is None
    assert llm._parse_night("nachts") is None


def test_without_the_setting_there_is_no_lane():
    """The behaviour before lanes: nothing waits, nothing is counted."""
    assert llm.lane_needed(SERVICE, "batch") is None
    with llm.batch_lane(SERVICE, "batch") as waited:
        assert waited == 0.0
    assert llm.lane_http_client(MODEL, "batch") is None
    assert llm.lane_status() == {}


def test_only_eval_and_batch_take_a_lane(monkeypatch):
    lane = _lanes(monkeypatch, day=2, night=2)
    assert llm.lane_needed(SERVICE, "interactive") is None
    assert llm.lane_needed(SERVICE, "swarm") is None
    assert llm.lane_needed(SERVICE, "eval") is lane
    assert llm.lane_needed(SERVICE, "batch") is lane
    # …and only for the service that has one.
    assert llm.lane_needed("glm52-hybrid", "batch") is None
    assert llm.lane_needed(None, "batch") is None


# --- blocking and releasing --------------------------------------------------------

def test_a_full_lane_blocks_and_a_release_lets_the_next_one_through(monkeypatch):
    lane = _lanes(monkeypatch, day=2, night=2)
    monkeypatch.setattr(llm, "_berlin_now",
                        lambda: datetime(2026, 9, 25, 10, tzinfo=UTC))
    lane.acquire()
    lane.acquire()
    got = threading.Event()

    def third():
        lane.acquire()
        got.set()

    worker = threading.Thread(target=third, daemon=True)
    worker.start()
    assert _until(lambda: lane.waiting == 1)
    assert not got.is_set() and lane.inflight == 2

    lane.release()
    assert got.wait(5)
    worker.join(5)
    assert lane.inflight == 2 and lane.waiting == 0
    assert lane.waits == 1 and lane.served == 3
    lane.release()
    lane.release()
    assert lane.inflight == 0


def test_releasing_more_than_was_taken_is_an_error(monkeypatch):
    lane = _lanes(monkeypatch)
    with pytest.raises(ValueError):
        lane.release()


def test_the_lane_is_freed_when_the_call_fails(monkeypatch):
    lane = _lanes(monkeypatch)
    with pytest.raises(RuntimeError):
        with llm.batch_lane(SERVICE, "batch"):
            raise RuntimeError("the engine went away")
    assert lane.inflight == 0


def test_the_pipeline_port_waits_for_its_lane(monkeypatch):
    """End to end through the door every built-in step passes: with one
    place, the second page is sent only when the first came back."""
    from backend.services.corpus import models

    lane = _lanes(monkeypatch, day=1, night=1)
    monkeypatch.setattr(llm, "ensure_awake", lambda *a, **kw: None)
    first_in = threading.Event()
    first_may_answer = threading.Event()
    order: list[str] = []

    def fake_post(url, payload, headers, **kw):
        prompt = payload["messages"][0]["content"]
        order.append(f"sent:{prompt}")
        if prompt == "Seite 1":
            first_in.set()
            first_may_answer.wait(10)
        order.append(f"done:{prompt}")
        return {"choices": [{"message": {"content": "Text"}}], "usage": {}}

    monkeypatch.setattr(llm, "_post_json_geduldig", fake_post)
    port = models.OllamaChat()
    one = threading.Thread(target=port.chat, args=("Seite 1",),
                           kwargs={"model": MODEL}, daemon=True)
    two = threading.Thread(target=port.chat, args=("Seite 2",),
                           kwargs={"model": MODEL}, daemon=True)
    one.start()
    assert first_in.wait(5)
    two.start()
    assert _until(lambda: lane.waiting == 1)
    assert order == ["sent:Seite 1"]

    first_may_answer.set()
    one.join(5)
    two.join(5)
    assert order == ["sent:Seite 1", "done:Seite 1",
                     "sent:Seite 2", "done:Seite 2"]
    assert lane.inflight == 0 and lane.waits == 1


def test_a_live_request_passes_a_full_lane(monkeypatch):
    """The lane is the batch's, not the engine's: a person's question does
    not queue behind it."""
    lane = _lanes(monkeypatch, day=1, night=1)
    lane.acquire()
    sent: list[dict] = []
    monkeypatch.setattr(llm, "_post_json_geduldig",
                        lambda url, payload, headers, **kw: sent.append(headers)
                        or {"choices": [{"message": {"content": "ja"}}]})
    done = threading.Event()
    threading.Thread(target=lambda: (llm.chat_raw(
        [{"role": "user", "content": "Frage"}], model=MODEL), done.set()),
        daemon=True).start()
    assert done.wait(5)
    assert sent == [{"X-Vllm-Priority": "0"}]
    lane.release()


# --- day and night -----------------------------------------------------------------

def _berlin(y, mo, d, h, mi=0):
    """A Berlin wall-clock time, as the UTC instant it is."""
    offset = 2 if llm._last_sunday(y, 3) <= datetime(y, mo, d, h, mi, tzinfo=UTC) \
        < llm._last_sunday(y, 10) else 1
    return datetime(y, mo, d, h, mi, tzinfo=UTC) - timedelta(hours=offset)


def test_the_night_window_wraps_midnight_on_the_berlin_clock():
    window = (20 * 60, 6 * 60)
    for (h, mi), night in {(19, 59): False, (20, 0): True, (23, 30): True,
                           (0, 0): True, (5, 59): True, (6, 0): False,
                           (12, 0): False}.items():
        when = _berlin(2026, 9, 25, h, mi)
        assert llm.is_night(when, window) is night, (h, mi)
        # The same instants in winter, when Berlin is UTC+1.
        assert llm.is_night(_berlin(2026, 1, 15, h, mi), window) is night


def test_a_window_that_does_not_wrap():
    assert llm.is_night(_berlin(2026, 9, 25, 13), (12 * 60, 14 * 60))
    assert not llm.is_night(_berlin(2026, 9, 25, 14), (12 * 60, 14 * 60))


def test_no_window_is_never_night(monkeypatch):
    monkeypatch.setattr(llm, "BATCH_NIGHT", None)
    assert not llm.is_night(_berlin(2026, 9, 25, 2))


def test_the_lane_takes_its_night_bound_at_night(monkeypatch):
    lane = _lanes(monkeypatch, day=2, night=6)
    monkeypatch.setattr(llm, "_berlin_now",
                        lambda: llm.to_berlin(_berlin(2026, 9, 25, 23)))
    assert lane.capacity() == 6 and llm.lane_status()[SERVICE]["night_now"]
    monkeypatch.setattr(llm, "_berlin_now",
                        lambda: llm.to_berlin(_berlin(2026, 9, 25, 9)))
    assert lane.capacity() == 2
    assert llm.lane_status()[SERVICE] == {
        "day": 2, "night": 6, "night_now": False, "capacity": 2,
        "inflight": 0, "waiting": 0, "served": 0, "waits": 0, "waited_s": 0.0}


def test_a_waiting_request_goes_when_the_night_opens_the_lane(monkeypatch):
    """Nobody signals the window opening; the waiter re-reads the bound."""
    lane = _lanes(monkeypatch, day=1, night=2)
    monkeypatch.setattr(llm, "LANE_RECHECK_S", 0.05)
    clock = {"now": llm.to_berlin(_berlin(2026, 9, 25, 19, 59))}
    monkeypatch.setattr(llm, "_berlin_now", lambda: clock["now"])
    lane.acquire()
    got = threading.Event()
    threading.Thread(target=lambda: (lane.acquire(), got.set()),
                     daemon=True).start()
    assert _until(lambda: lane.waiting == 1)
    clock["now"] = llm.to_berlin(_berlin(2026, 9, 25, 20, 1))
    assert got.wait(5)
    assert lane.inflight == 2
    lane.release()
    lane.release()


def test_the_berlin_clock_without_a_tz_database(monkeypatch):
    """A slim image may ship no zoneinfo; the EU rule by hand must agree with
    the real zone at every hour of a year, the two changeovers included."""
    real = llm._BERLIN
    if real is None:
        pytest.skip("no tz database here to compare against")
    start = datetime(2026, 1, 1, tzinfo=UTC)
    hours = [start + timedelta(hours=h) for h in range(0, 366 * 24)]
    expected = [llm.to_berlin(h).utcoffset() for h in hours]
    monkeypatch.setattr(llm, "_BERLIN", None)
    assert [llm.to_berlin(h).utcoffset() for h in hours] == expected
    # The changeovers of 2026: 29 March and 25 October, 01:00 UTC.
    assert llm._last_sunday(2026, 3) == datetime(2026, 3, 29, 1, tzinfo=UTC)
    assert llm._last_sunday(2026, 10) == datetime(2026, 10, 25, 1, tzinfo=UTC)
