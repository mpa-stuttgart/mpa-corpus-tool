"""High-level run/resume over the compiled graph + a CLI.

run_turn_events / resume_turn_events are event generators (like agent.py's
*_events): they yield coarse phase events per node and end with a single
{"type":"result", ...}. The result contract is a superset of the classic
engine's (adds thread_id + memory), so wiring /api/agent to it later is additive.

Streaming NOTE: v1 emits node-granular phase events (agent round, each tool,
budget). Token-level deltas (the live "Überlegung"/answer growth of the classic
SSE tree) are the next phase — LangGraph exposes them via
stream_mode="messages"; the translator plugs in here without touching the graph.
"""
from __future__ import annotations

import logging

import re
import threading
import time
import uuid
from dataclasses import dataclass

from backend import tracing
from backend.i18n import DEFAULT as DEFAULT_LANG, normalize, t
from backend.services.agentgraph import config as C
from backend.services.agentgraph import sources, swarm_control
from backend.services.agentgraph import research_prompts
from backend.data import access
from backend.data.search import shared as search_shared
from backend.services.agentgraph.notes import _filter_note, _reference_note
from backend.services.agentgraph.config import (AGENT_MODEL, AGENT_THINK,
                                                 MAX_STEPS, S, THOUGHT_CHARS,
                                                 TIER_MANUAL, TIER_SWARM)
from backend.services.agentgraph.graph import _measure, get_graph
from backend.services.llm import context_window, model_cold, wake_service


_log = logging.getLogger(__name__)


def _system(lang: str, group: int | None = None) -> str:
    """The standing instruction: the group's own text of it (or the
    catalogue's, `research_prompts`) plus the deploy's supplement."""
    return (research_prompts.text("agent.system_prompt", lang, group,
                                  max_steps=MAX_STEPS)
            + S("supplement", lang))


def _audit_user(user: dict | None) -> dict | None:
    """The two fields a turn keeps of a session user — id and name, and nothing
    else (whose chat files it may see, whom a requested computation is kept
    under). A whole user record would put e-mail and role flags into every
    checkpoint, which is not what a turn needs to know about a person."""
    if not user:
        return None
    return {"id": str(user.get("id") or ""),
            "name": str(user.get("username") or user.get("name") or "")}


def _last_answer(messages: list) -> str:
    from langchain_core.messages import AIMessage
    for m in reversed(messages):
        if isinstance(m, AIMessage) and not (getattr(m, "tool_calls", None) or []):
            c = (getattr(m, "content", "") or "").strip()
            if c:
                return c
    return ""


def _result(config: dict, lang: str, tid: str, model: str) -> dict:
    state = get_graph().get_state(config).values
    src = sources.items(state.get("sources"))
    trace = state.get("trace", [])
    memory = list(state.get("memory") or [])
    base = {"thread_id": tid, "session_id": tid, "sources": src, "memory": memory,
            "provider": "lokal", "model": state.get("model") or model,
            "tier": state.get("tier") or TIER_MANUAL,
            "derivation": {"mode": "agent", "trace": trace,
                           "max_steps": MAX_STEPS}}
    pending = state.get("pending")
    if pending:
        return {**base, "status": "followup", "question": pending["question"],
                "options": pending.get("options", [])}
    answer = _last_answer(state.get("messages", []))
    if "?" in answer and not src:      # text-only counter-question -> follow-up
        return {**base, "status": "followup", "question": answer, "options": []}
    return {**base, "status": "done", "answer": answer}


def _prewarm(model: str, lang: str):
    """Yield a model-load phase if cold, wake the RIGHT service, raise on
    refusal. It used to call `wake_service(lang)` bare — the Ollama default —
    so a compat model (glm-5.2, ornith) had the wrong pod woken and paid its
    cold start on the first real request; `model.prewarm` resolves the service
    and existed unused.

    The CHAT model, and nothing else. What the RETRIEVAL spends is
    `_prewarm_state`'s, for the reason that whole function exists: which
    embedder, which reranker and which visual model a turn needs is a property
    of the DATA STATE and not of this process."""
    from backend.services.agentgraph.model import prewarm as wake_model
    from backend.services.llm import KALTSTART_BUDGET_S, compat_service

    if not model_cold(model):
        return
    yield {"type": "phase", "node": "model", "status": "active",
           "model": f"lokal/{model}"}
    # Woken, then WAITED FOR. One wake and a "done" was right for a pod that
    # answers within a request timeout; the vLLM chat server takes four
    # minutes from zero, and the first real request then met a 503, woke
    # again into the orchestrator's blocked start endpoint, and turned the
    # timeout of that second wake into "der Dienst kann nicht starten". The
    # phase stays open until the orchestrator reports the service ready; the
    # wake is re-issued every half minute (a start refused for VRAM says so
    # and stops this at once); and a keepalive goes down the stream between
    # polls, so no proxy between here and the browser sees four silent
    # minutes and closes the connection. The keepalive is its own event type,
    # which every consumer ignores — a second "active" phase for the model
    # node would open a second step in the transcript.
    deadline = time.time() + KALTSTART_BUDGET_S
    started = time.time()
    last_wake = 0.0
    while True:
        if time.time() - last_wake >= 30:
            last_wake = time.time()
            reason = wake_model(model, lang)
            if reason:
                raise RuntimeError(t("llm.cold_cant_start", lang, reason=reason))
        if not model_cold(model):
            break
        if time.time() >= deadline:
            raise RuntimeError(t("llm.cold_timeout", lang,
                                 service=compat_service(model) or "ollama"))
        time.sleep(5)
        yield {"type": "keepalive", "node": "model",
               "waited_s": int(time.time() - started)}
    yield {"type": "phase", "node": "model", "status": "done"}


def _wake(model: str, lang: str):
    """Wake the turn's model (`_prewarm`): the turn waits for the model the
    person picked as long as it takes. A generator RETURNING the model the
    turn runs on (`model = yield from _wake(...)`).

    A model outside the house is refused here, before anything is sent:
    nothing leaves the house (2026-10-14), whoever names the model — a
    request, a stored chat, a column of the comparison lab."""
    from backend.services.llm import is_external

    if is_external(model):
        raise RuntimeError(t("err.model.external", lang, model=model))
    yield from _prewarm(model, lang)
    return model


