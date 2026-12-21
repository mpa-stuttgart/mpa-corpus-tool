"""A swarm runs its workers and can be finished (2026-09-25).

A fan-out runs for minutes inside ONE tools node; what the stream sees of it
travels through the in-process registry (agentgraph/swarm_control.py):

  * a worker waiting for its place says so until it starts;
  * finishing the swarm ("answer now", a course correction, a stream that
    was left) ends every worker after its current step; a worker still
    waiting for its turn in the pool is not started at all;
  * every event reaches the stream from the tools node's own thread, never
    from a worker's;
  * a third live swarm waits for a place, and says so;
  * nobody steers a worker from outside (2026-11-29, "The lead agent runs
    the subagents"): the routes that stopped, hinted, redirected, added and
    merged are gone.

No model: the workers are scripted and block on gates the test opens.
"""
from __future__ import annotations

import threading
import time

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402

TID = "t-steer"


class Rig:
    """Scripted workers: each one searches once (the search blocks on the
    worker's gate while `hold` names it), then answers citing its find."""

    def __init__(self):
        self.events: list[dict] = []
        self.emit_threads: set[str] = set()
        self.seen: dict[int, list] = {}
        self.hold: set[int] = set()
        self.gates: dict[int, threading.Event] = {}
        self.searching: dict[int, threading.Event] = {}
        self.result: tuple | None = None
        self.reg = sources.new()
        self.memory: list[str] = []

    def gate(self, i: int) -> threading.Event:
        return self.gates.setdefault(i, threading.Event())

    def in_search(self, i: int) -> threading.Event:
        return self.searching.setdefault(i, threading.Event())

    def emit(self, ev: dict) -> None:
        self.emit_threads.add(threading.current_thread().name)
        self.events.append(ev)

    def of(self, node: str, status: str | None = None) -> list[dict]:
        return [e for e in self.events if e.get("node") == node
                and (status is None or e.get("status") == status)]


def _index(task: str) -> int:
    return int(task.split("#")[1].split()[0])


@pytest.fixture()
def rig(monkeypatch):
    rig = Rig()
    SC.reset()
    run = SC.start_run(TID)
    monkeypatch.setattr(SC, "current_run", lambda: run)
    monkeypatch.setattr(SC, "current_thread_id", lambda: TID)

    class _Worker:
        def invoke(self, messages, config=None):
            task = str(messages[1].content)
            i = _index(task)
            rig.seen.setdefault(i, []).append(list(messages))
            if not any(isinstance(m, AIMessage) for m in messages):
                return AIMessage(content="", tool_calls=[
                    {"name": "search", "args": {"query": task}, "id": f"s{i}"}])
            return AIMessage(content=f"Ergebnis {i} [Quelle 1]")

    monkeypatch.setattr(SA, "make_llm", lambda model=None, **kw: _Worker())

    def dispatch(reg, mem, name, args, filters, lang, config_id, run_id=None, as_if=None):
        i = _index(str(args.get("query")))
        rig.in_search(i).set()
        if i in rig.hold:
            assert rig.gate(i).wait(5), "the test never opened the gate"
        n = sources.register(reg, f"bericht-{i}.pdf", "S. 2")
        return f"[Quelle {n}] bericht-{i}.pdf S. 2: Fund {i}", 1, []

    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    yield rig
    for gate in rig.gates.values():
        gate.set()
    SC.reset()


def _start(rig: Rig, n: int, *, concurrency: int = 1,
           max_steps: int = 8) -> threading.Thread:
    profile = SA.FanoutProfile(worker_model="m",
                               worker_think=False, max_steps=max_steps,
                               concurrency=concurrency, request_class="swarm")
    tasks = [f"Teilaufgabe #{i} prüfen" for i in range(n)]

    def run() -> None:
        rig.result = SA.run_delegate(rig.reg, rig.memory, {"tasks": tasks},
                                     None, "de", "m", emit=rig.emit,
                                     round_no=3, profile=profile)

    worker = threading.Thread(target=run, name="tools-node")
    worker.start()
    return worker


