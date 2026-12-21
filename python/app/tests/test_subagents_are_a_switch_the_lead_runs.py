"""Subagents are a switch, and the lead runs them (2026-11-29, "The lead
agent runs the subagents"; before: "A swarm starts only at the button").

"This button should serve as a toggle, and then the subagents are managed
completely by the main agent." What must hold:

  * a turn with subagents off is offered no `delegate` — not in its first
    round, not in a follow-up, not after a swarm, and the ledger's note to a
    stalled lead does not suggest one;
  * a `delegate` the model names anyway is a tool the turn does not have:
    refused, no worker runs;
  * with subagents on, the lead is offered `delegate` and told that it
    decides; it runs a wave of its own choosing, and no plan is placed in
    front of it;
  * the switch is read per turn: a follow-up with it on is a swarm whatever
    came before, one with it off is not;
  * there is no model "auto" and no triage.

No model and no network: the models are scripted.
"""
from __future__ import annotations

import json

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import AIMessage, AIMessageChunk  # noqa: E402

from backend.api.routes import models as models_route  # noqa: E402
from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import engine as E  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph import ledger as L  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402
from backend.services.agentgraph import tools as T  # noqa: E402

QUESTION = "Vergleiche die Befunde der Berichte 752329 und 752466."
TASKS = ["Nur Bericht 752329: Befunde", "Nur Bericht 752466: Befunde"]


def _answer(text: str) -> list:
    return [AIMessageChunk(content=text)]


def _delegate(tasks: list[str]) -> list:
    return [AIMessageChunk(content="", tool_call_chunks=[
        {"name": "delegate", "args": json.dumps({"tasks": tasks}),
         "id": "d1", "index": 0}])]


class _Lead:
    def __init__(self, rig: dict, tools: list | None):
        self.rig, self.tools = rig, tools

    def stream(self, messages):
        rig = self.rig
        rig["offered"].append({t["function"]["name"] for t in (self.tools or [])})
        rig["asked"].append(str(getattr(messages[-1], "content", "")))
        n = len(rig["offered"]) - 1
        yield from rig["rounds"][min(n, len(rig["rounds"]) - 1)]


class _Worker:
    def __init__(self, record: list):
        self.record = record

    def invoke(self, messages, config=None):
        task = str(messages[1].content)
        if not any(isinstance(m, AIMessage) for m in messages):
            self.record.append(task)
            return AIMessage(content="", tool_calls=[
                {"name": "search", "args": {"query": task}, "id": "w1"}])
        return AIMessage(content="Befund [Quelle 1]")


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    rig = {"rounds": [], "offered": [], "workers": [], "asked": []}
    monkeypatch.setattr(G, "make_llm", lambda model=None, tools=None, **kw:
                        _Lead(rig, tools))
    monkeypatch.setattr(SA, "make_llm", lambda model=None, **kw:
                        _Worker(rig["workers"]))

    def dispatch(reg, mem, name, args, filters, lang, config_id, *a, **kw):
        n = sources.register(reg, "a.pdf", "S. 1")
        return f"[Quelle {n}] a.pdf S. 1: Fundstelle", 1, []

    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    monkeypatch.setattr(G, "dispatch_readonly", dispatch)
    monkeypatch.setattr(T, "_live_filters", lambda conn=None: {})
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(E, "_prewarm_state", lambda run_id, config_id: None)
    monkeypatch.setattr(E, "_prewarm_worker", lambda worker, lead: None)
    monkeypatch.setattr(C, "LEDGER", False)
    monkeypatch.setattr(C, "VERIFY", False)
    monkeypatch.setattr(G, "CHECKPOINT_SQLITE", str(tmp_path / "checkpoints.db"))
    monkeypatch.setattr(G, "_GRAPH", None)
    monkeypatch.setattr(G, "_SAVER", None)
    SC.reset()
    yield rig
    SC.reset()


def _swarm_ran(events: list[dict]) -> bool:
    return any(ev.get("node") in ("swarm", "subagent") for ev in events)


def test_a_turn_with_subagents_off_is_offered_no_delegate(rig):
    rig["rounds"][:] = [_answer("Befund [Quelle 1].")]
    events = list(E.run_turn_events(QUESTION, model="m", lang="de",
                                    thread_id="t-plain"))
    assert events[-1]["tier"] == C.TIER_MANUAL
    assert rig["offered"] and all("delegate" not in o for o in rig["offered"])
    assert "search" in rig["offered"][0]
    assert not _swarm_ran(events)