def _prewarm_worker(worker_model: str | None, lead: str | None) -> None:
    """Wake a swarm's own worker model in the background, while the lead
    reads the question — a courtesy like `_prewarm_state`; the wave
    itself takes the lead when the worker model is still asleep
    (`subagents._ready_worker_model`)."""
    if not worker_model or worker_model == lead:
        return
    from backend.services.agentgraph.subagents import warm_worker_model

    def _wake_worker() -> None:
        try:
            if model_cold(worker_model):
                # Loaded, not only its pod started (an Ollama model is not
                # loaded by a started pod — see warm_worker_model).
                warm_worker_model(worker_model, DEFAULT_LANG)
        except Exception:   # noqa: BLE001 -- warming is a courtesy
            pass

    threading.Thread(target=_wake_worker, name="prewarm-worker",
                     daemon=True).start()


def _prewarm_state(run_id, config_id) -> None:
    """Wake what the data state RETRIEVES with — its text embedder, its visual
    embedding and its reranker — in the background, before the first tool call
    needs them.

    Measured 2026-08-27: cold, the first search of a research on "Advanced 2"
    took 194 s (visual embedding 109 s + reranker 84 s); warm, 1.9 s. A
    research that opens with a three-minute stall reads as broken, which is
    what "the agent stops working once you switch the embedding" was. The
    wake runs while the model thinks its first round, so the first search
    finds the services up or well on their way. Fire-and-forget: a wake that
    fails only means the first search pays the cold start, as before — and the
    channel line in the trace names it."""
    from backend.data import configs
    from backend.services.llm import compat_service

    try:
        cfg = configs.resolve_data_state(run_id=run_id, config_id=config_id)
    except Exception:   # noqa: BLE001 -- warming is a courtesy, never a gate
        return
    # The TEXT embedder first, because every arm of every search needs it. It
    # was warmed in `_prewarm` with the PROCESS default (`MPA_EMBED_MODEL`)
    # instead of the model this state embedded its corpus with. While every
    # state shares one embedder that is invisible; the day a second state
    # embeds with another one it costs twice over — a model slot filled with a
    # model no arm will ask for, and the cold start of the RIGHT one paid by
    # the first real search. Which is the very failure the visual model and the
    # reranker below were given this function for; the text embedder was the
    # one left outside it.
    embed_model = cfg.get("embed_model") or None

    def _warm_embedder():
        try:
            from backend.data.embeddings import embed_query
            embed_query("warm", model=embed_model)
        except Exception:   # noqa: BLE001 -- the search path's own business
            pass
    threading.Thread(target=_warm_embedder, name="prewarm-embed",
                     daemon=True).start()
    from backend.data.configs import reranker_of
    wanted = (cfg.get("visual_model"),
              reranker_of(cfg.get("retrieval_params")))
    slugs = sorted({s for s in (compat_service(m) for m in wanted if m) if s})
    if not slugs:
        return
    _log.info("waking the data state's services: %s", ", ".join(slugs))
    for slug in slugs:
        threading.Thread(target=wake_service, args=(DEFAULT_LANG, slug),
                         name=f"prewarm-{slug}", daemon=True).start()


def _stream(config: dict, graph_input, lang: str, tid: str, model: str):
    """Drive the graph in stream_mode='custom' — the nodes emit the classic SSE
    phase events (llm/thought/answer/tool/followup, active/delta/done) directly;
    we forward them and cap the turn with the result event built from state."""
    graph = get_graph()
    # The run is registered first, so the swarm controls reach it and a
    # continuation knows whether something is still running on this thread
    # (swarm_control). Its token travels in the config, where every node can
    # read it — and in the session event, where the SSE layer takes it out
    # again to let exactly this run go if the client leaves (deps._sse_response).
    run = swarm_control.start_run(tid)
    # Announce the thread id up front (before any node runs) so the client knows
    # which thread to steer — this is what makes the live "answer now" button work
    # mid-run, long before the terminal result event carries the session id.
    try:
        yield {"type": "session", "session_id": tid, "run": run.token}
    except BaseException:
        swarm_control.end_run(run)
        raise
    # MLflow callbacks only on the streaming run (not on get_state): LangGraph
    # hands them down to every nested runnable, so the ChatOllama calls of the
    # agent node land as child spans of the turn.
    run_config = dict(config)
    callbacks = tracing.langchain_callbacks()
    if callbacks:
        run_config["callbacks"] = callbacks
    run_config["configurable"] = {**(config.get("configurable") or {}),
                                  swarm_control.RUN_KEY: run.token}
    stream = graph.stream(graph_input, run_config, stream_mode="custom")
    run.stream = stream
    try:
        for ev in stream:
            if isinstance(ev, dict) and ev.get("type") == "phase":
                yield ev
    except GeneratorExit:
        # The client left: to steer, to answer now, or to cancel. The run is
        # given up — its nodes stop at their next check and a running swarm
        # finishes with what it has — and the graph stream is closed on a
        # thread of its own, because LangGraph's close waits for the node
        # that runs, and this generator is closed wherever Starlette drops
        # it, the event loop included.
        swarm_control.abandon(run)
        swarm_control.close_in_background(run, stream)
        raise
    except BaseException:
        swarm_control.end_run(run)
        raise
    swarm_control.end_run(run)
    yield {"type": "result", **_result(config, lang, tid, model)}


def _turn_outputs(ev: dict) -> dict:
    """Span outputs of a finished turn — what the user actually got out of it."""
    return {"status": ev.get("status"),
            "answer": ev.get("answer") or ev.get("question"),
            "sources": [s["file"] + (f" {s['place']}" if s.get("place") else "")
                        for s in (ev.get("sources") or [])],
            "memory": ev.get("memory") or []}


