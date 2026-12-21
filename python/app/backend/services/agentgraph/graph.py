r"""Main agent graph: agent <-> tools loop, DB checkpointing.

    START -> compact -> agent --(tool_calls?)--> tools --(route)--> compact
                         |                                      \-> END  (ask_user pending)
                         \--(no tool_calls)--> verify --> END (or a repair round)

When the runaway guard (MAX_STEPS) is reached — or the user pressed "answer
now" (state flag `finalize`) — the next agent round runs in FINALIZE mode: the
LLM is called WITHOUT tools and WITHOUT reasoning (think off) and nudged to
answer from the evidence gathered so far, so the turn ends with a real answer
right away instead of pausing to ask the user or spending another thinking
budget. There is no more budget pause.

State lives in the checkpointer (SQLite dev / Postgres deploy) keyed by thread_id,
so a turn is resumable in a fresh process — this replaces the classic engine's
in-memory session dict AND resume_session/_replay_tool. Per-turn config (lang,
model, think, filters) rides in RunnableConfig.configurable, not in the persisted
state. The tools node is single-threaded and authoritative for the source
registry and working memory (subagents fan out INSIDE run_delegate and merge back
before the node returns), so plain overwrite semantics are correct.
"""
from __future__ import annotations

import json
import logging
import operator
import os
import re
import threading
import time
from typing import Annotated, Any, Optional, TypedDict

from mpa_corpus import repetition

from backend import tracing
from backend.i18n import DEFAULT as DEFAULT_LANG, t
from backend.services.agentgraph import config as C
from backend.services.agentgraph import (ledger, progress, sources, stand,
                                         swarm_control, verify)
from backend.services.agentgraph.config import (AGENT_MODEL, CHARS_PER_TOKEN,
                                                 NUM_PREDICT, NUM_PREDICT_THINK,
                                                 CONTEXT_FULL_RATIO,
                                                 COMPACT_KEEP_ROUNDS,
                                                 COMPACT_TARGET_RATIO,
                                                 COMPACT_TRIGGER_RATIO,
                                                 DELEGATE_RESULT_MIN_TOKENS,
                                                 DELEGATE_RESULT_SHARE,
                                                 MAX_STEPS,
                                                 OLLAMA_NUM_CTX,
                                                 ROUND_PREDICT_MIN, S,
                                                 THOUGHT_CHARS,
                                                 TIER_MANUAL, TIER_SWARM,
                                                 TRACE_CHARS, CHECKPOINT_SQLITE,
                                                 WINDOW_CHARS_PER_TOKEN,
                                                 WINDOW_MARGIN_TOKENS)
from backend.services.agentgraph.model import make_llm
from backend.services.agentgraph.subagents import (cut_at_word, fanout_profile,
                                                    run_delegate)
from backend.services.llm import (DEFAULT_REQUEST_CLASS, DegenerateWatch,
                                  cache_salt, compat_service, context_window,
                                  count_tokens, current_request_class,
                                  note_degenerate, note_degenerate_outcome,
                                  request_class, strip_degenerate,
                                  tokenize_takes_tools)
from backend.services.agentgraph.tools import (dispatch_readonly,
                                                take_retrieval_meta, tools_for)

_log = logging.getLogger(__name__)

#: Consecutive rounds of nothing but repeated tool calls before the turn is
#: made to answer with what it has. Two, not one: asking the same thing a
#: second time is something a model does for an ordinary reason — it lost
#: track of an answer in a long context — and one round is not evidence of a
#: loop. Three would be two wasted rounds.
STALLED_ROUNDS = int(os.environ.get("MPA_AGENT_STALLED_ROUNDS", "2"))

# A nominally successful model response can still carry this exact transport
# placeholder as its whole answer.  It is not an answer and must never enter a
# checkpoint as one.  Keep the spellings deliberately narrow: bracketed prose
# in a real answer remains valid content.
_UPSTREAM_FAILURE_MARKERS = frozenset({
    "[verbindungsfehler]",
    "[connection error]",
})


#: How long the model's words of a round are held before they count as the
#: answer (2026-11-06, "An answer is shown only once it is one").
#: The words streamed as the answer from their first token, and a round that
#: then called a tool took them back again: on the page an answer appeared,
#: vanished, and its text turned up inside the folded reasoning. A comment
#: beside a tool call is a sentence or two ("Ich sehe mir zuerst die Berichte
#: zu X an"); past this many characters, or at its first citation, what the
#: model writes is the answer. A round that ends earlier says which it was:
#: with a tool call it was a comment, without one the answer.
ANSWER_CLAIM_CHARS = 280
_CITATION_OPENERS = ("[quelle", "[source")


def _reads_as_answer(text: str) -> bool:
    """Whether a round's words, as far as they have come, are the answer."""
    body = text.strip()
    if len(body) >= ANSWER_CLAIM_CHARS:
        return True
    folded = body.casefold()
    return any(opener in folded for opener in _CITATION_OPENERS)


def _group(state) -> int | None:
    """The group a turn reads in (`access.GROUP` in its filters): whose
    prompts its side calls send (`research_prompts`)."""
    from backend.data import access
    return (state.get("filters") or {}).get(access.GROUP)


class State(TypedDict):
    messages: Annotated[list, "add_messages"]   # real reducer wired in get_graph
    sources: dict
    memory: list
    round: int
    trace: Annotated[list, operator.add]
    pending: Optional[dict]
    # turn config carried in state (set once in the initial input, persisted with
    # the thread so a resume remembers language/model/frame). Kept out of
    # RunnableConfig on purpose — LangGraph's config injection proved brittle
    # under `from __future__ import annotations`.
    lang: str
    model: Optional[str]
    think: bool
    filters: Optional[dict]
    # Data state of this turn (pipeline_runs.id): the completed run whose pinned
    # step keys decide which figures, which vectors and which retrieval mode the
    # tools see. None = the adopted state.
    run_id: Optional[int]
    # The same choice as a PIPELINE (its head), which is how a comparison
    # column of the lab names its arm until the eval ledger learns runs. Only
    # applies without a run_id.
    config_id: Optional[int]
    # That state read AS IF its holdings had been analysed for less
    # (`configs.seen_as_if`, {"aspects": [...]}) — a comparison column limited
    # to some analysis levels. None = as computed.
    as_if: Optional[dict]
    # A column of the direct comparison (set when its thread starts): what
    # the turn spends counts as the comparison's (`backend.data.usage`).
    comparison: Optional[bool]
    # Who is running this turn, as {"id", "name"} — carried in state because
    # the tools that need a person (whose chat files a turn sees, whom a
    # requested computation is kept under) run deep inside a node, long after
    # the request that started it. None for a turn nobody signed in to.
    user: Optional[dict]
    # Set to force a final answer on the next agent round (LLM without tools):
    # true once the round budget is spent, or when the user pressed "answer now".
    finalize: Optional[bool]
    # Consecutive rounds in which EVERY tool call had already been made, with
    # the same arguments, earlier in this turn. A repetition loop one level up
    # from the decoder's: the model asks, gets an observation it has already
    # seen, and the identical context makes the identical call the likeliest
    # next move. Counted rather than acted on immediately, because asking the
    # same thing twice is a normal thing to do once.
    stalled: Optional[int]
    # What the runner last reported about the transcript: the prompt's token
    # count, and the character count of the messages it stood for. The
    # compaction estimate is anchored on it, so the window is measured rather
    # than guessed from a chars-per-token figure (2026-08-27).
    ctx_calib: Optional[dict]
    # The tier this turn runs in: swarm when the person switched subagents
    # on (only then is `delegate` offered, and the lead decides), manual
    # otherwise (2026-11-29, "The lead agent runs the subagents"). Absent on a
    # thread from before the tiers = manual.
    tier: Optional[str]
    # The model a fan-out's workers run on (MPA_SUBAGENT_MODEL or the lead).
    worker_model: Optional[str]
    # The running Stand of this thread (agentgraph/stand.py, 2026-09-26):
    # the folds the small model wrote, newest last — persisted so a fresh
    # process continues the chain. Written by compact_node.
    stand: Optional[dict]
    # An answer is checked against its pages (2026-10-13, agentgraph/verify.py):
    # the verdicts of the newest pass, how many repair rounds the turn has
    # spent, whether the next agent round is the repair, and whether the
    # newest answer was the one the person asked for with "answer now" (a
    # repair never follows that). Written by verify_node and agent_node.
    verdicts: Optional[list]
    verify_repairs: Optional[int]
    repairing: Optional[bool]
    user_finalized: Optional[bool]
    # The lead's progress ledger (2026-10-13, agentgraph/ledger.py): one entry
    # per round of tool calls, the newest last; how many rounds in a row
    # brought nothing. Written by tools_node.
    ledger: Optional[list]
    dry_rounds: Optional[int]


def _writer():
    """The active stream writer (stream_mode='custom') or a no-op when the graph
    runs blocking. Nodes emit the classic SSE phase events through this, so the
    frontend's live decision tree is fed without any change to its contract."""
    try:
        from langgraph.config import get_stream_writer
        return get_stream_writer()
    except Exception:  # not inside a streaming run -> discard events
        return lambda _ev: None


def _reasoning(obj: Any) -> str:
    """qwen3 reasoning as ChatOllama surfaces it (streamed: additional_kwargs
    'reasoning_content'; some versions use 'thinking'/'reasoning') — and as
    the compat route surfaces it since 2026-09-26 (`model.compat_chat_class`
    copies vLLM's field under the same key; plain ChatOpenAI dropped it)."""
    ak = getattr(obj, "additional_kwargs", None) or {}
    for k in ("reasoning_content", "thinking", "reasoning"):
        if ak.get(k):
            return str(ak[k])
    return ""


def _finish(acc) -> dict:
    """How the round ended and what it cost, by the runner's own record:
    Ollama's final /api/chat fields (done_reason, prompt_eval_count,
    eval_count) as ChatOllama puts them into response_metadata; an
    OpenAI-compatible service says finish_reason and counts in usage_metadata.
    Zeros when a stub or an older client says nothing — then nothing below
    fires, which is the behaviour from before this existed."""
    md = getattr(acc, "response_metadata", None) or {}
    usage = getattr(acc, "usage_metadata", None) or {}
    reason = str(md.get("done_reason") or md.get("finish_reason") or "")
    prompt = int(md.get("prompt_eval_count") or usage.get("input_tokens") or 0)
    output = int(md.get("eval_count") or usage.get("output_tokens") or 0)
    return {"reason": reason, "prompt": prompt, "output": output}


def _join(first, second):
    """Glue a continuation onto a cut answer. NOT `first + second`: both parts
    carry the runner's final record in response_metadata, and merging two
    records with different counts raises in langchain-core. The content adds
    up; reasoning and tool calls are the first part's (a continuation has
    neither); the record is the continuation's — its done_reason is the one
    that says whether the answer is whole now — with the output counted for
    both parts."""
    if second is None:
        return first
    from langchain_core.messages import AIMessageChunk
    record = dict(getattr(second, "response_metadata", {}) or {})
    if "eval_count" in record:
        record["eval_count"] = (int(record.get("eval_count") or 0)
                                + _finish(first)["output"])
    return AIMessageChunk(
        content=(first.content or "") + (second.content or ""),
        additional_kwargs=dict(getattr(first, "additional_kwargs", {}) or {}),
        tool_call_chunks=list(getattr(first, "tool_call_chunks", []) or []),
        response_metadata=record,
        id=getattr(first, "id", None))


