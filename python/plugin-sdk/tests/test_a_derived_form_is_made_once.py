"""A whole-file form is made once per file and generation, then kept.

`Step.derived` is for the expensive forms — a conversion through a helper —
that several steps of the same file need. The host's rendition is the cache
that lasts, the process keeps the bytes for the steps that follow, and only a
step that declared the rendition records it.
"""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from mpa_plugin_sdk import plugin as sdk
from mpa_plugin_sdk.plugin import Step


class FakeHost:
    """The two doors `derived` uses: the content door, which answers a
    rendition it does not have with the file and says so, and the rendition
    door, which keeps what it is given."""

    def __init__(self) -> None:
        self.original = b"the original bytes"
        self.kept: dict[str, bytes] = {}
        self.gets: list[str] = []
        self.puts: list[str] = []
        host = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                url = urlparse(self.path)
                kind = (parse_qs(url.query).get("rendition") or [""])[0]
                host.gets.append(kind or "original")
                body = host.kept.get(kind) if kind else None
                self.send_response(200)
                self.send_header("X-Content-Rendition",
                                 kind if body is not None else "original")
                self.end_headers()
                self.wfile.write(body if body is not None else host.original)

            def do_PUT(self):
                kind = self.path.rstrip("/").rsplit("/", 1)[-1]
                body = self.rfile.read(int(self.headers["Content-Length"]))
                host.kept[kind] = body
                host.puts.append(kind)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"blob_ref": "_rendition/x/' + kind.encode()
                                 + b'/1.1"}')

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


@pytest.fixture
def host():
    sdk._derived_clear()
    fake = FakeHost()
    yield fake
    fake.server.shutdown()
    sdk._derived_clear()


ITEM = {"id": 1, "file_id": 1, "content_url": "/api/content/1?version=1"}


def _step(host, renditions=("docx",)) -> Step:
    return Step(kind="sections", step_key="k", params={}, input_type="mpa/file",
                output_type="office/section", host=host.url,
                renditions=tuple(renditions))


def test_the_first_step_makes_it_and_records_it(host):
    made: list[bytes] = []

    def make(data: bytes) -> bytes:
        made.append(data)
        return b"converted"

    got = _step(host).derived(ITEM, "docx", make)
    assert got.data == b"converted" and got.made
    assert made == [b"the original bytes"]
    assert got.rendition is not None and got.rendition.kind == "docx"
    assert host.kept == {"docx": b"converted"}


def test_a_later_process_reads_the_kept_form_and_makes_nothing(host):
    host.kept["docx"] = b"converted earlier"

    def make(data: bytes) -> bytes:
        raise AssertionError("made again although the host keeps it")

    got = _step(host, renditions=()).derived(ITEM, "docx", make)
    assert got.data == b"converted earlier" and not got.made
    # A step that did not declare the rendition records nothing.
    assert got.rendition is None and host.puts == []


def test_a_declaring_step_records_a_form_it_did_not_make(host):
    """A rendition belongs to the step that records it: the step that made it
    first may be swept with its run, and the copy with it."""
    host.kept["docx"] = b"converted earlier"
    got = _step(host).derived(ITEM, "docx", lambda data: b"never")
    assert not got.made and got.rendition is not None
    assert host.puts == ["docx"]


def test_the_steps_that_follow_do_not_ask_the_host_again(host):
    calls = []
    first = _step(host, renditions=())
    first.derived(ITEM, "docx", lambda data: calls.append(1) or b"converted")
    asked = list(host.gets)
    second = _step(host, renditions=())
    got = second.derived(ITEM, "docx", lambda data: calls.append(1) or b"x")
    assert got.data == b"converted" and calls == [1]
    assert host.gets == asked


def test_a_new_generation_is_a_new_form(host):
    _step(host, renditions=()).derived(ITEM, "docx", lambda data: b"one")
    host.kept.clear()
    newer = {**ITEM, "content_url": "/api/content/1?version=2"}
    got = _step(host, renditions=()).derived(newer, "docx", lambda data: b"two")
    assert got.data == b"two" and got.made


def test_threads_asking_at_once_make_it_once(host):
    """The pages of one file arrive together on several threads. Each finding
    the cache empty used to make the whole form beside the others."""
    made = []
    started = threading.Event()

    def make(data: bytes) -> bytes:
        made.append(1)
        started.set()
        threading.Event().wait(0.2)        # long enough for the others to queue
        return b"converted"

    results = []
    threads = [threading.Thread(target=lambda: results.append(
        _step(host, renditions=()).derived(ITEM, "docx", make).data))
        for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert made == [1]
    assert results == [b"converted"] * 4
    assert sdk._derived_gates == {}        # noqa: SLF001 -- nothing left held


# --- a form used where there is one, never made -------------------------------

def test_a_form_the_host_keeps_is_read(host):
    host.kept["searchable"] = b"the copy"
    step = _step(host, renditions=())
    assert step.rendition_of(ITEM, "searchable") == b"the copy"


def test_a_form_the_host_does_not_keep_is_none_and_nothing_is_made(host):
    step = _step(host, renditions=())
    assert step.rendition_of(ITEM, "searchable") is None
    assert host.puts == []


def test_an_absence_is_asked_once_per_slice(host):
    """The host answers a form it does not have with the FILE. A step asking
    once per page would download the report every time to learn there is no
    copy — so the first answer stands for the rest of the slice."""
    step = _step(host, renditions=())
    step.rendition_of(ITEM, "searchable")
    asked = len(host.gets)
    step.rendition_of(ITEM, "searchable")
    assert len(host.gets) == asked
    # A new slice asks again: the copy may have been made since.
    host.kept["searchable"] = b"made since"
    assert _step(host, renditions=()).rendition_of(ITEM, "searchable") \
        == b"made since"