@dataclass(frozen=True)
class _Turn:
    """What a person brings to a turn besides the question: the model they
    picked, the files they named, the state to read and whether subagents
    are on."""
    model: str | None = None
    think: bool | None = None
    references: list[str] | None = None
    config_id: int | None = None
    user: dict | None = None
    run_id: int | None = None
    subagents: bool = False
    as_if: dict | None = None
    #: A column of the direct comparison: what it spends is the comparison's.
    comparison: bool = False


def run_turn_events(question: str, thread_id: str | None = None,
                    model: str | None = None, filters: dict | None = None,
                    think: bool | None = None, lang: str = DEFAULT_LANG,
                    references: list[str] | None = None,
                    config_id: int | None = None,
                    user: dict | None = None,
                    run_id: int | None = None,
                    subagents: bool = False,
                    as_if: dict | None = None,
                    comparison: bool = False):
    """Start a research turn on a fresh (or given) thread. Yields phase events,
    ends with a result. The thread persists in the checkpointer — resume later
    with resume_turn_events(thread_id, ...).

    `subagents` is the composer's switch: on, the turn runs in the swarm
    tier and the lead may delegate — it decides itself whether and how
    (2026-11-29, "The lead agent runs the subagents"). `comparison` marks a
    column of the direct comparison: what the thread spends counts as the
    comparison's (`backend.data.usage`).

    Deliberately NOT a generator function itself: it returns the traced wrapper
    around the actual generator, so one turn = one trace even though the SSE
    layer resumes the generator on changing worker threads (backend.tracing)."""
    turn = _Turn(model=model, think=think, references=references,
                 config_id=config_id, user=user, run_id=run_id,
                 subagents=bool(subagents),
                 as_if=as_if, comparison=bool(comparison))
    return tracing.traced_events(
        "agent_turn", tracing.AGENT,
        _run_turn_events(question, thread_id, filters, lang, turn),
        inputs={"question": question, "filters": filters,
                "references": references, "lang": lang, "model": model,
                "think": think, "run_id": run_id, "config_id": config_id,
                "as_if": as_if,
                "subagents": bool(subagents)},
        outputs_fn=_turn_outputs,
        tags={"mode": "agent", "engine": "langgraph", "lang": normalize(lang),
              "model": model or AGENT_MODEL})


def _run_turn_events(question: str, thread_id: str | None,
                     filters: dict | None, lang: str, turn: _Turn):
    """The actual turn — seed the state, prewarm, drive the graph.

    The session id goes out with the graph's start (`_stream`): announced any
    earlier, "answer now" pressed during a cold start would find no thread
    to answer on.

    With subagents on, the tier is swarm: the lead is the model the person
    picked and is offered `delegate` (2026-11-29). Every other turn is the
    tier `manual` — the agent on that model, without `delegate`."""
    from langchain_core.messages import HumanMessage, SystemMessage
    lang = normalize(lang)
    tid = thread_id or uuid.uuid4().hex[:16]
    think = AGENT_THINK if turn.think is None else bool(turn.think)
    filters = {k: v for k, v in (filters or {}).items() if v not in (None, "")
               and k not in (search_shared.CHAT_FILES, access.VISIBLE,
                             access.GROUP)}
    own = _chat_files(turn.references, turn.user)
    model = turn.model or AGENT_MODEL
    model = yield from _wake(model, lang)
    _prewarm_state(turn.run_id, turn.config_id)
    tiered = _tiered(turn.subagents, model)
    tier, worker_model = tiered["tier"], tiered["worker_model"]
    task = (question + (_filter_note(filters, lang) if filters else "")
            + _reference_note(turn.references, lang, own)
            + _subagents_note(turn.subagents, lang))
    carried = _with_own(filters, own, turn.user)
    messages = [SystemMessage(content=_system(lang, carried.get(access.GROUP))),
                HumanMessage(content=task)]
    round_no = 0
    initial = {"messages": messages,
               "sources": sources.new(), "memory": [], "round": round_no,
               "trace": [], "pending": None, "finalize": False,
               "lang": lang, "model": model, "think": think,
               "filters": carried,
               "run_id": turn.run_id,
               "config_id": turn.config_id, "as_if": turn.as_if or None,
               "comparison": turn.comparison,
               "user": _audit_user(turn.user),
               "tier": tier, "worker_model": worker_model}
    config = {"configurable": {"thread_id": tid},
              "recursion_limit": MAX_STEPS * 4 + 10}
    yield from _stream(config, initial, lang, tid, model)


def _tiered(subagents: bool, model: str) -> dict:
    """The tier of a new turn and its workers' model: the swarm tier with
    subagents on (the worker model woken in passing), manual otherwise."""
    from backend.services.agentgraph.subagents import worker_model_for

    if not subagents:
        return {"tier": TIER_MANUAL, "worker_model": None}
    worker_model = worker_model_for(model)
    _prewarm_worker(worker_model, model)
    return {"tier": TIER_SWARM, "worker_model": worker_model}


def _subagents_note(subagents: bool, lang: str) -> str:
    """What the lead is told under a question asked with subagents on: that
    it may delegate and decides itself whether it pays off. Nothing with
    them off — the tool is not offered then."""
    return S("swarm.offered", lang) if subagents else ""


def _chat_files(references: list[str] | None, user: dict | None) -> list[int]:
    """The uploads these references name that belong to this person — the
    files the conversation may see although they are not holdings."""
    if not references or not user:
        return []
    from backend.data import connect
    from backend.services.corpus import uploads

    conn = connect()
    try:
        return uploads.chat_files(conn, references, user)
    finally:
        conn.close()


def _with_own(filters: dict | None, ids, user: dict | None) -> dict:
    """The turn's filters with the files put into this chat, and with the
    projects its person may read (`access.VISIBLE`, 2026-10-14) — carried in
    the state, so a swarm worker on a thread of its own reads as its person
    too. Recomputed at every turn from the asker: a membership given or taken
    since the thread began counts from the next question on."""
    from backend.services.corpus import uploads

    out = uploads.with_chat_files(access.strip_trusted(filters), ids) or {}
    return {**out, access.VISIBLE: access.carried_for(user),
            access.GROUP: access.group_carried_for(user)}


def _own_of(filters: dict | None) -> list[int]:
    return [int(i) for i in (filters or {}).get(search_shared.CHAT_FILES) or ()]