def _finalize_prep(state: State, lang: str):
    """Build the message list for a FINALIZE round: satisfy any tool calls left
    dangling by an interrupted round (so the transcript stays valid), then append
    a transient directive nudging the model to answer now. Returns (llm_messages,
    extra_out) — extra_out are the stub tool results to persist; the directive is
    NOT persisted (it only steers this one call)."""
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    msgs = list(state["messages"])
    extra_out: list = []
    last = msgs[-1] if msgs else None
    if isinstance(last, AIMessage) and (getattr(last, "tool_calls", None) or []):
        # "answer now" hit between an agent round and its tools node: close out the
        # pending calls with a stub so the model does not see an open tool request.
        stubs = [ToolMessage(content=S("finalize.aborted_tool", lang),
                             tool_call_id=tc.get("id") or tc.get("name"),
                             name=tc.get("name")) for tc in last.tool_calls]
        msgs += stubs
        extra_out += stubs
    llm_messages = msgs + [HumanMessage(content=S("finalize.instruction", lang))]
    return llm_messages, extra_out


def _broken_tool_call(exc: Exception) -> bool:
    """True for the one model failure that must not cost a whole run: the model
    wrote a tool call whose JSON arguments do not parse (usually cut off), and
    the runner refuses the response instead of returning it — Ollama says
    `llama-server returned invalid tool call arguments for "web_search":
    unexpected end of JSON input`.

    Matched on the message, not on an exception class: it travels up through
    langchain_ollama from the `ollama` package, and importing that package's
    error type here would be a dependency taken on for one string."""
    text = str(exc).lower()
    return "invalid tool call" in text or "tool call arguments" in text


def _context_overflow(exc: Exception) -> bool:
    """True for the one refusal a round can be fitted to: the engine says the
    prompt plus the output budget exceed its window — vLLM's 400 `This
    model's maximum context length is 65536 tokens. However, you requested
    6000 output tokens and your prompt contains at least 59537 input tokens
    …` (live, 2026-09-26, the synthesis round of a swarm of five). Matched on
    the message like `_broken_tool_call`: the class travels from the openai
    package through langchain_openai, and importing it here would be a
    dependency taken on for one string."""
    text = str(exc).lower()
    return ("maximum context length" in text
            or ("context length" in text and "input tokens" in text))


def _overflow_numbers(exc: Exception) -> tuple[int | None, int | None]:
    """The window and the prompt's token count as the refusal states them —
    `maximum context length is N`, `at least N input tokens` (or the
    `value=N` of its parameter line) — None where it does not say."""
    text = str(exc)
    window = re.search(r"maximum context length is (\d+)", text, re.I)
    prompt = (re.search(r"at least (\d+) input tokens", text, re.I)
              or re.search(r"value=(\d+)", text, re.I))
    return ((int(window.group(1)) if window else None),
            (int(prompt.group(1)) if prompt else None))


def _upstream_failure_marker(text: str) -> bool:
    """Whether *text* is a model gateway's successful-looking error marker."""
    return str(text or "").strip().casefold() in _UPSTREAM_FAILURE_MARKERS


def _tier(state: State) -> str:
    """The turn's tier: swarm, or manual for anything else — a thread from
    before the tiers, or one of the tiers the triage chose until 2026-10-14
    (none of them offers `delegate` any more)."""
    return TIER_SWARM if state.get("tier") == TIER_SWARM else TIER_MANUAL


def agent_node(state: State) -> dict:
    """One LLM round, STREAMED: reasoning tokens feed the live 'thought' node,
    content tokens the live 'answer' node (retracted as 'discard' if the round
    turns out to call tools — the content was a comment beside the call). Emits
    the same phase events as the classic engine's _run_events.

    FINALIZE round (budget spent or user pressed "answer now"): the LLM is called
    WITHOUT tools and WITHOUT reasoning (think forced off) and nudged to answer
    from the evidence gathered, so the turn ends with a real answer right away
    instead of looping, pausing, or thinking more.

    An abandoned run (its stream is gone, `swarm_control`) does not start a
    round and hangs up on a round it is in, writing nothing: nobody reads it,
    and the continuation that replaced the stream is waiting for this run to
    end."""
    if swarm_control.abandoned():
        return {}
    try:
        with turn_spending(state):
            return _agent_round(state)
    except _Abandoned:
        return {}


def turn_purpose(state=None) -> str:
    """What a research turn's model calls count as (`backend.data.usage`):
    a column of the direct comparison is the comparison's, an eval worker's
    turn is the eval's, every other one research."""
    from backend.data.usage import record
    from backend.services.llm import current_request_class
    if state is not None and state.get("comparison"):
        return record.COMPARISON
    return (record.EVAL if current_request_class() == "eval"
            else record.RESEARCH)


def turn_spending(state):
    """The usage scope of a node of this turn, in the group it reads in. A
    comparison's lead counts as comparison/research, and whatever its side
    calls name themselves (worker, stand, check, ...) becomes the detail of
    the comparison (`record.spending`)."""
    from backend.data.usage import record
    purpose = turn_purpose(state)
    return record.spending(purpose, _group(state),
                           detail=(record.RESEARCH
                                   if purpose == record.COMPARISON else ""))


def _accounted(node):
    """`node`, its model calls counted for the turn (`turn_spending`) —
    every node, so the check, the compaction and the tools count as the
    turn's too, and so do the threads they start (`record.carried`)."""
    def run(state):
        with turn_spending(state):
            return node(state)
    run.__name__ = node.__name__
    run.__doc__ = node.__doc__
    return run


class _Abandoned(Exception):
    """The run's stream went away mid-round (see agent_node)."""


def _without_degenerate(acc):
    """The accumulated message without its degenerate run (vllm#55766) — in
    the content and in the reasoning. A copy, never an edit of the chunk."""
    from langchain_core.messages import AIMessageChunk
    kwargs = dict(getattr(acc, "additional_kwargs", {}) or {})
    for key in ("reasoning_content", "thinking", "reasoning"):
        if kwargs.get(key):
            kwargs[key] = strip_degenerate(str(kwargs[key]))
    return AIMessageChunk(
        content=strip_degenerate(str(getattr(acc, "content", "") or "")),
        additional_kwargs=kwargs,
        tool_call_chunks=list(getattr(acc, "tool_call_chunks", []) or []),
        response_metadata=dict(getattr(acc, "response_metadata", {}) or {}),
        id=getattr(acc, "id", None))


def _agent_round(state: State) -> dict:
    """The body of agent_node — raises _Abandoned when its run is given up."""
    rnd = _Round(state)
    rnd.open()
    rnd.call()
    rnd.answer_if_empty()
    rnd.continue_if_cut()
    return rnd.close()


class _Speech:
    """The words of one model stream on their way to the page (see
    `_Round.consume`): held back while they could still be a gateway marker
    or a comment beside a tool call."""

    def __init__(self, rnd: "_Round", claimed: bool):
        self.rnd = rnd
        # Hold back only a prefix that could still become an exact gateway
        # marker.  Ordinary answers stream normally as soon as their prefix
        # differs; the marker itself never flashes in the answer node.
        self.pending = ""
        self.marker_prefix = True
        # The words not yet known to be the answer (ANSWER_CLAIM_CHARS). A
        # finalize round has no tools to call: everything it says is the
        # answer from the first token.
        self.held = ""
        self.claimed = claimed
        self.calling = False
        self.settled_thought = False

    def speak(self, text: str) -> None:
        """The model's words: the answer once they read as one, held
        while they might still be a comment beside a tool call."""
        rnd = self.rnd
        if not text:
            return
        if rnd.thought_open and not self.settled_thought:
            # The reasoning is over once the model writes: its row stops
            # spinning now, not when the round ends.
            self.settled_thought = True
            rnd.emit({"type": "phase", "node": "thought", "round": rnd.round_no,
                      "status": "settle"})
        if self.claimed:
            rnd.answer_delta(text)
            return
        self.held += text
        if not self.calling and _reads_as_answer(self.held):
            self.claimed = True
            rnd.answer_delta(self.held)
            self.held = ""

    def take(self, ct: str) -> None:
        """One piece of streamed content."""
        if not self.marker_prefix:
            self.speak(ct)
            return
        self.pending += ct
        folded = self.pending.strip().casefold()
        if any(marker.startswith(folded)
               for marker in _UPSTREAM_FAILURE_MARKERS):
            return
        self.marker_prefix = False
        self.speak(self.pending)
        self.pending = ""

    def close(self, failed: bool, acc) -> None:
        """The end of the stream: what is still held is said or dropped."""
        if self.pending and not failed:
            self.speak(self.pending)
        # A round that ends without a tool call answered, however short;
        # with one, what it held was a comment beside the call, said with the
        # reasoning when the round settles (`said` on the thought).
        if self.held and not failed and not self.calling \
                and not (getattr(acc, "tool_calls", None) if acc is not None else None):
            self.rnd.answer_delta(self.held)


