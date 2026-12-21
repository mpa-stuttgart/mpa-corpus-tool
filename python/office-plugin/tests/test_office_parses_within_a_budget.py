"""The office plugin parses within a byte budget (2026-12-18).

A parse holds the whole package as objects until it ends; what it returns is
text. One pod reached 26.9 GiB and was OOM-killed while its siblings sat at 1
and 4.5 GiB, because nothing bounded how many parses ran at once. The budget
is weighted by the file's size, so small files keep flowing past a big one,
and a file larger than the whole budget parses alone instead of never.
"""
from __future__ import annotations

import threading
import time

import pytest

from mpa_office_plugin import ooxml


@pytest.fixture(autouse=True)
def _budget(monkeypatch):
    monkeypatch.setattr(ooxml, "PARSE_BUDGET", 100)
    monkeypatch.setattr(ooxml, "_PARSE_WAIT_NOTE_S", 0.05)
    assert ooxml.parsing_now() == 0


def _hold(nbytes: int, entered: threading.Event, leave: threading.Event,
          step=None) -> threading.Thread:
    def run():
        with ooxml.parse_budget(nbytes, step):
            entered.set()
            leave.wait(5)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def test_a_parse_waits_while_the_budget_is_spent_and_a_small_one_does_not():
    first_in, first_out = threading.Event(), threading.Event()
    first = _hold(60, first_in, first_out)
    assert first_in.wait(2)

    big_in, big_out = threading.Event(), threading.Event()
    big = _hold(60, big_in, big_out)
    small_in, small_out = threading.Event(), threading.Event()
    small = _hold(10, small_in, small_out)

    assert small_in.wait(2), "a small file is not held up behind a big one"
    assert not big_in.wait(0.2), "60 + 60 is over a budget of 100"
    first_out.set()
    assert big_in.wait(2)
    for done in (big_out, small_out):
        done.set()
    for thread in (first, big, small):
        thread.join(2)
    assert ooxml.parsing_now() == 0


def test_a_file_larger_than_the_budget_parses_alone():
    other_in, other_out = threading.Event(), threading.Event()
    other = _hold(10, other_in, other_out)
    assert other_in.wait(2)

    huge_in, huge_out = threading.Event(), threading.Event()
    huge = _hold(10_000, huge_in, huge_out)
    assert not huge_in.wait(0.2)
    other_out.set()
    assert huge_in.wait(2), "never refused: it waits until it is alone"
    assert ooxml.parsing_now() == 100
    huge_out.set()
    for thread in (other, huge):
        thread.join(2)


def test_a_wait_for_the_budget_is_not_silence():
    """The host's deadline is for silence, and a thread waiting here computes
    nothing the host could see."""
    notes: list[dict] = []

    class Step:
        def progress(self, note="", **facts):
            notes.append({"note": note, **facts})

    first_in, first_out = threading.Event(), threading.Event()
    first = _hold(100, first_in, first_out)
    assert first_in.wait(2)
    second_in, second_out = threading.Event(), threading.Event()
    second = _hold(50, second_in, second_out, Step())
    time.sleep(0.3)
    first_out.set()
    assert second_in.wait(2)
    second_out.set()
    for thread in (first, second):
        thread.join(2)
    assert notes and notes[0]["note"] == "waiting for the parse budget"
    assert notes[0]["bytes"] == 50


def test_a_parse_that_fails_gives_its_share_back():
    def unreadable(_raw):
        raise ooxml.Unreadable("not a package")

    with pytest.raises(ooxml.Unreadable):
        ooxml.parsed("/api/content/1?version=1", "test", lambda: b"x" * 50,
                     unreadable)
    assert ooxml.parsing_now() == 0


def test_a_wait_for_a_host_that_has_left_ends():
    """2026-12-20: slices waited behind a parse of hours, saying so every
    fifteen seconds, after the host had long given them up. A wait whose host
    has left (`Step.gone`) leaves the queue instead of parsing for nobody."""
    hog_in, hog_out = threading.Event(), threading.Event()
    hog = _hold(100, hog_in, hog_out)
    assert hog_in.wait(2)

    class Step:
        gone = False

        def progress(self, note="", **facts):
            pass

    step = Step()
    caught: list[BaseException] = []

    def wait():
        try:
            with ooxml.parse_budget(10, step):
                pass
        except BaseException as exc:      # noqa: BLE001 -- what it raised
            caught.append(exc)

    waiter = threading.Thread(target=wait, daemon=True)
    waiter.start()
    time.sleep(0.1)
    assert waiter.is_alive()
    step.gone = True
    waiter.join(2)
    assert not waiter.is_alive()
    from mpa_plugin_sdk import HostUnreachable
    assert isinstance(caught[0], HostUnreachable)
    assert ooxml.parsing_now() == 100            # the hog's, not the waiter's
    hog_out.set()
    hog.join(2)
