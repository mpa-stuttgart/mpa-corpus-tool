"""A transfer that fails on the way is not the item's failure (2026-12-18).

`Step.fetch` turned a refused connection into `HostUnreachable` — the host
holds the step and charges nobody — but only what urllib wraps in `URLError`.
Once the response was open, a stalled read raised a bare `TimeoutError`, a
body cut short `IncompleteRead`, a dropped connection `ConnectionError`, and
each escaped to the handler's exception arm as the item's own final error. On
the house installation that settled 2,301 good Office files as "timed out"
within three hours of heavy load, never to be tried again.

These run a real HTTP server on the loopback, so the failures are the ones a
socket really raises, not stand-ins.
"""
from __future__ import annotations

import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mpa_plugin_sdk import HostUnreachable, Plugin, Result
from mpa_plugin_sdk import step as S

BODY = b"PK" + b"\0" * 4096


class _Host(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):        # noqa: N802 -- the stdlib's name
        how = self.path.rsplit("/", 1)[-1]
        if how == "whole":
            self._head(len(BODY))
            self.wfile.write(BODY)
        elif how == "stall":
            self._head(len(BODY))
            self.wfile.write(BODY[:100])
            self.wfile.flush()
            time.sleep(1.5)
        elif how == "trickle":
            self._head(len(BODY))
            step = len(BODY) // 8 + 1
            for start in range(0, len(BODY), step):
                self.wfile.write(BODY[start:start + step])
                self.wfile.flush()
                time.sleep(0.2)
        elif how == "short":
            self._head(len(BODY))
            self.wfile.write(BODY[:100])
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_RDWR)
        elif how == "chunked":
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(b"64\r\n" + BODY[:100] + b"\r\n")
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_RDWR)
        elif how == "missing":
            self.send_error(404)
        else:
            self.send_error(503)

    def _head(self, length: int) -> None:
        self.send_response(200)
        self.send_header("Content-Length", str(length))
        self.end_headers()


@pytest.fixture(scope="module")
def host():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Host)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture(autouse=True)
def _short_silence(monkeypatch):
    monkeypatch.setattr(S, "FETCH_TIMEOUT_S", 0.5)


def _plugin() -> Plugin:
    p = Plugin(id="t", version="2026-12-18.1")

    @p.node(kind="divide", input_type="mpa/file", output_type="mpa/file",
            outputs=("out", "error"))
    def divide(step, item):
        return Result(text=str(len(step.fetch(item))))

    return p


def _run(host: str, how: str) -> dict:
    return _plugin().run(
        {"kind": "divide", "step_key": "k", "params": {},
         "input_type": "mpa/file", "output_type": "mpa/file",
         "items": [{"id": 1, "content_url": f"/api/content/1/{how}"}]},
        host=host)


def test_a_whole_transfer_arrives(host):
    [result] = _run(host, "whole")["results"]
    assert result["outcome"] == "out"


@pytest.mark.parametrize("how", ["stall", "short", "chunked", "server-error"])
def test_a_transfer_that_fails_on_the_way_gives_the_slice_back(host, how):
    with pytest.raises(HostUnreachable):
        _run(host, how)


def test_a_file_the_host_does_not_have_is_the_items(host):
    """The host ANSWERED: a 404 is about this item."""
    [result] = _run(host, "missing")["results"]
    assert result["outcome"] == "error"
    assert "404" in result["detail"]["error"]


def test_the_silence_is_per_read_not_per_transfer(host):
    """A transfer that keeps sending is not cut, however long it takes in
    all: the deadline is for silence (0.5 s here), so a large file is not
    refused for its size. This one takes 1.6 s and is never silent 0.5 s."""
    [result] = _run(host, "trickle")["results"]
    assert result["outcome"] == "out"
    assert result["text"] == str(len(BODY))
