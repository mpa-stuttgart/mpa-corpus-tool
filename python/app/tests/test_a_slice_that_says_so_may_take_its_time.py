"""A plugin's slice is given a budget for SILENCE, not for work.

Before this, `POST /run` had one timeout for the whole call — 300 s by default
(`MPA_PLUGIN_TIMEOUT`). That number is a guess about work whose size the host
does not know and cannot learn: sixty-four pages of OCR is four minutes on one
report and forty on the next, and the same slice of `pdf:searchable` over a
two-hundred-page scan is longer again. Set it small and good work is thrown
away as "plugin unreachable", the items go back unsettled and the step is
backed off; set it large — the only safe direction — and a plugin that has
genuinely hung holds a scheduler slot for the whole of it, every pass.

So the plugin says what it is doing while it does it and the host budgets the
gaps between those notes instead (`mpa_plugin_sdk.server.NDJSON`,
`Step.progress`). The mechanism is one line of arithmetic nobody has to write:
a socket timeout in Python is per read, so a plugin that keeps writing keeps
being waited for, and one that stops is abandoned that many seconds later.

The three things that follow, and this file is each of them against a real
socket, because "the timeout is per read" is a claim about the standard library
and not about our code:

  * work that takes longer than the budget and says so, finishes,
  * work that stops saying anything is given up on soon after it stops — not
    after however long the largest job anybody might submit would have taken,
  * a stream that ends with no answer in it is a FAILURE and not an empty
    result. A plugin killed halfway through a slice (the OOM killer during a
    large OCR is the case this whole mechanism exists for) would otherwise come
    back as `{}` — which reads to the applier as a plugin that answered about
    no item, so every page in the slice is noted against, and nothing anywhere
    says the process died.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.services.corpus import plugins as host_plugins

#: One "page" of the pretend slice, and how many. Six of them at 0.3 s is 1.8 s
#: of work under a budget of one second of silence — comfortably over, so the
#: old rule fails the same test.
STEP_S = 0.3
PAGES = 6
#: What the host allows between two notes, for these tests only.
SILENCE_S = 1

ANSWER = {"results": [{"item_id": 1, "outcome": "out"}]}


def _serving(handler_body):
    """A one-off HTTP server on a free port, gone when the block ends."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):        # noqa: N802 -- BaseHTTPRequestHandler's name
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            handler_body(self.wfile)

        def log_message(self, *args):        # noqa: ARG002 -- quiet
            pass

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def _line(wfile, message: dict) -> None:
    wfile.write((json.dumps(message) + "\n").encode("utf-8"))
    wfile.flush()


class _Server:
    def __init__(self, body):
        self.httpd = _serving(body)
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       daemon=True)

    def __enter__(self):
        self.thread.start()
        port = self.httpd.server_address[1]
        return host_plugins.HttpTransport(
            where={"slow": f"http://127.0.0.1:{port}"}, secrets={})

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def test_work_that_says_what_it_is_doing_outlives_the_budget():
    """1.8 s of work under a 1 s budget, and it finishes: what is being waited
    for is the next note, and there is one every 0.3 s."""
    def body(wfile):
        for done in range(1, PAGES + 1):
            time.sleep(STEP_S)
            _line(wfile, {"progress": {"note": "ocr", "done": done,
                                       "total": PAGES}})
        _line(wfile, ANSWER)

    seen: list[dict] = []
    with _Server(body) as transport:
        started = time.monotonic()
        answer = transport.invoke("slow", "/run", {"kind": "slow:ocr"},
                                  timeout=SILENCE_S, on_progress=seen.append)
        took = time.monotonic() - started

    assert answer == ANSWER
    assert took > SILENCE_S, "the test did not take longer than the budget"
    # And the notes arrived, in order, while the call was open — the host logs
    # them, which is the difference between "it is working" and "it has hung"
    # for whoever is watching a step that has been going for twenty minutes.
    assert [note["done"] for note in seen] == list(range(1, PAGES + 1))


def test_work_that_stops_saying_anything_is_given_up_on():
    """Two notes, then silence. The wait ends a budget after the last one and
    not after the length of the largest job anybody might submit."""
    def body(wfile):
        _line(wfile, {"progress": {"note": "ocr", "done": 1, "total": 200}})
        _line(wfile, {"progress": {"note": "ocr", "done": 2, "total": 200}})
        time.sleep(20)

    with _Server(body) as transport:
        started = time.monotonic()
        with pytest.raises(Exception) as caught:       # noqa: PT011 -- socket
            transport.invoke("slow", "/run", {"kind": "slow:ocr"},
                             timeout=SILENCE_S)
        took = time.monotonic() - started

    assert took < 10, f"waited {took:.1f}s on a plugin that had gone quiet"
    assert "timed out" in str(caught.value).lower()


def test_a_slice_that_ends_without_an_answer_is_a_failure():
    """The plugin got through four pages and then its process went away. That
    is not a slice in which nothing was asked about any item."""
    def body(wfile):
        for done in range(1, 5):
            _line(wfile, {"progress": {"note": "ocr", "done": done,
                                       "total": 200}})

    with _Server(body) as transport:
        with pytest.raises(RuntimeError, match="stopped answering"):
            transport.invoke("slow", "/run", {"kind": "slow:ocr"},
                             timeout=SILENCE_S)


def test_the_plugins_own_sentence_survives_the_stream():
    """`/run` answers as it works, so its status line is long gone by the time
    a slice fails. A failure is the last LINE, and it has to read the way the
    status it replaced did — `executors/remote` turns any of it into
    `PluginUnreachable`, but the sentence is what an operator sees."""
    def body(wfile):
        _line(wfile, {"progress": {"note": "slice", "done": 0, "total": 1}})
        _line(wfile, {"error": "503 could not fetch /api/content/1"})

    with _Server(body) as transport:
        with pytest.raises(RuntimeError, match="could not fetch"):
            transport.invoke("slow", "/run", {"kind": "slow:ocr"},
                             timeout=SILENCE_S)


def test_a_plugin_that_streams_nothing_still_works():
    """The fallback, and the contract for a third party who mounts `dispatch`
    in their own framework: a plain JSON answer, the whole call under the same
    budget, exactly as before."""
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):        # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = json.dumps(ANSWER).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):        # noqa: ARG002
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        transport = host_plugins.HttpTransport(
            where={"plain": f"http://127.0.0.1:{httpd.server_address[1]}"},
            secrets={})
        assert transport.invoke("plain", "/run", {"kind": "plain:x"},
                                timeout=SILENCE_S) == ANSWER
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
