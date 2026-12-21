"""The transcript has a Stand (2026-09-26).

After a swarm's synthesis was refused by the engine: "Wir müssen
smart für das Benutzen von langen Chatverläufen und Agentenschwärmen werden
— schaue dir gängige Techniken bei Anthropic ab." Three things were blunt:

  * the compaction STUBBED old tool results and nothing else — a research of
    twelve rounds kept two verbatim and forgot the rest;
  * the window was GUESSED at four characters a token, an English figure a
    third short on German report text, so the trigger did not even fire on
    the incident's transcript;
  * a stored chat continued from its history was REPLAYED as a flat list of
    question and answer, with nothing to stub — thirty turns walked into the
    window unbraked.

Now (services/agentgraph/stand.py, llm.count_tokens, engine's rebuild):

  * a small model keeps a running Stand beside the transcript — question,
    findings, evidence with the transcript's own `[Quelle N]`, open points,
    the person's notes, what was not found — folded round by round on a
    thread of its own, never in a round's way, every failure swallowed;
  * the compaction swaps the Stand in for the rounds it covers as ONE block
    after the question, keeps the last COMPACT_KEEP_ROUNDS verbatim, leaves
    the system message and the question, keeps the transcript valid, and
    falls back to the stubs where the Stand lags; the page is told what
    happened and can read the Stand;
  * where the engine has a tokenize door (vLLM behind the orchestrator) the
    prompt is COUNTED — with the round's tools when the door takes them —
    and the fit of a round, the compaction's trigger and the page's ring
    read the count, the estimate only where there is none;
  * a stored chat over CHAT_REBUILD_STAND_RATIO of the window is continued
    from a Stand of its older turns, the last two pairs verbatim; with the
    small model down it replays as before and says so.

No model and no network: the small model is scripted, the tokenize door is
a local `http.server`, the lead is a scripted stream, the checkpoint lives
in tmp.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

pytest.importorskip("langgraph")

from langchain_core.messages import (AIMessage, AIMessageChunk,  # noqa: E402
                                     HumanMessage, SystemMessage,
                                     ToolMessage)

from backend.services import llm  # noqa: E402
from backend.services.agentgraph import config as C  # noqa: E402
from backend.services.agentgraph import engine as E  # noqa: E402
from backend.services.agentgraph import graph as G  # noqa: E402
from backend.services.agentgraph import research_prompts  # noqa: E402


# =====================================================================================
# A2 — the prompt is counted where the engine counts
# =====================================================================================

class _Door:
    """A tokenize door like vLLM's: counts the JSON of what it is sent, adds
    a fixed price for tools, and can be told to refuse tools, to fail, or to
    sleep past the caller's patience."""

    def __init__(self):
        self.calls: list[dict] = []
        self.refuse_tools = False
        self.fail = False
        self.sleep = 0.0
        self.max_model_len = 5000

    def serve(self):
        door = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):   # quiet
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                door.calls.append({"path": self.path, "body": body})
                if door.sleep:
                    time.sleep(door.sleep)
                if door.fail:
                    self.send_response(500)
                    self.end_headers()
                    return
                if door.refuse_tools and body.get("tools"):
                    self.send_response(400)
                    self.end_headers()
                    self.wfile.write(b'{"error": "tools not supported"}')
                    return
                count = len(json.dumps(body["messages"])) // 4
                if body.get("tools"):
                    count += 100
                payload = json.dumps({"count": count,
                                      "max_model_len": door.max_model_len,
                                      "tokens": []}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server


@pytest.fixture()
def door(monkeypatch):
    door = _Door()
    server = door.serve()
    port = server.server_address[1]
    monkeypatch.setattr(llm, "OLLAMA_BASE", f"http://127.0.0.1:{port}/proxy/ollama")
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {"m": "engine"})
    monkeypatch.setattr(llm, "OPENAI_COMPAT_NUM_CTX", {"m": 5000})
    monkeypatch.setattr(llm, "TOKENIZE_TIMEOUT_S", 0.5)
    llm.forget_tokenize()
    yield door
    server.shutdown()
    server.server_close()
    llm.forget_tokenize()


TOOLS = [{"type": "function", "function": {"name": "search", "parameters": {
    "type": "object", "properties": {"query": {"type": "string"}}}}}]


def _transcript() -> list:
    return [SystemMessage(content="Du bist der Agent.", id="s0"),
            HumanMessage(content="Welche Bewertungsgruppe hat Bericht 752329?", id="u0"),
            AIMessage(content="", id="a0", tool_calls=[
                {"name": "search", "args": {"query": "Bewertungsgruppe 752329"},
                 "id": "c0"}]),
            ToolMessage(content="[Quelle 1] a.pdf S. 1: Gruppe B", tool_call_id="c0",
                        id="t0")]


