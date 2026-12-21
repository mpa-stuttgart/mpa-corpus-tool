"""A host that cannot be reached does not settle the items in hand.

The host has believed this in one direction since the day plugins existed:
`executors/remote.run` turns any transport failure into `PluginUnreachable`,
which the scheduler holds and backs off from without charging the items,
because "nothing is wrong with the items, and charging them would eventually
mark perfectly good pages as permanently failed because a service was
restarting". The plugin end believed nothing of the kind. `Step.fetch` raised
a plain `LookupError`, the SDK's item loop turns any exception into a FINAL
error result, and the host writes that as the item's own outcome.

Seen on the first rollout of the Postgres deployment (2026-08-25). While the
host's pod was still coming up, `pdf:extract` asked for the one report in the
corpus and got `Connection refused`. That settled the file as errored at zero
attempts, no backoff applied because nothing had raised, and the divider every
PDF goes through never ran again — a corpus permanently stuck on a service
that had been unavailable for a few seconds. Only a person pressing "retry"
undoes it.

`HostUnreachable` is that direction of the rule.
"""
from __future__ import annotations

import json
import urllib.error

import pytest

from mpa_plugin_sdk import HostUnreachable, Made, Plugin
from mpa_plugin_sdk import plugin as sdk


class _Refused:
    """`urlopen` with nobody at the other end."""

    def __init__(self, monkeypatch, exc=None):
        self.exc = exc or urllib.error.URLError(
            ConnectionRefusedError(111, "Connection refused"))
        self.calls = 0
        monkeypatch.setattr(sdk.urllib.request, "urlopen", self._open)

    def _open(self, req, timeout=None):    # noqa: ARG002 -- urlopen's signature
        self.calls += 1
        raise self.exc


def _step():
    return sdk.Step(kind="extract", step_key="k", params={},
                    input_type="mpa/file", output_type="mpa/page",
                    host="http://host.invalid", secret="s")


def _item(item_id=1):
    return {"id": item_id, "content_url": f"/api/content/{item_id}?version=1"}


# --- what fetch raises --------------------------------------------------------

def test_a_refused_connection_is_the_host_and_not_the_item(monkeypatch):
    _Refused(monkeypatch)
    with pytest.raises(HostUnreachable):
        _step().fetch(_item())


def test_a_timeout_is_the_host_too(monkeypatch):
    _Refused(monkeypatch, urllib.error.URLError(TimeoutError("timed out")))
    with pytest.raises(HostUnreachable):
        _step().fetch(_item())


def test_a_404_stays_the_item(monkeypatch):
    """The host ANSWERED, about this item: its bytes are gone. That is the
    item's own state and belongs in the item's ledger."""
    _Refused(monkeypatch, urllib.error.HTTPError(
        "http://host.invalid/api/content/1", 404, "Not Found", {}, None))
    with pytest.raises(LookupError) as caught:
        _step().fetch(_item())
    assert not isinstance(caught.value, HostUnreachable)


def test_a_500_is_the_host(monkeypatch):
    _Refused(monkeypatch, urllib.error.HTTPError(
        "http://host.invalid/api/content/1", 500, "Internal Error", {}, None))
    with pytest.raises(HostUnreachable):
        _step().fetch(_item())


def test_an_old_handler_still_catches_it(monkeypatch):
    """A handler written against the contract as it was caught what `fetch`
    used to raise. Subclassing `LookupError` is what keeps that working."""
    _Refused(monkeypatch)
    with pytest.raises(LookupError):
        _step().fetch(_item())


def test_storing_a_rendition_has_the_same_two_answers(monkeypatch):
    wire = _Refused(monkeypatch)
    with pytest.raises(HostUnreachable):
        _step().put_rendition({"id": 1, "file_id": 1}, "searchable", b"x")
    assert wire.calls == 1


# --- what the slice does with it ---------------------------------------------

