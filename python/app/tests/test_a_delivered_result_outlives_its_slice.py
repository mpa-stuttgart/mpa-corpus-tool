"""A result the plugin delivered is kept, whatever becomes of the slice.

The plugin sends each item's result the moment the item is done
(`{"result": …}`, asked for with `stream_results`). The host reads them
beside the notes; a slice that then ends badly — silence past the budget, an
error line, a process gone — raises `SliceCut` carrying the lines that did
arrive, so the engine writes them and only the rest go back. Against a real
socket, because "the timeout is per read" is a claim about the standard
library (see `test_a_slice_that_says_so_may_take_its_time.py`).
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.services.corpus import plugins as host_plugins
from mpa_corpus import plugins as contract

SILENCE_S = 1


def _line(wfile, message: dict) -> None:
    wfile.write((json.dumps(message) + "\n").encode("utf-8"))
    wfile.flush()


class _Server:
    def __init__(self, body):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):        # noqa: N802 -- BaseHTTPRequestHandler's
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                body(self.wfile)

            def log_message(self, *args):        # noqa: ARG002 -- quiet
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


def _invoke(transport):
    return transport.invoke("office", "/run", {"kind": "sheets"},
                            timeout=SILENCE_S)


def test_delivered_results_join_the_answer():
    def body(wfile):
        _line(wfile, {"result": {"item_id": 1, "outcome": "out"}})
        _line(wfile, {"progress": {"note": "item", "done": 1, "total": 2}})
        _line(wfile, {"results": [{"item_id": 2, "outcome": "empty"}]})

    with _Server(body) as transport:
        answer = _invoke(transport)

    assert [r["item_id"] for r in answer["results"]] == [1, 2]


def test_silence_after_a_delivery_keeps_the_delivery():
    """One file keeps the plugin silent past the budget. The item finished
    before it is not lost with it."""
    def body(wfile):
        _line(wfile, {"result": {"item_id": 1, "outcome": "out"}})
        time.sleep(20)

    with _Server(body) as transport:
        started = time.monotonic()
        with pytest.raises(contract.SliceCut) as caught:
            _invoke(transport)
        took = time.monotonic() - started

    assert took < 10
    assert "timed out" in str(caught.value).lower()
    assert caught.value.results == [{"item_id": 1, "outcome": "out"}]


def test_an_error_line_after_a_delivery_keeps_the_delivery():
    def body(wfile):
        _line(wfile, {"result": {"item_id": 1, "outcome": "out"}})
        _line(wfile, {"error": "500 MemoryError: "})

    with _Server(body) as transport:
        with pytest.raises(contract.SliceCut, match="MemoryError") as caught:
            _invoke(transport)

    assert [r["item_id"] for r in caught.value.results] == [1]


def test_a_stream_that_ends_without_an_answer_says_what_it_settled():
    def body(wfile):
        _line(wfile, {"result": {"item_id": 1, "outcome": "out"}})

    with _Server(body) as transport:
        with pytest.raises(contract.SliceCut,
                           match="stopped answering.*1 of its items") as caught:
            _invoke(transport)

    assert len(caught.value.results) == 1


def test_silence_is_not_a_death():
    def body(wfile):
        time.sleep(20)

    with _Server(body) as transport:
        with pytest.raises(contract.SliceCut) as caught:
            _invoke(transport)

    assert caught.value.died is False


def test_a_connection_cut_in_the_middle_of_a_chunk_is_a_death():
    """What the host sees when the plugin's process is killed: a chunked
    answer that stops inside a chunk. Delivered stays delivered, and the cut
    says the process died (`SliceCut.died`), which `executors.remote` counts
    against the items it left unfinished."""
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):        # noqa: N802 -- BaseHTTPRequestHandler's
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            line = (json.dumps({"result": {"item_id": 1, "outcome": "out"}})
                    + "\n").encode("utf-8")
            self.wfile.write(b"%x\r\n%s\r\n" % (len(line), line))
            self.wfile.write(b"400\r\n{\"result\": ")
            self.wfile.flush()
            self.close_connection = True

        def log_message(self, *args):        # noqa: ARG002 -- quiet
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        transport = host_plugins.HttpTransport(
            where={"office": f"http://127.0.0.1:{httpd.server_address[1]}"},
            secrets={})
        with pytest.raises(contract.SliceCut) as caught:
            _invoke(transport)
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)

    assert caught.value.died is True
    assert caught.value.results == [{"item_id": 1, "outcome": "out"}]