def resume_turn_events(thread_id: str, answer: str,
                       references: list[str] | None = None,
                       finalize: bool = False,
                       steer: bool = False,
                       user: dict | None = None,
                       subagents: bool = False):
    """Continue an existing thread with the user's answer/steering. Restores the
    thread from the checkpointer (fresh process is fine). The existence check runs
    EAGERLY (this is a plain function returning the generator), so an unknown
    thread raises KeyError before the first event — the route turns that into a
    clean 404, matching the classic engine's continuation contract.

    finalize=True is the live "answer now" button: no new user message is added —
    the agent is nudged to answer from what it already gathered on this thread.

    steer=True is the live course correction, the other half of the same idea:
    `answer` reaches the RUNNING research as an interjection and it works on.
    Neither of the two things the thread could do before is what is wanted here —
    finalize ends the turn, a follow-up starts a new one and resets the round
    count. Steering is why the round caps could stop being research budgets
    (2026-08-12): the person watching can correct the course instead of only
    being able to stop it.

    `user` is the person sending this continuation; None (the CLI) leaves
    the thread's own.

    `subagents` is the composer's switch for a follow-up or an answer to the
    agent's question: on, that turn runs in the swarm tier. A course
    correction and "answer now" stay in the tier the turn runs in."""
    graph = get_graph()
    config = {"configurable": {"thread_id": thread_id},
              "recursion_limit": MAX_STEPS * 4 + 10}
    snap = graph.get_state(config)
    if not snap.values:
        raise KeyError(thread_id)
    v = snap.values
    return tracing.traced_events(
        "agent_resume", tracing.AGENT,
        _resume_stream(config, thread_id, v, answer, references, finalize,
                       steer, user, harvest=_tools_harvest(snap),
                       subagents=bool(subagents)),
        inputs={"thread_id": thread_id, "answer": answer,
                "references": references, "finalize": finalize, "steer": steer,
                "round": v.get("round"), "filters": v.get("filters"),
                "subagents": bool(subagents)},
        outputs_fn=_turn_outputs,
        tags={"mode": "agent", "engine": "langgraph",
              "lang": v.get("lang", DEFAULT_LANG),
              "model": v.get("model", AGENT_MODEL),
              "kind": "finalize" if finalize else "steer" if steer else "resume"})


def _settle(config: dict, thread_id: str, v: dict, harvest: dict | None = None,
            replay: bool = True):
    """End what is still running on this thread before a continuation runs.

    A continuation that arrives while its thread still runs is the normal case
    for "answer now" and for a course correction: the client aborts the stream
    and asks again at once, and the backend may not even have noticed the
    abort. So every live run of the thread is abandoned here (its nodes stop,
    a swarm finishes after the current step of each worker) and waited for,
    bounded by SWARM_FINISH_WAIT_S, with keepalives down the new stream.

    A generator RETURNING (state, harvest): the thread's state as it is now,
    and what the abandoned run's tools node produced and could not commit —
    LangGraph keeps a closed run's finished node as pending writes, and a new
    input discards them. That is how "answer now" during a swarm answers from
    the swarm's partial results instead of from nothing: they are carried
    into the continuation's input. The swarm's terminal rows are replayed,
    because the stream that would have shown them is gone.

    Replayed only with `replay` — a continuation the page shows in the SAME
    message as the swarm ("answer now", a course correction). A new question
    or the answer to the agent's own question opens a message of its own,
    and a swarm replayed there is a phantom panel of stopped workers under
    it. The record is taken either way, so no later turn replays it — but
    by a replaying continuation only once it HAS replayed it: one the page
    aborts while it waits here (a second correction typed meanwhile) leaves
    the record to the continuation that replaces it.

    `harvest` is what the caller already found pending on the thread (see
    `_tools_harvest`): when the abandoned run ended before this continuation
    arrived, nothing is running any more, and that is the only place its
    result is left."""
    runs = swarm_control.abandon_thread(thread_id, "continuation")
    if replay:
        swarm = swarm_control.peek_abandoned_swarm(thread_id)
    else:
        swarm_control.take_abandoned_swarm(thread_id)
        swarm = None
    if swarm is not None and not swarm.done:
        yield {"type": "phase", "node": "swarm", "status": "finishing",
               "round": swarm.round}
    if not runs:
        if swarm is not None:
            yield from swarm.replay()
            swarm_control.take_abandoned_swarm(thread_id, swarm)
        return v, harvest
    started = time.time()
    deadline = started + C.SWARM_FINISH_WAIT_S
    for run in runs:
        # The stream it belonged to may never be closed by the server (see
        # swarm_control.close_when_idle), so the run is closed from here.
        swarm_control.close_when_idle(run)
        while not run.ended.is_set():
            left = deadline - time.time()
            if left <= 0:
                _log.warning("thread %s: the abandoned run did not end within"
                             " %.0f s — continuing without it", thread_id,
                             C.SWARM_FINISH_WAIT_S)
                break
            if run.ended.wait(min(5.0, left)):
                break
            yield {"type": "keepalive", "node": "swarm",
                   "waited_s": int(time.time() - started)}
    if swarm is not None:
        yield from swarm.replay()
        swarm_control.take_abandoned_swarm(thread_id, swarm)
    snap = get_graph().get_state(config)
    fresh = snap.values or v
    harvest = _tools_harvest(snap)
    _log.info("thread %s: %d abandoned run(s) settled in %.1f s%s", thread_id,
              len(runs), time.time() - started,
              " — the tools node's result is carried over" if harvest else "")
    return fresh, harvest