def test_the_door_is_asked_with_the_tools_and_the_wire_shape_the_request_has(door):
    n = llm.count_tokens("m", _transcript(), TOOLS)
    assert n is not None and n > 100
    assert llm.tokenize_takes_tools("m") is True
    [call] = door.calls
    assert call["path"] == "/proxy/engine/tokenize"
    body = call["body"]
    assert body["model"] == "m" and body["add_generation_prompt"] is True
    assert body["tools"] == TOOLS
    # The messages as ChatOpenAI puts them on the wire: content null beside
    # a tool call, the arguments a JSON string, the result with its id.
    assert [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "tool"]
    assistant = body["messages"][2]
    assert assistant["content"] is None
    assert assistant["tool_calls"][0]["function"] == {
        "name": "search", "arguments": json.dumps({"query": "Bewertungsgruppe 752329"})}
    assert body["messages"][3] == {"role": "tool", "content": "[Quelle 1] a.pdf S. 1: Gruppe B",
                                   "tool_call_id": "c0"}


def test_a_door_that_refuses_tools_is_asked_without_them_from_then_on(door):
    door.refuse_tools = True
    n = llm.count_tokens("m", _transcript(), TOOLS)
    assert n is not None
    assert llm.tokenize_takes_tools("m") is False
    # Refused once, then asked without — and the next call never tries.
    assert [bool(c["body"].get("tools")) for c in door.calls] == [True, False]
    llm.count_tokens("m", _transcript()[:2], TOOLS)
    assert [bool(c["body"].get("tools")) for c in door.calls] == [True, False, False]


def test_no_count_for_an_ollama_model_a_failure_or_a_slow_door(door):
    assert llm.count_tokens("qwen3.8-unsloth:27b-q8_0", _transcript()) is None
    assert door.calls == []
    door.fail = True
    assert llm.count_tokens("m", _transcript()) is None
    door.fail = False
    door.sleep = 1.5
    started = time.monotonic()
    assert llm.count_tokens("m", _transcript()[:2]) is None
    assert time.monotonic() - started < 1.4


def test_the_count_of_a_transcript_is_cached(door):
    first = llm.count_tokens("m", _transcript())
    second = llm.count_tokens("m", _transcript())
    assert first == second and len(door.calls) == 1
    # Another transcript, another call; the same one with tools too.
    llm.count_tokens("m", _transcript()[:2])
    llm.count_tokens("m", _transcript(), TOOLS)
    assert len(door.calls) == 3


def test_the_engines_own_window_wins_over_the_declared_one(door):
    assert llm.context_window("m") == 5000
    door.max_model_len = 65536
    llm.count_tokens("m", _transcript())
    assert llm.context_window("m") == 65536
    llm.forget_tokenize()
    assert llm.context_window("m") == 5000


def test_the_measurement_prefers_the_count_and_adds_what_the_tools_cost(monkeypatch):
    msgs = _transcript()
    monkeypatch.setattr(G, "count_tokens", lambda model, messages, tools=None: None)
    est = G._est_tokens(msgs)
    assert G._measure("m", msgs, None) == {"tokens": est, "counted": None,
                                          "estimate": est, "tools_counted": False}
    monkeypatch.setattr(G, "count_tokens", lambda model, messages, tools=None: 3000)
    # The door takes the tools: the count is the whole prompt.
    monkeypatch.setattr(G, "tokenize_takes_tools", lambda model: True)
    assert G._measure("m", msgs, None, TOOLS)["tokens"] == 3000
    assert G._measure("m", msgs, None, TOOLS)["tools_counted"] is True
    # It does not: the learned overhead is added, or the schemas' size
    # before anything was learned.
    monkeypatch.setattr(G, "tokenize_takes_tools", lambda model: False)
    assert G._measure("m", msgs, {"tools_overhead": 420}, TOOLS)["tokens"] == 3420
    guessed = G._measure("m", msgs, None, TOOLS)["tokens"]
    assert guessed == 3000 + len(json.dumps(TOOLS)) // C.WINDOW_CHARS_PER_TOKEN
    # Without schemas at hand (the compaction), what the thread learned.
    assert G._measure("m", msgs, {"tools_overhead": 420})["tokens"] == 3420
    assert G._measure("m", msgs, None)["tokens"] == 3000


# -- a scripted turn through the whole graph -------------------------------------------

def _scripted(monkeypatch, tmp_path, rounds: list):
    builds: list[dict] = []
    calls: list[list] = []

    class _Stub:
        def stream(self, messages):
            calls.append(list(messages))
            yield from rounds[min(len(calls) - 1, len(rounds) - 1)]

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