def test_a_delegate_named_anyway_runs_no_worker(rig):
    rig["rounds"][:] = [_delegate(["A", "B"]), _answer("Ohne Schwarm.")]
    events = list(E.run_turn_events(QUESTION, model="m", lang="de",
                                    thread_id="t-named"))
    assert not _swarm_ran(events) and rig["workers"] == []
    assert events[-1]["answer"] == "Ohne Schwarm."


def test_with_subagents_on_the_lead_decides_and_runs_its_wave(rig):
    rig["rounds"][:] = [_delegate(TASKS), _answer("Zusammengeführt [Quelle 1].")]
    events = list(E.run_turn_events(QUESTION, model="m", lang="de",
                                    thread_id="t-swarm", subagents=True))
    assert events[-1]["tier"] == C.TIER_SWARM
    # The lead's first round reads the question — no plan is placed in front
    # of it — and is told that it decides.
    assert rig["asked"][0].startswith(QUESTION)
    assert C.S("swarm.offered", "de").strip() in rig["asked"][0]
    assert rig["offered"] and all("delegate" in o for o in rig["offered"])
    # The wave it chose ran.
    assert sorted(rig["workers"]) == sorted(TASKS)
    assert not any(ev.get("status") in ("review", "checkin") for ev in events)


def test_the_switch_is_read_per_turn(rig):
    rig["rounds"][:] = [_delegate(TASKS), _answer("Zusammengeführt [Quelle 1].")]
    list(E.run_turn_events(QUESTION, model="m", lang="de",
                           thread_id="t-turns", subagents=True))
    # Off for the follow-up: no swarm, whatever the turn before was.
    rig["offered"].clear()
    rig["rounds"][:] = [_answer("Und 2019 [Quelle 1].")]
    events = list(E.resume_turn_events("t-turns", "Und 2019?"))
    assert events[-1]["tier"] == C.TIER_MANUAL
    assert rig["offered"] and all("delegate" not in o for o in rig["offered"])
    # On again: a swarm, whatever the turn before was.
    rig["offered"].clear()
    rig["rounds"][:] = [_answer("Und 2020 [Quelle 1].")]
    events = list(E.resume_turn_events("t-turns", "Und 2020?",
                                       subagents=True))
    assert events[-1]["tier"] == C.TIER_SWARM
    assert rig["offered"] and all("delegate" in o for o in rig["offered"])


def test_the_ledger_never_suggests_a_swarm_outside_one():
    entry = L.Entry(4, False, True, "die Prüfnorm", "")
    for lang in ("de", "en"):
        assert "delegate" not in L.stall_note(entry, 2, lang, swarm=False)
    # With subagents on, the lead may plan a differently framed wave — and
    # nobody is said to review it.
    note = L.stall_note(entry, 2, "de", swarm=True)
    assert "delegate" in note and "Nutzer" not in note


def test_the_tool_list_has_delegate_only_in_a_swarm(monkeypatch):
    monkeypatch.setattr(T, "_live_filters", lambda conn=None: {})
    names = lambda tools: {t["function"]["name"] for t in tools}  # noqa: E731
    assert "delegate" not in names(T.tools_for())
    assert "delegate" in names(T.tools_for(swarm=True))
    # A worker never fans out further.
    assert "delegate" not in names(T.subagent_tools())


def test_there_is_no_auto_model_and_no_triage(monkeypatch):
    for name in ("AUTO_MODEL", "TRIAGE_ENABLED", "TIER_SIMPLE", "TIER_STANDARD",
                 "AGENT_FALLBACK_MODEL"):
        assert not hasattr(C, name), name
    with pytest.raises(ImportError):
        __import__("backend.services.agentgraph.triage")
    monkeypatch.setattr(models_route, "orchestrator_services", lambda: {})
    monkeypatch.setattr(models_route, "OPENAI_COMPAT_MODELS", {})
    monkeypatch.setattr(models_route, "_in_use", lambda: set())
    monkeypatch.setattr(models_route, "model_capabilities",
                        lambda name, digest: ["completion"])
    monkeypatch.setattr(models_route, "service_ready", lambda s, slug: True)
    monkeypatch.setattr(models_route, "_ollama_get", lambda path: (
        {"models": [{"name": "qwen3:32b", "size": 2e10}]} if path == "/api/tags"
        else {"models": []}))
    answer = models_route.api_models("de")
    assert "triage" not in answer
    assert "auto" not in {m["name"] for m in answer["models"]}