def _undelivered_interjections(thread_id: str, v: dict, own: str | None,
                               keep: bool) -> list[tuple[str, str]]:
    """The course corrections held for this thread (oldest first, this
    continuation's own left out) that its state does not show — their
    continuations were aborted before the graph took their text. Called
    after `_settle`, so a run that did take one has committed it by then.
    What the state shows is forgotten; with `keep` false (a new question, an
    answer to the agent's question) everything held is: a correction belongs
    to the research it was typed into, and that one has ended."""
    delivered = {entry.get("id") for entry in (v.get("trace") or [])
                 if isinstance(entry, dict) and entry.get("kind") == "steer"
                 and entry.get("id")}
    held = [(ident, text)
            for ident, text in swarm_control.held_interjections(thread_id)
            if ident != own]
    if not keep:
        swarm_control.forget_interjections(thread_id)
        return []
    swarm_control.forget_interjections(
        thread_id, [ident for ident, _ in held if ident in delivered])
    undelivered = [(ident, text) for ident, text in held
                   if ident not in delivered]
    if undelivered:
        _log.info("thread %s: %d course correction(s) of an aborted"
                  " continuation go along", thread_id, len(undelivered))
    return undelivered


def _tools_harvest(snap) -> dict | None:
    """What a tools node finished and its run never committed: LangGraph
    keeps a finished node of a closed run as pending writes of the last
    checkpoint (`StateSnapshot.tasks[].result`), and discards them on the
    next input. Only an abandoned run (or a process that died mid-run)
    leaves one."""
    for task in getattr(snap, "tasks", None) or ():
        result = getattr(task, "result", None)
        if (getattr(task, "name", None) == "tools" and isinstance(result, dict)
                and result.get("messages")):
            return result
    return None


def _open_calls(messages: list) -> list[dict]:
    """The tool calls of the last round that have no result yet."""
    from langchain_core.messages import AIMessage, ToolMessage
    answered: set = set()
    for m in reversed(messages or []):
        if isinstance(m, ToolMessage):
            answered.add(getattr(m, "tool_call_id", None))
            continue
        if isinstance(m, AIMessage) and (getattr(m, "tool_calls", None) or []):
            return [tc for tc in m.tool_calls
                    if (tc.get("id") or tc.get("name")) not in answered]
        return []
    return []


def _stubs(calls: list[dict], text: str) -> list:
    from langchain_core.messages import ToolMessage
    return [ToolMessage(content=text, tool_call_id=tc.get("id") or tc.get("name"),
                        name=tc.get("name")) for tc in calls]


@dataclass
class _Continuation:
    """What every way back into a settled thread shares: where it runs, the
    state it continues, and what an earlier, abandoned run handed over."""
    config: dict
    thread_id: str
    v: dict
    lang: str
    model: str
    turn_user: dict | None
    tiered: dict
    carried: list
    carried_trace: list
    earlier: list


def _thread_state(c: _Continuation, filters, tiered: dict | None = None) -> dict:
    """The persistent channels of the thread, passed through so the graph's
    __start__ cannot reset them."""
    return {"sources": c.v.get("sources") or sources.new(),
            "memory": c.v.get("memory") or [],
            "lang": c.lang, "model": c.model,
            "think": c.v.get("think"), "filters": filters,
            "run_id": c.v.get("run_id"),
            "as_if": c.v.get("as_if"),
            "config_id": c.v.get("config_id"),
            "user": c.turn_user, **(c.tiered if tiered is None else tiered)}


def _resume_stream(config: dict, thread_id: str, v: dict, answer: str,
                   references: list[str] | None, finalize: bool = False,
                   steer: bool = False,
                   user: dict | None = None,
                   harvest: dict | None = None,
                   subagents: bool = False):
    # Whatever still runs on this thread ends first (see _settle); what its
    # tools node finished is carried over. How an abandoned swarm ended is
    # shown only where the page continues the same message.
    steering = bool(steer and (answer or "").strip())
    live = steering or bool(finalize)
    # A course correction is held from here until the thread shows it: the
    # wait in _settle can be minutes, and a page that aborts this
    # continuation meanwhile must not lose it (swarm_control.hold_interjection).
    own = (swarm_control.hold_interjection(thread_id, answer.strip())
           if steering else None)
    v, harvest = yield from _settle(config, thread_id, v, harvest,
                                    replay=live)
    # Corrections of continuations that were aborted before their text
    # reached the thread go along with this one — into the same research.
    earlier = _undelivered_interjections(thread_id, v, own, keep=live)
    # lang/model/think/filters are persisted IN the thread state.
    lang = v.get("lang", DEFAULT_LANG)
    model = v.get("model", AGENT_MODEL)
    # ... the person is NOT: it is whoever sends this continuation, on every way
    # back into the thread — a follow-up, a steer, an answer to the agent's
    # question. Nobody named (the CLI) leaves the thread's own.
    turn_user = _audit_user(user) or v.get("user")
    model = yield from _wake(model, lang)
    # The state is IN the thread — a follow-up retrieves against the corpus the
    # chat was opened on, so that is the corpus whose services get woken.
    _prewarm_state(v.get("run_id"), v.get("config_id"))
    # The tier travels with the turn — a course correction and "answer now"
    # stay in the tier the turn runs in; a follow-up and an answer to the
    # agent's own question take the composer's switch — see
    # _resume_follow_up.
    c = _Continuation(
        config=config, thread_id=thread_id, v=v, lang=lang, model=model,
        turn_user=turn_user,
        tiered={"tier": v.get("tier"), "worker_model": v.get("worker_model")},
        carried=list((harvest or {}).get("messages") or []),
        carried_trace=list((harvest or {}).get("trace") or []),
        earlier=earlier)
    if steering:
        yield from _resume_steering(c, own, answer)
    elif finalize:
        yield from _resume_finalizing(c)
    else:
        yield from _resume_follow_up(c, answer, references, user, subagents)


def _resume_steering(c: _Continuation, own: str | None, answer: str):
    """A course correction into the running turn."""
    from langchain_core.messages import HumanMessage
    # The stream was aborted to get here, so the last round may have asked
    # for tools that never ran —
    # they are closed with a stub first, or the transcript is invalid
    # (an assistant tool call with no result, same case as finalize).
    msgs: list = list(c.carried)
    msgs += _stubs(_open_calls(c.v.get("messages") or []),
                   S("steer.aborted_tool", c.lang))
    said = c.earlier + [(own, answer.strip())]
    msgs.append(HumanMessage(content=S(
        "steer.note", c.lang, text="\n".join(text for _, text in said))))
    # The round count is KEPT: this is the same piece of research, redirected.
    # Resetting it would hand a turn that has already run fifteen rounds a
    # fresh twenty, which is exactly the runaway the cap exists for.
    yield from _stream(c.config, {"messages": msgs, "pending": None,
                                  "finalize": False,
                                  "trace": c.carried_trace
                                  + [{"kind": "steer", "text": text,
                                      "id": ident} for ident, text in said],
                                  "round": c.v.get("round", 0),
                                  **_thread_state(c, c.v.get("filters"))},
                       c.lang, c.thread_id, c.model)
    # Delivered and run through: nothing left to hold. (Aborted, this
    # line is never reached, and the next continuation reads the trace.)
    swarm_control.forget_interjections(c.thread_id,
                                       [ident for ident, _ in said])