class _Round:
    """One agent round: its model call or calls, their stream onto the page
    and the state update they leave (the body of agent_node)."""

    def __init__(self, state: State):
        self.state = state
        self.emit = _writer()
        self.lang = state.get("lang", DEFAULT_LANG)
        think = bool(state.get("think"))
        self.model = state.get("model") or AGENT_MODEL
        self.tier = _tier(state)
        self.round_no = int(state.get("round", 0)) + 1
        self.user_finalize = bool(state.get("finalize"))
        self.guard = int(state.get("round", 0)) >= MAX_STEPS
        self.finalize = self.user_finalize or self.guard
        if self.guard and not self.user_finalize:
            # MAX_STEPS is a runaway guard: reaching it is rare and worth
            # counting in the comparison lab (2026-11-30).
            _log.warning("agent guard reached: %d rounds without an answer —"
                         " answering from what is there", MAX_STEPS)
        self.extra_out: list = []
        if self.finalize:
            # "Answer now": the user wants an answer immediately from what has been
            # gathered — so reasoning is switched OFF for this round (think=False),
            # no matter the turn's setting. The model writes the answer straight away
            # instead of spending another thinking budget first.
            self.llm_messages, self.extra_out = _finalize_prep(state, self.lang)
            self.round_tools = None
            self.round_think = False
            self.round_predict = NUM_PREDICT
        else:
            self.llm_messages = state["messages"]
            # `delegate` only with subagents switched on (2026-11-29).
            self.round_tools = tools_for(swarm=self.tier == TIER_SWARM)
            self.round_think = think
            self.round_predict = NUM_PREDICT_THINK if think else NUM_PREDICT

        # --- the round fits the window (2026-09-26) --------------------------
        #
        # The output budget goes out as `max_tokens` on a compat engine, and vLLM
        # refuses a request whose prompt plus that budget exceed the window with
        # a 400 instead of answering short — a whole research lost in its
        # synthesis round, live. So the budget is clamped to what the window
        # leaves beside the transcript, never below ROUND_PREDICT_MIN, and the
        # clamp is said out loud in the thought (`cut_notes`, below). The estimate
        # runs short of the truth on German text, which is what layer 3 — the one
        # fitted retry after a refusal, further down — is for.
        self.window = context_window(self.model)
        self.cut_notes: list[str] = []
        #: The round's tool schemas, for the count of what goes out — only on a
        #: service with a tokenize door; an Ollama model is estimated anyway.
        self.schemas = (_tool_schemas(self.round_tools)
                        if compat_service(self.model) else None)
        self.round_predict = self.fit(self.round_predict, self.llm_messages)
        self.acc = None
        self.thought_open = self.answer_open = False
        self._reset_watches()
        self.said: list[dict] = []
        self.said_out = False
        self.aside = None
        self.salvage_note = ""
        self.partial_thought = ""
        #: The refusal's own count of the prompt, as the anchor for the next
        #: compaction — the one real measurement of this transcript.
        self.overflow_calib: dict | None = None

    def fit(self, wanted: int, messages) -> int:
        """`wanted` output tokens, or what the window leaves beside
        `messages` — never below ROUND_PREDICT_MIN. A clamp is noted. The
        prompt is measured where the engine counts (`_measure`)."""
        prompt = _measure(self.model, messages, self.state.get("ctx_calib"),
                          self.schemas)["tokens"]
        room = self.window - prompt - WINDOW_MARGIN_TOKENS
        if room >= wanted:
            return wanted
        clamped = max(ROUND_PREDICT_MIN, room)
        _log.warning("agent round %s: the window leaves %d of the %d output"
                     " tokens asked (prompt ~%d of %d) — budget clamped to %d",
                     self.round_no, room, wanted, prompt, self.window, clamped)
        self.cut_notes.append(S("round.window_output", self.lang, tokens=clamped,
                                prompt=prompt, window=self.window))
        return clamped

    @staticmethod
    def _salted(salt: str | None) -> dict:
        # Only the one retry after a degenerate answer carries a salt; every
        # other call is built exactly as before.
        return {"cache_salt": salt} if salt else {}

    def fresh_llm(self, salt: str | None = None):
        return make_llm(self.model, think=self.round_think, tools=self.round_tools,
                        num_predict=self.round_predict, **self._salted(salt))

    def _plain_llm(self, predict: int):
        """A factory for the model without tools and without reasoning."""
        return lambda salt=None: make_llm(self.model, think=False, tools=None,
                                          num_predict=predict,
                                          **self._salted(salt))

    def _reset_watches(self) -> None:
        # One watch per channel. A model that loops inside its `think` block never
        # reaches the answer at all, and that is the failure where the user watches
        # the turn move for two minutes and gets nothing.
        self.loop_watch = repetition.LoopWatch()
        self.think_watch = repetition.LoopWatch()
        # And one per channel for the NaN failure of vllm#55766: a run of token 0
        # ("!") after a prefix-cache hit. Not a loop the model fell into but a
        # broken decode — asked once more with a fresh cache salt, counted either
        # way (llm.degenerate_stats).
        self.degenerate = False
        self.deg_answer = DegenerateWatch()
        self.deg_think = DegenerateWatch()

    def open(self) -> None:
        """The round's model, its `llm`/active event and the status aside."""
        self.llm = self.fresh_llm()
        #: What the round goes out with, measured where the engine counts and
        #: estimated where it does not — the same figure the fit and the
        #: compaction plan with, so the page's ring is honest (2026-09-26).
        measured = _measure(self.model, self.llm_messages,
                            self.state.get("ctx_calib"), self.schemas)
        self.measured = measured
        self.emit({"type": "phase", "node": "llm", "round": self.round_no,
                   "status": "active", "model": f"lokal/{self.model}",
                   # How full the context window is, by the same figure the
                   # compaction trigger uses — what lets the page show a fill bar
                   # instead of the user guessing why answers degrade.
                   "ctx_used": measured["tokens"],
                   "ctx_budget": self.window,
                   # What the ring opens onto (2026-09-26: the fill has to
                   # say more when clicked): whether the engine counted or the page
                   # reads an estimate, what the prompt is made of, what the round
                   # keeps free for its answer, and where the compaction starts.
                   "ctx_counted": measured["counted"] is not None,
                   "ctx_parts": _ctx_parts(self.llm_messages, self.schemas,
                                           self.state.get("ctx_calib"),
                                           measured["tokens"]),
                   "ctx_output": self.round_predict,
                   "ctx_compact_at": int(self.window * COMPACT_TRIGGER_RATIO),
                   # How many rounds the turn may take at most (2026-09-27): with the
                   # round number, the page's outlook knows when the budget itself
                   # will end the research — a fact about the remaining way that is
                   # not a clock.
                   "round_budget": MAX_STEPS})
        # The output budget the round goes out with is NOT on the event: the
        # page is tested against a recording of every event shape it is sent
        # (test_the_page_reads_the_stream_it_is_sent.py), and a field it does not
        # read would change a shape for nothing. A clamped budget is said where
        # the person reads it, in the round's thought (`fit`), and in the log.
        self.t0 = time.time()
        self._start_aside()

    def _start_aside(self) -> None:
        """The status aside, running BESIDE this round.

        Where a research stands is a question only the model that read the
        results can answer, so it is asked (services/agentgraph/progress.py) —
        but never in the research's path. Measured live 2026-09-07: in front of
        the round the same call cost 13-24 s on a turn whose rounds think for
        twenty, which nearly doubled the research to narrate it. On its own
        thread it costs nothing anybody waits for, and it lands MID-THINKING,
        which is exactly the minute somebody is watching a spinner.

        It asks about the round that just ended (`_last_moves`), because that is
        what there is to report; a finalize round is answering and reports
        nothing.

        The aside asks as the turn does. Its thread starts in an empty context
        and would read "interactive": an eval's aside would go out at priority
        0, level with live research, and skip its batch lane. So the class is
        read here, on the node's thread, and named inside the aside. And it is
        asked only where somebody reads it: a turn of any other class (an eval
        pass) has nobody watching a spinner, and its collector drops the row —
        one model call per round for nothing."""
        state, said = self.state, self.said
        moves = _last_moves(state, self.round_no)
        klass = current_request_class()
        if not (moves and not self.finalize and klass == DEFAULT_REQUEST_CLASS):
            return
        model, lang = self.model, self.lang

        def run_aside() -> None:
            try:
                with request_class(klass):
                    answer = progress.ask(model,
                                          _asked_question(state["messages"]),
                                          moves, lang, _group(state))
            except Exception:   # noqa: BLE001 -- an aside may not cost a round
                _log.warning("the progress aside failed", exc_info=True)
                return
            if answer:
                said.append(answer)

        from backend.data.usage import record
        self.aside = threading.Thread(target=record.carried(run_aside),
                                      name="progress-aside", daemon=True)
        self.aside.start()

    def flush_aside(self) -> None:
        """Put the status on the stream the moment it is there, once."""
        if self.said_out or not self.said:
            return
        self.said_out = True
        answer = self.said[0]
        self.emit({"type": "phase", "node": "progress", "round": self.round_no,
                   "found": answer["found"], "doing": answer["doing"],
                   "next": answer["next"],
                   # How near the answer is, in the model's own judgement (start,
                   # middle, near, or unsaid) — the page's outlook line (2026-09-27).
                   "stage": answer.get("stage")})

    def answer_delta(self, text: str) -> None:
        if not text:
            return
        if not self.answer_open:
            self.answer_open = True
            self.emit({"type": "phase", "node": "answer", "round": self.round_no,
                       "status": "active"})
        self.emit({"type": "phase", "node": "answer", "round": self.round_no,
                   "status": "delta", "delta": text})

    def discard_answer(self) -> None:
        """Take back an answer the page has started showing."""
        if self.answer_open:
            self.emit({"type": "phase", "node": "answer", "round": self.round_no,
                       "status": "discard"})
            self.answer_open = False

    def _open_thought(self) -> None:
        if not self.thought_open:
            self.thought_open = True
            self.emit({"type": "phase", "node": "thought", "round": self.round_no,
                       "status": "active"})

    def _hangs_up(self, rc: str, ct: str) -> bool:
        """Whether the stream has turned degenerate or started repeating."""
        if self.deg_answer.feed(ct) or self.deg_think.feed(rc):
            self.degenerate = True
            _log.warning("agent round %s: degenerate output from %s"
                         " (vllm#55766) — hanging up on the stream",
                         self.round_no, self.model)
            return True
        if self.loop_watch.feed(ct) or self.think_watch.feed(rc):
            _log.warning("agent round %s: the model repeated itself (%s)"
                         " — hanging up on the stream", self.round_no,
                         self.loop_watch.loop or self.think_watch.loop)
            return True
        return False

    def consume(self, stream) -> bool:
        """One model stream into the live nodes, accumulating the message.

        Hangs up when the stream starts repeating itself. Not a nicety: a round
        that has fallen into a decoder loop runs to its full `num_predict`
        emitting the same handful of tokens, live, into somebody's browser.
        Cut here, the tail is trimmed off the stored message below, and the
        round carries on exactly like a short one.
        """
        speech = _Speech(self, claimed=self.finalize)
        for chunk in stream:
            self.flush_aside()
            self.acc = chunk if self.acc is None else self.acc + chunk
            rc = _reasoning(chunk)
            ct = chunk.content or ""
            if swarm_control.abandoned():
                # The stream this round was for is gone.
                raise _Abandoned()
            if self._hangs_up(rc, ct):
                break
            if getattr(chunk, "tool_call_chunks", None):
                speech.calling = True
            if rc:
                self._open_thought()
                self.emit({"type": "phase", "node": "thought",
                           "round": self.round_no, "status": "delta",
                           "delta": rc})
            if ct:
                speech.take(ct)
        failed = _upstream_failure_marker(
            getattr(self.acc, "content", "") if self.acc is not None else "")
        speech.close(failed, self.acc)
        return failed

    def consume_model(self, first, retry_factory, messages) -> None:
        """Consume one model call, retrying an embedded gateway marker once
        and a degenerate answer once (with a fresh cache salt). A degenerate
        answer that comes back degenerate again keeps whatever it said before
        the run, and the round carries on like a short one."""
        if swarm_control.abandoned():
            raise _Abandoned()
        current = first
        marker_retried = salted = False
        while True:
            self.acc = None
            self._reset_watches()
            failed = self.consume(current.stream(messages))
            if self.degenerate:
                self.discard_answer()
                if not salted:
                    salted = True
                    note_degenerate(self.model, "agent_node", outcome="retried")
                    current = retry_factory(cache_salt()["cache_salt"])
                    continue
                note_degenerate(self.model, "agent_node", outcome="failed")
                self.acc = (_without_degenerate(self.acc)
                            if self.acc is not None else None)
                return
            if salted:
                # The salted retry came back clean — the one number that says
                # the workaround works.
                note_degenerate_outcome("recovered")
                salted = False
            if not failed:
                return
            self.discard_answer()
            if not marker_retried:
                marker_retried = True
                _log.warning("model round %s returned an upstream failure marker"
                             " — retrying once", self.round_no)
                current = retry_factory()
                continue
            raise RuntimeError(S("round.upstream_failure", self.lang))

    def call(self) -> None:
        """The round's model call, with its two recoveries: a refusal for the
        window is fitted and sent again, a broken tool call is answered
        without tools."""
        try:
            self.consume_model(self.llm, self.fresh_llm, self.llm_messages)
        except Exception as exc:      # noqa: BLE001 -- narrowed by the two matchers
            if _context_overflow(exc):
                if not self._retry_fitted(exc):
                    raise
            elif self.finalize or not _broken_tool_call(exc):
                raise
            else:
                self._salvage_broken_call(exc)

    def _retry_fitted(self, exc: Exception) -> bool:
        """The engine refused the round: prompt plus output budget exceed
        its window (2026-09-26). A refusal, not a failure of the
        research — everything gathered sits in the state — so the round
        is sent again ONCE, fitted: with the output budget the window
        leaves where that is worth having, else with the newest fat
        tool result cut down to make room for ROUND_PREDICT_MIN. The
        refusal's own counts anchor the estimate, so the compaction
        measures the next round instead of guessing it. A second
        refusal raises as before: two fits that did not fit are a
        window this transcript cannot enter. False when nothing can be
        cut to fit."""
        said_window, said_prompt = _overflow_numbers(exc)
        self.window = said_window or self.window
        chars_before = _chars(self.llm_messages)
        prompt = said_prompt or _est_tokens(self.llm_messages,
                                            self.state.get("ctx_calib"))
        room = self.window - prompt - WINDOW_MARGIN_TOKENS
        self.discard_answer()
        self.acc = None
        if room >= ROUND_PREDICT_MIN:
            self.round_predict = min(self.round_predict, room)
            _log.warning("agent round %s: the engine refused the round"
                         " (prompt %d of %d tokens, %s) — retrying once"
                         " with %d output tokens", self.round_no, prompt,
                         self.window, exc, self.round_predict)
            self.cut_notes.append(S("round.window_output", self.lang,
                                    tokens=self.round_predict, prompt=prompt,
                                    window=self.window))
        elif not self._clip_to_fit(exc, prompt):
            return False
        if said_prompt:
            self.overflow_calib = {"tokens": said_prompt, "chars": chars_before}
        self.consume_model(self.fresh_llm(), self.fresh_llm, self.llm_messages)
        return True

    def _clip_to_fit(self, exc: Exception, prompt: int) -> bool:
        """Cut what the smallest worthwhile answer still lacks, at the
        estimate's four characters a token: German text runs denser, so the
        cut takes at least what it has to. False when there is nothing to cut."""
        window = self.window
        cut_tokens = prompt + ROUND_PREDICT_MIN + WINDOW_MARGIN_TOKENS - window
        fitted = _clip_newest_tool_result(
            self.llm_messages, cut_tokens * CHARS_PER_TOKEN, self.lang)
        if fitted is None:
            return False
        clipped, original = fitted
        self.llm_messages = [clipped if getattr(m, "id", None) == clipped.id
                             else m for m in self.llm_messages]
        # Persisted with the same id: add_messages replaces it in the
        # state, the way the compaction's stubs are.
        self.extra_out.append(clipped)
        cut_chars = max(0, len(original.content or "")
                        - len(clipped.content or ""))
        self.round_predict = min(self.round_predict, window - (prompt - cut_tokens)
                                 - WINDOW_MARGIN_TOKENS)
        _log.warning("agent round %s: the engine refused the round"
                     " (prompt %d of %d tokens, %s) — the newest tool"
                     " result cut by %d chars (%d tokens), retrying"
                     " once with %d output tokens", self.round_no, prompt,
                     window, exc, cut_chars, cut_tokens, self.round_predict)
        self.cut_notes.append(S("round.window_clipped", self.lang, input=prompt,
                                window=window, cut=cut_chars,
                                tokens=self.round_predict))
        return True

    def _answer_without_tools(self) -> None:
        """One forced round without tools and without reasoning, answering
        from the evidence gathered so far."""
        self.discard_answer()
        self.acc = None
        self.llm_messages, self.extra_out = _finalize_prep(self.state, self.lang)
        predict = self.fit(NUM_PREDICT, self.llm_messages)
        fallback = self._plain_llm(predict)
        self.consume_model(fallback(), fallback, self.llm_messages)

    def _salvage_broken_call(self, exc: Exception) -> None:
        """A tool call the runner cannot parse is a lost ROUND, not a lost
        run: everything researched so far sits in the state, and a
        research turn costs minutes. So the same model finishes the
        round without tools — it then cannot repeat the fault — and the
        run ends with an answer instead of an internal error. Said out
        loud in the thought, because a round that silently lost its
        tools would be a lie about what ran."""
        _log.warning("agent round %s: %s — finishing the round without"
                     " tools", self.round_no, exc)
        self.partial_thought = (_reasoning(self.acc).strip()
                                if self.acc is not None else "")
        self.salvage_note = S("round.tool_call_broken", self.lang)
        self._answer_without_tools()

    def answer_if_empty(self) -> None:
        """An EMPTY round: neither an answer nor a tool call (at most some
        reasoning). Both local models produce these occasionally — qwen3.8
        after a long think, nemotron3 right after tool results — and routing
        them to END would end the turn with a BLANK answer (the "the agent
        said nothing, I had to ask what it found" failure). Same recovery as
        the broken tool call: one forced round without tools and without
        reasoning, answering from the evidence gathered so far."""
        acc = self.acc
        empty = (acc is None
                 or (not (getattr(acc, "tool_calls", None) or [])
                     and not str(getattr(acc, "content", "") or "").strip()))
        if not empty or self.finalize or self.salvage_note:
            return
        budget = _finish(acc)
        spent = budget["reason"] == "length"
        _log.warning("agent round %s returned neither content nor tool calls%s"
                     " — forcing a final answer without tools", self.round_no,
                     f" (output budget spent: {budget['output']} tokens)"
                     if spent else "")
        self.partial_thought = _reasoning(acc).strip() if acc is not None else ""
        # A think that ate the whole output budget is the same hole with a
        # known cause — name it, so the number is on the record.
        self.salvage_note = S("round.think_budget" if spent else "round.empty",
                              self.lang, tokens=budget["output"])
        self._answer_without_tools()

    def continue_if_cut(self) -> None:
        """How the round ended, by the runner's own record. Two ways an answer
        stops short, and they look the same in the chat — a sentence that ends
        nowhere (2026-08-27, mid-presentation) — but need opposite reactions:
        the OUTPUT budget (num_predict) is spent -> the same model continues
        from the break, once; the CONTEXT window is full -> continuing would
        overflow again, so the cut is said out loud and the anchor returned
        below makes the compaction trim the transcript before the next round.
        A service with a fixed server-side window (MPA_OPENAI_COMPAT_MODELS)
        is not measured against our num_ctx — but against its own: a
        continuation the window has no room for (the cut answer itself is now
        part of the prompt) is not sent, since it would be refused."""
        acc, window, lang = self.acc, self.window, self.lang
        fin = _finish(acc)
        self.sent = self.llm_messages
        ctx_full = (not compat_service(self.model)
                    and fin["prompt"] + fin["output"]
                    >= int(OLLAMA_NUM_CTX * CONTEXT_FULL_RATIO))
        answer_cut = (fin["reason"] == "length"
                      and not (getattr(acc, "tool_calls", None) or [])
                      and bool(str(getattr(acc, "content", "") or "").strip()))
        resume, prompt_after, no_room = self._resume_room(answer_cut and not ctx_full)
        if answer_cut and not ctx_full and not no_room:
            fin = self._continue_answer(fin, resume)
        elif answer_cut:
            self.cut_notes.append(S("round.answer_cut_final", lang,
                                    tokens=fin["output"]))
            if no_room:
                _log.warning("agent round %s: answer cut at the output limit"
                             " (%d tokens), and the window (~%d of %d tokens)"
                             " has no room for a continuation", self.round_no,
                             fin["output"], prompt_after, window)
                self.cut_notes.append(S("round.context_full", lang,
                                        used=prompt_after, ctx=window))
        if ctx_full:
            _log.warning("agent round %s: context window full (%d of %d tokens)",
                         self.round_no, fin["prompt"] + fin["output"],
                         OLLAMA_NUM_CTX)
            self.cut_notes.append(S("round.context_full", lang,
                                    used=fin["prompt"] + fin["output"],
                                    ctx=OLLAMA_NUM_CTX))
        self.fin = fin

    def _resume_room(self, wanted: bool) -> tuple[list, int, bool]:
        """The continuation's transcript — the cut answer is part of the prompt
        now — its estimate, and whether the window has no room left for one."""
        from langchain_core.messages import AIMessage, HumanMessage
        if not wanted:
            return [], 0, False
        resume = list(self.llm_messages) + [
            AIMessage(content=self.acc.content),
            HumanMessage(content=S("round.continue", self.lang))]
        prompt_after = _est_tokens(resume, self.state.get("ctx_calib"))
        no_room = (self.window - prompt_after - WINDOW_MARGIN_TOKENS
                   < ROUND_PREDICT_MIN)
        return resume, prompt_after, no_room

    def _continue_answer(self, fin: dict, resume: list) -> dict:
        """The same model continues an answer cut at the output limit, once;
        the joined message's finish record."""
        _log.warning("agent round %s: answer cut at the output limit"
                     " (%d tokens) — continuing", self.round_no, fin["output"])
        self.cut_notes.append(S("round.answer_cut", self.lang,
                                tokens=fin["output"]))
        first = self.acc
        self.acc = None
        self.sent = resume
        predict = self.fit(NUM_PREDICT, self.sent)
        continuation = self._plain_llm(predict)
        self.consume_model(continuation(), continuation, self.sent)
        self.acc = _join(first, self.acc)
        fin = _finish(self.acc)
        if fin["reason"] == "length":
            self.cut_notes.append(S("round.answer_cut_final", self.lang,
                                    tokens=fin["output"]))
        return fin

    def _tools_overhead(self) -> int | None:
        """The count of the messages alone beside the runner's own prompt count:
        their difference is what the tool schemas and the template cost this
        thread, learned once and kept as `ctx_calib.tools_overhead` for every
        measurement that has no schemas at hand (the compaction's trigger)."""
        fin, measured = self.fin, self.measured
        plain = count_tokens(self.model, self.sent) if fin["prompt"] else None
        tools_overhead = (max(0, fin["prompt"] - plain)
                          if plain is not None and fin["prompt"] else None)
        if fin["prompt"]:
            _log.info("agent round %s: %s — prompt %d (counted %s, estimate %d)"
                      " + output %d of %d tokens (%s)",
                      self.round_no, self.model, fin["prompt"],
                      measured["counted"] if measured["counted"] is not None
                      else "-", measured["estimate"], fin["output"], self.window,
                      fin["reason"] or "?")
        return tools_overhead

    def _thought(self) -> str:
        """What the round thought, with its salvage and cut notes. What goes
        into the history is the answer without its repeat. The deltas
        already emitted keep whatever reached the browser before the watch
        could prove the loop — a stride's worth — and the message that is
        STORED, and that every later round reads back as context, does not
        carry it."""
        thought = repetition.trim(_reasoning(self.acc).strip(),
                                  self.think_watch.finish())
        if self.salvage_note:
            thought = "\n\n".join(x for x in (self.partial_thought,
                                              self.salvage_note, thought) if x)
            self._open_thought()
        if self.cut_notes:
            thought = "\n\n".join(x for x in (thought, *self.cut_notes) if x)
            self._open_thought()
        return thought

    def _settle(self, thought: str, comment: str, tool_calls: list,
                dur: float) -> str:
        """The round's closing events; the thought as the trace keeps it."""
        round_no = self.round_no
        # Words beside a tool call are an intermediate message, said as one
        # (`said`), never the reasoning's tail: shown in the open, not folded away
        # with what the model thought to itself (2026-11-06).
        said_beside = comment if tool_calls and comment else ""
        if tool_calls and self.answer_open:
            # Only a comment long enough to have read as the answer
            # (ANSWER_CLAIM_CHARS) gets here: it is taken back and said instead.
            self.emit({"type": "phase", "node": "answer", "round": round_no,
                       "status": "discard"})
        if thought or said_beside:
            done = {"type": "phase", "node": "thought", "round": round_no,
                    "status": "done", "text": thought[:THOUGHT_CHARS]}
            if said_beside:
                done["said"] = said_beside[:THOUGHT_CHARS]
            self.emit(done)
        if said_beside:
            # The trace keeps reading the round as before: reasoning, then words.
            thought = f"{thought}\n\n{said_beside}" if thought else said_beside
        if tool_calls:
            self.emit({"type": "phase", "node": "llm", "round": round_no,
                       "status": "done", "duration_s": dur,
                       "count": len(tool_calls),
                       "detail": [tc.get("name") for tc in tool_calls]})
        else:
            self.emit({"type": "phase", "node": "answer", "round": round_no,
                       "status": "done", "duration_s": dur})
        return thought

    def _calibration(self, tools_overhead: int | None) -> dict | None:
        """The anchor for the next compaction: what the runner counted for what
        we sent — or, when the runner said nothing, what a refusal counted for
        the transcript before its fit. Kept as it was when neither said
        anything (a stub, an older client) — never reset to a guess."""
        fin = self.fin
        calib = ({"tokens": fin["prompt"], "chars": _chars(self.sent)}
                 if fin["prompt"]
                 else self.overflow_calib or self.state.get("ctx_calib"))
        if calib is not None:
            # The learned overhead travels with the anchor; a thread that has
            # not measured it yet keeps what it had.
            known = (self.state.get("ctx_calib") or {}).get("tools_overhead")
            if tools_overhead is not None or known is not None:
                calib = {**calib, "tools_overhead": (tools_overhead
                                                     if tools_overhead is not None
                                                     else known)}
        return calib

    def close(self) -> dict:
        """The round's last events and its state update."""
        from langchain_core.messages import AIMessage
        acc, fin, measured, round_no = self.acc, self.fin, self.measured, self.round_no
        tools_overhead = self._tools_overhead()
        if self.aside is not None:
            self.aside.join(progress.JOIN_S)
            self.flush_aside()
        dur = round(time.time() - self.t0, 2)
        tool_calls = list(getattr(acc, "tool_calls", None) or [])
        thought = self._thought()
        comment = repetition.trim((getattr(acc, "content", "") or "").strip(),
                                  self.loop_watch.finish())
        thought = self._settle(thought, comment, tool_calls, dur)
        # Clean AIMessage for the history (avoid AIMessageChunk-in-history quirks).
        msg = AIMessage(content=comment, tool_calls=tool_calls,
                        additional_kwargs=getattr(acc, "additional_kwargs", {}) or {})
        trace = [{"kind": "thought", "round": round_no,
                  "text": thought[:THOUGHT_CHARS]}] if thought else []
        # The round's own record of what it cost, for the report beside the
        # log (tools/context_report.py): the runner's prompt count, the count
        # and the estimate the round planned with, the output.
        trace.append({"kind": "round", "round": round_no, "model": self.model,
                      "prompt": fin["prompt"], "counted": measured["counted"],
                      "estimate": measured["estimate"], "output": fin["output"],
                      "predict": self.round_predict, "window": self.window})
        # Clear the finalize flag so a later follow-up on this thread starts a
        # normal round again (the flag is one-shot per "answer now" / budget
        # exhaustion). A round that answered says whether it was the answer the
        # person asked for ("answer now"): the check that follows repairs no
        # such answer. And every round closes a repair: the next check is a
        # plain one.
        return {"messages": self.extra_out + [msg], "round": round_no,
                "trace": trace, "finalize": False,
                "ctx_calib": self._calibration(tools_overhead),
                "repairing": False, "user_finalized": self.user_finalize}