def _swarm() -> SC.Swarm:
    deadline = time.time() + 5
    while time.time() < deadline:
        swarm = SC.active_swarm(TID)
        if swarm is not None:
            return swarm
        time.sleep(0.01)
    raise AssertionError("the swarm never registered")


# -- queued workers --------------------------------------------------------------------

def test_a_worker_waiting_for_its_place_says_so_until_it_starts(rig):
    """Announced all at once, a worker the pool cannot start yet read "running"
    with a clock from the announcement — and the clock jumped back at its
    first report."""
    rig.hold.add(0)
    node = _start(rig, 3, concurrency=1)
    assert rig.in_search(0).wait(5)
    active = {e["index"]: e for e in rig.of("subagent", "active")}
    assert "queued" not in active[0]
    assert active[1]["queued"] is True and active[2]["queued"] is True
    rig.gate(0).set()
    node.join(10)
    starts = [e for e in rig.of("subagent", "progress") if e["step"] == 0]
    assert [e["index"] for e in starts] == [0, 1, 2]
    assert all(e["elapsed_ms"] == 0 and e["tool"] == "" and e["sources"] == 0
               for e in starts)
    # Each start comes before that worker's first step: its model call, its
    # search, its second model call.
    for i in range(3):
        rows = [e for e in rig.events if e.get("index") == i
                and e["status"] == "progress"]
        assert [(e["step"], e["tool"]) for e in rows] == [
            (0, ""), (1, ""), (1, "search"), (2, "")]


# -- finish ---------------------------------------------------------------------------

def test_finish_ends_every_worker_after_its_current_step(rig):
    rig.hold.add(0)
    node = _start(rig, 3)                 # one after the other
    assert rig.in_search(0).wait(5)
    assert _swarm().finish()
    time.sleep(0.4)                       # the queued two settle at once …
    queued = {e["index"] for e in rig.of("subagent", "stopped")}
    assert queued == {1, 2}
    rig.gate(0).set()                     # … the running one after its step
    node.join(10)
    stopped = rig.of("subagent", "stopped")
    assert sorted(e["index"] for e in stopped) == [0, 1, 2]
    assert [e["steps"] for e in stopped if e["index"] != 0] == [0, 0]
    assert 1 not in rig.seen and 2 not in rig.seen   # never started
    swarm_rows = rig.of("swarm")
    assert [r["status"] for r in swarm_rows] == ["active", "finishing", "done"]
    assert swarm_rows[-1]["sources"] == 1
    text, _ = rig.result
    assert text.count(C.S("subagent.finished", "de", steps=0)) == 2


def test_a_worker_row_reads_its_arguments_not_a_schema_dump(rig):
    """"Suche · query=Riss, material_group=Stahl, year_from=2015": English
    schema names on a German page. The row gets the arguments structured
    (the page labels them as the lead's tool rows do) and a plain text."""
    detail = SA._progress_detail({"query": "Riss", "material_group": "Stahl",
                                  "year_from": 2015})
    assert detail == "Riss"
    assert SA._progress_detail({"file": "B123.pdf", "page": 3}) == "B123.pdf #3"
    assert SA._progress_args({"query": "Riss", "year_from": 2015, "x": None,
                              "nested": {"a": 1}, "strict": True}) == {
        "query": "Riss", "year_from": 2015, "strict": True}
    node = _start(rig, 1)
    node.join(10)
    [search] = [e for e in rig.of("subagent", "progress") if e["tool"]]
    assert search["raw_args"] == {"query": "Teilaufgabe #0 prüfen"}
    assert search["detail"] == "Teilaufgabe #0 prüfen"
    assert "=" not in search["detail"]