def _resume_finalizing(c: _Continuation):
    """The "answer now" button: steer the existing transcript to a final
    answer."""
    from langchain_core.messages import HumanMessage
    # Keep the round count (agent_node's finalize flag forces the no-tools
    # answer) and add no user turn. What an abandoned swarm handed over comes along —
    # with a stub for any call it did not reach.
    msgs: list = []
    steers: list = []
    if c.carried or c.earlier:
        msgs += c.carried + _stubs(_open_calls(c.v.get("messages") or []),
                                   S("finalize.aborted_tool", c.lang))
    if c.earlier:
        # A correction typed just before "answer now" whose continuation
        # never reached the thread: the answer follows it too.
        msgs.append(HumanMessage(content=S(
            "steer.note", c.lang,
            text="\n".join(text for _, text in c.earlier))))
        steers = [{"kind": "steer", "text": text, "id": ident}
                  for ident, text in c.earlier]
    graph_input = {"messages": msgs, "pending": None,
                   "finalize": True,
                   "trace": c.carried_trace + steers + [{"kind": "finalize"}],
                   "round": c.v.get("round", 0),
                   **_thread_state(c, c.v.get("filters"))}
    yield from _stream(c.config, graph_input, c.lang, c.thread_id, c.model)
    swarm_control.forget_interjections(c.thread_id,
                                       [ident for ident, _ in c.earlier])


def _resume_follow_up(c: _Continuation, answer: str,
                      references: list[str] | None, user: dict | None,
                      subagents: bool):
    """An answer to the agent's own question, or a new turn on the thread."""
    pending = c.v.get("pending") or {}
    ans = (answer or "").strip() or t("agent.no_answer", c.lang)
    # Files put into this chat since the thread began join the ones it has.
    filters = _with_own(
        c.v.get("filters"), _chat_files(references, user or c.v.get("user")),
        user or c.v.get("user"))
    ans += _reference_note(references, c.lang, _own_of(filters))
    msg, round_no, tiered, per_turn = _follow_up_turn(
        c, pending, ans, subagents)
    # Pass the persistent channels through from the checkpoint so the graph's
    # __start__ cannot reset them (a follow-up on an existing thread must NEVER go
    # through run_turn — that re-seeds a fresh initial state; see ARCHITEKTUR-AGENT).
    graph_input = {"messages": c.carried + [msg],
                   "pending": None,
                   "finalize": False,
                   "trace": c.carried_trace
                   + [{"kind": "user", "text": ans[:THOUGHT_CHARS]}],
                   "round": round_no,
                   **_thread_state(c, filters, tiered), **per_turn}
    yield from _stream(c.config, graph_input, c.lang, c.thread_id, c.model)


def _follow_up_turn(c: _Continuation, pending: dict, ans: str,
                    subagents: bool) -> tuple:
    """The message a follow-up adds, its round count, its tier and the
    counters it starts again."""
    from langchain_core.messages import HumanMessage, ToolMessage
    # The composer's switch, for this turn: a follow-up without it is no
    # swarm, whatever the turn before it was (2026-10-14), and one with it
    # is, whatever the turn before it was (2026-11-29).
    tiered = _tiered(subagents, c.model)
    #: What a turn counts for itself and a new turn starts again: the repair
    #: of a checked answer, the ledger's dry rounds, the rounds of nothing
    #: but repeats. Carried over from the turn before, a follow-up's
    #: unsupported claims went unrepaired because the first answer of the
    #: thread had spent the one repair (live, 2026-10-15).
    per_turn: dict = {}
    if pending.get("kind") == "ask_user":
        # Answering the agent's own clarifying question continues the SAME turn —
        # keep the round count.
        msg = ToolMessage(content=t("agent.user_answer", c.lang, answer=ans)
                          + _subagents_note(subagents, c.lang),
                          tool_call_id=pending["tool_call_id"], name="ask_user")
        return msg, c.v.get("round", 0), tiered, per_turn
    # A fresh user follow-up is a NEW turn — reset the round budget so it gets
    # its own full allowance of tool-calling rounds before finalizing.
    msg = HumanMessage(content=ans + _subagents_note(subagents, c.lang))
    per_turn = {"verify_repairs": 0, "dry_rounds": 0, "stalled": 0}
    return msg, 0, tiered, per_turn


def resume_from_chat_events(chat: dict, answer: str, model: str | None = None,
                            think: bool | None = None,
                            references: list[str] | None = None,
                            config_id: int | None = None,
                            user: dict | None = None,
                            run_id: int | None = None,
                            subagents: bool = False,
                            as_if: dict | None = None,
                            comparison: bool = False):
    """Traced entry point of the chat continuation — see _resume_from_chat_events
    for the rebuild. Returns the wrapper, not a generator of its own (same reason
    as run_turn_events). `subagents` and `comparison` as in run_turn_events."""
    meta = chat.get("meta") or {}
    turn = _Turn(model=model, think=think, references=references,
                 config_id=config_id, user=user, run_id=run_id,
                 subagents=bool(subagents),
                 as_if=as_if, comparison=bool(comparison))
    return tracing.traced_events(
        "agent_resume_chat", tracing.AGENT,
        _resume_from_chat_events(chat, answer, turn),
        inputs={"chat_id": chat.get("id"), "answer": answer,
                "references": references,
                "messages": len(chat.get("messages") or []),
                "subagents": bool(subagents)},
        outputs_fn=_turn_outputs,
        tags={"mode": "agent", "engine": "langgraph",
              "lang": normalize(meta.get("lang")),
              "model": model or meta.get("model") or AGENT_MODEL,
              "kind": "resume_chat"})