def _already_called(messages: list, name: str, args: dict) -> int | None:
    """The round in which this exact call was already made, or None.

    The decoder loop has a twin one level up, and it is the more expensive of
    the two: the model asks for something, gets an observation, and the
    observation goes back into the context — so if it asks the SAME thing
    again, the context it reasons from next is the one that produced the call
    in the first place, only more so. That is a fixed point too, and unlike the
    decoder's it costs a retrieval and a full round each time round.

    Matched on name AND arguments, because the same tool with different
    arguments is research and not repetition.

    And only since the last answered `request_analysis`. A request is the one
    tool that changes what the others answer — it computes the figures
    `find_figures` came back without, the text `read_page` had none of — and
    its own answer tells the model to call that tool again. Before, that call
    was refused as a repeat and the computed result never reached the answer.
    A repeated identical REQUEST is still one.
    """
    seen: dict[str, tuple[str, dict]] = {}
    found: int | None = None
    for index, msg in enumerate(messages):
        for call in (getattr(msg, "tool_calls", None) or []):
            cid = call.get("id")
            if cid:
                seen[cid] = (call.get("name"), call.get("args") or {})
        prior = seen.get(getattr(msg, "tool_call_id", None) or "")
        # Only a call that was actually ANSWERED counts. One that paused the
        # turn (ask_user) has no result yet, and telling the
        # model it already asked would strand the question it is waiting on.
        if not prior:
            continue
        if prior[0] == name and prior[1] == args:
            found = index
        elif prior[0] == _REQUEST_TOOL and name != _REQUEST_TOOL:
            found = None
    return found