def test_a_worker_row_counts_its_finds_while_the_model_thinks(rig):
    """The only report went out BEFORE each tool call, with the count from
    before it: during the next model call (20-60 s) the row still said
    "search … no sources", and the head left the finds out."""
    node = _start(rig, 1)
    node.join(10)
    rows = [e for e in rig.events if e.get("index") == 0
            and e["status"] == "progress"]
    # The search found one source; the model call after it says so.
    assert (rows[-1]["tool"], rows[-1]["sources"], rows[-1]["step"]) == ("", 1, 2)


def test_a_worker_out_of_steps_hands_back_what_it_found(rig):
    """The for-else returned only "(budget exhausted, no final result)":
    the tool results were thrown away while their sources were merged and
    counted, and the lead had to research the subtask again."""
    node = _start(rig, 1, max_steps=1)       # it searches, then is out
    node.join(10)
    text, _ = rig.result
    assert C.S("subagent.exhausted_partial", "de", steps=1) in text
    assert "Fund 0" in text and "[Quelle 1]" in text
    assert [s["file"] for s in sources.items(rig.reg)] == ["bericht-0.pdf"]
    assert rig.of("subagent", "done")[0]["sources"] == 1


def test_the_rows_and_labels_of_a_wave_tell_its_workers_apart(rig):
    """A task cut at 120 characters (the row) and 100 (the lead's label) read
    the same for every worker whose task differs further on — the lead could
    not tell which result was which, nor a person which worker to stop."""
    prefix = ("Welche Kerbschlagarbeit und welche Prüftemperatur wurden für"
              " den Grundwerkstoff und die Wärmeeinflusszone angegeben, und"
              " zwar")
    assert len(prefix) > 120
    tasks = [f"{prefix} für Teilaufgabe #{i} prüfen" for i in range(3)]
    profile = SA.FanoutProfile(worker_model="m", worker_think=False,
                               max_steps=8, concurrency=3,
                               request_class="swarm")
    text, _ = SA.run_delegate(rig.reg, rig.memory, {"tasks": tasks}, None,
                              "de", "m", emit=rig.emit, round_no=3,
                              profile=profile)
    rows = [e["task"] for e in rig.of("subagent", "active")]
    assert rows == tasks                     # whole, under TASK_EVENT_CHARS
    labels = [line for line in text.splitlines() if line.startswith("Subagent ")]
    assert len(labels) == 3 and len(set(labels)) == 3
    assert all(f"#{i}" in label for i, label in enumerate(labels))
    # A task past the label's length keeps its start and its end.
    long = SA._label("A" * 300 + " Bericht 752329", SA.TASK_LABEL_CHARS)
    assert len(long) <= SA.TASK_LABEL_CHARS and long.endswith("Bericht 752329")


def test_the_swarm_head_says_whether_its_workers_reason(rig):
    node = _start(rig, 1)
    node.join(10)
    assert rig.of("swarm", "active")[0]["think"] is False


def test_the_stream_is_fed_from_the_tools_node_thread_only(rig):
    node = _start(rig, 3, concurrency=3)
    node.join(10)
    assert rig.emit_threads == {"tools-node"}
    progress = [p for p in rig.of("subagent", "progress") if p["tool"]]
    assert len(progress) == 3
    assert all(p["tool"] == "search" and p["step"] == 1 for p in progress)
    # The order the contract names: swarm active, the workers, swarm done.
    nodes = [(e["node"], e["status"]) for e in rig.events
             if e["status"] != "progress"]
    assert nodes[0] == ("swarm", "active")
    assert nodes[1:4] == [("subagent", "active")] * 3
    assert nodes[-1] == ("swarm", "done")
    active = rig.of("swarm", "active")[0]
    assert (active["workers"], active["worker_model"], active["concurrency"]) \
        == (3, "m", 3)


# -- the cap on live swarms --------------------------------------------------------------

def test_a_swarm_over_the_cap_waits_and_says_so(rig, monkeypatch):
    monkeypatch.setattr(C, "SWARM_MAX_ACTIVE", 1)
    assert SC.acquire_slot(lambda: False)
    node = _start(rig, 1)
    deadline = time.time() + 5
    while not rig.of("swarm", "waiting") and time.time() < deadline:
        time.sleep(0.01)
    waiting = rig.of("swarm", "waiting")
    assert waiting and waiting[0]["active"] == 1 and waiting[0]["cap"] == 1
    assert rig.of("swarm", "active") == []
    SC.release_slot()
    node.join(10)
    assert rig.of("subagent", "done")
    assert SC.active_swarms() == 0


