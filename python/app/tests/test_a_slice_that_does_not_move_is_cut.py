"""A slice that talks but does not move is cut.

The host gives a plugin's slice a budget for SILENCE, and every note resets it
(`test_a_slice_that_says_so_may_take_its_time.py`). A note can be true for
ever, though: a parse queued behind the office plugin's byte budget said
"waiting for the parse budget" every fifteen seconds for as long as the parse
ahead of it took, and on 2026-12-20 forty-five slices had been open for seven
to fourteen hours, nineteen on a step that owed nothing, each holding a share
of the slice ceiling from the files that were still owed.

So the host keeps a second clock (`plugins.STALL_S`, `MPA_PLUGIN_STALL`): a
result line, or a note naming a count it has not heard before, moves the
slice; a note that the plugin is waiting or computing does not. Past it the
slice is cut like a silent one, with what was delivered kept, and the items
the last "computing" note named are the ones it is laid at.

Against a real socket, as the silence tests are: the claim is about what
arrives on the wire.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.services.corpus import plugins as host_plugins
from mpa_corpus import plugins as contract

#: The silence budget for these tests: generous, so only the stall can end a
#: call.
SILENCE_S = 5
#: The stall budget for these tests.
STALL_S = 0.6
NOTE_S = 0.1


class _Server:
    """A one-off NDJSON plugin on a free port, writing `body(wfile)`."""

    def __init__(self, body):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):        # noqa: N802
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                try:
                    body(self.wfile)
                except (BrokenPipeError, ConnectionResetError):
                    pass              # the host hung up, which is the point

            def log_message(self, *args):        # noqa: ARG002
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       daemon=True)

    def __enter__(self):
        self.thread.start()
        port = self.httpd.server_address[1]
        return host_plugins.HttpTransport(
            where={"office": f"http://127.0.0.1:{port}"}, secrets={})

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def _line(wfile, message: dict) -> None:
    wfile.write((json.dumps(message) + "\n").encode("utf-8"))
    wfile.flush()


@pytest.fixture(autouse=True)
def _stall(monkeypatch):
    monkeypatch.setattr(host_plugins, "STALL_S", STALL_S)


def _invoke(transport):
    return transport.invoke("office", "/run", {"kind": "office:sections"},
                            timeout=SILENCE_S)


def test_a_slice_that_only_waits_is_cut():
    """One item delivered, then notes that it is waiting, for ever. The call
    ends a stall budget later, keeps the delivered line, and lays the cut at
    nobody: nothing was computing."""
    def body(wfile):
        _line(wfile, {"progress": {"note": "slice", "done": 0, "total": 2}})
        _line(wfile, {"result": {"item_id": 1, "outcome": "out"}})
        for _ in range(200):
            time.sleep(NOTE_S)
            _line(wfile, {"progress": {"note": "waiting for the parse budget",
                                       "waited_s": 15}})

    with _Server(body) as transport:
        started = time.monotonic()
        with pytest.raises(contract.SliceCut) as caught:
            _invoke(transport)
        took = time.monotonic() - started

    assert took < SILENCE_S, f"waited {took:.1f}s on a slice that only waited"
    cut = caught.value
    assert cut.stalled and not cut.died
    assert [r["item_id"] for r in cut.results] == [1]
    assert cut.computing == []
    assert "did not move" in str(cut)


def test_the_cut_is_laid_at_what_was_computing():
    """A thread computing one document for ever: the cut names that item and
    not the one beside it, which was waiting."""
    def body(wfile):
        for _ in range(200):
            time.sleep(NOTE_S)
            _line(wfile, {"progress": {"note": "computing", "items": [7],
                                       "cpu_s": 1.5}})

    with _Server(body) as transport:
        with pytest.raises(contract.SliceCut) as caught:
            _invoke(transport)
    assert caught.value.stalled
    assert caught.value.computing == [7]


def test_a_slice_that_moves_is_not_cut():
    """Pages counted up one at a time, for three stall budgets in all: each new
    count moves the slice, so it finishes."""
    pages = int(3 * STALL_S / NOTE_S)

    def body(wfile):
        for done in range(1, pages + 1):
            time.sleep(NOTE_S)
            _line(wfile, {"progress": {"note": "ocr", "done": done,
                                       "total": pages}})
            _line(wfile, {"progress": {"note": "computing", "items": [1]}})
        _line(wfile, {"results": [{"item_id": 1, "outcome": "out"}]})

    with _Server(body) as transport:
        answer = _invoke(transport)
    assert answer["results"] == [{"item_id": 1, "outcome": "out"}]


def test_the_same_count_said_again_is_not_movement():
    """A plugin repeating "3 of 200" has not moved since it first said it."""
    def body(wfile):
        for _ in range(200):
            time.sleep(NOTE_S)
            _line(wfile, {"progress": {"note": "ocr", "done": 3,
                                       "total": 200}})

    with _Server(body) as transport:
        with pytest.raises(contract.SliceCut) as caught:
            _invoke(transport)
    assert caught.value.stalled


def test_zero_switches_the_stall_clock_off(monkeypatch):
    monkeypatch.setattr(host_plugins, "STALL_S", 0)

    def body(wfile):
        for _ in range(int(3 * STALL_S / NOTE_S)):
            time.sleep(NOTE_S)
            _line(wfile, {"progress": {"note": "waiting on fetch"}})
        _line(wfile, {"results": []})

    with _Server(body) as transport:
        assert _invoke(transport) == {"results": []}