def _fold_history(messages: list, model: str, lang: str,
                  group: int | None = None, comparison: bool = False):
    """A stored chat's older turns, folded into a Stand before the model
    reads them (2026-09-26). Yields the `compact` events the page shows
    before the first round; returns `(messages, fold, folded)` — the
    transcript to start from, the fold the thread's folder continues and
    how many messages it stands for (None and 0 where nothing was folded).

    The rebuilt transcript used to be replayed whole: thirty stored turns
    walked into the window unbraked, with not a tool result in them to
    stub. Over CHAT_REBUILD_STAND_RATIO of the window the turns before the
    last CHAT_REBUILD_KEEP_TURNS messages (two pairs) are folded by the
    Stand's own folder (`stand.fold_once`), one fold per stored answer
    with the question that followed it, synchronously — the page is told
    after every fold, and the person waits seconds for a transcript the
    model can read instead of minutes for one it cannot. The system
    message and the original question stay in front of the block, as the
    compaction leaves them. The stored citations keep their numbers: the
    registry was restored under them, the folds keep only numbers the
    folded turns hold, so `[Quelle N]` in the Stand opens the page the
    stored answer cited. A fold the small model would not write — or no
    small model at all — keeps the replay: a continuation is never lost
    to its summary, and the log says so."""
    from backend.services.agentgraph import stand as ST

    window = context_window(model)
    used = _measure(model, messages, None)["tokens"]
    limit = int(window * C.CHAT_REBUILD_STAND_RATIO)
    if used <= limit:
        return messages, None, 0
    keep = max(0, int(C.CHAT_REBUILD_KEEP_TURNS))
    head, body = messages[:2], messages[2:]
    older = body[:-keep] if keep else body
    recent = body[-keep:] if keep else []
    segs = ST.segments(older)
    if not segs:
        return messages, None, 0
    small = ST.stand_model()
    if small is None:
        _log.info("chat rebuild: %d tokens of history over %d, and no model to"
                  " fold them — the history is replayed", used, limit)
        return messages, None, 0
    folded = yield from _fold_segments(segs, head, recent, model, lang, small,
                                       (group, comparison), used)
    if folded is None:
        return messages, None, 0
    block, fold, folded_count, after = folded
    _log.info("chat rebuild: %d stored turns folded into a Stand by %s in %d ms"
              " (%d -> %d tokens), the last %d messages verbatim", len(segs),
              small, fold.ms, used, after, len(recent))
    return head + [block] + recent, fold, folded_count


def _fold_segments(segs: list, head: list, recent: list, model: str,
                   lang: str, small: str, whom: tuple, used: int):
    """Fold the stored segments one after the other, telling the page after
    every fold. Returns `(block, fold, folded_count, after_tokens)`, or None
    where the small model would not write a fold. `whom` is the turn's
    `(group, comparison)`: a comparison's folds are the comparison's."""
    from langchain_core.messages import HumanMessage

    from backend.services.agentgraph import stand as ST

    previous = None
    block = None
    folded_ms = folded_count = after = 0
    group, comparison = whom
    for i, seg in enumerate(segs):
        # Only the call in the scope: the generator yields below.
        with _rebuild_spending(group, comparison):
            fold = ST.fold_once(previous, seg.messages, seg.ai_id, lang,
                                small, calls_before=i, group=group)
        if fold is None:
            _log.warning("chat rebuild: %s did not fold turn %d of %d — the"
                         " history is replayed", small, i + 1, len(segs))
            return None
        previous = fold
        folded_ms += fold.ms
        folded_count += len(seg.messages)
        block = HumanMessage(
            content=S("stand.block", lang, rounds=fold.rounds, model=fold.model,
                      s=f"{folded_ms / 1000:.1f}", text=fold.text),
            id="hist-stand", name=ST.BLOCK_NAME)
        rest = [m for later in segs[i + 1:] for m in later.messages]
        after = _measure(model, head + [block] + rest + recent, None)["tokens"]
        yield {"type": "phase", "node": "compact", "round": 0, "status": "done",
               "count": folded_count, "kind": "stand", "model": fold.model,
               "ms": folded_ms, "before_tokens": used, "after_tokens": after,
               "through_round": fold.rounds, "text": fold.text[:THOUGHT_CHARS]}
    fold = ST.Fold(text=previous.text, through=block.id, rounds=previous.rounds,
                   model=previous.model, ms=folded_ms,
                   folded_tokens=previous.folded_tokens)
    return block, fold, folded_count, after


def _rebuild_spending(group: int | None, comparison: bool):
    """The usage scope of a fold while a stored chat is rebuilt: a
    comparison column's is the comparison's, a chat's the Stand's own."""
    from contextlib import nullcontext

    from backend.data.usage import record
    if not comparison:
        return nullcontext()
    return record.spending(record.COMPARISON, group, detail=record.RESEARCH)


def _rebuilt_transcript(chat: dict, lang: str, group: int | None) -> tuple:
    """The stored chat as system + alternating user/agent messages, and the
    source registry restored from the stored citations."""
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
    messages = [SystemMessage(content=_system(lang, group))]
    reg = sources.new()
    # Every rebuilt message carries an id (`hist-<n>`): the folds below and
    # the compaction later address the rounds by the id of the message that
    # opened them.
    for i, m in enumerate(chat.get("messages", [])):
        content = (m.get("content") or "").strip()
        if m.get("role") == "user":
            if content:
                messages.append(HumanMessage(content=content, id=f"hist-{i}"))
        else:
            if content:
                messages.append(AIMessage(content=content, id=f"hist-{i}"))
            for s in (m.get("sources") or []):
                sources.restore(reg, s)
    return messages, reg