def test_a_waiting_swarm_can_be_finished_before_it_starts(rig, monkeypatch):
    monkeypatch.setattr(C, "SWARM_MAX_ACTIVE", 1)
    assert SC.acquire_slot(lambda: False)
    node = _start(rig, 2)
    deadline = time.time() + 5
    while not rig.of("swarm", "waiting") and time.time() < deadline:
        time.sleep(0.01)
    assert _swarm().finish()
    node.join(10)
    assert sorted(e["index"] for e in rig.of("subagent", "stopped")) == [0, 1]
    assert rig.seen == {}
    SC.release_slot()


def test_a_swarm_wave_takes_the_worker_model_and_the_swarm_class(monkeypatch):
    """The workers of a swarm a person waits for run as "swarm" on the
    worker model; an eval's keep the eval's class."""
    from backend.services import llm

    monkeypatch.setattr(C, "SUBAGENT_MODEL", "fast-engine")
    swarm = SA.fanout_profile("lead")
    assert (swarm.worker_model, swarm.request_class) == ("fast-engine", "swarm")
    with llm.request_class("eval"):
        assert SA.fanout_profile("lead").request_class == "eval"


def test_a_swarm_wave_is_sized_by_its_engine(monkeypatch):
    from backend.services import llm

    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS",
                        {"qwen3.8-27b-int4": "qwen38-chat-server"})
    assert SA.fanout_profile("qwen3.8-27b-int4").concurrency \
        == C.SWARM_CONCURRENCY_COMPAT
    assert SA.fanout_profile("qwen3:32b").concurrency \
        == C.SWARM_CONCURRENCY_OLLAMA


def test_a_sleeping_ollama_worker_model_is_loaded_not_only_its_pod(monkeypatch):
    """"Woken" by starting the Ollama pod, a worker model that was not
    resident stayed so: every wave found it cold, gave itself to the lead,
    and nothing ever sent the model a request."""
    from backend.services import llm

    loaded, woken = threading.Event(), []
    calls: list = []

    def warmup(model, num_ctx, retries=10, base=None):
        calls.append((model, num_ctx))
        loaded.wait(5)
        return 0.1

    monkeypatch.setattr(llm, "model_cold", lambda model=None: True)
    monkeypatch.setattr(llm, "wake_service",
                        lambda lang="de", service="ollama": woken.append(service))
    monkeypatch.setattr(llm, "ollama_warmup", warmup)
    profile = SA.fanout_profile("lead:27b", worker_model="qwen3:4b")
    for _ in range(3):                  # three waves while it loads
        model, note = SA._ready_worker_model(profile, "lead:27b", "de")
        assert model == "lead:27b" and "qwen3:4b" in note
    deadline = time.time() + 5
    while not calls and time.time() < deadline:
        time.sleep(0.01)
    loaded.set()
    # Loaded once, with the context its workers ask for.
    assert calls == [("qwen3:4b", llm.OLLAMA_NUM_CTX)]
    assert woken == ["ollama"]
    deadline = time.time() + 5
    while SA._WARMING and time.time() < deadline:
        time.sleep(0.01)
    assert SA._WARMING == set()


def test_a_compat_worker_engine_is_started_not_loaded(monkeypatch):
    from backend.services import llm

    woken: list = []
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {"fast": "fast-engine"})
    monkeypatch.setattr(llm, "wake_service",
                        lambda lang="de", service="ollama": woken.append(service))
    monkeypatch.setattr(llm, "ollama_warmup",
                        lambda *a, **kw: pytest.fail("a compat engine is no Ollama model"))
    assert SA.warm_worker_model("fast", "de") is True
    deadline = time.time() + 5
    while not woken and time.time() < deadline:
        time.sleep(0.01)
    assert woken == ["fast-engine"]