def _plugin(fail_with):
    plugin = Plugin(id="t", version="2026-08-25.1")
    plugin.content_type(id="page", parent="mpa/file", locator={"page_no": "int"})

    @plugin.node(kind="extract", input_type="mpa/file", output_type="t/page",
                 outputs=("out", "error"))
    def extract(step, item):        # noqa: ARG001
        if fail_with is not None:
            raise fail_with
        return [Made(text="a page", locator={"page_no": 1})]

    return plugin


def _run(plugin, items=(1, 2, 3)):
    return plugin.run({"kind": "extract", "step_key": "k",
                       "input_type": "mpa/file", "output_type": "t/page",
                       "items": [{"id": i} for i in items]},
                      host="http://host.invalid", secret="s")


def test_the_slice_goes_back_unrun(monkeypatch):
    """Not one error result per item — no result at all. Every item in the
    slice is as pending as it was before, and the host's own
    `PluginUnreachable` accounting takes it from there."""
    with pytest.raises(HostUnreachable):
        _run(_plugin(HostUnreachable("could not fetch /api/content/1")))


def test_an_ordinary_failure_is_still_the_item(monkeypatch):
    """The rule is about the host being away, not about errors in general. A
    handler that cannot read a page it did receive still errors that page."""
    answer = _run(_plugin(ValueError("page 2 is not a page")))
    assert [r["outcome"] for r in answer["results"]] == ["error"] * 3


def test_a_working_slice_is_untouched(monkeypatch):
    answer = _run(_plugin(None))
    assert [r["outcome"] for r in answer["results"]] == ["out"] * 3


def test_the_first_item_does_not_speak_for_the_rest(monkeypatch):
    """The whole point of raising rather than reporting: the items behind the
    one in hand are not written off with it.

    And they are not ASKED for either. Serially that meant "the slice stopped
    at the first item"; since a slice runs several items at a time
    (2026-09-01) it means "no item starts after the host was found away" —
    what is already in flight cannot be taken back, so the bound is the
    parallelism, not one. Sixty items against a restarting service would
    otherwise be sixty timeouts."""
    seen = []
    plugin = Plugin(id="t", version="2026-08-25.1")
    plugin.content_type(id="page", parent="mpa/file", locator={"page_no": "int"})

    @plugin.node(kind="extract", input_type="mpa/file", output_type="t/page",
                 outputs=("out", "error"))
    def extract(step, item):        # noqa: ARG001
        seen.append(item["id"])
        raise HostUnreachable("connection refused")

    with pytest.raises(HostUnreachable):
        _run(plugin, items=range(1, 61))
    assert len(seen) <= sdk.PARALLEL, (
        f"the slice kept asking a host that is away ({len(seen)} of 60)")


# --- and what the service answers --------------------------------------------

def test_the_service_says_503_in_the_last_line():
    """The host being away is still a 503, and it is now the last LINE.

    `/run` answers as it works, so its status line goes out before the first
    page is turned and nothing after that can be an HTTP error any more. The
    503 is kept because it is what the sentence means and what the host reads
    it back as — an environment failure that charges no item — and only the
    place it is written has moved.

    A 404 is the other half and has not moved: an unknown kind is knowable
    before any work starts, so it is refused before the stream opens.
    """
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from mpa_plugin_sdk import asgi_app

    plugin = _plugin(HostUnreachable("could not fetch /api/content/1"))
    client = TestClient(asgi_app(plugin, host="http://host.invalid", secret=""),
                        raise_server_exceptions=False)
    asked = {"kind": "extract", "step_key": "k", "input_type": "mpa/file",
             "output_type": "t/page", "items": [{"id": 1}]}
    answer = client.post("/run", json=asked)
    assert answer.status_code == 200, answer.text
    assert answer.headers["content-type"].startswith("application/x-ndjson")
    lines = [json.loads(line) for line in answer.text.splitlines() if line.strip()]
    assert lines[-1]["error"].startswith("503 ")
    assert "could not fetch" in lines[-1]["error"]

    unknown = client.post("/run", json={**asked, "kind": "nonesuch"})
    assert unknown.status_code == 404, unknown.text
    del fastapi