def _resume_from_chat_events(chat: dict, answer: str,
                             turn: _Turn | None = None):
    """Continue a persisted chat on a FRESH thread, seeded from the stored
    transcript (like the classic resume_session): system + alternating
    user/agent messages, the source registry restored from the stored citations,
    then the user's answer as the next turn. The stored chat holds the answer
    transcript, not the graph state, so no original checkpoint is reused — the
    model continues from the transcript and searches anew if needed. From here on
    the returned thread_id is live (subsequent turns go through resume_turn).
    It is a swarm only with subagents on (`turn.subagents`)."""
    from langchain_core.messages import HumanMessage
    turn = turn or _Turn()
    meta = chat.get("meta") or {}
    lang = normalize(meta.get("lang"))
    model = turn.model or meta.get("model") or AGENT_MODEL
    # What was put into the chat over its whole history, by the references
    # its messages carry — the files it sees although they are not holdings.
    own = _chat_files([r for m in chat.get("messages", [])
                       for r in (m.get("references") or [])]
                      + list(turn.references or []), turn.user)
    filters = _with_own(
        {k: v for k, v in (meta.get("filters") or {}).items()
         if k != search_shared.CHAT_FILES}, own, turn.user)
    tid = uuid.uuid4().hex[:16]
    group = filters.get(access.GROUP)
    messages, reg = _rebuilt_transcript(chat, lang, group)
    # The older turns as a Stand, where the history would crowd the window.
    messages, history, folded = yield from _fold_history(
        messages, model, lang, group, turn.comparison)
    ans = (answer or "").strip() or t("agent.no_answer", lang)
    ans += _reference_note(turn.references, lang, own)
    messages.append(HumanMessage(content=ans
                                 + _subagents_note(turn.subagents, lang)))
    round_no = 0
    initial = _reopened_state(turn, meta, messages, reg, round_no,
                              _reopened_trace(history, folded, ans), history)
    config = {"configurable": {"thread_id": tid},
              "recursion_limit": MAX_STEPS * 4 + 10}
    model = yield from _wake(model, lang)
    initial.update(lang=lang, model=model, filters=filters,
                   **_tiered(turn.subagents, model))
    _prewarm_state(initial["run_id"], initial["config_id"])
    yield from _stream(config, initial, lang, tid, model)


def _reopened_trace(history, folded: int, ans: str) -> list:
    """The trace a reopened chat starts with: its fold, then the question."""
    trace: list = []
    if history is not None:
        trace.append({"kind": "compact", "round": 0, "mode": "stand",
                      "count": folded, "model": history.model, "ms": history.ms,
                      "through_round": history.rounds,
                      "text": history.text[:THOUGHT_CHARS]})
    trace.append({"kind": "user", "text": ans[:THOUGHT_CHARS]})
    return trace


def _reopened_state(turn: _Turn, meta: dict, messages: list, reg: dict,
                    round_no: int, trace: list, history) -> dict:
    """The initial state of the fresh thread a stored chat continues on."""
    return {"messages": messages, "sources": reg, "memory": [],
            "round": round_no,
            "trace": trace,
            "pending": None, "finalize": False,
            # The Stand the folds ended in: the thread's folder continues it.
            "stand": ({"folds": [history.as_dict()]} if history is not None
                      else None),
            "think": AGENT_THINK if turn.think is None else bool(turn.think),
            # The chat remembers the state it ran on, so continuing it later
            # asks the same corpus rather than whatever is adopted today.
            "run_id": turn.run_id or meta.get("run_id"),
            "config_id": turn.config_id or meta.get("config_id"),
            # ... and how it read that state: a comparison column limited
            # to some analysis levels stays limited when it is continued.
            "as_if": turn.as_if or meta.get("as_if") or None,
            "comparison": turn.comparison,
            "user": _audit_user(turn.user)}


def _consume(events) -> dict:
    result = None
    for ev in events:
        if ev.get("type") == "result":
            result = {k: v for k, v in ev.items() if k != "type"}
    assert result is not None
    return result


def run_turn(question: str, **kw) -> dict:
    return _consume(run_turn_events(question, **kw))


def resume_turn(thread_id: str, answer: str, **kw) -> dict:
    return _consume(resume_turn_events(thread_id, answer, **kw))


def resume_from_chat(chat: dict, answer: str, **kw) -> dict:
    return _consume(resume_from_chat_events(chat, answer, **kw))


def main() -> None:
    import argparse
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(
        description="LangGraph agent (local) over the report index")
    ap.add_argument("question")
    ap.add_argument("--thread", default=None, help="thread id (default: new)")
    ap.add_argument("--model", default=None)
    ap.add_argument("--think", action="store_true")
    ap.add_argument("--lang", default="de")
    args = ap.parse_args()

    # A question on an EXISTING thread is a continuation (resume, keeps state);
    # a new/unknown thread starts a fresh research turn.
    existing = False
    if args.thread:
        snap = get_graph().get_state({"configurable": {"thread_id": args.thread}})
        existing = bool(snap.values)
    if existing:
        result = resume_turn(args.thread, args.question)
    else:
        result = run_turn(args.question, thread_id=args.thread, model=args.model,
                          think=args.think or None, lang=args.lang)
    print(f"[{result['provider']}/{result['model']}] thread={result['thread_id']}\n")
    while result.get("status") == "followup":
        print(f"Follow-up question: {result['question']}")
        for i, o in enumerate(result.get("options") or [], 1):
            print(f"  {i}) {o}")
        answer = input("Answer> ").strip()
        opts = result.get("options") or []
        if answer.isdigit() and 1 <= int(answer) <= len(opts):
            answer = opts[int(answer) - 1]
        result = resume_turn(result["thread_id"], answer)
    print(_last_answer_str(result))
    if result.get("memory"):
        print("\nWorking memory:")
        for m in result["memory"]:
            print(f"  - {m}")
    for s in result.get("sources", []):
        loc = f" {s['place']}" if s.get("place") else ""
        print(f"  [Quelle {s['no']}] {s['file']}{loc}")
    # Short-lived process: drain the async trace export before exiting, or the
    # exporter dies with half-transferred traces.
    tracing.flush()


def _last_answer_str(result: dict) -> str:
    return "\n" + re.sub(r"\n{3,}", "\n\n", result.get("answer") or "") + "\n"


if __name__ == "__main__":
    main()
