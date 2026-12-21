"""A cut transfer is picked up where it stopped, and a file too large to hold
is refused before its body is read (2026-12-18).

A 1,076 MB report was fetched three times an hour, each try cut short near
the end (`IncompleteRead(1020264448 bytes read, 108480663 more expected)`)
and started again from byte 0. The content door honours `Range`, so `fetch`
now asks for the rest. And a file larger than `MPA_PLUGIN_FETCH_MAX_MB` is the
item's own state, said from the size the host announces.

A real HTTP server on the loopback, so the cuts are the ones a socket raises.
"""
from __future__ import annotations

import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mpa_plugin_sdk import HostUnreachable, Plugin, Result
from mpa_plugin_sdk import step as S

BODY = bytes(range(256)) * 64          # 16 KiB, every offset recognisable
_RANGE = re.compile(r"bytes=(\d+)-")
_asked: list[str | None] = []


class _Host(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):        # noqa: N802 -- the stdlib's name
        how = self.path.rsplit("/", 1)[-1]
        asked = self.headers.get("Range")
        _asked.append(asked)
        match = _RANGE.match(asked or "")
        start = int(match.group(1)) if match and how != "no-ranges" else 0
        if start:
            self.send_response(206)
            self.send_header("Content-Range",
                             f"bytes {start}-{len(BODY) - 1}/{len(BODY)}")
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(BODY) - start))
        self.end_headers()
        rest = BODY[start:]
        cut_each_try = how in ("cut-twice", "no-ranges", "cut-always")
        if (cut_each_try or start == 0) and how != "whole":
            # Cut every try a quarter of the file further on: progress each time.
            stop = min(len(rest), len(BODY) // 4)
            if how == "cut-twice" and start >= len(BODY) // 2:
                stop = len(rest)
            self.wfile.write(rest[:stop])
            self.wfile.flush()
            if stop < len(rest):
                self.connection.shutdown(socket.SHUT_RDWR)
            return
        self.wfile.write(rest)


@pytest.fixture(scope="module")
def host():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Host)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(S, "FETCH_TIMEOUT_S", 0.5)
    _asked.clear()


def _run(host: str, how: str) -> dict:
    p = Plugin(id="t", version="2026-12-18.1")

    @p.node(kind="divide", input_type="mpa/file", output_type="mpa/file",
            outputs=("out", "error"))
    def divide(step, item):
        data = step.fetch(item)
        return Result(text="same" if data == BODY else f"differs: {len(data)}")

    return p.run({"kind": "divide", "step_key": "k", "params": {},
                  "input_type": "mpa/file", "output_type": "mpa/file",
                  "items": [{"id": 1, "content_url": f"/api/content/1/{how}"}]},
                 host=host)


def test_a_cut_transfer_resumes_where_it_stopped(host):
    [result] = _run(host, "cut-once")["results"]
    assert result["text"] == "same"
    assert _asked == [None, f"bytes={len(BODY) // 4}-"]


def test_each_resume_that_brings_bytes_earns_another(host):
    [result] = _run(host, "cut-twice")["results"]
    assert result["text"] == "same"
    assert len(_asked) == 3


def test_a_host_that_ignores_the_range_is_read_from_the_start(host):
    """It answers 200 with the whole file; the bytes held are dropped, not
    glued in front of it. Each try reaches as far as the last, so no try
    brings anything new and the slice goes back."""
    with pytest.raises(HostUnreachable):
        _run(host, "no-ranges")
    assert len(_asked) == 2


def test_resuming_ends_after_its_count(host, monkeypatch):
    monkeypatch.setattr(S, "FETCH_RESUMES", 1)
    with pytest.raises(HostUnreachable):
        _run(host, "cut-always")
    assert len(_asked) == 2


def test_a_file_too_large_to_hold_is_the_items_and_costs_no_body(host,
                                                                   monkeypatch):
    monkeypatch.setattr(S, "FETCH_MAX_BYTES", len(BODY) - 1)
    [result] = _run(host, "whole")["results"]
    assert result["outcome"] == "error"
    assert "MPA_PLUGIN_FETCH_MAX_MB" in result["detail"]["error"]
    assert len(_asked) == 1
