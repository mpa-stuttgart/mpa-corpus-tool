"""A swarm tells the page what it found while it runs (2026-09-26).

The workers of a swarm reported only a COUNT of sources; the finds sat in
each worker's local registry until the merge re-registered them under new
numbers, so nothing a worker found could be opened before the answer stood.
Now:

  * after every tool result a worker posts `found` with the finds the page
    has not seen — each with its address, keyed by an identity that survives
    the merge (`subagents.find_key`), never with the worker's own number;
  * a tool that found nothing new posts nothing;
  * the swarm's `done` carries `numbers`: what every key is numbered in the
    parent registry after the merge, one map for the swarm;
  * a worker that ran out of steps settles `done` and says `exhausted`.

No model: the workers are scripted, the tools register what the script says.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import AIMessage  # noqa: E402

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402

TID = "t-finds"


def _address(file_id: int, item_id: int) -> dict:
    return {"file_id": file_id, "file_version": 1, "item_type": "mpa/page",
            "item_id": item_id, "locator": {"page_no": item_id % 100}}


#: What a search for `query` registers: (file, place, address or None).
FINDS: dict[str, list[tuple[str, str | None, dict | None]]] = {
    "p41": [("752329.pdf", "S. 4", _address(1, 41))],
    "p41+p47": [("752329.pdf", "S. 4", _address(1, 41)),
                ("752329.pdf", "S. 7", _address(1, 47))],
    "p99": [("752466.pdf", "S. 9", _address(2, 99))],
    "nothing": [],
    "old": [("alt.pdf", "S. 2", None), ("alt.pdf", None, None)],
}


class _Worker:
    """Searches once per query of its script, then answers."""

    def __init__(self, queries: list[str]):
        self.queries = queries

    def invoke(self, messages, config=None):
        done = sum(1 for m in messages if isinstance(m, AIMessage))
        if done < len(self.queries):
            return AIMessage(content="", tool_calls=[
                {"name": "search", "args": {"query": self.queries[done]},
                 "id": f"s{done}"}])
        return AIMessage(content="Befund [Quelle 1].")


@pytest.fixture()
def rig(monkeypatch):
    """The tools, scripted: a search registers what FINDS says for its
    query. Which model answers is patched per test, since each one scripts
    its own workers."""
    def dispatch(reg, mem, name, args, filters, lang, config_id, run_id=None, as_if=None):
        query = str(args.get("query") or "")
        lines = []
        for file, place, address in FINDS.get(query, []):
            n = sources.register(reg, file, place, matches=[query],
                                 **(address or {}))
            lines.append(f"[Quelle {n}] {file} {place or ''}")
        return "\n".join(lines) or "nichts", len(lines), []

    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    SC.reset()
    yield
    SC.reset()


def _worker_events(rig, queries: list[str], *, max_steps: int = 8) -> tuple[dict, list[dict]]:
    """One worker on its own, its events drained off the swarm's queue."""
    swarm = SC.Swarm(TID, 1, ["Teilaufgabe"])
    worker = _Worker(queries)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SA, "make_llm", lambda model=None, **kw: worker)
        res = SA.run_subagent("Teilaufgabe", [], None, "de", "m", swarm=swarm,
                              index=0, round_no=1, max_steps=max_steps)
    return res, swarm.drain()


def _of(events: list[dict], status: str) -> list[dict]:
    return [e for e in events if e.get("status") == status]


# -- found ------------------------------------------------------------------------

def test_found_is_posted_only_with_new_finds_and_keyed_by_address(rig):
    res, events = _worker_events(rig, ["p41", "p41+p47", "nothing"])
    found = _of(events, "found")
    # Three searches, two of them with something new: page 41, then page 47
    # alone — page 41 was told already, and a second search that finds it
    # again is not news.
    assert [[f["key"] for f in ev["finds"]] for ev in found] == [
        ["1:mpa/page:41"], ["1:mpa/page:47"]]
    assert [ev["step"] for ev in found] == [1, 2]
    for ev in found:
        assert ev["type"] == "phase" and ev["node"] == "subagent"
        assert ev["index"] == 0 and ev["round"] == 1
        for find in ev["finds"]:
            # The address travels whole, the worker's number never.
            assert set(sources.ADDRESS_KEYS) <= set(find)
            assert "no" not in find
            assert find["file"] == "752329.pdf"
            assert find["matches"]
    assert found[1]["finds"][0]["place"] == "S. 7"
    assert found[1]["finds"][0]["locator"] == {"page_no": 47}
    # The count on the progress rows keeps saying how many so far.
    counts = [ev["sources"] for ev in _of(events, "progress") if ev.get("tool")]
    assert counts == [0, 1, 2]
    assert res["exhausted"] is False


