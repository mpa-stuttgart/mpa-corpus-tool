"""One slice, one fetch per file.

`Step.fetch` goes back through the host on purpose — that is what lets the host
see and refuse a request for something a plugin has no business reading, and
what keeps a confidential corpus out of a JSON body. It was also an
unconditional GET called once per ITEM, and a slice of a part-level step is the
pages of one file.

Measured on a dev instance with a single 10 MB report: 883 fetches of the same
bytes in one visible log window, roughly 9 GB over the loopback for one
document, because `pdf:figures` and `pdf:transcribe` each open the file per
page. Nothing was wrong with the answers; there were simply hundreds of
identical questions.
"""
from __future__ import annotations

import pytest

from mpa_plugin_sdk import plugin as sdk


class _Wire:
    def __init__(self, monkeypatch, payload=b"%PDF-1.7 ..."):
        self.urls: list[str] = []
        self.payload = payload
        monkeypatch.setattr(sdk.urllib.request, "urlopen", self._open)

    def _open(self, req, timeout=None):    # noqa: ARG002 -- urlopen's signature
        self.urls.append(req.full_url)
        return _Body(self.payload)


class _Body:
    """What `urlopen` answers, as far as `fetch` reads it: a 200 with its
    length, read in blocks."""
    status = 200

    def __init__(self, raw):
        self.raw = raw
        self.headers = {"Content-Length": str(len(raw))}
        self._at = 0

    def read(self, amt=None):
        end = len(self.raw) if amt is None else self._at + amt
        block, self._at = self.raw[self._at:end], min(end, len(self.raw))
        return block

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _step():
    return sdk.Step(kind="extract", step_key="k", params={},
                    input_type="mpa/file", output_type="mpa/page",
                    host="http://host.invalid", secret="s")


def _item(item_id, url="/api/content/1?version=1"):
    return {"id": item_id, "content_url": url}


def test_the_pages_of_one_file_cost_one_fetch(monkeypatch):
    wire = _Wire(monkeypatch)
    step = _step()

    for page in range(1, 41):
        assert step.fetch(_item(page)) == wire.payload

    assert len(wire.urls) == 1


def test_a_second_file_in_the_same_slice_is_fetched(monkeypatch):
    """Not a cache of everything seen — the held entry is replaced. A slice
    that spans files must not grow a plugin's memory by the size of its
    batch."""
    wire = _Wire(monkeypatch)
    step = _step()

    step.fetch(_item(1, "/api/content/1?version=1"))
    step.fetch(_item(2, "/api/content/2?version=1"))
    step.fetch(_item(3, "/api/content/1?version=1"))

    assert wire.urls == ["http://host.invalid/api/content/1?version=1",
                         "http://host.invalid/api/content/2?version=1",
                         "http://host.invalid/api/content/1?version=1"]


def test_a_new_version_of_a_file_is_fetched_again(monkeypatch):
    """The address carries the version, so answering from memory can never
    return the bytes of a generation that has been replaced."""
    wire = _Wire(monkeypatch)
    step = _step()

    step.fetch(_item(1, "/api/content/1?version=1"))
    step.fetch(_item(1, "/api/content/1?version=2"))

    assert len(wire.urls) == 2


def test_each_slice_starts_empty(monkeypatch):
    """A `Step` is built per slice, so nothing is held across them. Bytes kept
    between slices would be a cache with no way to be told they went stale."""
    wire = _Wire(monkeypatch)

    _step().fetch(_item(1))
    _step().fetch(_item(1))

    assert len(wire.urls) == 2


def test_an_item_without_an_address_still_says_so(monkeypatch):
    _Wire(monkeypatch)
    with pytest.raises(LookupError):
        _step().fetch({"id": 1})


def test_a_failed_fetch_is_not_remembered_as_an_answer(monkeypatch):
    """A slice whose first fetch failed must be able to succeed on the next
    item — holding the failure would turn one bad moment into a dead slice."""
    calls = {"n": 0}

    def flaky(req, timeout=None):    # noqa: ARG001
        calls["n"] += 1
        if calls["n"] == 1:
            raise sdk.urllib.error.URLError("connection refused")
        return _Body(b"ok")

    monkeypatch.setattr(sdk.urllib.request, "urlopen", flaky)
    step = _step()

    with pytest.raises(LookupError):
        step.fetch(_item(1))
    assert step.fetch(_item(2)) == b"ok"