def test_a_model_named_without_its_tag_is_found_loaded(monkeypatch):
    """Ollama lists `qwen3` as `qwen3:latest`; compared bare, a loaded
    model counted as cold for ever."""
    import io
    import json as _json
    from backend.services import llm

    answers = {"/status": {"ready": 1},
               "/api/ps": {"models": [{"name": "qwen3:latest"},
                                      {"name": "hf.co/org/model:Q4"}]}}

    class _Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(url, timeout=None):
        key = next(k for k in answers if str(url).endswith(k))
        return _Reply(_json.dumps(answers[key]).encode())

    monkeypatch.setattr(llm.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {})
    assert llm.model_cold("qwen3") is False
    assert llm.model_cold("qwen3:latest") is False
    assert llm.model_cold("hf.co/org/model:Q4") is False
    assert llm.model_cold("qwen3:4b") is True


def test_a_worker_model_outside_the_house_is_never_taken(monkeypatch):
    """The fallback refused a cloud model ("the chain is local or nothing");
    MPA_SUBAGENT_MODEL did not, and a worker reads confidential reports."""

    monkeypatch.setattr(C, "SUBAGENT_MODEL", "gpt-oss:120b-cloud")
    assert SA.fanout_profile("lead").worker_model == "lead"
    assert SA.fanout_profile("lead",
                             worker_model="kimi-k2:1t-cloud").worker_model == "lead"
    assert SA.worker_model_for("lead") == "lead"
    monkeypatch.setattr(C, "SUBAGENT_MODEL", "qwen3.8-27b-int4")
    assert SA.worker_model_for("lead") == "qwen3.8-27b-int4"


def test_a_swarm_wave_has_no_cap(rig):
    """A swarm's wave runs every task of the plan (2026-09-26)."""
    tasks = [f"Teilaufgabe #{i} prüfen" for i in range(3)]
    profile = SA.FanoutProfile(worker_model="m", worker_think=False,
                               max_steps=8, concurrency=3,
                               request_class="interactive")
    swarm, count = SA.run_delegate(sources.new(), [], {"tasks": tasks}, None,
                                   "de", "m", emit=rig.emit, profile=profile)
    assert count == 3
    assert "Ohne Worker geblieben" not in swarm
    assert "Teilaufgabe #2" in swarm


def test_an_eval_fan_out_takes_no_place(rig, monkeypatch):
    monkeypatch.setattr(C, "SWARM_MAX_ACTIVE", 1)
    assert SC.acquire_slot(lambda: False)
    profile = SA.FanoutProfile(worker_model="m", worker_think=True,
                               max_steps=10, concurrency=1,
                               request_class="eval")
    text, count = SA.run_delegate(rig.reg, rig.memory,
                                  {"tasks": ["Teilaufgabe #0 prüfen"]}, None,
                                  "de", "m", emit=rig.emit, profile=profile)
    assert count == 1 and rig.of("swarm", "waiting") == []
    SC.release_slot()


# -- nobody steers from outside (2026-11-29) ------------------------------------------

@pytest.fixture()
def client(db, sign_in):
    from fastapi.testclient import TestClient

    from backend.api import app
    with TestClient(app) as c:
        sign_in(c)
        yield c


@pytest.mark.parametrize("path, body", [
    ("/api/agent/t/workers/0", {"action": "stop"}),
    ("/api/agent/t/swarm", {"action": "finish"}),
    ("/api/agent/t/review", {"action": "approve"}),
    ("/api/agent/t/board", {"text": "nur 2019"}),
    ("/api/agent/plan", {"question": "Wo steht der Wert?"}),
])
def test_there_is_no_door_to_steer_a_swarm(client, path, body):
    """The lead runs its swarm: no route stops, hints, redirects, answers,
    adds, reviews, writes on the board or plans for it."""
    assert client.post(path, json=body).status_code in (404, 405)