def test_a_find_without_an_address_is_keyed_by_report_and_place(rig):
    _, events = _worker_events(rig, ["old"])
    [found] = _of(events, "found")
    assert [f["key"] for f in found["finds"]] == ["alt.pdf|S. 2", "alt.pdf|"]
    assert found["finds"][1]["place"] is None
    assert found["finds"][0]["item_type"] is None


def test_the_key_is_the_same_in_the_worker_and_in_the_parent():
    info = {"no": 3, "file": "a.pdf", "place": "S. 4", **_address(1, 41)}
    assert SA.find_key(info) == SA.find_key({**info, "no": 12})
    assert SA.find_key(info) == "1:mpa/page:41"
    # A figure on a page is its own find, keyed by its crop.
    figure = {"no": 1, "file": "a.pdf", "place": "S. 4",
              "figure": {"image_key": "img-7", "kind": "figure"}}
    assert SA.find_key(figure) == "a.pdf|S. 4|img-7"


def test_a_worker_that_finds_nothing_new_posts_no_found(rig):
    _, events = _worker_events(rig, ["nothing", "nothing"])
    assert _of(events, "found") == []
    assert [ev["sources"] for ev in _of(events, "progress")] == [0, 0, 0, 0, 0, 0]


# -- exhausted --------------------------------------------------------------------

def test_a_worker_out_of_steps_says_so(rig):
    res, events = _worker_events(rig, ["p41", "p99"], max_steps=1)
    assert res["exhausted"] is True and res["stopped"] is False
    # Its one step's find was told before the budget ran out.
    assert [[f["key"] for f in ev["finds"]] for ev in _of(events, "found")] == [
        ["1:mpa/page:41"]]


# -- the merge ------------------------------------------------------------------------

def _delegate(rig, tasks: dict[str, list[str]], *, max_steps: int = 8) -> list[dict]:
    """`run_delegate` outside the graph, every worker scripted by its task."""
    events: list[dict] = []
    workers = {task: _Worker(queries) for task, queries in tasks.items()}

    def make_llm(model=None, **kw):
        return _Picker(workers)

    profile = SA.FanoutProfile(worker_model="m",
                               worker_think=False, max_steps=max_steps,
                               concurrency=2, request_class="swarm")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SA, "make_llm", make_llm)
        SA.run_delegate(sources.new(), [], {"tasks": list(tasks)}, None, "de",
                        "m", emit=events.append, round_no=1, profile=profile)
    return events


class _Picker:
    """One model object for the pool: it answers as the worker whose task
    the conversation opens with."""

    def __init__(self, workers: dict[str, _Worker]):
        self.workers = workers

    def invoke(self, messages, config=None):
        task = str(messages[1].content)
        for name, worker in self.workers.items():
            if task.startswith(name):
                return worker.invoke(messages, config)
        raise AssertionError(f"no worker for {task!r}")


def test_the_merge_numbers_every_find_the_page_was_told(rig):
    events = _delegate(rig, {"Erster": ["p41", "p41+p47"], "Zweiter": ["p41", "p99"]})
    told = {f["key"] for ev in events if ev.get("status") == "found"
            for f in ev["finds"]}
    assert told == {"1:mpa/page:41", "1:mpa/page:47", "2:mpa/page:99"}
    [done] = [ev for ev in events if ev.get("node") == "swarm"
              and ev.get("status") == "done"]
    # Page 41, found by both workers, is one key with one number; the
    # numbers are the parent's, handed out in task order.
    assert done["numbers"] == {"1:mpa/page:41": 1, "1:mpa/page:47": 2,
                               "2:mpa/page:99": 3}
    assert done["sources"] == 3
    assert set(done["numbers"]) == told
    # Every worker settled done, none of them out of steps.
    settled = [ev for ev in events if ev.get("node") == "subagent"
               and ev.get("status") == "done"]
    assert len(settled) == 2 and not any("exhausted" in ev for ev in settled)


def test_a_worker_out_of_steps_settles_done_and_the_row_says_why(rig):
    events = _delegate(rig, {"Knapp": ["p41", "p99"]}, max_steps=1)
    [done] = [ev for ev in events if ev.get("node") == "subagent"
              and ev.get("status") == "done"]
    assert done["exhausted"] is True
    assert done["steps"] == 1 and done["sources"] == 1


def test_an_empty_merge_still_says_so(rig):
    events = _delegate(rig, {"Leer": ["nothing"]})
    [done] = [ev for ev in events if ev.get("node") == "swarm"
              and ev.get("status") == "done"]
    assert done["numbers"] == {} and done["sources"] == 0
