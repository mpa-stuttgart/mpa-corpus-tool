"""A worker of live research reports back (2026-09-26).

Feedback: "Dennoch sollen die Agenten in regelmäßigen Abständen zurück zur
Main Session melden."

  * a wave of a live research (class "interactive" or "swarm") runs without
    a budget that runs out (`fanout_profile` → `max_steps is None`); its
    ceiling is SWARM_LIVE_MAX_STEPS, where it writes its answer (2026-11-29);
    an eval or a batch keeps its budget;
  * such a worker ends with its answer, or when the swarm is finished —
    never `exhausted`;
  * every SWARM_REPORT_EVERY steps it reports: one call without tools, posted
    as `report` with the text as the page reads it (the worker's own
    [Quelle N] named by report and place, never by number), kept in its
    conversation in place of the older tool results;
  * a worker finished after a report hands the lead that report.

No model: the workers are scripted, the tools register what the script says.
"""
from __future__ import annotations

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402

TID = "t-report"
REPORT_ASK = C.S("subagent.report", "de", chars=900)[:40]


class _Worker:
    """Searches `searches` times, then answers; a report prompt is answered
    with a report that cites the first find. Records every conversation."""

    def __init__(self, searches: int, on_step=None):
        self.searches = searches
        self.on_step = on_step
        self.seen: list[list] = []
        self.reports = 0

    def invoke(self, messages, config=None):
        self.seen.append(list(messages))
        last = messages[-1]
        if isinstance(last, HumanMessage) and str(last.content).startswith(REPORT_ASK):
            self.reports += 1
            return AIMessage(content=f"Bericht {self.reports}: Rm = 510 MPa [Quelle 1].")
        done = sum(1 for m in messages if isinstance(m, AIMessage)
                   and getattr(m, "tool_calls", None))
        if self.on_step:
            self.on_step(done)
        if done < self.searches:
            return AIMessage(content="", tool_calls=[
                {"name": "search", "args": {"query": f"q{done}"}, "id": f"s{done}"}])
        return AIMessage(content="Befund [Quelle 1].")


@pytest.fixture()
def rig(monkeypatch):
    def dispatch(reg, mem, name, args, filters, lang, config_id, run_id=None, as_if=None):
        query = str(args.get("query") or "")
        n = sources.register(reg, "752329.pdf", f"S. {len(reg['info']) + 1}",
                             matches=[query])
        return f"[Quelle {n}] 752329.pdf Ergebnis zu {query} " + "x" * 200, 1, []

    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    monkeypatch.setattr(C, "SWARM_REPORT_EVERY", 3)
    monkeypatch.setattr(C, "SWARM_REPORT_KEEP_RESULTS", 1)
    SC.reset()
    yield
    SC.reset()


def _run(worker: _Worker, *, budget: bool = False, report_every: int = 3,
         swarm: SC.Swarm | None = None) -> tuple[dict, list[dict]]:
    swarm = swarm or SC.Swarm(TID, 1, ["Teilaufgabe"])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SA, "make_llm", lambda model=None, **kw: worker)
        res = SA.run_subagent("Teilaufgabe", [], None, "de", "m", swarm=swarm,
                              index=0, round_no=1, max_steps=2, budget=budget,
                              report_every=report_every)
    return res, swarm.drain()


def _of(events: list[dict], status: str) -> list[dict]:
    return [e for e in events if e.get("status") == status]


# -- no budget ------------------------------------------------------------------

def test_a_live_wave_has_no_step_budget_and_an_eval_keeps_one():
    for klass in ("interactive", "swarm"):
        profile = SA.fanout_profile("m", request_class=klass)
        assert profile.max_steps is None, klass
    for klass in ("eval", "batch"):
        assert SA.fanout_profile("m", request_class=klass).max_steps \
            == C.SWARM_WORKER_MAX_STEPS


