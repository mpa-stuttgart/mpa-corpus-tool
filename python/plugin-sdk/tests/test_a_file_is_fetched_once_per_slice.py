"""A file is fetched once per slice, however many of its pages run at once
(2026-10-29).

The host used to send a wide step one request per item, and a `Step` is built
per request, so every page of a report fetched the whole report: sixteen pages
at a time were sixteen fetches and sixteen copies of it in the plugin's memory
(the OOM of the PDF plugin). The host now sends the slice in one request with
its width (`parallel`); here the threads of that request share one fetch per
file, and a file is let go once its last item is done.
"""
from __future__ import annotations

import threading
import time

from mpa_plugin_sdk import plugin as P
from mpa_plugin_sdk.plugin import Plugin, Result


def _slice(urls: list[str], parallel: int | None = None) -> dict:
    request = {"kind": "work", "step_key": "k", "params": {},
               "input_type": "mpa/page", "output_type": "mpa/page",
               "items": [{"id": n, "content_url": url}
                         for n, url in enumerate(urls, start=1)]}
    if parallel is not None:
        request["parallel"] = parallel
    return request


def _rig(monkeypatch, handler=None):
    fetched: list[str] = []
    lock = threading.Lock()

    def download(self, url, timeout):
        with lock:
            fetched.append(url)
        time.sleep(0.05)          # long enough for every thread to ask at once
        return url.encode()

    monkeypatch.setattr(P.Step, "_download", download)
    p = Plugin(id="t", version="2026-10-29.1")

    def default(step, item):
        return Result(text=step.fetch(item).decode())

    p.node(kind="work", input_type="mpa/page", output_type="mpa/page",
           outputs=("out",))(handler or default)
    return p, fetched


def test_sixteen_pages_of_one_report_are_one_fetch(monkeypatch):
    p, fetched = _rig(monkeypatch)
    out = p.run(_slice(["/api/content/7"] * 16, parallel=16), host="http://h")
    assert fetched == ["/api/content/7"]
    assert len(out["results"]) == 16


def test_the_width_is_the_hosts_word(monkeypatch):
    monkeypatch.setattr(P, "PARALLEL", 2)
    live = most = 0
    lock = threading.Lock()

    def handler(step, item):
        nonlocal live, most
        with lock:
            live += 1
            most = max(most, live)
        time.sleep(0.05)
        with lock:
            live -= 1
        return Result(text="x")

    p, _ = _rig(monkeypatch, handler)
    p.run(_slice(["/a"] * 12, parallel=8), host="http://h")
    assert most > 2
    most = 0
    p.run(_slice(["/a"] * 12), host="http://h")
    assert most <= 2


def test_interleaved_files_are_fetched_once_each_and_answered_in_order(monkeypatch):
    p, fetched = _rig(monkeypatch)
    urls = ["/a", "/b", "/a", "/c", "/b", "/a"]
    out = p.run(_slice(urls, parallel=4), host="http://h")
    assert sorted(fetched) == ["/a", "/b", "/c"]
    assert [r["item_id"] for r in out["results"]] == [1, 2, 3, 4, 5, 6]
    assert [r["text"] for r in out["results"]] == urls


def test_a_file_is_let_go_after_its_last_item(monkeypatch):
    seen: list[set[str]] = []

    def handler(step, item):
        step.fetch(item)
        seen.append(set(step._held))
        return Result(text="x")

    p, fetched = _rig(monkeypatch, handler)
    p.run(_slice(["/a", "/a", "/b", "/b"], parallel=1), host="http://h")
    assert fetched == ["/a", "/b"]
    # While /b is read, /a — whose items are all done — is no longer held.
    assert seen[2] == {"/b"} and seen[3] == {"/b"}