#: The tool that computes rather than reads (`tools.tool_request_analysis`).
_REQUEST_TOOL = "request_analysis"


def _asked_question(messages: list) -> str:
    """What this turn is about: the newest thing the user typed.

    The newest and not the first — a follow-up turn continues a thread whose
    opening question may be three subjects ago, and the status the composer
    shows is about what is being worked on now.
    """
    from langchain_core.messages import HumanMessage

    for msg in reversed(messages):
        if isinstance(msg, HumanMessage) and not stand.is_block(msg) \
                and getattr(msg, "name", None) not in MACHINE_NOTES:
            text = str(msg.content or "").strip()
            if text:
                return text
    return ""


#: The `name` of a user-role message the MACHINE put into the transcript
#: (2026-10-13): the ledger's note that the research stands still, the
#: check's note that claims are unsupported. Neither is the person's
#: question, and nothing that asks "what is this turn about" reads them.
LEDGER_NOTE, VERIFY_NOTE = "ledger", "verify"
MACHINE_NOTES = frozenset((LEDGER_NOTE, VERIFY_NOTE))


def _last_moves(state: State, round_no: int) -> list[dict]:
    """What the round before this one actually did — the status aside's input.

    Read off the turn's own trace rather than passed between nodes: the trace
    already carries one entry per tool call with its arguments, its count and
    its result, and it is state, so a resumed thread has it too.
    """
    return [entry for entry in (state.get("trace") or [])
            if entry.get("kind") == "tool" and entry.get("round") == round_no - 1]


def _after_delegate(lang: str) -> str:
    """What the lead is told under a swarm's results: the synthesis note."""
    return S("swarm.synthesize", lang)


def tools_node(state: State) -> dict:
    """Run the tool calls of the last round.

    Two things more happen here. A `delegate` call runs as a swarm
    (`subagents.fanout_profile`) — only with subagents switched on; anywhere
    else it is a tool the turn does not have (2026-11-29, "The lead agent
    runs the subagents"). And an abandoned run answers the calls it has not
    reached with a stub, so the transcript stays valid for the continuation
    that replaces it."""
    from langchain_core.messages import ToolMessage
    emit = _writer()
    lang = state.get("lang", DEFAULT_LANG)
    tier = _tier(state)
    last = state["messages"][-1]
    tool_calls = getattr(last, "tool_calls", None) or []

    reg = sources.merge(sources.new(), state.get("sources"))  # working copy
    memory = list(state.get("memory") or [])
    round_no = int(state.get("round", 0))
    #: What the registry held before this round: the ledger reads how many
    #: sources the round added (2026-10-13).
    sources_before = len(reg.get("info") or {})
    out_msgs, trace = [], []
    pending = None
    #: Calls in THIS round that had already been made with the same arguments.
    repeats = 0

    for position, tc in enumerate(tool_calls):
        name, args, cid = tc.get("name"), (tc.get("args") or {}), tc.get("id")
        if swarm_control.abandoned():
            # The stream is gone: every call not yet run gets a stub, so the
            # transcript the continuation reads has no open call in it.
            out_msgs += [ToolMessage(content=S("finalize.aborted_tool", lang),
                                     tool_call_id=rest.get("id") or rest.get("name"),
                                     name=rest.get("name"))
                         for rest in tool_calls[position:]]
            break
        if name == "delegate" and tier != TIER_SWARM:
            # `delegate` with subagents off, which no such turn is offered. It is answered right here and never reaches
            # `dispatch_readonly`, so the refusal has to stand in front of the
            # branch, not behind it.
            out_msgs.append(ToolMessage(content=t("agent.tool.unknown", lang, name=name),
                                        tool_call_id=cid or name, name=name))
            continue
        if name == "ask_user":
            # The tool that PAUSES the turn: not answered here, its ToolMessage
            # is filled on resume. Only one question can be in flight at a time
            # (there is one `pending` slot and one thing the user is looking
            # at), so a second one in the same round is skipped rather than
            # silently overwriting the first.
            if pending is not None:
                out_msgs.append(ToolMessage(content=t("agent.ask_user.skip", lang),
                                            tool_call_id=cid or name, name=name))
                continue
            pending = _ask_user_pending(args, cid, lang, round_no, trace, emit)
            # NB: no ToolMessage for this call — the resume fills it
            continue
        if _already_called(state["messages"], name, args) is not None:
            repeats += 1
            out_msgs.append(_answer_repeat(name, args, cid, lang, round_no,
                                           trace, emit))
            continue
        out_msgs.append(_run_tool_call(state, reg, memory, name, args, cid,
                                       round_no, trace, emit))

    return _tools_update(state, tool_calls, reg, memory, out_msgs, trace,
                         pending, repeats, sources_before, round_no, tier, lang,
                         emit)


def _ask_user_pending(args: dict, cid, lang: str, round_no: int, trace: list,
                      emit) -> dict:
    """The pending question an `ask_user` call pauses the turn with."""
    pending = {"kind": "ask_user", "tool_call_id": cid,
               "question": (args.get("question")
                            or t("agent.ask_user.default_question", lang)),
               "options": [o for o in (args.get("options") or [])
                           if isinstance(o, str)][:4]}
    trace.append({"kind": "followup", "round": round_no,
                  "text": pending["question"]})
    emit({"type": "phase", "node": "followup", "round": round_no,
          "status": "done"})
    return pending


def _answer_repeat(name: str, args: dict, cid, lang: str, round_no: int,
                   trace: list, emit):
    """A call already made with the same arguments.

    Answered with a POINTER, not with the result again. The result is
    already in the context — appending a second identical copy is
    precisely the feedback that makes the identical next call likely,
    and it costs the retrieval as well. Saying "you have this" is what
    changes the context enough for the model to move on."""
    from langchain_core.messages import ToolMessage
    arg_str = ", ".join(f"{k}={v}" for k, v in args.items())
    emit({"type": "phase", "node": "tool", "round": round_no,
          "tool": name, "args": arg_str[:160], "raw_args": args,
          "status": "done", "count": 0, "duration_s": 0.0})
    trace.append({"kind": "tool", "round": round_no, "tool": name,
                  "args": args, "count": 0,
                  "result": t("agent.tool.repeat", lang),
                  "truncated": False})
    return ToolMessage(content=t("agent.tool.repeat", lang),
                       tool_call_id=cid or name, name=name)


def _run_tool_call(state: State, reg: dict, memory: list, name: str,
                   args: dict, cid, round_no: int, trace: list, emit):
    """One tool call run inside its span: its active and done events, its
    trace row; the ToolMessage that answers it."""
    from langchain_core.messages import ToolMessage
    lang = state.get("lang", DEFAULT_LANG)
    arg_str = ", ".join(f"{k}={v}" for k, v in args.items())
    emit({"type": "phase", "node": "tool", "round": round_no,
          "tool": name, "args": arg_str[:160], "raw_args": args,
          "status": "active"})
    t1 = time.time()
    results: list[dict] = []
    # The node runs inside the turn's generator while its root span is
    # attached, so an implicit span nests correctly — and the retrieval /
    # subagent spans below it in turn nest under this one.
    with tracing.span(f"tool.{name}", tracing.TOOL) as tool_span:
        tracing.set_inputs(tool_span, {"tool": name, "args": args,
                                       "round": round_no,
                                       "filters": state.get("filters"),
                                       "run_id": state.get("run_id"),
                                       "config_id": state.get("config_id"),
                                       "as_if": state.get("as_if")})
        if name == "delegate":
            result, count = _run_delegate_call(state, reg, memory, args,
                                               round_no, emit, tool_span)
        else:
            result, count, results = _dispatch(state, reg, memory, name, args)
        tracing.set_outputs(tool_span, {"count": count, "result": result,
                                        "hits": results})
    done_ev = {"type": "phase", "node": "tool", "round": round_no, "tool": name,
               "args": arg_str[:160], "status": "done", "count": count,
               "duration_s": round(time.time() - t1, 2)}
    if results:  # clickable result rows for the frontend tool step
        done_ev["results"] = results
    # The structured channel record of a page retrieval (BM25 / vector
    # arms, reranker) — taken ALWAYS so a stale one never sticks to the
    # next tool, attached only where one was produced. The feed draws the
    # search from this instead of describing it.
    retrieval = take_retrieval_meta()
    if retrieval:
        done_ev["retrieval"] = retrieval
    emit(done_ev)
    trace.append({"kind": "tool", "round": round_no, "tool": name,
                  "args": args, "count": count, "result": result[:TRACE_CHARS],
                  "truncated": len(result) > TRACE_CHARS})
    return ToolMessage(content=result, tool_call_id=cid or name, name=name)


def _dispatch(state: State, reg: dict, memory: list, name: str,
              args: dict) -> tuple[str, int, list[dict]]:
    """A read-only tool call; a failure is its result, not the round's."""
    lang = state.get("lang", DEFAULT_LANG)
    try:
        return dispatch_readonly(
            reg, memory, name, args, state.get("filters"), lang,
            state.get("config_id"), run_id=state.get("run_id"),
            user=state.get("user"), as_if=state.get("as_if"))
    except Exception as exc:  # noqa: BLE001
        return t("agent.tool.error", lang, error=exc), 0, []