def _turn(question: str, tid: str, **kw) -> tuple[dict, list[dict]]:
    events = list(E.run_turn_events(question, thread_id=tid, lang="de",
                                    think=True, **kw))
    result = {k: v for k, v in events[-1].items() if k != "type"}
    return result, events


def _state(tid: str) -> dict:
    return G.get_graph().get_state({"configurable": {"thread_id": tid}}).values


def _counted(text: str, prompt: int) -> list[AIMessageChunk]:
    """An answer whose runner said what the prompt cost."""
    return [AIMessageChunk(content=text, response_metadata={
        "prompt_eval_count": prompt, "eval_count": 7, "done_reason": "stop"})]


def test_the_round_fits_and_reports_with_the_count_where_there_is_one(
        tmp_path, monkeypatch):
    builds, _ = _scripted(monkeypatch, tmp_path, [_counted("Gruppe B.", 3500)])
    monkeypatch.setattr(G, "context_window", lambda model: 4000)
    monkeypatch.setattr(G, "compat_service", lambda model: "engine")
    monkeypatch.setattr(G, "count_tokens", lambda model, messages, tools=None: 3000)
    monkeypatch.setattr(G, "tokenize_takes_tools", lambda model: False)
    result, events = _turn("Frage", "t-count")
    [active] = [ev for ev in events if ev.get("node") == "llm"
                and ev.get("status") == "active"]
    # The ring reads the count (plus the tools' price, nothing learned yet),
    # not the estimate of a two-line transcript; the same key set as before,
    # plus the round budget the outlook counts with (2026-09-27).
    assert active["ctx_used"] >= 3000
    assert set(active) == {"type", "node", "round", "status", "model",
                           "ctx_used", "ctx_budget", "ctx_counted", "ctx_parts",
                           "ctx_output", "ctx_compact_at", "round_budget"}
    assert sum(active["ctx_parts"].values()) == active["ctx_used"]
    # The budget was clamped to what the count leaves.
    assert builds[0]["num_predict"] == max(
        C.ROUND_PREDICT_MIN, 4000 - active["ctx_used"] - C.WINDOW_MARGIN_TOKENS)
    # The runner counted 3,500 for what the door counted 3,000: the thread
    # learned what its tools cost, and the round's record holds every figure.
    state = _state("t-count")
    assert state["ctx_calib"]["tools_overhead"] == 500
    [record] = [e for e in result["derivation"]["trace"] if e.get("kind") == "round"]
    assert record["prompt"] == 3500 and record["counted"] == 3000
    assert record["estimate"] >= 1
    assert record["output"] == 7 and record["window"] == 4000
    assert record["predict"] == builds[0]["num_predict"]


def test_the_trigger_reads_the_count_where_the_estimate_would_not_fire(monkeypatch):
    msgs = [HumanMessage(content="Frage", id="u0")]
    for r in range(3):
        msgs.append(AIMessage(content="", id=f"a{r}", tool_calls=[
            {"name": "search", "args": {"q": str(r)}, "id": f"c{r}"}]))
        msgs.append(ToolMessage(content="x" * 2000, tool_call_id=f"c{r}", id=f"t{r}"))
    monkeypatch.setattr(llm, "OPENAI_COMPAT_NUM_CTX", {})
    monkeypatch.setattr(llm, "OLLAMA_NUM_CTX", 16384)
    # ~1,500 tokens by the estimate: nowhere near a 16k window.
    monkeypatch.setattr(G, "count_tokens", lambda model, messages, tools=None: None)
    assert G.compact_node({"messages": msgs, "lang": "de", "round": 3}) == {}
    # The engine says 12,000: over the trigger, and the oldest result goes.
    monkeypatch.setattr(G, "count_tokens", lambda model, messages, tools=None: 12000)
    out = G.compact_node({"messages": msgs, "lang": "de", "round": 3})
    assert "t0" in {m.id for m in out["messages"]}
# =====================================================================================
# A1 — the Stand: folded in the background, swapped in by the compaction
# =====================================================================================

from backend.services.agentgraph import stand as ST  # noqa: E402
from backend.services.agentgraph import swarm_control as SC  # noqa: E402
from backend.services.agentgraph.config import S  # noqa: E402

STAND_DE = ("Welche Bewertungsgruppe hat Bericht 752329?\n"
            "ERKENNTNISSE:\n- Bericht 752329 ist in Gruppe B eingestuft [Quelle 1].\n"
            "BELEGE:\n- [Quelle 1] a.pdf S. 1: Bewertungsgruppe B nach DIN EN ISO 5817.\n"
            "OFFEN:\n- Prüfbericht 752466 noch lesen.\n"
            "HINWEISE DER PERSON:\n- keine\n"
            "NICHT GEFUNDEN:\n- nichts")


