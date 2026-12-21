"""A swarm result fits the window (2026-09-26).

Live, on the vLLM engine (window 65,536): a swarm of five workers ran 62 s
and registered 205 sources — then the lead's synthesis round was refused
with a 400, `maximum context length is 65536 tokens … you requested 6000
output tokens and your prompt contains at least 59537 input tokens`, and
the whole research surfaced as an internal error. The merged worker texts
went into ONE tool result without an upper bound, the round asked for its
full output budget whatever the window had left, the compaction leaves the
newest round whole, and nobody caught the refusal. Now:

  * a delegate result gets a budget from the lead's window
    (`graph._delegate_result_chars`): the label lines stay whole, every
    worker's text gets a fair share, a longer one is cut at a word boundary
    and closed with `delegate.clipped` — the registry untouched, so every
    number in the kept part is valid and the swarm's `numbers` complete;
  * a round's output budget is clamped to what the window leaves, never
    below ROUND_PREDICT_MIN, said in the thought (`round.window_output`) —
    and the `llm active` event keeps the shape the page is tested with;
  * a refusal is retried ONCE, fitted: with the output budget the window
    leaves where that is worth having, else with the newest fat tool result
    cut (same id, persisted, closed with `compact.window`); the refusal's
    own count anchors the compaction; a second refusal raises as before.

No model and no network: the lead and the workers are scripted, the tools
register what the script says, the checkpoint lives in tmp.
"""
from __future__ import annotations

import json
import re

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage  # noqa: E402

from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import engine as E  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph import sources  # noqa: E402
from backend.services.agentgraph import subagents as SA  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402
from backend.services.agentgraph.config import S  # noqa: E402

WINDOW = 65536


def _refusal(prompt: int, window: int = WINDOW, output: int = 6000) -> Exception:
    """The 400 as the openai client raises it, word for word (2026-09-26)."""
    return Exception(
        "Error code: 400 - {'error': {'message': \"This model's maximum context"
        f" length is {window} tokens. However, you requested {output} output"
        f" tokens and your prompt contains at least {prompt} input tokens, for a"
        f" total of at least {prompt + output} tokens. Please reduce the length"
        " of the input prompt or the number of requested output tokens."
        f" (parameter=input_tokens, value={prompt})\", 'type':"
        " 'BadRequestError', 'param': 'input_tokens', 'code': 400}}")


def _answer(text: str) -> list[AIMessageChunk]:
    return [AIMessageChunk(content=text)]


def _tool_call(name: str, args: str) -> list[AIMessageChunk]:
    return [AIMessageChunk(content="", tool_call_chunks=[
        {"name": name, "args": args, "id": "c1", "index": 0}])]


def _thoughts(result: dict) -> list[str]:
    return [e["text"] for e in result["derivation"]["trace"]
            if e.get("kind") == "thought"]