def _run_delegate_call(state: State, reg: dict, memory: list, args: dict,
                       round_no: int, emit, tool_span) -> tuple[str, int]:
    """A `delegate` call run as a swarm: (result, count)."""
    lang = state.get("lang", DEFAULT_LANG)
    model = state.get("model")
    think = bool(state.get("think"))
    tier = _tier(state)
    profile = fanout_profile(model,
                             worker_model=state.get("worker_model"))
    tracing.set_inputs(tool_span, {
        "tool": "delegate", "args": args, "round": round_no,
        "filters": state.get("filters"), "run_id": state.get("run_id"),
        "config_id": state.get("config_id"), "as_if": state.get("as_if"),
        "tier": tier,
        "worker_model": profile.worker_model,
        "concurrency": profile.concurrency,
        "request_class": profile.request_class})
    # What the lead's window leaves for the merged result: the
    # delegate is the one tool whose result has no natural size,
    # and the next round has to read it beside everything
    # gathered so far and still answer (2026-09-26).
    result_chars = _delegate_result_chars(
        context_window(model or AGENT_MODEL),
        _measure(model or AGENT_MODEL, state["messages"],
                 state.get("ctx_calib"))["tokens"],
        NUM_PREDICT_THINK if think else NUM_PREDICT)
    result, count = run_delegate(reg, memory, args, state.get("filters"), lang,
                                 model, emit=emit, round_no=round_no,
                                 config_id=state.get("config_id"),
                                 run_id=state.get("run_id"),
                                 as_if=state.get("as_if"),
                                 profile=profile,
                                 question=_asked_question(
                                     state["messages"]),
                                 result_chars=result_chars)
    result += _after_delegate(lang)
    return result, count


def _tools_update(state: State, tool_calls: list, reg: dict, memory: list,
                  out_msgs: list, trace: list, pending, repeats: int,
                  sources_before: int, round_no: int, tier: str, lang: str,
                  emit) -> dict:
    """The tools node's state update: the answers, the stall count, the
    pending question or the ledger's judgement of the round."""
    upd: dict = {"messages": out_msgs, "sources": reg, "memory": memory,
                 "trace": trace}
    # A round whose every call was a repeat produced no new evidence, so the
    # next round reasons from exactly the context that produced this one.
    # Once is a coincidence — a model re-checking something is normal. Twice
    # running is a loop, and the way out is the one the round budget already
    # uses: answer from what has been gathered. Better a real answer built on
    # eight tools than twelve more rounds of asking the ninth again.
    stalled = int(state.get("stalled") or 0)
    stalled = stalled + 1 if (repeats and repeats == len(tool_calls)) else 0
    upd["stalled"] = stalled
    if stalled >= STALLED_ROUNDS:
        _log.warning("agent: %s rounds of nothing but repeated tool calls —"
                     " forcing a final answer", stalled)
        upd["finalize"] = True
    if pending is not None:
        upd["pending"] = pending
    elif tool_calls and not swarm_control.abandoned():
        # The ledger (2026-10-13): a small model judges the round that just
        # ran — did it move the research, does it repeat itself — and a run
        # of rounds that did not puts a note in front of the lead.
        kept, notes, judged = _keep_ledger(
            state, _asked_question(state["messages"]),
            [entry for entry in trace if entry.get("kind") == "tool"],
            len(reg.get("info") or {}) - sources_before, round_no, tier, lang,
            emit, all_repeats=bool(repeats and repeats == len(tool_calls)))
        upd.update(kept)
        upd["messages"] = out_msgs + notes
        upd["trace"] = trace + judged
    return upd


def _keep_ledger(state: State, question: str, moves: list[dict],
                 new_sources: int, round_no: int, tier: str, lang: str,
                 emit, all_repeats: bool = False) -> tuple[dict, list, list]:
    """The lead's progress ledger after one round of tool calls (2026-10-13,
    agentgraph/ledger.py): the entry, what it does to the state, the note
    to the lead where the research stands still, the trace. Only where
    somebody reads the research (the interactive and swarm classes), only
    with a ledger model; else nothing.

    A round that brought no new source, or repeated earlier calls only, is
    dry without asking the model (2026-12-04, `ledger.mechanical`); a round
    that registered new sources is judged by the model.

    Returns (state update, messages for the lead, trace entries)."""
    from langchain_core.messages import HumanMessage
    if current_request_class() not in ("interactive", "swarm") or not moves:
        return {}, [], []
    model = ledger.ledger_model()
    if model is None:
        return {}, [], []
    entry = ledger.mechanical(round_no, moves, all_repeats, new_sources)
    if entry is not None:
        _log.info("ledger round %d: settled mechanically — %s, no model asked",
                  round_no, "only repeated calls" if all_repeats
                  else "no new source")
    else:
        entry = ledger.judge(question, state.get("ledger") or [], moves,
                             new_sources, lang, round_no, model=model,
                             group=_group(state))
    if entry is None:
        return {}, [], []
    dry = ledger.dry_after(int(state.get("dry_rounds") or 0), entry)
    stalled = ledger.stalls(dry)
    forced = ledger.forces(dry)
    emit(entry.event(dry, stalled, forced))
    upd: dict = {"ledger": ledger.keep(state.get("ledger") or [], entry),
                 "dry_rounds": dry}
    notes: list = []
    if stalled:
        _log.warning("ledger round %s: %d rounds without progress — the lead is"
                     " told to plan anew or answer", round_no, dry)
        notes.append(HumanMessage(
            content=ledger.stall_note(entry, dry, lang, tier == TIER_SWARM,
                                      state.get("ledger") or []),
            name=LEDGER_NOTE))
    if forced:
        _log.warning("ledger round %s: %d rounds without progress — forcing"
                     " the answer", round_no, dry)
        upd["finalize"] = True
    judged = [{"kind": "ledger", "round": round_no, **entry.as_dict(),
               "dry": dry, "stalled": stalled, "forced": forced}]
    return upd, notes, judged


def _chars(messages: list) -> int:
    """The transcript's size in characters: content plus tool argument JSON."""
    total = 0
    for m in messages:
        total += len(getattr(m, "content", "") or "")
        for tc in (getattr(m, "tool_calls", None) or []):
            total += len(str(tc.get("args", "")))
    return total