class _Small:
    """A scripted small model: records every call, answers with a Stand."""

    def __init__(self, text: str = STAND_DE, fail: bool = False, sleep: float = 0.0):
        self.calls: list[dict] = []
        self.text, self.fail, self.sleep = text, fail, sleep

    def __call__(self, messages, model=None, **kw):
        self.calls.append({"messages": messages, "model": model, **kw})
        if self.sleep:
            time.sleep(self.sleep)
        if self.fail:
            raise RuntimeError("model gone")
        return {"content": self.text}


BIG = "x" * 4000


def _rounds(n: int, calls_per_round: int = 4, question: str = "Frage") -> list:
    msgs = [SystemMessage(content="System.", id="s0"),
            HumanMessage(content=question, id="u0")]
    for r in range(n):
        ids = [f"c{r}-{k}" for k in range(calls_per_round)]
        msgs.append(AIMessage(content="", id=f"a{r}", tool_calls=[
            {"name": "search", "args": {"query": f"Suche {r}-{k}"}, "id": cid}
            for k, cid in enumerate(ids)]))
        for k, cid in enumerate(ids):
            msgs.append(ToolMessage(content=f"[Quelle {r * 4 + k + 1}] b.pdf S. {k}: " + BIG,
                                    tool_call_id=cid, name="search", id=f"t{r}-{k}"))
    return msgs