def test_a_steered_worker_runs_past_any_budget_until_it_answers(rig):
    # max_steps=2 is passed, but without a budget it does not count.
    res, events = _run(_Worker(searches=7))
    assert res["exhausted"] is False and res["stopped"] is False
    assert res["steps"] == 8
    assert res["answer"].startswith("Befund")


def test_with_a_budget_the_worker_still_runs_out(rig):
    res, _ = _run(_Worker(searches=7), budget=True, report_every=0)
    assert res["exhausted"] is True and res["steps"] == 2


# -- reports --------------------------------------------------------------------

def test_a_worker_reports_every_n_steps_in_the_readers_words(rig):
    worker = _Worker(searches=7)
    _, events = _run(worker)
    reports = _of(events, "report")
    assert [ev["step"] for ev in reports] == [3, 6]
    assert [ev["n"] for ev in reports] == [1, 2]
    for ev in reports:
        assert ev["type"] == "phase" and ev["node"] == "subagent" and ev["index"] == 0
        # The worker's own number is named by report and place, never shown.
        assert "[Quelle" not in ev["text"]
        assert "(752329.pdf, S. 1)" in ev["text"]
        assert "510 MPa" in ev["text"]
    assert reports[0]["sources"] == 3


def test_after_a_report_older_tool_results_are_stubs_and_the_report_stays(rig):
    worker = _Worker(searches=7)
    _run(worker)
    # The conversation of the last model call.
    last = worker.seen[-1]
    stub = C.S("compact.stub", "de")
    results = [m for m in last if isinstance(m, ToolMessage)]
    assert len(results) == 7
    # Up to the second report (after step 6) all but the newest one are stubs;
    # the one of step 7 came after it.
    assert [m.content == stub for m in results] == [True] * 5 + [False, False]
    kept = [m for m in last if isinstance(m, HumanMessage)
            and "Zwischenbericht nach Schritt" in str(m.content)]
    assert len(kept) == 2 and "Bericht 2" in str(kept[-1].content)


def test_no_report_without_report_every(rig):
    worker = _Worker(searches=7)
    _, events = _run(worker, report_every=0)
    assert _of(events, "report") == [] and worker.reports == 0


def test_a_finished_worker_hands_the_lead_its_last_report(rig):
    swarm = SC.Swarm(TID, 1, ["Teilaufgabe"])

    def on_step(done: int) -> None:
        if done == 4:
            swarm.finish()

    res, _ = _run(_Worker(searches=9, on_step=on_step), swarm=swarm)
    assert res["stopped"] is True and res["exhausted"] is False
    assert C.S("subagent.last_report", "de", step=3,
               text="Bericht 1: Rm = 510 MPa [Quelle 1].") in res["answer"]


def test_a_failing_report_is_skipped_and_the_worker_goes_on(rig):
    class _Flaky(_Worker):
        def invoke(self, messages, config=None):
            last = messages[-1]
            if isinstance(last, HumanMessage) and str(last.content).startswith(REPORT_ASK):
                raise RuntimeError("engine gone")
            return super().invoke(messages, config)

    res, events = _run(_Flaky(searches=4))
    assert _of(events, "report") == []
    assert res["answer"].startswith("Befund")


def test_the_delegate_of_a_live_research_reports(rig):
    events: list[dict] = []
    worker = _Worker(searches=4)
    profile = SA.FanoutProfile(worker_model="m",
                               worker_think=False, max_steps=None,
                               concurrency=1, request_class="swarm")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(SA, "make_llm", lambda model=None, **kw: worker)
        SA.run_delegate(sources.new(), [], {"tasks": ["Teilaufgabe"]}, None, "de",
                        "m", emit=events.append, round_no=1, profile=profile)
    assert [ev["step"] for ev in events if ev.get("status") == "report"] == [3]
    [done] = [ev for ev in events if ev.get("node") == "subagent"
              and ev.get("status") == "done"]
    assert "exhausted" not in done and done["steps"] == 5
