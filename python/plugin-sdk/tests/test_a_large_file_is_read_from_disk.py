"""A large file is read from disk, not from memory (2026-12-18).

PDFs of up to 2 GB are in the holdings. `fetch` holds a file in memory for as
long as a slice owes an item of it, and several slices of one pod can hold the
same report at once. `fetch_path` writes it to disk once per process and
generation, shares it between slices and drawings, and lets the least
recently used files go past a disk budget.

A real HTTP server on the loopback, as for the transfer tests.
"""
from __future__ import annotations

import os
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mpa_plugin_sdk import HostUnreachable, Plugin, Result
from mpa_plugin_sdk import step as S

BODY = bytes(range(256)) * 256          # 64 KiB
#: The tag the host gives an address, when a test changes it.
_tags: dict[str, str] = {}
_RANGE = re.compile(r"bytes=(\d+)-")
_asked: list[str] = []       # bodies
_probed: list[str] = []      # first bytes, asked for the tag


class _Host(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):        # noqa: N802 -- the stdlib's name
        path, _, query = self.path.partition("?")
        how = path.rsplit("/", 1)[-1]
        probe = self.headers.get("Range") == "bytes=0-0"
        (_probed if probe else _asked).append(self.path)
        match = _RANGE.match(self.headers.get("Range") or "")
        start = int(match.group(1)) if match else 0
        if how == "gone":
            self.send_error(503)
            return
        if probe:
            self.send_response(206)
            if how == "scanned" and "rendition=searchable" in query:
                self.send_header("X-Content-Rendition", "searchable")
            self.send_header("ETag", f'"{_tags.get(how, how)}"')
            self.send_header("Content-Range", f"bytes 0-0/{len(BODY)}")
            self.send_header("Content-Length", "1")
            self.end_headers()
            self.wfile.write(BODY[:1])
            return
        self.send_response(206 if start else 200)
        if start:
            self.send_header("Content-Range",
                             f"bytes {start}-{len(BODY) - 1}/{len(BODY)}")
        self.send_header("Content-Length", str(len(BODY) - start))
        self.end_headers()
        rest = BODY[start:]
        if how == "cut" and start == 0:
            self.wfile.write(rest[:1000])
            self.wfile.flush()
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
def _fresh_spool(monkeypatch, tmp_path):
    monkeypatch.setattr(S, "FETCH_TIMEOUT_S", 0.5)
    monkeypatch.setenv("MPA_PLUGIN_SPOOL_DIR", str(tmp_path))
    monkeypatch.setattr(S, "_spool", S._Spool())
    _asked.clear()
    _probed.clear()
    _tags.clear()


def _run(host: str, how: str, items: int = 1) -> dict:
    p = Plugin(id="t", version="2026-12-18.1")

    @p.node(kind="pages", input_type="mpa/file", output_type="mpa/file",
            outputs=("out", "error"))
    def pages(step, item):
        path = step.fetch_path(item)
        with open(path, "rb") as fh:
            return Result(text="same" if fh.read() == BODY else "differs")

    url = f"/api/content/7/{how}"
    return p.run({"kind": "pages", "step_key": "k", "params": {},
                  "input_type": "mpa/file", "output_type": "mpa/file",
                  "parallel": 4,
                  "items": [{"id": n, "content_url": url} for n in range(items)]},
                 host=host)


def _files(spool: S._Spool) -> list[str]:
    return [f for f in os.listdir(spool.directory())] if spool._dir else []


def test_a_file_is_fetched_to_disk_once_for_every_slice(host):
    first = _run(host, "whole", items=6)["results"]
    second = _run(host, "whole", items=2)["results"]
    assert {r["text"] for r in first + second} == {"same"}
    assert len(_asked) == 1, "the second slice reads the copy the first made"
    assert len(_probed) == 2, "each slice asks for the tag once"
    entry = S._spool.entries['/api/content/7/whole#whole']
    assert entry["users"] == 0, "nothing holds it once the slices are over"


def test_a_cut_transfer_resumes_onto_disk(host):
    [result] = _run(host, "cut")["results"]
    assert result["text"] == "same"
    assert len(_asked) == 2


def test_a_failed_fetch_leaves_no_file_behind(host):
    with pytest.raises(HostUnreachable):
        _run(host, "gone")
    assert _files(S._spool) == []
    assert S._spool.entries == {}


def test_files_nobody_holds_go_past_the_budget(host, monkeypatch):
    monkeypatch.setattr(S, "SPOOL_BYTES", len(BODY) + 1)
    _run(host, "whole")
    _run(host, "other")
    assert list(S._spool.entries) == ["/api/content/7/other#other"], \
        "the least recently used file went"
    assert len(_files(S._spool)) == 1


def test_a_file_in_use_is_never_taken_away(host, monkeypatch):
    monkeypatch.setattr(S, "SPOOL_BYTES", 0)
    step = S.Step(kind="pages", step_key="k", params={}, input_type="mpa/file",
                  output_type="mpa/file", host=host)
    path = step.fetch_path({"id": 1, "content_url": "/api/content/7/whole"})
    _run(host, "other")
    assert os.path.exists(path), "held by a step, kept whatever the budget"
    step._let_go()
    assert not os.path.exists(path)


def test_a_rendition_is_read_from_disk_too(host):
    """The searchable copy of a 2 GB scan is as large as the scan, and every
    page step of it reads the copy."""
    step = S.Step(kind="pages", step_key="k", params={}, input_type="mpa/file",
                  output_type="mpa/file", host=host)
    scanned = {"id": 1, "content_url": "/api/content/7/scanned"}
    path = step.rendition_path(scanned, "searchable")
    with open(path, "rb") as fh:
        assert fh.read() == BODY
    assert step.rendition_path(scanned, "searchable") == path
    assert step.fetch_path(scanned) != path, "the copy is not the file"
    plain = {"id": 2, "content_url": "/api/content/7/whole"}
    assert step.rendition_path(plain, "searchable") is None
    asked = len(_asked)
    assert step.rendition_path(plain, "searchable") is None
    assert len(_asked) == asked, "an absence is remembered"
    step._let_go()
    assert all(e["users"] == 0 for e in S._spool.entries.values())


def test_other_bytes_under_the_same_address_are_fetched_again(host):
    """A reinstalled host numbers its files from 1 again; a plugin that
    outlived it must not hand out the old bytes under the new address."""
    assert {r["text"] for r in _run(host, "whole")["results"]} == {"same"}
    _tags["whole"] = "after-a-reinstall"
    assert {r["text"] for r in _run(host, "whole")["results"]} == {"same"}
    assert len(_asked) == 2, "the new bytes are fetched, not the old ones read"


def test_a_spool_left_by_a_dead_process_is_swept(tmp_path):
    """A plugin killed for its memory leaves its spool; the pod's `/tmp`
    outlives the container, so the next process clears it."""
    dead = tmp_path / "mpa-spool-999999999-abc"     # no such process
    earlier = tmp_path / f"mpa-spool-{os.getpid()}-old"   # a restart's pid
    living = tmp_path / "mpa-spool-1-xyz"           # init: alive, not ours
    other = tmp_path / "unrelated"
    for d in (dead, earlier, living, other):
        d.mkdir()
        (d / "f").write_bytes(b"x")
    mine = S._spool.directory()
    assert not dead.exists() and not earlier.exists()
    assert living.exists() and other.exists()
    assert os.path.isdir(mine)