def _est_tokens(messages: list, calib: dict | None = None) -> int:
    """Token estimate of the transcript for the compaction trigger.

    The guess is chars/CHARS_PER_TOKEN — an English figure. German report
    text and JSON tool results tokenize denser, and the system prompt with the
    tool schemas is not in the messages at all, so the guess ran short of the
    truth by a third and let a transcript grow into the window: the answer
    then ended mid-sentence, with nothing in the trace to say why
    (2026-08-27). With an ANCHOR — the runner's own prompt count for a
    transcript of known size — only the growth since then is guessed. The
    anchored figure can only raise the estimate, never lower it: a runner
    that leaves cached prefix tokens out of its count would otherwise make the
    transcript look smaller than it is."""
    chars = _chars(messages)
    est = chars // CHARS_PER_TOKEN
    if calib and int(calib.get("tokens") or 0) > 0:
        anchored = (int(calib["tokens"])
                    + (chars - int(calib.get("chars") or 0)) // CHARS_PER_TOKEN)
        est = max(est, anchored)
    return est


def _tool_schemas(tools) -> list[dict] | None:
    """The OpenAI schemas of a round's tools, as `bind_tools` puts them on
    the request — what a count of the prompt has to include. None when
    there are no tools, or one of them will not convert (then the count
    leaves them out and the overhead is added, see `_measure`)."""
    if not tools:
        return None
    try:
        from langchain_core.utils.function_calling import convert_to_openai_tool
        return [convert_to_openai_tool(tool) for tool in tools] or None
    except Exception:   # noqa: BLE001 -- a schema that will not convert is no reason to guess
        _log.debug("the round's tool schemas could not be converted",
                   exc_info=True)
        return None


def _measure(model: str | None, messages: list, calib: dict | None,
             schemas: list[dict] | None = None) -> dict:
    """What the prompt for `messages` costs, measured where it can be
    (2026-09-26): `{"tokens", "counted", "estimate", "tools_counted"}`.

    `tokens` is the figure to plan with: the engine's own count
    (`llm.count_tokens`, a compat service's tokenize door) where there is
    one, else the anchored estimate. The count is of what is sent: with the
    round's `schemas` when the door takes them (`tools_counted`); where it
    does not — or where no schemas are given, as in the compaction — the
    overhead the thread learned for its tools is added
    (`ctx_calib.tools_overhead`, from the runner's own prompt count minus
    the count of the messages alone), and before it is learned, the
    schemas' JSON at the dense chars-per-token figure. The estimate's anchor
    already holds the tools, as the runner counted them."""
    estimate = _est_tokens(messages, calib)
    counted = count_tokens(model, messages, schemas)
    if counted is None:
        return {"tokens": estimate, "counted": None, "estimate": estimate,
                "tools_counted": False}
    tools_counted = bool(schemas) and tokenize_takes_tools(model) is True
    overhead = 0
    if not tools_counted:
        learned = (calib or {}).get("tools_overhead")
        if learned is not None:
            overhead = int(learned)
        elif schemas:
            overhead = len(json.dumps(schemas)) // WINDOW_CHARS_PER_TOKEN
    return {"tokens": counted + overhead, "counted": counted,
            "estimate": estimate, "tools_counted": tools_counted}


def _ctx_parts(messages: list, schemas: list[dict] | None,
               calib: dict | None, total: int) -> dict:
    """What a round's prompt of `total` tokens is made of, for the page's
    context detail: `system` (the instructions), `tools` (the tool schemas),
    `dialog` (questions, answers and the tool calls asked) and `results`
    (what the tools returned). No engine counts the parts, so the schemas
    are the overhead the thread learned for them (`ctx_calib`) or their JSON
    at the dense figure, and the rest of `total` is split by characters —
    the parts always add up to `total`, and the page says they are shares.
    Schemas are only carved out of a total that holds them: without a
    count (`schemas` None, an Ollama model) the estimate's anchor holds
    them unseparated, and a guess on top would be a part of nothing."""
    from langchain_core.messages import SystemMessage, ToolMessage
    learned = (calib or {}).get("tools_overhead")
    if learned is not None:
        tools = int(learned)
    elif schemas:
        tools = len(json.dumps(schemas)) // WINDOW_CHARS_PER_TOKEN
    else:
        tools = 0
    tools = max(0, min(tools, total))
    chars = {"system": 0, "dialog": 0, "results": 0}
    for m in messages:
        part = ("system" if isinstance(m, SystemMessage)
                else "results" if isinstance(m, ToolMessage) else "dialog")
        chars[part] += _chars([m])
    rest = total - tools
    whole = sum(chars.values())
    parts = {"system": 0, "tools": tools, "dialog": 0, "results": 0}
    if whole:
        parts["system"] = rest * chars["system"] // whole
        parts["results"] = rest * chars["results"] // whole
        parts["dialog"] = rest - parts["system"] - parts["results"]
    else:
        parts["dialog"] = rest
    return parts


def _round_starts(msgs: list) -> list[int]:
    """Indices of the assistant messages that opened a round — each followed
    by the tool results it asked for. A round is the unit a transcript is
    kept in: keeping half of one leaves the model a call without its answer."""
    from langchain_core.messages import AIMessage
    return [i for i, m in enumerate(msgs) if isinstance(m, AIMessage)]


def _delegate_result_chars(window: int, used_tokens: int,
                           reserve_tokens: int) -> int:
    """The budget in characters a delegate result gets from the lead's window
    (layer 1 of 2026-09-26): what the window leaves beside the transcript
    (`used_tokens`), the next round's output (`reserve_tokens`) and the
    margin — capped at DELEGATE_RESULT_SHARE of the window, so a merge never
    fills a fresh window either, and never below DELEGATE_RESULT_MIN_TOKENS,
    a merge below which says nothing. Tokens become characters at
    WINDOW_CHARS_PER_TOKEN, the dense figure — see config."""
    room = window - used_tokens - reserve_tokens - WINDOW_MARGIN_TOKENS
    share = int(window * DELEGATE_RESULT_SHARE)
    budget_tokens = max(DELEGATE_RESULT_MIN_TOKENS, min(room, share))
    return budget_tokens * WINDOW_CHARS_PER_TOKEN


def _clip_newest_tool_result(messages: list, cut_chars: int, lang: str):
    """The largest tool result of the newest round, shorter by `cut_chars`
    (at a word boundary, `cut_at_word`) and closed with `compact.window` — a
    copy with the SAME id, so add_messages replaces it in the state as it
    does the compaction's stubs. Returns (clipped, original), or None when
    the transcript has no tool result with an id to cut (a stub of this
    round has none yet and is never the fat one)."""
    from langchain_core.messages import ToolMessage
    starts = _round_starts(messages)
    newest = messages[starts[-1]:] if starts else messages
    candidates = [m for m in newest
                  if isinstance(m, ToolMessage) and getattr(m, "id", None)]
    if not candidates:
        candidates = [m for m in messages
                      if isinstance(m, ToolMessage) and getattr(m, "id", None)]
    if not candidates:
        return None
    original = max(candidates, key=lambda m: len(m.content or ""))
    content = str(original.content or "")
    head = cut_at_word(content, len(content) - max(0, cut_chars))
    note = S("compact.window", lang, before=len(content), after=len(head))
    return (original.model_copy(update={"content": f"{head}\n{note}" if head
                                        else note}),
            original)


def _usable_fold(folder, msgs: list, keep_from: int):
    """The newest fold whose coverage ends before the rounds the compaction
    keeps verbatim, or None. A fold still in flight that would be it is
    waited for, STAND_WAIT_S at most: a fold takes seconds, the rounds it
    would save take minutes to research again."""
    def pick():
        for fold in reversed(folder.folds()):
            span = stand.coverage(msgs, fold)
            if span is not None and span[1] < keep_from:
                return fold
        return None

    fold = pick()
    if fold is None and folder.busy and C.STAND_WAIT_S > 0:
        folder.wait(C.STAND_WAIT_S)
        fold = pick()
    return fold


def compact_node(state: State) -> dict:
    """Context-window management, before every agent round (2026-09-26).

    When the transcript nears the window of the model it is going to
    (`_measure`: the engine's count where there is one, else the anchored
    estimate; `llm.context_window`), the older rounds go — first as the
    STAND, then as stubs:

    1. The Stand (agentgraph/stand.py). The thread's folder is handed
       every complete round on the way in, so it folds while the next
       round thinks. Over the trigger, the newest fold that ends before
       the COMPACT_KEEP_ROUNDS rounds kept verbatim replaces everything
       between the original question and the end of the round it covers
       by ONE block (`stand.apply`: the block under the id of the first
       message it replaces, RemoveMessage for the rest — add_messages
       keeps the order). The system message and the question stay; the
       current turn's question stays where the fold reaches into it.
    2. The stubs, as before: where the Stand lags (or is off), the CONTENT
       of the oldest fat tool results is stubbed down until the transcript
       is back under target — the newest COMPACT_KEEP_ROUNDS rounds whole,
       and only when even they would not bring it under target does the
       older of them go, one round at a time, down to the last. Ids are
       preserved (add_messages replaces by id); the full output stays in
       the trace and the checkpoint.

    Every step is said: one `compact` event per kind with its counts,
    model, time and tokens before and after — and the Stand's text, which
    is the model's memory and has to be readable. The folds are written to
    the state whenever there are new ones, so a resumed thread keeps them."""
    msgs = state["messages"]
    model = state.get("model") or AGENT_MODEL
    budget = context_window(model)
    calib = state.get("ctx_calib")
    lang = state.get("lang", DEFAULT_LANG)
    round_no = int(state.get("round", 0))
    folder = stand.for_thread(swarm_control.current_thread_id(), lang,
                              seed=state.get("stand"), group=_group(state))
    if folder is not None:
        folder.feed_transcript(stand.segments(msgs))

    def with_stand(upd: dict) -> dict:
        kept = stand.persisted(folder)
        if kept is not None and kept != state.get("stand"):
            upd["stand"] = kept
        return upd

    before = _measure(model, msgs, calib)["tokens"]
    if before <= int(budget * COMPACT_TRIGGER_RATIO):
        return with_stand({})
    target = int(budget * COMPACT_TARGET_RATIO)
    emit = _writer()
    update: list = []
    trace: list = []
    after = list(msgs)

    # 1. the Stand
    fold, applied, est = _compact_into_stand(
        folder, after, model, calib, lang, round_no, before, emit, update, trace)
    if applied is not None:
        after = applied[1]

    # 2. the stubs
    stubbed, est = _compact_into_stubs(after, est, target, lang, round_no,
                                       emit, update, trace)
    if not update:
        return with_stand({})
    with tracing.span("compact", tracing.PARSER) as span:
        tracing.set_outputs(span, {"stubbed": len(stubbed), "budget": budget,
                                   "before_tokens": before, "after_tokens": est,
                                   "anchor": calib,
                                   "stand_rounds": fold.rounds if applied else 0})
    return with_stand({"messages": update, "trace": trace})


def _compact_into_stand(folder, after: list, model: str, calib, lang: str,
                        round_no: int, before: int, emit, update: list,
                        trace: list):
    """Step 1 of the compaction: the newest usable fold replaces the rounds
    it covers by one block. Appends to `update` and `trace`; returns the
    fold, what `stand.apply` gave (None when nothing was folded) and the
    measure after."""
    est = before
    starts = _round_starts(after)
    keep_from = starts[-COMPACT_KEEP_ROUNDS] if len(starts) >= COMPACT_KEEP_ROUNDS else 0
    fold = _usable_fold(folder, after, keep_from) if folder is not None else None
    applied = stand.apply(after, fold, lang) if fold is not None else None
    if applied is not None:
        block_update, after, replaced = applied
        update += block_update
        est = _measure(model, after, calib)["tokens"]
        _log.info("compact: rounds 1-%d folded into the Stand of %s (%d messages,"
                  " %d -> %d tokens)", fold.rounds, fold.model, len(replaced),
                  before, est)
        ev = {"type": "phase", "node": "compact", "round": round_no,
              "status": "done", "count": len(replaced), "kind": "stand",
              "model": fold.model, "ms": fold.ms, "before_tokens": before,
              "after_tokens": est, "through_round": fold.rounds,
              "text": fold.text[:THOUGHT_CHARS]}
        emit(ev)
        trace.append({"kind": "compact", "round": round_no, "mode": "stand",
                      "count": len(replaced), "model": fold.model,
                      "ms": fold.ms, "before_tokens": before,
                      "after_tokens": est, "through_round": fold.rounds,
                      "text": fold.text[:THOUGHT_CHARS]})
    return fold, applied, est


def _compact_into_stubs(after: list, est: int, target: int, lang: str,
                        round_no: int, emit, update: list, trace: list):
    """Step 2 of the compaction: the oldest fat tool results are stubbed
    until the transcript is under `target`. Appends to `update` and `trace`;
    returns the stubbed messages and the measure after."""
    from langchain_core.messages import ToolMessage
    stub = S("compact.stub", lang)
    stubbed: list = []
    if est <= target:
        return stubbed, est
    # What a character costs, as the figure says — the estimate's four
    # to one, or the density the count revealed.
    density = est / max(1, _chars(after))
    starts = _round_starts(after)
    before_stubs = est
    seen: set[int] = set()
    for keep_rounds in range(max(1, COMPACT_KEEP_ROUNDS), 0, -1):
        if est <= target:
            break
        keep_from = starts[-keep_rounds] if len(starts) >= keep_rounds else 0
        for i, m in enumerate(after):
            if est <= target or i >= keep_from:
                break
            if i in seen:
                continue
            if isinstance(m, ToolMessage) and len(m.content or "") > len(stub) + 200:
                est -= int((len(m.content) - len(stub)) * density)
                stubbed.append(m.model_copy(update={"content": stub}))
                seen.add(i)
    if stubbed:
        update += stubbed
        emit({"type": "phase", "node": "compact", "round": round_no,
              "status": "done", "count": len(stubbed), "kind": "stub",
              "before_tokens": before_stubs, "after_tokens": est})
        trace.append({"kind": "compact", "round": round_no, "mode": "stub",
                      "count": len(stubbed), "before_tokens": before_stubs,
                      "after_tokens": est})
    return stubbed, est


def _route_after_agent(state: State) -> str:
    """tools for a round with calls, the check for an answer (2026-10-13:
    an answer is checked against its pages before the turn ends) — and
    the end."""
    if swarm_control.abandoned():
        return "__end__"
    messages = state.get("messages") or []
    last = messages[-1] if messages else None
    if getattr(last, "tool_calls", None) or []:
        return "tools"
    return "verify" if C.VERIFY else "__end__"


def _route_after_verify(state: State) -> str:
    """The end of the turn. A checkpoint from before 2026-11-06 may still
    say the check asked the lead for a corrected answer: that one gets its
    round."""
    if state.get("repairing") and not swarm_control.abandoned():
        return "compact"
    return "__end__"


def verify_node(state: State) -> dict:
    """An answer is checked against its pages (2026-10-13, agentgraph/
    verify.py): every sentence of the newest answer that cites a page is
    put to the verifier model with that page's text, one question per
    claim; every verdict goes on the stream as it arrives, the pass closes
    with its counts.

    Where a claim is unsupported and the turn has a correction left
    (VERIFY_REPAIR_ROUNDS), the sentence is corrected where it stands
    (2026-11-06, `verify.mend`): the answer stays on the page while it is
    (`verify`/`mending`), the corrected answer arrives as a patch
    (`answer`/`patch`, with its edits) and replaces the stored message by
    its id, and only the corrected sentences are checked once more. The
    lead is not sent back: that withdrew the answer and cost the person two
    minutes for a sentence. Never after "answer now".

    Nothing here when the check is off, the model is none, the answer cites
    nothing the registry knows, or the run was abandoned: the turn ends as
    it always did."""
    from langchain_core.messages import AIMessage
    target = _verify_target(state)
    if target is None:
        return {}
    last, answer, model, reg, claims = target
    lang = state.get("lang", DEFAULT_LANG)
    round_no = int(state.get("round", 0))
    repairs = int(state.get("verify_repairs") or 0)
    group = _group(state)
    emit = _writer()
    emit({"type": "phase", "node": "verify", "status": "active",
          "round": round_no, "claims": len(claims), "model": model})
    verdicts: list[verify.Verdict] = []
    edits: list[verify.Edit] = []
    with tracing.span("verify", tracing.PARSER) as span:
        tracing.set_inputs(span, {"claims": len(claims), "model": model,
                                  "round": round_no, "repairs": repairs})
        for verdict in verify.run(claims, reg, lang, model,
                                  first_call=not state.get("verdicts"),
                                  interrupted=swarm_control.abandoned,
                                  group=group):
            verdicts.append(verdict)
            emit(verdict.event(round_no))
        # The verdicts in the order of their claims: the stream had them as
        # they came in, and one the value check settled comes in at once.
        order = {(c.prose, c.no): i for i, c in enumerate(claims)}
        verdicts.sort(key=lambda v: order.get((v.prose, v.no), len(order)))
        # How many claims the value check settled without the model, in
        # the first pass (the comparison lab counts them from the log).
        by_value = verify.by_value(verdicts)
        # A correction: unsupported sentences, a correction left, an answer
        # the person did not ask for as it is, a stream still there.
        wanted = verify.to_mend(verdicts)
        if (wanted and repairs < max(0, int(C.VERIFY_REPAIR_ROUNDS))
                and not state.get("user_finalized")
                and not swarm_control.abandoned()):
            answer, verdicts, edits = _mend_answer(
                answer, verdicts, wanted, reg, lang, model, round_no, group, emit)
        tally = verify.counts(verdicts)
        repaired = bool(edits)
        tracing.set_outputs(span, {**tally, "repair": repaired,
                                   "edits": [e.as_dict() for e in edits],
                                   "verdicts": [v.as_dict() for v in verdicts]})
    upd = _verify_closed(verdicts, edits, tally, len(claims), model,
                         round_no, emit, by_value)
    upd["verify_repairs"] = repairs + (1 if wanted and edits else 0)
    upd["repairing"] = False
    if edits and not last.id:
        _log.warning("verify: the answer has no message id — the correction"
                     " is shown, the stored answer stays as it was")
    elif edits:
        # The stored answer is the corrected one: the same message, by its id,
        # so a follow-up and a reopened chat read what the page shows.
        upd["messages"] = [AIMessage(
            content=answer, id=last.id,
            additional_kwargs=getattr(last, "additional_kwargs", {}) or {})]
    return upd


def _verify_target(state: State):
    """What the check reads — the newest answer, the verifier model, the
    registry and the answer's claims — or None when there is nothing to
    check (see verify_node)."""
    from langchain_core.messages import AIMessage
    if not C.VERIFY or swarm_control.abandoned():
        return None
    messages = state.get("messages") or []
    last = messages[-1] if messages else None
    if not isinstance(last, AIMessage) or (getattr(last, "tool_calls", None) or []):
        return None
    answer = str(getattr(last, "content", "") or "").strip()
    if not answer:
        return None
    model = verify.verify_model()
    if model is None:
        return None
    reg = state.get("sources") or sources.new()
    claims = verify.claims_of(answer, reg)
    if not claims:
        return None
    return last, answer, model, reg, claims


def _mend_answer(answer: str, verdicts: list, wanted: list, reg: dict,
                 lang: str, model: str, round_no: int, group, emit):
    """Correct the unsupported sentences where they stand and check only the
    corrected ones again: (answer, verdicts, edits) as they stand after."""
    emit({"type": "phase", "node": "verify", "status": "mending",
          "round": round_no,
          "count": len({v.source for v in wanted})})
    mended, edits = verify.mend(answer, verdicts, lang, model,
                                interrupted=swarm_control.abandoned,
                                group=group)
    if edits:
        answer = mended
        emit({"type": "phase", "node": "answer", "round": round_no,
              "status": "patch", "answer": answer,
              "edits": [e.as_dict() for e in edits]})
        fixed = {e.after for e in edits if e.after}
        again = [c for c in verify.claims_of(answer, reg) if c.source in fixed]
        rechecked: list[verify.Verdict] = []
        for verdict in verify.run(again, reg, lang, model, first_call=False,
                                  interrupted=swarm_control.abandoned,
                                  group=group):
            rechecked.append(verdict)
            emit(verdict.event(round_no))
        verdicts = verify.merged(verdicts, edits, rechecked)
    return answer, verdicts, edits


def _verify_closed(verdicts: list, edits: list, tally: dict, n_claims: int,
                   model: str, round_no: int, emit, by_value: int = 0) -> dict:
    """The check's closing log line, event and trace row; the state update
    with the verdicts and the trace. `by_value` is how many claims the value
    check settled without the model (`verify.value_check`)."""
    _log.info("verify round %s: %d claims on %s — %d supported, %d partial,"
              " %d unsupported, %d unchecked, %d settled by value%s", round_no,
              n_claims, model,
              tally[verify.SUPPORTED], tally[verify.PARTIAL],
              tally[verify.UNSUPPORTED], tally[verify.UNCHECKED], by_value,
              f" — {len(edits)} sentence(s) corrected" if edits else "")
    repaired = bool(edits)
    done = {"type": "phase", "node": "verify", "status": "done",
            "round": round_no, "model": model, "repair": repaired, **tally}
    if repaired:
        # The verdicts as they stand after the correction: the page puts
        # them in place of the ones the first pass sent.
        done["verdicts"] = [v.as_dict() for v in verdicts]
        done["edits"] = [e.as_dict() for e in edits]
    emit(done)
    trace = [{"kind": "verify", "round": round_no, "model": model,
              "repair": repaired, **tally, "by_value": by_value,
              "claims": [v.as_dict() for v in verdicts],
              **({"edits": [e.as_dict() for e in edits]} if edits else {})}]
    return {"verdicts": [v.as_dict() for v in verdicts], "trace": trace}


def _route_after_tools(state: State) -> str:
    # A pending ask_user pauses the turn; otherwise loop back to the agent. When
    # the round budget is spent, agent_node itself runs in finalize mode (LLM
    # without tools) and ends the turn — no separate budget pause.
    if state.get("pending"):
        return "__end__"
    return "agent"


# -- checkpointer + compiled-graph singletons (per process) -------------------
_GRAPH = None
_SAVER = None


def _make_saver():
    """Durable checkpointer: Postgres when MPA_DB_BACKEND=postgres, else a
    local SQLite file (NOT the index DB).

    The Postgres path is what lets a thread survive a redeploy: the SQLite file
    lives INSIDE the container, so with it every open research — including a
    pending release gate — dies with the old container. It needs the
    `agent-postgres` extra in the image and the index DSN. A deploy that asks
    for Postgres but cannot get it still comes up (the app matters more than
    the agent's memory), but says so LOUDLY: this fallback used to swallow the
    error silently, which hid both a missing package and a wrong import for
    weeks."""
    backend = os.environ.get("MPA_DB_BACKEND", "sqlite").strip().lower()
    if backend == "postgres":
        try:
            import psycopg
            from langgraph.checkpoint.postgres import PostgresSaver
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool
            from backend.data.store.config import PG_DSN
            if not PG_DSN:
                raise RuntimeError("MPA_PG_DSN is empty")
            # setup() runs on its OWN guarded connection, not on the pool. The
            # saver's migrations build their indexes with CREATE INDEX
            # CONCURRENTLY, and CONCURRENTLY waits for EVERY open transaction
            # in the database — this database always has some (a pipeline run
            # writes for hours), so setup hung forever, taking the first agent
            # turn with it (2026-08-17). Three guards, all on this connection
            # only: the known indexes are pre-created plain (instant, and the
            # CONCURRENTLY migration then no-ops on IF NOT EXISTS); an INVALID
            # shell left by a killed CONCURRENTLY build is dropped first, or
            # IF NOT EXISTS would keep it forever; and lock/statement timeouts
            # turn any residual wait (fresh DB: the tables do not exist before
            # the first setup) into a loud fallback instead of a hang — the
            # NEXT start then finds the tables, pre-creates the indexes plain
            # and heals itself.
            _IDX = {"checkpoints", "checkpoint_blobs", "checkpoint_writes"}
            with psycopg.connect(PG_DSN, autocommit=True,
                                 row_factory=dict_row) as conn:
                conn.execute("SET lock_timeout = '15s'")
                conn.execute("SET statement_timeout = '120s'")
                for r in conn.execute(
                        "SELECT c.relname AS name FROM pg_index i"
                        " JOIN pg_class c ON c.oid = i.indexrelid"
                        " WHERE NOT i.indisvalid AND c.relname = ANY(%s)",
                        ([f"{t}_thread_id_idx" for t in sorted(_IDX)],)):
                    _log.warning("dropping invalid checkpoint index %s",
                                 r["name"])
                    conn.execute(f'DROP INDEX IF EXISTS "{r["name"]}"')
                for tbl in sorted(_IDX):
                    if conn.execute("SELECT to_regclass(%s) IS NOT NULL AS t",
                                    (tbl,)).fetchone()["t"]:
                        conn.execute(
                            f"CREATE INDEX IF NOT EXISTS {tbl}_thread_id_idx"
                            f" ON {tbl}(thread_id)")
                PostgresSaver(conn).setup()
            # A small pool rather than one held connection: checkpoint writes
            # arrive from changing worker threads, and a pooled connection is
            # re-established after a Postgres restart where a single held one
            # would stay broken for the process lifetime. Connection kwargs as
            # PostgresSaver.from_conn_string sets them.
            pool = ConnectionPool(PG_DSN, min_size=1, max_size=4, open=True,
                                  kwargs={"autocommit": True,
                                          "row_factory": dict_row})
            return PostgresSaver(pool)
        except Exception as exc:  # noqa: BLE001
            _log.warning(
                "postgres checkpointer unavailable (%s) — falling back to"
                " container-local SQLite: agent threads will NOT survive a"
                " redeploy", exc)
    import sqlite3
    from langgraph.checkpoint.sqlite import SqliteSaver
    os.makedirs(os.path.dirname(CHECKPOINT_SQLITE) or ".", exist_ok=True)
    conn = sqlite3.connect(CHECKPOINT_SQLITE, check_same_thread=False)
    saver = SqliteSaver(conn)
    saver.setup()
    return saver


def _state_schema() -> dict:
    """The RUNTIME state schema — the fields of State with the real reducers
    attached (the annotations up there are placeholders for readers).

    Every field of State has to appear here, and the check below is not
    pedantry: LangGraph builds one channel per schema entry and silently DROPS
    every other key it is handed, so a field forgotten here is not a type error
    but a value that vanishes between two nodes. `user` was missing exactly that
    way, and the loss was invisible until an audit row came out without a
    name (2026-08-12)."""
    from langgraph.graph.message import add_messages

    schema = {
        "messages": Annotated[list, add_messages],
        "sources": dict,
        "memory": list,
        "round": int,
        "trace": Annotated[list, operator.add],
        "pending": Optional[dict],
        "lang": str,
        "model": Optional[str],
        "think": bool,
        "filters": Optional[dict],
        "run_id": Optional[int],
        "config_id": Optional[int],
        "as_if": Optional[dict],
        "comparison": Optional[bool],
        "user": Optional[dict],
        "finalize": Optional[bool],
        "stalled": Optional[int],
        "ctx_calib": Optional[dict],
        "tier": Optional[str],
        "worker_model": Optional[str],
        "stand": Optional[dict],
        "verdicts": Optional[list],
        "verify_repairs": Optional[int],
        "repairing": Optional[bool],
        "user_finalized": Optional[bool],
        "ledger": Optional[list],
        "dry_rounds": Optional[int],
    }
    missing = [k for k in State.__annotations__ if k not in schema]
    if missing:
        raise RuntimeError(f"state fields without a channel: {missing}")
    return schema


_GRAPH_LOCK = threading.Lock()


def get_graph():
    global _GRAPH, _SAVER
    if _GRAPH is not None:
        return _GRAPH
    # Under a lock: the first turns of a process arrive concurrently (an API
    # request and the eval worker), and two threads building two savers means
    # two setup() migration runs racing each other on the same tables.
    with _GRAPH_LOCK:
        if _GRAPH is not None:
            return _GRAPH
        from langgraph.graph import StateGraph, START, END

        g = StateGraph(TypedDict("State", _state_schema()))  # type: ignore[misc]
        g.add_node("compact", _accounted(compact_node))
        g.add_node("agent", agent_node)
        g.add_node("tools", _accounted(tools_node))
        g.add_node("verify", _accounted(verify_node))
        # compact runs before every agent round (no-op under the trigger).
        g.add_edge(START, "compact")
        g.add_edge("compact", "agent")
        # An answer goes through the check before the turn ends
        # (2026-10-13); the check may send the lead back for a correction.
        g.add_conditional_edges("agent", _route_after_agent,
                                {"tools": "tools", "verify": "verify",
                                 "__end__": END})
        g.add_conditional_edges("verify", _route_after_verify,
                                {"compact": "compact", "__end__": END})
        g.add_conditional_edges("tools", _route_after_tools,
                                {"agent": "compact", "__end__": END})
        _SAVER = _make_saver()
        _GRAPH = g.compile(checkpointer=_SAVER)
        return _GRAPH