def _long(page: str, chars: int) -> str:
    """A worker's answer of exactly `chars` characters, cited front and back."""
    head = f"Befund zu {page} [Quelle 1]. "
    tail = " Ende [Quelle 1]."
    filler = "Zugfestigkeit gemessen und bewertet " * (chars // 30 + 1)
    return (head + filler)[:chars - len(tail)] + tail


# -- layer 1: the merge --------------------------------------------------------------

class _Worker:
    """One search for its own page, then a long answer."""

    def __init__(self, page: str, chars: int):
        self.page, self.chars = page, chars

    def invoke(self, messages, config=None):
        if not any(isinstance(m, AIMessage) for m in messages):
            return AIMessage(content="", tool_calls=[
                {"name": "search", "args": {"query": self.page}, "id": "s1"}])
        return AIMessage(content=_long(self.page, self.chars))


class _Picker:
    """One model object for the pool: it answers as the worker whose page
    the conversation opens with."""

    def __init__(self, workers: dict[str, _Worker]):
        self.workers = workers

    def invoke(self, messages, config=None):
        task = str(messages[1].content)
        for page, worker in self.workers.items():
            if task.startswith(page):
                return worker.invoke(messages, config)
        raise AssertionError(f"no worker for {task!r}")


@pytest.fixture()
def wave(monkeypatch):
    """Three workers on three pages, 20,000 characters of answer each; a
    search registers the page it is asked for."""
    def dispatch(reg, mem, name, args, filters, lang, config_id, run_id=None, as_if=None):
        page = str(args.get("query") or "")
        n = sources.register(reg, f"{page}.pdf", "S. 4", matches=[page],
                             file_id=int(page[1:]), file_version=1,
                             item_type="mpa/page", item_id=int(page[1:]),
                             locator={"page_no": 4})
        return f"[Quelle {n}] {page}.pdf S. 4", 1, []

    workers = {page: _Worker(page, 20_000) for page in ("p1", "p2", "p3")}
    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    monkeypatch.setattr(SA, "make_llm", lambda model=None, **kw: _Picker(workers))
    # The worker's tool schema reads the index for the live filters; three
    # workers at once on the suite's SQLite file is a lock waiting to happen,
    # and the schema goes to a scripted model anyway.
    monkeypatch.setattr(SA, "subagent_tools", lambda conn=None: [])
    # The digest step (2026-09-26) is off here: this file tests the merge's
    # cut, `test_a_worker_hands_back_a_digest.py` the digest.
    monkeypatch.setattr(C, "SUBAGENT_DIGEST_CHARS", 0)
    SC.reset()
    yield workers
    SC.reset()


def _delegate(result_chars: int | None) -> tuple[str, dict, list[dict]]:
    events: list[dict] = []
    reg = sources.new()
    profile = SA.FanoutProfile(worker_model="m",
                               worker_think=False, max_steps=8, concurrency=3,
                               request_class="swarm")
    text, count = SA.run_delegate(reg, [], {"tasks": ["p1", "p2", "p3"]}, None,
                                  "de", "m", emit=events.append, round_no=1,
                                  profile=profile, result_chars=result_chars)
    assert count == 3
    return text, reg, events


def _note_head() -> str:
    """The clipped note up to its first number."""
    return S("delegate.clipped", "de", kept=1, total=2).split("1")[0]


def test_every_worker_text_is_clipped_to_its_share_and_no_source_is_lost(wave):
    text, reg, events = _delegate(12_000)
    # Bounded as a whole, and every one of the three sections says so.
    assert len(text) <= 12_000
    assert text.count(_note_head()) == 3
    assert text.count("von 20000 Zeichen") == 3
    # The registry holds every find of every worker, numbered in task order;
    # the citations in the kept parts are those numbers.
    assert sorted(info["file"] for info in reg["info"].values()) == [
        "p1.pdf", "p2.pdf", "p3.pdf"]
    for n in (1, 2, 3):
        assert f"Befund zu p{n} [Quelle {n}]." in text
    # The page was told each find and is told what it is numbered now.
    [done] = [ev for ev in events if ev.get("node") == "swarm"
              and ev.get("status") == "done"]
    assert done["numbers"] == {"1:mpa/page:1": 1, "2:mpa/page:2": 2,
                               "3:mpa/page:3": 3}
    assert done["sources"] == 3
    # The label lines are whole: the lead still reads which worker did what.
    for n in (1, 2, 3):
        assert S("delegate.sub_label", "de", i=n, task=f"p{n}") in text


def test_without_a_budget_nothing_is_clipped(wave):
    text, reg, _ = _delegate(None)
    assert len(text) > 60_000
    assert _note_head() not in text
    assert len(reg["info"]) == 3


def test_a_share_is_never_below_the_workers_minimum(wave):
    # A budget the label lines alone nearly fill: every worker still gets
    # DELEGATE_WORKER_MIN_CHARS, so its result says something.
    text, _, _ = _delegate(300)
    assert text.count(_note_head()) == 3
    assert len(text) <= 3 * C.DELEGATE_WORKER_MIN_CHARS + 400


def test_the_cut_lands_on_a_word_and_never_inside_a_citation():
    assert SA.cut_at_word("eins zwei drei", 20) == "eins zwei drei"
    assert SA.cut_at_word("eins zwei drei", 9) == "eins zwei"
    assert SA.cut_at_word("eins zwei drei", 11) == "eins zwei"
    # The seam before a citation, and — a bracket left open at the end being
    # a number the lead cannot find — the seam inside one.
    assert SA.cut_at_word("Befund [Quelle 12] und [Quelle 13, 14]", 30) == \
        "Befund [Quelle 12] und"
    assert SA.cut_at_word("Befund [Quelle 12] und [Quelle 13, 14]", 33) == \
        "Befund [Quelle 12] und"
    # No seam in the second half: cut hard rather than throw half away.
    assert SA.cut_at_word("x" * 100, 40) == "x" * 40
    assert SA.cut_at_word("egal", 0) == ""


def test_the_delegate_budget_follows_the_leads_window():
    share = int(WINDOW * C.DELEGATE_RESULT_SHARE) * C.WINDOW_CHARS_PER_TOKEN
    # The incident's numbers: the window leaves plenty, the share caps it.
    assert G._delegate_result_chars(WINDOW, 9000, 6000) == share
    assert share == 22937 * 3
    # The window leaves less than the share: what it leaves.
    room = WINDOW - 45000 - 6000 - C.WINDOW_MARGIN_TOKENS
    assert G._delegate_result_chars(WINDOW, 45000, 6000) == room * C.WINDOW_CHARS_PER_TOKEN
    assert room * C.WINDOW_CHARS_PER_TOKEN < share
    # The window leaves nothing: the floor, below which a merge says nothing.
    assert G._delegate_result_chars(WINDOW, 60000, 6000) == (
        C.DELEGATE_RESULT_MIN_TOKENS * C.WINDOW_CHARS_PER_TOKEN)
    # Tokens become characters at the dense figure, not the estimate's.
    assert C.WINDOW_CHARS_PER_TOKEN < C.CHARS_PER_TOKEN


# -- layers 2 and 3: the round -----------------------------------------------------------

def _scripted(monkeypatch, tmp_path, rounds: list):
    """make_llm stubbed with a script; every build's kwargs and every call's
    messages are recorded. A round that is an exception is raised when its
    stream is first read — as the openai client raises a 400."""
    builds: list[dict] = []
    calls: list[list] = []

    class _Stub:
        def stream(self, messages):
            calls.append(list(messages))
            script = rounds[min(len(calls) - 1, len(rounds) - 1)]
            if isinstance(script, Exception):
                raise script
            yield from script

    def make_llm(model=None, **kw):
        builds.append(dict(kw))
        return _Stub()

    monkeypatch.setattr(G, "make_llm", make_llm)
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(E, "_prewarm_state", lambda run_id, config_id: None)
    monkeypatch.setattr(G, "CHECKPOINT_SQLITE", str(tmp_path / "checkpoints.db"))
    monkeypatch.setattr(G, "_GRAPH", None)
    monkeypatch.setattr(G, "_SAVER", None)
    return builds, calls


def _turn(question: str, tid: str) -> tuple[dict, list[dict]]:
    events = list(E.run_turn_events(question, thread_id=tid, lang="de",
                                    think=True))
    result = {k: v for k, v in events[-1].items() if k != "type"}
    return result, events


def _llm_active(events: list[dict]) -> list[dict]:
    return [ev for ev in events if ev.get("node") == "llm"
            and ev.get("status") == "active"]


def _state(tid: str) -> dict:
    return G.get_graph().get_state({"configurable": {"thread_id": tid}}).values


def test_the_round_clamps_its_output_budget_to_the_window(tmp_path, monkeypatch):
    builds, calls = _scripted(monkeypatch, tmp_path, [_answer("Knapp [Quelle 1].")])
    monkeypatch.setattr(G, "context_window", lambda model: 4000)
    result, events = _turn("Frage", "t-clamp")
    assert result["status"] == "done" and result["answer"] == "Knapp [Quelle 1]."
    [active] = _llm_active(events)
    room = active["ctx_budget"] - active["ctx_used"] - C.WINDOW_MARGIN_TOKENS
    assert active["ctx_budget"] == 4000
    assert C.ROUND_PREDICT_MIN <= room < C.NUM_PREDICT_THINK
    # The build asked for what the window leaves.
    assert builds[0]["num_predict"] == room
    assert builds[0]["think"] is True and builds[0]["tools"]
    # The clamp is said in the thought, and the ring's detail shows the
    # budget the round went out with (2026-09-26).
    assert active["ctx_output"] == room
    # And the round budget the outlook counts with (2026-09-27, "A
    # research says how near the answer is").
    assert set(active) == {"type", "node", "round", "status", "model",
                           "ctx_used", "ctx_budget", "ctx_counted", "ctx_parts",
                           "ctx_output", "ctx_compact_at", "round_budget"}
    assert sum(active["ctx_parts"].values()) == active["ctx_used"]
    assert any(S("round.window_output", "de", tokens=room,
                 prompt=active["ctx_used"], window=4000) in t
               for t in _thoughts(result))


def test_a_round_the_window_has_room_for_is_not_clamped(tmp_path, monkeypatch):
    builds, _ = _scripted(monkeypatch, tmp_path, [_answer("Antwort.")])
    result, events = _turn("Frage", "t-room")
    assert builds[0]["num_predict"] == C.NUM_PREDICT_THINK
    assert len(_llm_active(events)) == 1
    assert not _thoughts(result)


def test_the_window_never_clamps_below_the_smallest_worthwhile_answer(
        tmp_path, monkeypatch):
    builds, _ = _scripted(monkeypatch, tmp_path, [_answer("Antwort.")])
    monkeypatch.setattr(G, "context_window", lambda model: 500)
    result, _ = _turn("Frage", "t-floor")
    assert result["answer"] == "Antwort."
    assert builds[0]["num_predict"] == C.ROUND_PREDICT_MIN


def test_the_refusal_is_recognised_and_its_numbers_read():
    exc = _refusal(59537)
    assert G._context_overflow(exc)
    assert G._overflow_numbers(exc) == (WINDOW, 59537)
    other = Exception("Error code: 400 - The context length of this request"
                      " exceeds the limit: 70000 input tokens")
    assert G._context_overflow(other)
    assert G._overflow_numbers(other) == (None, None)
    assert not G._context_overflow(RuntimeError("connection reset"))
    assert not G._context_overflow(RuntimeError(
        'llama-server returned invalid tool call arguments for "web_search"'))


def test_a_refused_round_is_retried_once_with_the_budget_the_window_leaves(
        tmp_path, monkeypatch):
    builds, calls = _scripted(monkeypatch, tmp_path, [
        _refusal(59537), _answer("Zusammengeführt [Quelle 1].")])
    monkeypatch.setattr(G, "context_window", lambda model: WINDOW)
    result, events = _turn("Frage", "t-fit")
    assert result["status"] == "done"
    assert result["answer"] == "Zusammengeführt [Quelle 1]."
    # Two builds: the round as asked, then the retry fitted to the window
    # the refusal named — the same think, the same tools.
    fitted = WINDOW - 59537 - C.WINDOW_MARGIN_TOKENS
    assert len(builds) == 2 and len(calls) == 2
    assert builds[0]["num_predict"] == C.NUM_PREDICT_THINK
    assert builds[1]["num_predict"] == fitted
    assert builds[1]["think"] is True and builds[1]["tools"]
    assert calls[1] == calls[0]
    assert any(S("round.window_output", "de", tokens=fitted, prompt=59537,
                 window=WINDOW) in t for t in _thoughts(result))
    # Nothing new on the stream: the events are the round's own.
    assert {ev.get("node") for ev in events if ev.get("type") == "phase"} <= {
        "llm", "thought", "answer"}
    # The refusal's count is the anchor the next compaction measures with.
    assert _state("t-fit")["ctx_calib"]["tokens"] == 59537


@pytest.fixture()
def fat_search(monkeypatch):
    """A search whose result is 42,000 characters — the fat tool result of
    a round."""
    def dispatch(reg, mem, name, args, filters, lang, config_id,
                 run_id=None, user=None, as_if=None):
        n = sources.register(reg, "a.pdf", "S. 1")
        return f"[Quelle {n}] a.pdf S. 1: " + "Befund gemessen " * 2620, 1, []

    monkeypatch.setattr(G, "dispatch_readonly", dispatch)


def test_a_refusal_no_budget_can_fit_cuts_the_newest_tool_result(
        tmp_path, monkeypatch, fat_search):
    builds, calls = _scripted(monkeypatch, tmp_path, [
        _tool_call("search", '{"query": "Befund"}'), _refusal(70000),
        _answer("Gekürzt und beantwortet [Quelle 1].")])
    monkeypatch.setattr(G, "context_window", lambda model: WINDOW)
    result, _ = _turn("Frage", "t-clip")
    assert result["status"] == "done"
    assert result["answer"] == "Gekürzt und beantwortet [Quelle 1]."
    assert len(builds) == 3 and len(calls) == 3
    # The estimate saw room for the whole budget — the refusal knew better.
    assert builds[1]["num_predict"] == C.NUM_PREDICT_THINK
    # The retry ran with the smallest worthwhile answer, not with none.
    assert builds[2]["num_predict"] >= C.ROUND_PREDICT_MIN
    # The fat result went to the retry shorter, under the same id, closed
    # with the note — and it is what the state holds now.
    before = next(m for m in calls[1] if isinstance(m, ToolMessage))
    after = next(m for m in calls[2] if isinstance(m, ToolMessage))
    assert after.id == before.id and len(after.content) < len(before.content)
    cut_tokens = 70000 + C.ROUND_PREDICT_MIN + C.WINDOW_MARGIN_TOKENS - WINDOW
    assert len(before.content) - len(after.content) >= cut_tokens * C.CHARS_PER_TOKEN - 300
    kept = after.content.rsplit("\n", 1)[0]
    assert after.content.endswith(S("compact.window", "de", before=len(before.content),
                                    after=len(kept)))
    assert kept.startswith("[Quelle 1] a.pdf S. 1:")
    stored = next(m for m in _state("t-clip")["messages"]
                  if getattr(m, "id", None) == before.id)
    assert stored.content == after.content
    cut = len(before.content) - len(after.content)
    assert any(S("round.window_clipped", "de", input=70000, window=WINDOW,
                 cut=cut, tokens=builds[2]["num_predict"]) in t
               for t in _thoughts(result))
    assert _state("t-clip")["ctx_calib"]["tokens"] == 70000


def test_a_second_refusal_in_a_row_still_raises(tmp_path, monkeypatch, fat_search):
    builds, calls = _scripted(monkeypatch, tmp_path, [
        _tool_call("search", '{"query": "Befund"}'), _refusal(70000),
        _refusal(70000)])
    monkeypatch.setattr(G, "context_window", lambda model: WINDOW)
    with pytest.raises(Exception, match="maximum context length"):
        _turn("Frage", "t-twice")
    # Exactly one retry.
    assert len(calls) == 3


# -- the whole swarm through the engine -----------------------------------------------

class _Lead:
    def __init__(self, rounds: list, calls: list):
        self.rounds, self.calls = rounds, calls

    def stream(self, messages):
        self.calls.append(list(messages))
        yield from self.rounds[min(len(self.calls) - 1, len(self.rounds) - 1)]


@pytest.fixture()
def swarm(tmp_path, monkeypatch):
    """The graph on a checkpoint of its own: a scripted lead whose builds
    are recorded, workers that answer 5,000 characters each, no wake."""
    rig = {"lead": [], "builds": [], "rounds": [
        _tool_call("delegate", json.dumps({"tasks": TASKS})),
        _answer("Zusammengeführt [Quelle 1].")]}

    def make_lead(model=None, **kw):
        rig["builds"].append(dict(kw))
        return _Lead(rig["rounds"], rig["lead"])

    class _Long:
        def invoke(self, messages, config=None):
            task = str(messages[1].content)
            if not any(isinstance(m, AIMessage) for m in messages):
                return AIMessage(content="", tool_calls=[
                    {"name": "search", "args": {"query": task}, "id": "w1"}])
            return AIMessage(content=_long(task[:12], 5000))

    def dispatch(reg, mem, name, args, filters, lang, config_id,
                 run_id=None, as_if=None):
        # Every branch names its report: one page per worker.
        report = re.search(r"\d{6}", str(args.get("query") or "")).group(0)
        n = sources.register(reg, f"{report}.pdf", "S. 1")
        return f"[Quelle {n}] {report}.pdf S. 1: Fundstelle", 1, []

    monkeypatch.setattr(G, "make_llm", make_lead)
    monkeypatch.setattr(SA, "make_llm", lambda model=None, **kw: _Long())
    monkeypatch.setattr(SA, "dispatch_readonly", dispatch)
    monkeypatch.setattr(SA, "subagent_tools", lambda conn=None: [])
    monkeypatch.setattr(C, "SUBAGENT_DIGEST_CHARS", 0)
    monkeypatch.setattr(E, "_prewarm", lambda model, lang: iter(()))
    monkeypatch.setattr(E, "_prewarm_state", lambda run_id, config_id: None)
    monkeypatch.setattr(E, "_prewarm_worker", lambda worker, lead: None)
    monkeypatch.setattr(G, "CHECKPOINT_SQLITE", str(tmp_path / "checkpoints.db"))
    monkeypatch.setattr(G, "_GRAPH", None)
    monkeypatch.setattr(G, "_SAVER", None)
    SC.reset()
    yield rig
    SC.reset()


TASKS = ["Nur Bericht 752329: Befunde", "Nur Bericht 752466: Befunde",
         "Nur Bericht 752500: Befunde"]


def test_the_whole_swarm_fits_a_tiny_window(swarm, monkeypatch):
    monkeypatch.setattr(G, "context_window", lambda model: 5000)
    events = list(E.run_turn_events(
        "Vergleiche die Befunde der drei Berichte.", model="m", lang="de",
        thread_id="t-tiny", subagents=True, think=True))
    result = events[-1]
    # The turn ends with an answer, not an error.
    assert result["type"] == "result" and result["status"] == "done"
    assert result["answer"] == "Zusammengeführt [Quelle 1]."
    # The delegate result the lead read is within the budget a 5,000-token
    # window leaves (the floor), every worker's section closed with the note.
    [tool_msg] = [m for m in swarm["lead"][1] if isinstance(m, ToolMessage)]
    floor = C.DELEGATE_RESULT_MIN_TOKENS * C.WINDOW_CHARS_PER_TOKEN
    assert len(tool_msg.content) <= floor + len(S("swarm.synthesize", "de"))
    assert tool_msg.content.count(_note_head()) == 3
    assert "[Quelle 1]" in tool_msg.content and "[Quelle 3]" in tool_msg.content
    [done] = [ev for ev in events if ev.get("node") == "swarm"
              and ev.get("status") == "done"]
    assert done["sources"] == 3 and len(done["numbers"]) == 3
    # And the synthesis round went out with the budget the window left.
    active = _llm_active(events)[-1]
    predict = swarm["builds"][-1]["num_predict"]
    assert C.ROUND_PREDICT_MIN <= predict < C.NUM_PREDICT_THINK
    assert predict == 5000 - active["ctx_used"] - C.WINDOW_MARGIN_TOKENS
    assert any(S("round.window_output", "de", tokens=predict,
                 prompt=active["ctx_used"], window=5000) in ev.get("text", "")
               for ev in events if ev.get("node") == "thought"
               and ev.get("status") == "done")