def _wait(predicate, timeout=5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture()
def small(monkeypatch):
    script = _Small()
    monkeypatch.setattr(llm, "chat_raw", script)
    monkeypatch.setattr(C, "STAND_MODEL", "small")
    monkeypatch.setattr(C, "STAND_WAIT_S", 5.0)
    ST.reset()
    yield script
    ST.reset()


def test_a_fold_has_the_structure_and_keeps_only_numbers_the_transcript_holds(small):
    small.text = STAND_DE.replace("[Quelle 1].", "[Quelle 1], anders als [Quelle 9].") \
        + "\n- Dazu [Quelle 1, 9] und (siehe [Quelle 7-9])."
    msgs = _rounds(1, calls_per_round=2)
    fold = ST.fold_once(None, msgs[2:], "a0", "de", "small")
    assert fold is not None and fold.through == "a0" and fold.rounds == 1
    assert fold.model == "small" and fold.ms >= 0 and fold.folded_tokens > 0
    # The prefilled start is glued on, the sections are there.
    assert fold.text.startswith("FRAGE: Welche Bewertungsgruppe")
    for head in ("ERKENNTNISSE:", "BELEGE:", "OFFEN:", "HINWEISE DER PERSON:",
                 "NICHT GEFUNDEN:"):
        assert head in fold.text
    # [Quelle 9] and 7-9 are numbers the transcript never held: gone; 1 stays.
    assert "[Quelle 9]" not in fold.text and "7-9" not in fold.text
    assert "[Quelle 1], anders als ." in fold.text
    assert "Dazu [Quelle 1] und (siehe )." in fold.text
    # What the model was asked: the prompt, the digest, the prefill.
    [call] = small.calls
    system, user, prefill = call["messages"]
    assert system["content"] == research_prompts.text("stand.system", "de")
    assert prefill == {"role": "assistant", "content": "FRAGE: "}
    assert S("stand.none", "de") in user["content"]
    assert "Runde 1:" in user["content"] and "Aufruf: search(query=Suche 0-0)" in user["content"]
    assert call["max_tokens"] == C.STAND_TOKENS and call["think"] is False


def test_a_fold_clips_every_result_and_shows_the_stand_so_far(small):
    previous = ST.Fold(text="FRAGE: Alt\nERKENNTNISSE:\n- [Quelle 2] gilt.", through="a0",
                       rounds=1, model="small", ms=10)
    msgs = _rounds(2, calls_per_round=8)
    text = ST.digest(previous, msgs[2 + 9:], 2, "de")
    assert text.startswith(S("stand.previous", "de", text=previous.text))
    assert "Runde 2:" in text
    # Eight results share the input budget: each clipped, and said so.
    assert text.count(S("stand.clipped", "de", cut=0).split("{")[0][:12]) == 8
    assert len(text) < C.STAND_INPUT_CHARS + 8 * 200
    # A fold with a Stand so far keeps that Stand's numbers as known.
    small.text = "Neu [Quelle 2], [Quelle 5] und [Quelle 99]."
    fold = ST.fold_once(previous, msgs[2 + 9:], "a1", "de", "small")
    assert fold.rounds == 2 and "[Quelle 2]" in fold.text and "[Quelle 5]" in fold.text
    assert "[Quelle 99]" not in fold.text


def test_a_service_that_ignored_the_prefill_is_read_too(small):
    small.text = "FRAGE: Alles da.\nERKENNTNISSE:\n- nichts"
    fold = ST.fold_once(None, _rounds(1)[2:], "a0", "de", "small")
    assert fold.text.startswith("FRAGE: Alles da.") and fold.text.count("FRAGE:") == 1


def test_the_folder_never_blocks_a_round_and_folds_in_order(small):
    small.sleep = 0.3
    folder = ST.Folder("t-f", "de", "small").start()
    msgs = _rounds(4)
    started = time.monotonic()
    assert folder.feed_transcript(ST.segments(msgs)) == 3
    assert time.monotonic() - started < 0.1
    assert folder.busy
    # Fed again meanwhile: nothing is queued twice.
    assert folder.feed_transcript(ST.segments(msgs)) == 0
    assert folder.wait(5.0)
    folds = folder.folds()
    assert [f.through for f in folds] == ["a0", "a1", "a2"]
    assert [f.rounds for f in folds] == [1, 2, 3]
    # Each fold was shown the one before it.
    assert S("stand.none", "de") in small.calls[0]["messages"][1]["content"]
    assert folds[0].text in small.calls[1]["messages"][1]["content"]
    folder.close()


def test_a_folder_survives_a_failing_model_and_then_goes_silent(small):
    small.fail = True
    folder = ST.Folder("t-x", "de", "small").start()
    folder.feed_transcript(ST.segments(_rounds(6)))
    assert folder.wait(5.0)
    assert folder.folds() == []
    assert len(small.calls) == ST.MAX_FAILURES
    folder.close()


def test_a_restarted_folder_continues_from_the_persisted_fold(small):
    kept = ST.Fold(text="FRAGE: Alt [Quelle 1]", through="a1", rounds=2, model="small",
                   ms=5)
    folder = ST.Folder("t-r", "de", "small", folds=[kept]).start()
    assert folder.feed_transcript(ST.segments(_rounds(4))) == 1
    assert folder.wait(5.0)
    [call] = small.calls
    assert kept.text in call["messages"][1]["content"] and "Runde 3:" in call["messages"][1]["content"]
    assert [f.through for f in folder.folds()] == ["a1", "a2"]
    folder.close()
    # From the state, through the registry: the same continuation.
    seed = {"folds": [kept.as_dict()]}
    again = ST.for_thread("t-r2", "de", seed=seed)
    assert again is not None and [f.through for f in again.folds()] == ["a1"]
    assert ST.for_thread("t-r2", "de") is again


def test_the_stand_is_off_without_a_model_and_never_outside_the_house(monkeypatch):
    monkeypatch.setattr(C, "STAND_MODEL", "")
    monkeypatch.setattr(C, "SWARM_NARRATOR_MODEL", "")
    assert ST.stand_model() is None
    assert ST.for_thread("t-off", "de") is None
    monkeypatch.setattr(C, "SWARM_NARRATOR_MODEL", "qwen3:8b")
    assert ST.stand_model() == "qwen3:8b"
    monkeypatch.setattr(C, "STAND_MODEL", "gpt-oss:120b-cloud")
    assert ST.stand_model() is None
    ST.reset()


def _valid(messages: list) -> None:
    """No assistant call without its result, no result without its call."""
    open_calls: set[str] = set()
    for m in messages:
        if isinstance(m, AIMessage):
            assert not open_calls, f"calls left open before {m.id}: {open_calls}"
            open_calls = {tc["id"] for tc in m.tool_calls}
        elif isinstance(m, ToolMessage):
            assert m.tool_call_id in open_calls, f"orphan result {m.id}"
            open_calls.discard(m.tool_call_id)
        else:
            assert not open_calls, f"calls left open before {getattr(m, 'id', m)}"
    assert not open_calls


def test_a_fold_replaces_the_rounds_it_covers_and_the_reducer_keeps_the_order():
    from langgraph.graph.message import add_messages
    msgs = _rounds(4)
    fold = ST.Fold(text="FRAGE: F\nERKENNTNISSE:\n- [Quelle 1] gilt.", through="a1",
                   rounds=2, model="small", ms=2100)
    update, after, replaced = ST.apply(msgs, fold, "de")
    # The block under the id of the first replaced message, removes for the rest.
    block = update[0]
    assert isinstance(block, HumanMessage) and block.id == "a0" and ST.is_block(block)
    assert block.content.startswith(S("stand.block", "de", rounds=2, model="small",
                                      s="2.1", text="").rstrip())
    assert fold.text in block.content
    assert [m.id for m in replaced] == ["a0", "t0-0", "t0-1", "t0-2", "t0-3",
                                        "a1", "t1-0", "t1-1", "t1-2", "t1-3"]
    assert [m.id for m in update[1:]] == [m.id for m in replaced[1:]]
    # The transcript as the model reads it next: system, question, Stand, rounds 3 and 4.
    assert [m.id for m in after] == ["s0", "u0", "a0", "a2", "t2-0", "t2-1", "t2-2",
                                     "t2-3", "a3", "t3-0", "t3-1", "t3-2", "t3-3"]
    assert [m.id for m in add_messages(msgs, update)] == [m.id for m in after]
    _valid(after)
    # The block is no question: what the person asked is still the question.
    assert G._asked_question(after) == "Frage"
    # A second, newer fold replaces the block and the round after it.
    newer = ST.Fold(text="FRAGE: F2", through="a2", rounds=3, model="small", ms=900)
    update2, after2, replaced2 = ST.apply(after, newer, "de")
    assert update2[0].id == "a0" and "F2" in update2[0].content
    assert [m.id for m in replaced2] == ["a0", "a2", "t2-0", "t2-1", "t2-2", "t2-3"]
    assert [m.id for m in after2] == ["s0", "u0", "a0", "a3", "t3-0", "t3-1", "t3-2", "t3-3"]
    assert [m.id for m in add_messages(after, update2)] == [m.id for m in after2]


def test_a_fold_into_the_current_turn_keeps_its_question_verbatim():
    msgs = [SystemMessage(content="S", id="s0"), HumanMessage(content="Erste Frage", id="u0"),
            AIMessage(content="", id="a0", tool_calls=[{"name": "search", "args": {}, "id": "c0"}]),
            ToolMessage(content="[Quelle 1] x", tool_call_id="c0", id="t0"),
            AIMessage(content="Antwort eins [Quelle 1].", id="a1"),
            HumanMessage(content="Zweite Frage", id="u1"),
            AIMessage(content="", id="a2", tool_calls=[{"name": "search", "args": {}, "id": "c2"}]),
            ToolMessage(content="[Quelle 2] y", tool_call_id="c2", id="t2"),
            HumanMessage(content=S("steer.note", "de", text="nur 2019"), id="u2"),
            AIMessage(content="", id="a3", tool_calls=[{"name": "search", "args": {}, "id": "c3"}]),
            ToolMessage(content="[Quelle 3] z", tool_call_id="c3", id="t3"),
            AIMessage(content="", id="a4", tool_calls=[{"name": "search", "args": {}, "id": "c4"}]),
            ToolMessage(content="[Quelle 4] w", tool_call_id="c4", id="t4")]
    segs = ST.segments(msgs)
    assert [(s.ai_id, [m.id for m in s.messages]) for s in segs] == [
        ("a0", ["a0", "t0"]), ("a1", ["a1", "u1"]), ("a2", ["a2", "t2", "u2"]),
        ("a3", ["a3", "t3"]), ("a4", ["a4", "t4"])]
    fold = ST.Fold(text="FRAGE: Zweite Frage", through="a2", rounds=3, model="m", ms=1)
    assert ST.coverage(msgs, fold) == (2, 8)
    update, after, replaced = ST.apply(msgs, fold, "de")
    assert [m.id for m in after] == ["s0", "u0", "a0", "u1", "a3", "t3", "a4", "t4"]
    assert ST.is_block(after[2]) and after[3].content == "Zweite Frage"
    _valid(after)
    assert G._asked_question(after) == "Zweite Frage"
    # A fold that covers nothing the transcript holds any more is no fold.
    assert ST.apply(after, ST.Fold(text="x", through="a1", rounds=2, model="m", ms=1), "de") is None


def _compact(monkeypatch, msgs: list, window: int, tid: str = "t-c") -> tuple[dict, list[dict]]:
    events: list[dict] = []
    monkeypatch.setattr(llm, "OPENAI_COMPAT_NUM_CTX", {})
    monkeypatch.setattr(llm, "OLLAMA_NUM_CTX", window)
    monkeypatch.setattr(SC, "current_thread_id", lambda: tid)
    monkeypatch.setattr(G, "_writer", lambda: events.append)
    out = G.compact_node({"messages": msgs, "lang": "de", "round": 4})
    return out, events


def test_the_compaction_swaps_the_stand_in_and_stubs_where_it_lags(small, monkeypatch):
    from langgraph.graph.message import add_messages
    # Four rounds of four fat results (~4,000 tokens each) on a window of
    # 8,000: trigger at 5,600, target 4,000.
    msgs = _rounds(4)
    out, events = _compact(monkeypatch, msgs, 8000)
    # The folder was fed the three complete rounds and folded them; the
    # compaction could use the fold through round 2 (rounds 3 and 4 stay).
    folder = ST.for_thread("t-c", "de")
    assert [f.through for f in folder.folds()] == ["a0", "a1", "a2"]
    update = out["messages"]
    block = update[0]
    assert ST.is_block(block) and block.id == "a0"
    assert "Runden 1–2" in block.content and STAND_DE.split("\n", 1)[1] in block.content
    after = add_messages(msgs, update)
    ids = [m.id for m in after]
    assert ids[:3] == ["s0", "u0", "a0"] and "a1" not in ids and "t1-0" not in ids
    assert "a2" in ids and "a3" in ids
    _valid(after)
    # The Stand alone leaves rounds 3 and 4 (~8,000 tokens) over target:
    # round 3's results are stubbed, round 4 stays whole.
    stubs = [m for m in update if isinstance(m, ToolMessage)]
    assert {m.id for m in stubs} == {"t2-0", "t2-1", "t2-2", "t2-3"}
    assert all(m.content == S("compact.stub", "de") for m in stubs)
    assert all(m.content.endswith(BIG) for m in after if m.id.startswith("t3-"))
    # Two events, one per kind, with their numbers — and the Stand's text.
    assert [ev["kind"] for ev in events] == ["stand", "stub"]
    standing, stubbing = events
    assert set(standing) == {"type", "node", "round", "status", "count", "kind", "model",
                             "ms", "before_tokens", "after_tokens", "through_round", "text"}
    assert standing["node"] == "compact" and standing["status"] == "done"
    assert standing["round"] == 4 and standing["count"] == 10
    assert standing["model"] == "small" and standing["through_round"] == 2
    assert standing["before_tokens"] > standing["after_tokens"] > 0
    assert standing["text"].startswith("FRAGE: ")
    assert set(stubbing) == {"type", "node", "round", "status", "count", "kind",
                             "before_tokens", "after_tokens"}
    assert stubbing["count"] == 4 and stubbing["before_tokens"] == standing["after_tokens"]
    assert stubbing["after_tokens"] < stubbing["before_tokens"]
    # The trace says the same; the folds went to the state.
    assert [e["mode"] for e in out["trace"]] == ["stand", "stub"]
    assert out["trace"][0]["through_round"] == 2 and out["trace"][0]["text"]
    assert [f["through"] for f in out["stand"]["folds"]] == ["a0", "a1", "a2"]


def test_without_a_usable_fold_the_compaction_stubs_as_before(small, monkeypatch):
    small.fail = True
    msgs = _rounds(3)
    out, events = _compact(monkeypatch, msgs, 17000, tid="t-lag")
    assert [ev["kind"] for ev in events] == ["stub"]
    assert {m.id for m in out["messages"]} == {"t0-0", "t0-1", "t0-2", "t0-3"}
    assert "stand" not in out
    # Under the trigger nothing happens, but the folder is still fed.
    monkeypatch.setattr(C, "STAND_MODEL", "small")
    small.fail = False
    out2, events2 = _compact(monkeypatch, _rounds(2), 100000, tid="t-quiet")
    assert events2 == [] and "messages" not in out2
    folder = ST.for_thread("t-quiet", "de")
    assert folder.wait(5.0) and [f.through for f in folder.folds()] == ["a0"]


def test_a_thread_outside_a_run_or_without_a_model_compacts_as_before(monkeypatch):
    monkeypatch.setattr(C, "STAND_MODEL", "")
    monkeypatch.setattr(C, "SWARM_NARRATOR_MODEL", "")
    monkeypatch.setattr(llm, "OPENAI_COMPAT_NUM_CTX", {})
    monkeypatch.setattr(llm, "OLLAMA_NUM_CTX", 17000)
    out = G.compact_node({"messages": _rounds(3), "lang": "de", "round": 3})
    assert {m.id for m in out["messages"]} == {"t0-0", "t0-1", "t0-2", "t0-3"}
    assert "stand" not in out
# =====================================================================================
# A3 — a stored chat is continued from a Stand, not a replay
# =====================================================================================

from backend.services.agentgraph import sources  # noqa: E402

LEAD = "qwen3.8-27b-int4"


def _chat(pairs: int, chars: int = 6000) -> dict:
    """A stored chat of `pairs` question/answer pairs, every answer citing
    its own source under the number the store kept."""
    messages = []
    for i in range(1, pairs + 1):
        messages.append({"role": "user",
                         "content": f"Frage {i}: Bewertungsgruppe von Bericht {750000 + i}?"})
        messages.append({"role": "agent",
                         "content": f"Antwort {i}: Gruppe B [Quelle {i}]. "
                                    + "Befund " * (chars // 7),
                         "sources": [{"no": i, "file": f"b{i}.pdf", "place": "S. 1"}]})
    return {"id": "chat-1", "meta": {"lang": "de", "model": LEAD},
            "messages": messages}


def _continue(chat: dict, answer: str = "Und weiter?") -> tuple[dict, list[dict], str]:
    events = list(E.resume_from_chat_events(chat, answer, model=LEAD))
    result = {k: v for k, v in events[-1].items() if k != "type"}
    [session] = [ev for ev in events if ev.get("type") == "session"]
    return result, events, session["session_id"]


@pytest.fixture()
def rebuild(monkeypatch, tmp_path, small):
    _scripted(monkeypatch, tmp_path, [_answer("Weiterhin Gruppe B [Quelle 1].")])
    monkeypatch.setattr(llm, "OPENAI_COMPAT_NUM_CTX", {})
    monkeypatch.setattr(llm, "OLLAMA_NUM_CTX", 16384)
    return small


def _answer(text: str) -> list[AIMessageChunk]:
    return [AIMessageChunk(content=text)]


def test_a_chat_over_the_ratio_is_continued_from_a_stand_of_its_older_turns(rebuild):
    small = rebuild
    small.text = STAND_DE + "\n- Dazu [Quelle 1] und [Quelle 42]."
    result, events, tid = _continue(_chat(6))
    assert result["status"] == "done"
    # Four folds (four stored answers before the last two pairs), told one
    # by one before the model got its first round.
    folds = [ev for ev in events if ev.get("node") == "compact"]
    first_round = next(i for i, ev in enumerate(events) if ev.get("node") == "llm")
    assert len(folds) == 4 and all(events.index(ev) < first_round for ev in folds)
    assert [ev["through_round"] for ev in folds] == [1, 2, 3, 4]
    assert [ev["count"] for ev in folds] == [2, 4, 6, 7]
    assert all(ev["kind"] == "stand" and ev["round"] == 0 and ev["model"] == "small"
               for ev in folds)
    assert set(folds[0]) == {"type", "node", "round", "status", "count", "kind", "model",
                             "ms", "before_tokens", "after_tokens", "through_round",
                             "text"}
    befores = {ev["before_tokens"] for ev in folds}
    afters = [ev["after_tokens"] for ev in folds]
    assert len(befores) == 1 and afters == sorted(afters, reverse=True)
    assert afters[-1] < folds[0]["before_tokens"]
    # The thread starts from: system, the first question, the Stand, the last
    # two pairs verbatim, the new question.
    state = _state(tid)
    ids = [m.id for m in state["messages"]]
    assert ids[1:7] == ["hist-0", "hist-stand", "hist-8", "hist-9", "hist-10", "hist-11"]
    assert isinstance(state["messages"][0], SystemMessage)
    block = state["messages"][2]
    assert ST.is_block(block) and "Runden 1–4" in block.content
    assert state["messages"][7].content == "Und weiter?"
    # The stored citations keep their numbers, and the Stand names only
    # numbers the folded turns held: 1 stays, 42 is gone.
    assert [s["no"] for s in sources.items(state["sources"])] == [1, 2, 3, 4, 5, 6]
    assert "[Quelle 1]" in block.content and "42" not in block.content
    # The fold chain continues on this thread: the folder starts from it.
    assert state["stand"]["folds"][-1]["through"] == "hist-stand"
    assert state["stand"]["folds"][-1]["rounds"] == 4
    [entry] = [e for e in result["derivation"]["trace"] if e.get("kind") == "compact"]
    assert entry["mode"] == "stand" and entry["count"] == 7 and entry["through_round"] == 4
    # Each fold was shown the stored turns, and the one before it.
    assert "Antwort des Agenten: Antwort 1:" in small.calls[0]["messages"][1]["content"]
    assert "Nachricht der Person: Frage 2:" in small.calls[0]["messages"][1]["content"]
    assert STAND_DE.split("\n", 1)[0] in small.calls[1]["messages"][1]["content"]


def test_a_chat_under_the_ratio_is_replayed_as_before(rebuild):
    result, events, tid = _continue(_chat(2))
    assert result["status"] == "done"
    assert not [ev for ev in events if ev.get("node") == "compact"]
    ids = [m.id for m in _state(tid)["messages"]]
    assert ids[1:5] == ["hist-0", "hist-1", "hist-2", "hist-3"]
    assert _state(tid).get("stand") is None
    # Whatever the thread's own folder did in the background afterwards, the
    # rebuild itself asked the small model for nothing.
    assert all(call["messages"][1]["content"].startswith(S("stand.none", "de"))
               for call in rebuild.calls)


def test_with_the_small_model_down_the_history_is_replayed_and_the_log_says_so(
        rebuild, caplog):
    rebuild.fail = True
    with caplog.at_level("WARNING", logger="backend.services.agentgraph.engine"):
        result, events, tid = _continue(_chat(6))
    assert result["status"] == "done"
    assert not [ev for ev in events if ev.get("node") == "compact"]
    ids = [m.id for m in _state(tid)["messages"]]
    assert ids[1:13] == [f"hist-{i}" for i in range(12)]
    assert any("the history is replayed" in r.message for r in caplog.records)
    assert _state(tid).get("stand") is None
