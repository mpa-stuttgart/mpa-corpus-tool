"""Configuration + a few new bilingual strings for the LangGraph engine.

Model/proxy settings are read straight from backend.services.llm so the two
engines stay in lockstep (same num_ctx, same keep_alive, same orchestrator
proxy). New user-facing tool strings (memory, delegate) live here as a tiny
de/en table — the existing agent strings stay in backend.i18n and are reused.
"""
from __future__ import annotations

import os

from backend.data.store.config import PROJECT_ROOT
from backend.services.llm import (OLLAMA_BASE, OLLAMA_CHAT_MODEL, OLLAMA_KEEP_ALIVE,
                                   OLLAMA_NUM_CTX)

# The agent model (defaults to the RAG/chat model), like backend.services.agent.
AGENT_MODEL = os.environ.get("MPA_AGENT_MODEL", OLLAMA_CHAT_MODEL)
AGENT_THINK = os.environ.get("MPA_AGENT_THINK", "1").lower() not in ("0", "false", "nein")
# The main agent's round cap. A RUNAWAY GUARD, not an effort budget
# (2026-08-12; raised from 20 to 60 on 2026-11-30): what stops a turn is the
# model's own answer, the ledger (a changed approach after
# LEDGER_STALL_ROUNDS dry rounds, a forced answer after LEDGER_FORCE_ROUNDS),
# "answer now" and the user. A cap low enough to cut off a legitimate piece of
# research takes that decision away from them and buries it here, so it sits
# where only a genuinely stuck loop reaches it. How much effort a question
# deserves is said in the lead's prompt, which a group may rewrite. Reaching
# it finalizes from what is there and logs `agent guard reached`.
MAX_STEPS = int(os.environ.get("MPA_AGENT_MAX_STEPS", "60"))

# Answer budget per round (Ollama num_predict). With native think the model's
# reasoning tokens SPEND FROM THIS SAME BUDGET, which is why the thinking
# rounds get twice the base — a long think otherwise eats the budget and the
# answer stops mid-sentence. Raise MPA_AGENT_NUM_PREDICT when that still
# happens; a cut answer is also detected, continued once and said out loud
# (round.answer_cut / round.answer_cut_final in graph.py).
NUM_PREDICT = int(os.environ.get("MPA_AGENT_NUM_PREDICT", "3000"))
NUM_PREDICT_THINK = int(os.environ.get("MPA_AGENT_NUM_PREDICT_THINK",
                                       str(NUM_PREDICT * 2)))

# Subagents: the workers of a swarm. A worker runs inside a tools node, and the
# person watching steers it only through the swarm controls
# (agentgraph/swarm_control.py — stop, a hint, "merge now"), not round by
# round. How many run at once is a property of the ENGINE they run on
# (SWARM_CONCURRENCY_* below): the Ollama pod effectively serves ONE request
# at a time (its 262k context forces a single slot, measured 2026-09-01:
# 1/2/4 parallel = 33/36/35 tok/s), and a vLLM engine batches continuously.
SUBAGENT_NUM_PREDICT = int(os.environ.get("MPA_SUBAGENT_NUM_PREDICT", "2500"))
# The model a swarm's worker runs on, when the turn did not name one itself.
# Empty = the lead model, which is today's
# behaviour; a fast engine for workers is phase 3 of the recommendation of
# 2026-09-24 and gets switched on here.
SUBAGENT_MODEL = os.environ.get("MPA_SUBAGENT_MODEL", "").strip()


def _on(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip().lower() not in (
        "0", "false", "nein", "no", "off", "")


# -- Tiers: subagents are a switch, the lead runs them (2026-11-29) ----------
#
# "The lead agent runs the subagents": the composer's button is a switch. With
# it on (`AgentRequest.subagents`) the turn runs in the swarm tier — the lead is
# offered `delegate` and decides itself whether a question splits, into how
# many directions and how often; nobody plans, reviews or steers a wave from
# the page, which only watches. With it off the turn is `manual`: the model
# the person picked, no `delegate`. Before, the person planned every swarm
# in a draft (2026-10-14, "A swarm starts only at the button"); before that a
# triage and the model "auto" chose for them.
TIER_SWARM, TIER_MANUAL = "swarm", "manual"
# swarm: how many subtasks the delegate tool suggests (MIN..MAX is a
# suggestion to the model, not a cap — a wave has no cap since 2026-09-26,
# every task of a delegate call becomes a worker, and
# subagents.WAVE_MAX_TASKS bounds one call), the workers' own budget and
# reasoning.
# Workers think OFF by default — with reasoning a worker spent its 2,500-token
# budget on the chain and returned half an answer (recommendation 4.4).
SWARM_FANOUT_MIN = int(os.environ.get("MPA_SWARM_FANOUT_MIN", "3"))
SWARM_FANOUT_MAX = int(os.environ.get("MPA_SWARM_FANOUT_MAX", "6"))
SWARM_WORKER_THINK = _on("MPA_SWARM_WORKER_THINK", "0")
SWARM_WORKER_MAX_STEPS = int(os.environ.get("MPA_SWARM_WORKER_MAX_STEPS", "8"))
# A worker of live research reports back every SWARM_REPORT_EVERY steps
# (0 = never): one call of its own model without tools, at most
# SWARM_REPORT_CHARS, posted as `report` to the chat and the swarm column and
# kept for the lead should the worker be finished early. After a report its
# tool results but the newest SWARM_REPORT_KEEP_RESULTS become stubs — the
# report holds what they said, the registry every source — so a long worker
# does not outgrow its window. It ends with its answer: on its own, after
# SWARM_STALL_STEPS calls in a row without anything new, or at
# SWARM_LIVE_MAX_STEPS steps (2026-11-29: nobody steers it any more, so it
# has a ceiling again, and at it writes its answer from what it has). That
# ceiling is a runaway guard like MAX_STEPS (60 since 2026-11-30): the stall
# rule and the worker's own answer end it, the ceiling only a stuck loop.
# SWARM_WORKER_MAX_STEPS bounds the waves nobody watches (eval, batch): out
# of steps there hands back a partial result.
SWARM_LIVE_MAX_STEPS = int(os.environ.get("MPA_SWARM_LIVE_MAX_STEPS", "60"))
SWARM_REPORT_EVERY = int(os.environ.get("MPA_SWARM_REPORT_EVERY", "4"))
SWARM_REPORT_CHARS = int(os.environ.get("MPA_SWARM_REPORT_CHARS", "900"))
SWARM_REPORT_KEEP_RESULTS = int(os.environ.get("MPA_SWARM_REPORT_KEEP_RESULTS", "2"))
# Parallel workers per engine: a vLLM engine batches them continuously, the
# Ollama pod serializes them in its one slot anyway.
SWARM_CONCURRENCY_COMPAT = int(os.environ.get("MPA_SWARM_CONCURRENCY_COMPAT", "6"))
SWARM_CONCURRENCY_OLLAMA = int(os.environ.get("MPA_SWARM_CONCURRENCY_OLLAMA", "1"))
# How many swarms of live research run at once in this process. A third one
# waits for a place (and says so) instead of pushing twelve more sequences
# into an engine whose `--max-num-seqs` is 16.
SWARM_MAX_ACTIVE = int(os.environ.get("MPA_SWARM_MAX_ACTIVE", "2"))
# How long "answer now" or a course correction waits for a running swarm to
# stop after its current step and hand over what it has, before the turn goes
# on without it.
SWARM_FINISH_WAIT_S = float(os.environ.get("MPA_SWARM_FINISH_WAIT_S", "120"))
# The narrator: a small local model that tells the person watching where each
# worker is heading and what it found, one line per step, and every
# SWARM_NARRATOR_OVERVIEW_S seconds where the swarm as a whole stands
# (agentgraph/narrator.py). qwen3:8b on the Ollama pod answers a step in about
# half a second (measured 2026-09-25) and sits on the second card, which a
# swarm on the vLLM engine leaves idle. Empty switches the narrator off; a
# model outside the house is never taken.
SWARM_NARRATOR_MODEL = os.environ.get("MPA_SWARM_NARRATOR_MODEL", "qwen3:8b").strip()
SWARM_NARRATOR_OVERVIEW_S = float(os.environ.get("MPA_SWARM_NARRATOR_OVERVIEW_S", "10"))
# The swarm's board (2026-09-26): what a worker tells the OTHERS while they
# run. A worker with `share` writes a note — a place (report, page), a value,
# where something is or is not — to every direction or to one; each worker
# reads what is new for it before its next model call, and the finds a note
# names get numbers in the reader's own registry, so it can cite them. The
# page shows the board; nobody writes on it but the workers. Only a swarm of
# two or more workers has one; off = no tool, no prompt line.
SWARM_BOARD = _on("MPA_SWARM_BOARD", "1")
# What one note may run to, and how many finds it may name.
SWARM_NOTE_CHARS = int(os.environ.get("MPA_SWARM_NOTE_CHARS", "1200"))
SWARM_NOTE_FINDS = int(os.environ.get("MPA_SWARM_NOTE_FINDS", "12"))
# A finished worker's own answer on the page (2026-09-27): a worker is a
# search of its own, and a click on it shows what it found out — its whole
# answer, not the digest the lead reads, up to this many characters (cut at
# a word, said so). 0 = whole.
SWARM_ANSWER_CHARS = int(os.environ.get("MPA_SWARM_ANSWER_CHARS", "16000"))
# What one tool call of a worker brought, on the page (2026-09-27): its hits
# with the passage each matched, at most this many, and — where it has no
# hits — the head of what it read, this long. 12 since 2026-09-28: the largest
# page a tool returns (REPORT_LIMIT, FIGURE_BROWSE_LIMIT), so every hit a step
# counts is one the page can open (feedback: "volle Transparenz").
SWARM_OUTCOME_HITS = int(os.environ.get("MPA_SWARM_OUTCOME_HITS", "12"))
SWARM_OUTCOME_TEXT_CHARS = int(os.environ.get("MPA_SWARM_OUTCOME_TEXT_CHARS", "700"))
# What a worker said beside its tool calls, on the page (2026-10-15): its
# reasoning or its words, as a reasoning row of its work, at most this long
# (cut at a word). 0 = whole.
SWARM_THOUGHT_CHARS = int(os.environ.get("MPA_SWARM_THOUGHT_CHARS", "4000"))
# A worker takes stock (2026-09-27: "die Agenten suchen teilweise wirklich
# ewig"): after SWARM_STALL_STEPS calls in a row that brought nothing new it
# writes its answer, and after every SWARM_CHECKIN_STEPS steps it states in
# three lines where it stands (at most SWARM_CHECKIN_CHARS), shown on the
# page, and goes on from that Stand. Until 2026-11-29 it waited for the
# person at both points; now nobody is asked. 0 switches a trigger off.
SWARM_STALL_STEPS = int(os.environ.get("MPA_SWARM_STALL_STEPS", "4"))
SWARM_CHECKIN_STEPS = int(os.environ.get("MPA_SWARM_CHECKIN_STEPS", "12"))
SWARM_CHECKIN_CHARS = int(os.environ.get("MPA_SWARM_CHECKIN_CHARS", "600"))

PAGE_CHARS = 4000
SNIPPET_LIMIT = 8
REPORT_LIMIT = 12
FIGURE_BROWSE_LIMIT = 12        # "show me the graphics from report X" (no keyword)
THOUGHT_CHARS = 4000
TRACE_CHARS = 8000
MEMORY_MAX_NOTES = 200          # hard cap so a runaway loop cannot bloat state
MEMORY_NOTE_CHARS = 1000

# Compaction (context-window management). The effective window is the one
# the model will be sent to (llm.context_window: the num_ctx of an Ollama
# request, the declared --max-model-len of an OpenAI-compat service) — NOT a
# fixed 16k: raise MPA_OLLAMA_NUM_CTX or declare MPA_OPENAI_COMPAT_NUM_CTX
# for a big-context model and the trigger scales with it. When the estimated
# transcript exceeds TRIGGER * window, the oldest fat tool results are stubbed
# down until it is back under TARGET * window. The full tool output stays in
# the derivation trace / checkpoint, only the LLM-facing copy shrinks. Token
# estimate ~ characters / CHARS_PER_TOKEN.
#
# What is kept is counted in ROUNDS, not messages. It was six messages
# (2026-09-02), and a round with four searches is five messages — so the
# previous round was stubbed on every round, the agent had a one-round memory
# and searched the same thing again until MAX_STEPS ran out, and every stub
# rewrote the prompt's front, which is what a prefix cache is keyed on. Two
# rounds: the evidence the model is reasoning over and the round that led to
# it. If two rounds alone would still overflow, the older of them goes too.
COMPACT_TRIGGER_RATIO = float(os.environ.get("MPA_AGENT_COMPACT_TRIGGER", "0.7"))
COMPACT_TARGET_RATIO = float(os.environ.get("MPA_AGENT_COMPACT_TARGET", "0.5"))
COMPACT_KEEP_ROUNDS = int(os.environ.get("MPA_AGENT_COMPACT_KEEP_ROUNDS", "2"))
CHARS_PER_TOKEN = 4
# When the runner's own count (prompt + generated tokens) reaches this share of
# num_ctx, the window was full for that round: the answer may have been cut,
# and the estimate above was too generous for this transcript.
CONTEXT_FULL_RATIO = float(os.environ.get("MPA_AGENT_CONTEXT_FULL", "0.97"))

# -- a swarm result fits the window (2026-09-26) -------------------------------
# A round goes out with an OUTPUT budget (num_predict, `max_tokens` on a compat
# engine), and vLLM refuses a request whose prompt plus that budget exceed its
# window with a 400 instead of answering short. Live on 2026-09-26: five
# workers, 62 s, 205 sources, one delegate result of 59,537 tokens against a
# window of 65,536, and a lead asking for 6,000 more — the whole research lost
# in its synthesis round. Three layers keep that from happening again (graph.py
# and subagents.py); their constants live here.
#
# Layer 1 — a delegate result gets a budget from the lead's window: at most
# DELEGATE_RESULT_SHARE of it, never more than the window leaves beside the
# transcript and the round's own output, never less than
# DELEGATE_RESULT_MIN_TOKENS (a merge cut below that says nothing). Every
# worker's text gets a fair share of that budget, at least
# DELEGATE_WORKER_MIN_CHARS.
DELEGATE_RESULT_SHARE = float(os.environ.get("MPA_DELEGATE_RESULT_SHARE", "0.35"))
DELEGATE_RESULT_MIN_TOKENS = int(os.environ.get("MPA_DELEGATE_RESULT_MIN_TOKENS", "3000"))
DELEGATE_WORKER_MIN_CHARS = int(os.environ.get("MPA_DELEGATE_WORKER_MIN_CHARS", "800"))
# What every fit against the window keeps free: the chat template's own tokens
# and the rounding of the estimate.
WINDOW_MARGIN_TOKENS = int(os.environ.get("MPA_AGENT_WINDOW_MARGIN_TOKENS", "256"))
# Characters per token when a budget in TOKENS becomes one in CHARACTERS —
# deliberately below CHARS_PER_TOKEN (4, the estimate's English figure).
# German report text and JSON tool results tokenize denser, about three
# characters per token on qwen3's vocabulary; a budget that turned tokens into
# characters at four would hand the lead a third more than it bargained for,
# and the 400 above is what a third too much looks like. Erring short costs a
# few hundred characters of a worker's text; erring long costs the round.
WINDOW_CHARS_PER_TOKEN = int(os.environ.get("MPA_AGENT_WINDOW_CHARS_PER_TOKEN", "3"))
# Layer 2 — the round's output budget is clamped to what the window leaves,
# never below this: an answer of 768 tokens is a short answer, one of 100 is
# none. Where the window leaves less than this, the transcript is cut instead
# (layer 3, the retry after a refusal).
ROUND_PREDICT_MIN = int(os.environ.get("MPA_AGENT_ROUND_PREDICT_MIN", "768"))

# -- a worker hands back a digest (2026-09-26) ---------------------------------
# What a worker returns is a digest — findings with their [Quelle N], one line
# of evidence per source, what was not found, what stays open — not prose: the
# lead reads the cited pages itself, and five workers at SUBAGENT_NUM_PREDICT
# each were the 59k-token tool result of 2026-09-26. A final answer longer
# than SUBAGENT_DIGEST_CHARS is condensed ONCE by the same model, without
# tools, and cut at a word when that is not enough (subagents.run_subagent).
# About 1,500 tokens on qwen3's vocabulary (WINDOW_CHARS_PER_TOKEN): the
# 1,000-2,000 a subagent that acts as a filter hands back. 0 switches the
# step off (the merge's own cut, layer 1 above, stays).
SUBAGENT_DIGEST_CHARS = int(os.environ.get("MPA_SUBAGENT_DIGEST_CHARS", "4500"))
# The working memory a worker is handed at its start: the notes that share
# the most word stems with its subtask, at most this many and this long in
# all (subagents.select_notes). Every note of the research went into every
# worker's prompt before — up to MEMORY_MAX_NOTES × MEMORY_NOTE_CHARS.
SUBAGENT_MEMORY_NOTES = int(os.environ.get("MPA_SUBAGENT_MEMORY_NOTES", "12"))
SUBAGENT_MEMORY_CHARS = int(os.environ.get("MPA_SUBAGENT_MEMORY_CHARS", "6000"))
# What the memory tool lists: the newest this many notes, and a line that
# says how many older ones there are (tools.tool_memory_read).
MEMORY_LIST_MAX = int(os.environ.get("MPA_MEMORY_LIST_MAX", "40"))
# -- the running Stand of a research (2026-09-26) ------------------------------
# The compaction stubbed old tool results and nothing else: a research of
# twelve rounds kept two verbatim and forgot the rest, and a stored chat
# continued from its history was replayed whole. Now a small model keeps a
# STAND beside the transcript (agentgraph/stand.py) — question, findings,
# evidence with the transcript's own [Quelle N], open points, the person's
# notes, what was not found — folded round by round on a thread of its own,
# and the compaction swaps it in for the rounds it covers. The patterns are
# Anthropic's ("Effective context engineering for AI agents": compaction as a
# structured summary that keeps decisions, open points and identifiers and
# drops redundant tool output; compaction in the background; just-in-time
# retrieval through lightweight identifiers).
#
# The model: MPA_STAND_MODEL, empty = the swarm narrator's (qwen3:8b on the
# second card); a model outside the house is never taken (the Stand reads
# confidential reports). Empty AND no narrator switches the Stand off — the
# compaction then stubs as before.
STAND_MODEL = os.environ.get("MPA_STAND_MODEL", "").strip()
# What a Stand may be (num_predict of the fold), and what one fold is shown of
# a round: each tool result clipped to STAND_RESULT_CHARS, the whole digest to
# STAND_INPUT_CHARS — so a fold fits the small model's window (OLLAMA_NUM_CTX,
# 16k: ~1,500 tokens of Stand, ~10,000 of round at three characters a token).
STAND_TOKENS = int(os.environ.get("MPA_STAND_TOKENS", "1500"))
STAND_RESULT_CHARS = int(os.environ.get("MPA_STAND_RESULT_CHARS", "6000"))
STAND_INPUT_CHARS = int(os.environ.get("MPA_STAND_INPUT_CHARS", "30000"))
# A compaction that is over the trigger and finds a fold still in flight waits
# this long for it before it stubs: a fold takes a few seconds on the small
# model, a round takes tens, so the fold is normally there — and where it is
# not, a short wait beats forgetting the rounds.
STAND_WAIT_S = float(os.environ.get("MPA_STAND_WAIT_S", "5"))
# How many folds the folder keeps: the compaction leaves the newest
# COMPACT_KEEP_ROUNDS rounds verbatim, so the fold it can use is never the
# newest one.
STAND_HISTORY = int(os.environ.get("MPA_STAND_HISTORY", "4"))
# A stored chat continued from its history: over this share of the window the
# older turns are folded into a Stand first (synchronously, one fold per
# question/answer pair), and the last CHAT_REBUILD_KEEP_TURNS messages (two
# pairs) stay verbatim.
CHAT_REBUILD_STAND_RATIO = float(os.environ.get("MPA_CHAT_REBUILD_STAND_RATIO", "0.4"))
CHAT_REBUILD_KEEP_TURNS = int(os.environ.get("MPA_CHAT_REBUILD_KEEP_TURNS", "4"))

# -- an answer is checked against its pages (2026-10-13) ------------------------
# After an agent round that ended in an answer, every sentence that cites a
# page is checked against that page by a model that did not write the answer
# (agentgraph/verify.py): one question per (sentence, number), prefilled, on
# MPA_VERIFY_MODEL — empty = the Stand's model (the narrator's qwen3:8b),
# never a model outside the house; empty and no Stand model switches the
# check off. The evidence: "Cited but Not Verified" (2605.06635) measured
# 39-77 % of cited sentences carried by their page at >94 % valid links;
# "Reference hallucinations" (2604.03173) measured a check tool cutting bad
# citations 6-79x. At most VERIFY_MAX_CLAIMS claims a pass, each page shown
# to the model within VERIFY_PAGE_CHARS (the window around the best-matching
# sentence of a longer page), VERIFY_CONCURRENCY questions at once, each
# with VERIFY_TIMEOUT_S, the pass as a whole within VERIFY_BUDGET_S — the
# rest is unchecked, and said so. An unsupported sentence is corrected where
# it stands (2026-11-06, verify.mend), VERIFY_REPAIR_ROUNDS (one) times a
# turn, the corrections within VERIFY_MEND_BUDGET_S; the corrected sentences
# are checked once more and only marked.
VERIFY = _on("MPA_VERIFY", "1")
VERIFY_MODEL = os.environ.get("MPA_VERIFY_MODEL", "").strip()
VERIFY_MAX_CLAIMS = int(os.environ.get("MPA_VERIFY_MAX_CLAIMS", "24"))
VERIFY_PAGE_CHARS = int(os.environ.get("MPA_VERIFY_PAGE_CHARS", "6000"))
VERIFY_NUM_PREDICT = int(os.environ.get("MPA_VERIFY_NUM_PREDICT", "120"))
VERIFY_TIMEOUT_S = float(os.environ.get("MPA_VERIFY_TIMEOUT_S", "20"))
VERIFY_BUDGET_S = float(os.environ.get("MPA_VERIFY_BUDGET_S", "90"))
VERIFY_CONCURRENCY = int(os.environ.get("MPA_VERIFY_CONCURRENCY", "3"))
VERIFY_REPAIR_ROUNDS = int(os.environ.get("MPA_VERIFY_REPAIR_ROUNDS", "1"))
VERIFY_MEND_BUDGET_S = float(os.environ.get("MPA_VERIFY_MEND_BUDGET_S", "45"))

# -- the lead keeps a progress ledger (2026-10-13) --------------------------------
# After every round of tool calls the lead made, a small model judges from
# the round — its calls, what came back, how many new sources — whether the
# research moved (agentgraph/ledger.py; Magentic-One's progress ledger, MAST's
# "step repetition" as the most frequent failure of a multi-agent system).
# The judgement is one prefilled line; MPA_LEDGER_MODEL, empty = the Stand's
# model (in the deployment the agent's own 27B model, see the Helm values),
# never outside the house, empty and no Stand model = no ledger (the
# mechanical brake STALLED_ROUNDS stays). A round without a new source, or of
# repeats only, is dry without a model call (2026-12-04, ledger.mechanical). LEDGER_STALL_ROUNDS rounds in a row
# without progress put a note in front of the lead — plan anew, or answer.
# LEDGER_FORCE_ROUNDS dry rounds in a row force the answer.
LEDGER = _on("MPA_LEDGER", "1")
LEDGER_MODEL = os.environ.get("MPA_LEDGER_MODEL", "").strip()
LEDGER_STALL_ROUNDS = int(os.environ.get("MPA_LEDGER_STALL_ROUNDS", "2"))
LEDGER_FORCE_ROUNDS = int(os.environ.get("MPA_LEDGER_FORCE_ROUNDS", "4"))
LEDGER_TIMEOUT_S = float(os.environ.get("MPA_LEDGER_TIMEOUT_S", "10"))
LEDGER_NUM_PREDICT = int(os.environ.get("MPA_LEDGER_NUM_PREDICT", "96"))

# -- a worker carries its Stand, not its log (2026-10-13) --------------------------
# After it takes stock, the worker's conversation is folded: the
# task, every note the board gave it, the three lines it just
# wrote about where it stands, and the newest SWARM_FOLD_KEEP_ROUNDS rounds
# verbatim — IterResearch (2511.07327) measured an evolving report as the
# only memory at +19 pp over an append-only log as a prompt pattern alone;
# Continuous Context Management (2609.35540) measured that folding EVERY turn
# costs an untrained model, so a fold happens when it takes stock and
# nowhere else.
SWARM_FOLD = _on("MPA_SWARM_FOLD", "1")
SWARM_FOLD_KEEP_ROUNDS = int(os.environ.get("MPA_SWARM_FOLD_KEEP_ROUNDS", "2"))

# -- a note on the board says what it is (2026-10-13) ------------------------------
# What the lead reads of the board under the workers' digests: the notes of
# the kinds that need settling (a contradiction, an open question), within
# this many characters. Kosmos (2511.02824) measured observed statements at
# 85 % accurate and interpreted ones at 58 %: a note says which it is.
SWARM_BOARD_DIGEST_CHARS = int(os.environ.get("MPA_SWARM_BOARD_DIGEST_CHARS", "2000"))

# Checkpoint store. Local SQLite file by default (NOT the index DB — keeps
# data/mpa.db clean); Postgres in the deploy via the same store config.
# Anchored at the repository root like data/mpa.db: a relative default lands
# wherever the process happens to start (python/app/data/, untracked).
CHECKPOINT_SQLITE = os.environ.get(
    "MPA_AGENT_CHECKPOINT_DB",
    str(PROJECT_ROOT / "data" / "agent_checkpoints.db"))

__all__ = ["OLLAMA_BASE", "OLLAMA_CHAT_MODEL", "OLLAMA_KEEP_ALIVE", "OLLAMA_NUM_CTX",
           "AGENT_MODEL", "AGENT_THINK", "MAX_STEPS", "NUM_PREDICT",
           "NUM_PREDICT_THINK", "SUBAGENT_NUM_PREDICT",
           "SUBAGENT_MODEL", "TIER_SWARM", "TIER_MANUAL",
           "SWARM_FANOUT_MIN", "SWARM_FANOUT_MAX",
           "SWARM_WORKER_THINK", "SWARM_WORKER_MAX_STEPS",
           "SWARM_LIVE_MAX_STEPS", "SWARM_REPORT_EVERY",
           "SWARM_REPORT_CHARS", "SWARM_REPORT_KEEP_RESULTS",
           "SWARM_CONCURRENCY_COMPAT", "SWARM_CONCURRENCY_OLLAMA",
           "SWARM_MAX_ACTIVE", "SWARM_FINISH_WAIT_S", "PAGE_CHARS",
           "SNIPPET_LIMIT", "REPORT_LIMIT", "FIGURE_BROWSE_LIMIT",
           "THOUGHT_CHARS", "TRACE_CHARS",
           "MEMORY_MAX_NOTES", "MEMORY_NOTE_CHARS",
           "DELEGATE_RESULT_SHARE", "DELEGATE_RESULT_MIN_TOKENS",
           "DELEGATE_WORKER_MIN_CHARS", "WINDOW_MARGIN_TOKENS",
           "WINDOW_CHARS_PER_TOKEN", "ROUND_PREDICT_MIN",
           "SUBAGENT_DIGEST_CHARS", "SUBAGENT_MEMORY_NOTES",
           "SUBAGENT_MEMORY_CHARS", "MEMORY_LIST_MAX",
           "STAND_MODEL", "STAND_TOKENS", "STAND_RESULT_CHARS",
           "STAND_INPUT_CHARS", "STAND_WAIT_S", "STAND_HISTORY",
           "CHAT_REBUILD_STAND_RATIO", "CHAT_REBUILD_KEEP_TURNS",
           "VERIFY", "VERIFY_MODEL", "VERIFY_MAX_CLAIMS", "VERIFY_PAGE_CHARS",
           "VERIFY_NUM_PREDICT", "VERIFY_TIMEOUT_S", "VERIFY_BUDGET_S",
           "VERIFY_CONCURRENCY", "VERIFY_REPAIR_ROUNDS", "VERIFY_MEND_BUDGET_S",
           "LEDGER", "LEDGER_MODEL", "LEDGER_STALL_ROUNDS", "LEDGER_FORCE_ROUNDS",
           "LEDGER_TIMEOUT_S", "LEDGER_NUM_PREDICT",
           "SWARM_FOLD",
           "SWARM_FOLD_KEEP_ROUNDS", "SWARM_BOARD_DIGEST_CHARS",
           "CHECKPOINT_SQLITE", "S"]


# -- new bilingual strings (existing agent.* keys are reused from backend.i18n) --
_STRINGS = {
    "mem.saved": {"de": "Notiz gespeichert ({n} im Arbeitsspeicher).",
                  "en": "Note saved ({n} in working memory)."},
    "mem.empty": {"de": "Arbeitsspeicher ist leer.",
                  "en": "Working memory is empty."},
    "mem.list_head": {"de": "Arbeitsspeicher ({n} Notizen):",
                      "en": "Working memory ({n} notes):"},
    "mem.too_long": {"de": " (gekürzt)", "en": " (truncated)"},
    # -- a worker hands back a digest (2026-09-26) --------------------------
    # The head of the notes a worker is handed when they had to be chosen
    # for its subtask (subagents.select_notes), and the tail of the lead's
    # own list when it shows only the newest MEMORY_LIST_MAX.
    "mem.list_selected": {
        "de": "{shown} von {total} Notizen des Leitagenten, die zur"
              " Teilaufgabe passen:",
        "en": "{shown} of {total} notes of the lead agent that fit the"
              " subtask:"},
    "mem.list_more": {
        "de": "Dazu {rest} ältere Notizen, hier nicht gezeigt.",
        "en": "Plus {rest} older notes, not shown here."},
    "search.mode.hybrid": {
        "de": "Stichwort- und Bedeutungssuche zusammengeführt",
        "en": "keyword and semantic search fused"},
    "search.mode.dense": {"de": "reine Bedeutungssuche",
                          "en": "semantic search only"},
    "search.no_vectors": {
        "de": "keine Vektoren für diese Konfiguration vorhanden — Stichwortsuche",
        "en": "no vectors for this configuration yet — keyword search"},
    "search.dense_failed": {
        "de": "Bedeutungssuche nicht verfügbar — Stichwortsuche",
        "en": "semantic search unavailable — keyword search"},
    "search.channels": {
        "de": "Kanäle: {parts}",
        "en": "channels: {parts}"},
    "search.channel.bm25": {"de": "Stichwortsuche", "en": "keyword"},
    "search.channel.dense": {"de": "Bedeutungssuche Seiten",
                             "en": "semantic pages"},
    "search.channel.evidence": {"de": "Bedeutungssuche Evidenzeinheiten",
                                "en": "semantic evidence units"},
    "search.channel.visual": {"de": "visuelle Suche", "en": "visual"},
    "search.channel.failed": {"de": "nicht verfügbar", "en": "unavailable"},
    "search.rerank": {
        "de": "Reranking: {n} Kandidaten, {model}, {s} s",
        "en": "reranking: {n} candidates, {model}, {s} s"},
    # Under a search whose best cross-encoder score is low (2026-11-29): no
    # candidate clearly answers — a prompt change of reranked searches only.
    "search.rerank_weak": {
        "de": "Hinweis: Das Reranking stuft keinen dieser Treffer als klare"
              " Antwort ein (bestes Urteil {score} von 1). Versuche andere"
              " Begriffe, einen bestimmten Bericht oder eine Seite, die ein"
              " Treffer nennt. Findet sich auch dann nichts, ist es womöglich"
              " nicht oder nur oberflächlich im Bestand erschlossen — sag das,"
              " statt aus dem am wenigsten schlechten Treffer zu antworten.",
        "en": "Note: the reranking judges none of these hits a clear answer"
              " (best score {score} of 1). Try other terms, a specific report"
              " or a page a hit names. If nothing turns up then either, it may"
              " not be in the holdings, or only analysed superficially — say"
              " so instead of answering from the least bad hit."},
    "search.rerank_failed": {
        "de": "Reranker nicht verfügbar — fusionierte Reihenfolge beibehalten "
              "({error})",
        "en": "reranker unavailable — fused order kept ({error})"},
    "finalize.instruction": {
        "de": "Beende die Recherche jetzt. Beantworte die Ausgangsfrage"
              " abschließend allein aus den bereits gesammelten Belegen und"
              " belege wie gewohnt mit [Quelle N]. Rufe KEINE Werkzeuge mehr auf;"
              " wenn etwas offen bleibt, benenne es kurz, statt weiterzusuchen.",
        "en": "End the research now. Give a final answer to the original question"
              " using only the evidence already gathered, cited as usual with"
              " [Quelle N]. Do NOT call any more tools; if something stays open,"
              " name it briefly instead of searching on."},
    "steer.note": {
        "de": "Zwischenruf des Nutzers zur laufenden Recherche: {text}\n\n"
              "Richte dich danach und arbeite weiter. Das ist keine neue Frage,"
              " sondern eine Korrektur des Kurses — was du schon belegt hast,"
              " bleibt gültig.",
        "en": "The user interjects in the running research: {text}\n\n"
              "Follow it and carry on. This is not a new question but a course"
              " correction — what you have already established stays valid."},
    "steer.aborted_tool": {
        "de": "[Werkzeugaufruf abgebrochen — der Nutzer hat eingegriffen]",
        "en": "[tool call aborted — the user interjected]"},
    "round.empty": {
        "de": "[Das Modell hat die Runde ohne Antwort und ohne Werkzeugaufruf"
              " beendet — die Antwort wurde ohne Werkzeuge aus den bereits"
              " gesammelten Belegen erzwungen.]",
        "en": "[The model ended the round with neither an answer nor a tool"
              " call — the answer was forced without tools, from the evidence"
              " already gathered.]"},
    "round.think_budget": {
        "de": "[Das Denkbudget war erschöpft ({tokens} Token), bevor eine Antwort"
              " entstand — die Antwort wurde ohne Nachdenken aus den bereits"
              " gesammelten Belegen erzwungen.]",
        "en": "[The thinking budget ran out ({tokens} tokens) before an answer"
              " emerged — the answer was forced without reasoning, from the"
              " evidence already gathered.]"},
    "round.answer_cut": {
        "de": "[Die Antwort wurde am Ausgabelimit abgeschnitten ({tokens} Token)"
              " — das Modell setzt sie fort.]",
        "en": "[The answer hit the output limit ({tokens} tokens) — the model"
              " continues it.]"},
    "round.answer_cut_final": {
        "de": "[Die Antwort wurde am Ausgabelimit abgeschnitten ({tokens} Token)"
              " und bleibt unvollständig.]",
        "en": "[The answer hit the output limit ({tokens} tokens) and remains"
              " incomplete.]"},
    "round.context_full": {
        "de": "[Das Kontextfenster war voll ({used} von {ctx} Token) — die"
              " Antwort kann unvollständig sein. Frühere Werkzeug-Ergebnisse"
              " werden für die nächste Runde gekürzt.]",
        "en": "[The context window was full ({used} of {ctx} tokens) — the"
              " answer may be incomplete. Earlier tool results are trimmed for"
              " the next round.]"},
    "round.continue": {
        "de": "Deine Antwort wurde am Ausgabelimit abgeschnitten. Setze sie"
              " exakt an der Abbruchstelle fort — notfalls mitten im Satz —,"
              " wiederhole nichts bereits Geschriebenes und bringe sie zu Ende."
              " Belege weiterhin mit [Quelle N].",
        "en": "Your answer was cut off at the output limit. Continue exactly"
              " where it broke off — mid-sentence if need be —, repeat nothing"
              " already written, and bring it to a close. Keep citing with"
              " [Quelle N]."},
    "round.tool_call_broken": {
        "de": "[Das Modell hat einen Werkzeugaufruf mit unvollständigen"
              " Argumenten gebaut — die Runde wurde ohne Werkzeuge aus den"
              " bereits gesammelten Belegen zu Ende geführt.]",
        "en": "[The model built a tool call with incomplete arguments — the"
              " round was finished without tools, from the evidence already"
              " gathered.]"},
    "round.upstream_failure": {
        "de": "Der Modell-Dienst hat zweimal eine Verbindungsstörung gemeldet."
              " Bitte die Anfrage erneut senden.",
        "en": "The model service reported a connection failure twice. Please"
              " send the request again."},
    # -- a swarm result fits the window (2026-09-26) -----------------------
    # What the person reads in the timeline when a round had to be fitted
    # into the window: what happened, and what still holds.
    "round.window_output": {
        "de": "[Das Kontextfenster ist fast voll ({prompt} von {window} Token"
              " belegt) — das Ausgabebudget dieser Runde ist auf {tokens}"
              " Token begrenzt. Die Belege bleiben registriert.]",
        "en": "[The context window is nearly full ({prompt} of {window} tokens"
              " taken) — this round's output budget is limited to {tokens}"
              " tokens. The sources stay registered.]"},
    "round.window_clipped": {
        "de": "[Der Modell-Dienst hat die Runde abgewiesen: {input} Token"
              " Eingabe bei einem Fenster von {window}. Das jüngste"
              " Werkzeug-Ergebnis wurde um {cut} Zeichen gekürzt und die Runde"
              " einmal mit {tokens} Ausgabe-Token wiederholt. Die Quellen"
              " bleiben registriert, die zitierten Seiten lesbar.]",
        "en": "[The model service refused the round: {input} input tokens"
              " against a window of {window}. The newest tool result was"
              " clipped by {cut} characters and the round retried once with"
              " {tokens} output tokens. The sources stay registered, the cited"
              " pages readable.]"},
    "finalize.aborted_tool": {
        "de": "[Werkzeugaufruf abgebrochen — es wird jetzt mit dem Zwischenstand"
              " geantwortet]",
        "en": "[tool call aborted — answering with the interim result now]"},
    # A worker out of steps hands back what it found, like a stopped one
    # (subagents._partial); it used to hand back only a note that it had
    # nothing ("subagent.exhausted", before 2026-09-25).
    "subagent.exhausted_partial": {
        "de": "(Schrittbudget erschöpft nach {steps} Schritten, kein"
              " abschließendes Ergebnis — Teilergebnis)",
        "en": "(step budget spent after {steps} steps, no final result —"
              " partial result)"},
    "compact.stub": {
        "de": "[frühes Werkzeug-Ergebnis gekürzt, um das Kontextfenster zu"
              " entlasten — bei Bedarf erneut suchen/lesen]",
        "en": "[earlier tool result trimmed to relieve the context window —"
              " search/read again if needed]"},
    # The tail of a tool result the round's retry had to cut (graph, layer 3
    # of 2026-09-26): read by the model in the transcript and by the person
    # in the derivation.
    "compact.window": {
        "de": "[Werkzeug-Ergebnis von {before} auf {after} Zeichen gekürzt,"
              " damit die Runde ins Kontextfenster passt — die Quellen bleiben"
              " registriert, bei Bedarf die zitierte Seite erneut lesen.]",
        "en": "[Tool result clipped from {before} to {after} characters so the"
              " round fits the context window — the sources stay registered;"
              " read the cited page again if needed.]"},
    # -- the running Stand (2026-09-26) -------------------------------------
    # The fold: what the small model is told, what it is shown, and the
    # block that stands in the transcript for the rounds it covers. The
    # section names are part of the prompt; the numbers guard is in code.
    "stand.system": {
        "de": "Du führst den Stand einer laufenden Recherche in den"
              " Berichten der MPA Stuttgart.{holdings} Du bekommst den"
              " bisherigen Stand und die jüngste Runde des Recherche-Agenten"
              " (seine Aufrufe, die Ergebnisse, Nachrichten der Person) und"
              " schreibst den neuen Stand: alles Wesentliche aus beiden,"
              " verdichtet, ohne Wiederholung.\n\n"
              "Antworte NUR mit dem Stand in genau dieser Gliederung, ohne"
              " Einleitung und ohne Text danach:\n"
              "FRAGE: <die Frage der Person, und was sie seither präzisiert hat>\n"
              "ERKENNTNISSE:\n"
              "- <belegte Aussage mit ihrem Beleg [Quelle N]>\n"
              "BELEGE:\n"
              "- [Quelle N] <Datei, Stelle>: <was dort steht, ein Satz>\n"
              "OFFEN:\n"
              "- <was noch fehlt oder als Nächstes zu prüfen ist>\n"
              "HINWEISE DER PERSON:\n"
              "- <Zwischenrufe, Vorgaben, Antworten der Person; sonst: keine>\n"
              "NICHT GEFUNDEN:\n"
              "- <wonach vergeblich gesucht wurde; sonst: nichts>\n\n"
              "Regeln:\n"
              "- Quellennummern [Quelle N] NUR so übernehmen, wie sie im"
              " bisherigen Stand oder in der Runde stehen. Erfinde keine"
              " Nummer und ändere keine.\n"
              "- Konkrete Werte, Berichtsnummern, Normen und Stellen"
              " behalten; ein Werkzeug-Ergebnis nicht abschreiben, sondern"
              " verdichten.\n"
              "- Was der bisherige Stand hatte, bleibt, außer die Runde"
              " widerlegt es — dann sage das.\n"
              "- Höchstens etwa 300 Wörter. Schreibe auf Deutsch.",
        "en": "You keep the Stand of a running research in the reports of"
              " MPA Stuttgart.{holdings} You are given the Stand so far and"
              " the research agent's newest round (its calls, the results,"
              " messages from the person) and write the new Stand:"
              " everything essential from both, condensed, without"
              " repetition.\n\n"
              "Answer ONLY with the Stand in exactly this structure, no"
              " preamble and no text after it:\n"
              "QUESTION: <the person's question, and what they specified since>\n"
              "FINDINGS:\n"
              "- <a backed statement with its evidence [Quelle N]>\n"
              "EVIDENCE:\n"
              "- [Quelle N] <file, place>: <what it says, one sentence>\n"
              "OPEN:\n"
              "- <what is still missing or to be checked next>\n"
              "NOTES FROM THE PERSON:\n"
              "- <interjections, instructions, answers of the person; else: none>\n"
              "NOT FOUND:\n"
              "- <what was searched for in vain; else: nothing>\n\n"
              "Rules:\n"
              "- Take source numbers [Quelle N] ONLY as they stand in the"
              " Stand so far or in the round. Never invent a number, never"
              " change one.\n"
              "- Keep concrete values, report numbers, standards and places;"
              " do not copy a tool result, condense it.\n"
              "- What the Stand so far held stays, unless the round refutes"
              " it — then say so.\n"
              "- At most about 300 words. Write in English."},
    "stand.prefill": {"de": "FRAGE: ", "en": "QUESTION: "},
    "stand.previous": {"de": "Bisheriger Stand:\n{text}",
                       "en": "Stand so far:\n{text}"},
    "stand.none": {"de": "Bisheriger Stand: noch keiner — dies ist die erste Runde.",
                   "en": "Stand so far: none yet — this is the first round."},
    "stand.round": {"de": "\nRunde {n}:", "en": "\nRound {n}:"},
    "stand.comment": {"de": "Kommentar des Agenten: {text}",
                      "en": "The agent's comment: {text}"},
    "stand.call": {"de": "Aufruf: {tool}({args})", "en": "Call: {tool}({args})"},
    "stand.result": {"de": "Ergebnis von {tool}:\n{text}",
                     "en": "Result of {tool}:\n{text}"},
    "stand.answer": {"de": "Antwort des Agenten: {text}",
                     "en": "The agent's answer: {text}"},
    "stand.note": {"de": "Nachricht der Person: {text}",
                   "en": "Message from the person: {text}"},
    "stand.clipped": {"de": "[… gekürzt, {cut} Zeichen ausgelassen]",
                      "en": "[… clipped, {cut} characters left out]"},
    # What stands in the transcript for the folded rounds: read by the model
    # as a user message right after the question.
    "stand.block": {
        "de": "[Verlauf verdichtet: Die Runden 1–{rounds} dieser Recherche"
              " stehen hier als Stand, geschrieben von {model} in {s} s. Die"
              " Quellennummern darin gelten weiter; die zitierten Seiten"
              " lassen sich mit read_page erneut lesen, und wo ein Detail"
              " fehlt, suche erneut.]\n\n{text}",
        "en": "[History condensed: rounds 1–{rounds} of this research stand"
              " here as a Stand, written by {model} in {s} s. The source"
              " numbers in it still hold; the cited pages can be read again"
              " with read_page, and where a detail is missing, search"
              " again.]\n\n{text}"},
    # -- an answer is checked against its pages (2026-10-13) ----------------
    # The verifier: what it is, what it is shown, the prefilled start of its
    # answer. A SEPARATE prompt, skeptical by design (Anthropic, harness
    # notes 2026-03: self-grading is lenient). The verdict words are read in
    # both languages (verify._WORDS).
    "verify.system": {
        "de": "Du prüfst Zitate eines Recherche-Assistenten über die"
              " Berichte der MPA Stuttgart.{holdings} Du bekommst EINEN Satz"
              " der Antwort und den Text der Seite, die er als Beleg nennt."
              " Entscheide streng, ob die Seite den Satz trägt:\n"
              "- gestützt: die Seite sagt das, was der Satz behauptet —"
              " Werte, Bezeichnungen und Einschränkungen stimmen überein.\n"
              "- teilweise: die Seite trägt einen Teil des Satzes; ein Wert"
              " weicht ab, eine Einschränkung fehlt, oder nur ein Teil der"
              " Aussage steht dort.\n"
              "- nicht gestützt: die Seite sagt etwas anderes oder nichts"
              " zu dieser Aussage.\n"
              "Prüfe nicht, ob der Satz wahr ist, sondern ob DIESE Seite ihn"
              " trägt. Zweifel sind „teilweise“, nie „gestützt“. Antworte in"
              " genau zwei Zeilen, ohne Einleitung:\n"
              "URTEIL: gestützt | teilweise | nicht gestützt\n"
              "BELEG: <der Wortlaut der Seite, der das Urteil trägt, höchstens"
              " zwei Sätze; bei „nicht gestützt“ was die Seite stattdessen"
              " sagt, oder „keiner“>",
        "en": "You check the citations of a research assistant over the"
              " reports of MPA Stuttgart.{holdings} You are given ONE sentence of"
              " the answer and the text of the page it cites as evidence."
              " Decide strictly whether the page carries the sentence:\n"
              "- gestützt (supported): the page says what the sentence claims"
              " — values, names and qualifications agree.\n"
              "- teilweise (partial): the page carries part of the sentence; a"
              " value differs, a qualification is missing, or only part of the"
              " statement is there.\n"
              "- nicht gestützt (unsupported): the page says something else,"
              " or nothing about this statement.\n"
              "Do not judge whether the sentence is true, only whether THIS"
              " page carries it. Doubt is partial, never supported. Answer in"
              " exactly two lines, no preamble:\n"
              "URTEIL: gestützt | teilweise | nicht gestützt\n"
              "BELEG: <the page's own words that carry the verdict, at most"
              " two sentences; for unsupported, what the page says instead,"
              " or none>"},
    "verify.user": {
        "de": "Satz der Antwort:\n{claim}\n\nZitierte Seite ({where}):\n{text}",
        "en": "Sentence of the answer:\n{claim}\n\nCited page ({where}):\n{text}"},
    # A claim that is one part of a sentence with several citations: the
    # whole sentence for context, and the rule for a bracket that names
    # several pages at once (2026-10-13, after the live table row).
    "verify.user_context": {
        "de": "Zur Einordnung der ganze Satz; seine übrigen Belege gehören"
              " zu anderen Seiten, geprüft wird nur der Satzteil unten:\n"
              "{sentence}",
        "en": "The whole sentence, for context; its other citations belong"
              " to other pages, only the part below is checked:\n{sentence}"},
    "verify.user_shared": {
        "de": "Hinweis: Die Stelle fasst {n} weitere Seiten mit dieser zusammen."
              " Diese Seite muss nicht alles tragen. Steht einer der genannten"
              " Werte oder Bereiche auf ihr, ist der Satzteil gestützt; stimmt"
              " ihr Wert nur ungefähr, teilweise; kommt keiner ihrer Werte vor,"
              " nicht gestützt.",
        "en": "Note: the place sums up {n} more pages with this one. This page"
              " need not carry everything. If one of the values or ranges named"
              " stands on it, the part is supported; if its value only roughly"
              " agrees, partial; if none of its values appears, unsupported."},
    "verify.prefill": {"de": "URTEIL: ", "en": "URTEIL: "},
    # The lead is told which sentences their pages do not carry, and writes
    # the answer again — a prompt change of the repair round.
    # The correction of an unsupported sentence where it stands (2026-11-06,
    # verify.mend): the system prompt is the group's to rewrite
    # (research_prompts, slug "mend").
    "verify.mend": {
        "de": "Du korrigierst einen Satz in der Antwort eines"
              " Recherche-Assistenten über die Berichte der MPA Stuttgart."
              "{holdings} Eine Prüfung hat ergeben, dass die zitierte Seite"
              " den Satz nicht trägt. Du bekommst den Satz, was die Prüfung"
              " auf der Seite fand, und den Text der Seite. Schreibe den Satz"
              " so um, dass die Seite ihn trägt:\n"
              "- Korrigiere Werte, Bezeichnungen und Einschränkungen nach dem"
              " Wortlaut der Seite.\n"
              "- Behalte jede Klammer [Quelle N], deren Seite ihren Teil"
              " trägt; streiche eine Klammer, deren Seite nichts dazu sagt."
              " Erfinde keine neue Nummer.\n"
              "- Behalte die Form des Satzes: Sprache, Markdown, Formeln,"
              " Listenzeichen.\n"
              "- Trägt die Seite nichts von dem Satz, antworte nur: STREICHEN\n"
              "Antworte nur mit dem korrigierten Satz in einer Zeile, ohne"
              " Einleitung, ohne Anführungszeichen, ohne Kommentar.",
        "en": "You correct one sentence in the answer of a research assistant"
              " over the reports of MPA Stuttgart.{holdings} A check found that"
              " the cited page does not carry the sentence. You are given the"
              " sentence, what the check found on the page, and the page's"
              " text. Rewrite the sentence so that the page carries it:\n"
              "- Correct values, names and qualifications to the page's own"
              " words.\n"
              "- Keep every bracket [Quelle N] whose page carries its part;"
              " drop a bracket whose page says nothing about it. Never invent"
              " a new number.\n"
              "- Keep the sentence's form: language, markdown, formulas, list"
              " markers.\n"
              "- If the page carries nothing of the sentence, answer only:"
              " DELETE\n"
              "Answer with the corrected sentence alone, on one line, no"
              " preamble, no quotation marks, no comment."},
    "verify.mend_user": {
        "de": "Satz:\n{sentence}\n\n{pages}",
        "en": "Sentence:\n{sentence}\n\n{pages}"},
    "verify.mend_page": {
        "de": "[Quelle {no}] ({where}) — die Prüfung fand: {says}\n"
              "Text der Seite:\n{text}",
        "en": "[Quelle {no}] ({where}) — the check found: {says}\n"
              "Text of the page:\n{text}"},
    "verify.mend_cell": {
        "de": "Der Satz ist eine Zelle einer Tabelle und wird mit seiner Zeile"
              " gelesen als: {read_as}\nAntworte nur mit dem Inhalt der Zelle.",
        "en": "The sentence is a cell of a table and is read with its row as:"
              " {read_as}\nAnswer with the content of the cell alone."},
    "verify.mend_silent": {
        "de": "die Seite sagt dazu nichts",
        "en": "the page says nothing about it"},
    # A claim settled by the value check (2026-12-04): the numbers the page
    # does not carry, as the claim wrote them.
    "verify.mend_value": {
        "de": "diese Werte stehen nicht auf der Seite: {values}",
        "en": "these values do not stand on the page: {values}"},
    # -- the lead keeps a progress ledger (2026-10-13) ------------------------
    # The ledger model: what it is, what it is shown, the prefilled line it
    # continues (ledger.PREFILL). Model-facing; the keys are read in both
    # languages (ledger.parse).
    "ledger.system": {
        "de": "Du führst das Fortschrittsbuch einer laufenden Recherche in"
              " den Berichten der MPA Stuttgart.{holdings} Du bekommst die"
              " Frage, die letzten Einträge des Buchs und die jüngste Runde"
              " des Recherche-Agenten: seine Aufrufe, den Anfang jedes"
              " Ergebnisses und wie viele neue Quellen die Runde registriert"
              " hat.\n\n"
              "Antworte mit GENAU EINER Zeile in genau diesem Format, ohne"
              " Erklärung, ohne Text davor oder danach:\n"
              "BUCH: fortschritt=ja | schleife=nein | fehlt=<was zur Antwort"
              " noch fehlt, höchstens 15 Wörter> | nächstes=<was die Runde"
              " nahelegt, höchstens 12 Wörter>\n\n"
              "- fortschritt=ja, wenn die Runde der Antwort näher gebracht"
              " hat: eine neue Quelle, ein Wert, eine Stelle, ein"
              " Ausschluss. fortschritt=nein, wenn sie nichts gebracht hat,"
              " was das Buch nicht schon hatte.\n"
              "- schleife=ja, wenn die Runde im Kern wiederholt, was eine"
              " frühere Runde schon getan hat — gleiche Suche in anderen"
              " Worten, dieselbe Seite noch einmal ohne neuen Befund.\n"
              "- fehlt=nichts, wenn die Frage beantwortbar ist.\n"
              "Urteile ehrlich; eine Runde ohne neue Quelle kann trotzdem"
              " Fortschritt sein, wenn sie einen Wert nachgelesen hat.",
        "en": "You keep the progress ledger of a running research in the"
              " reports of MPA Stuttgart.{holdings} You are given the"
              " question, the newest entries of the ledger and the research"
              " agent's newest round: its calls, the head of each result and"
              " how many new sources the round registered.\n\n"
              "Answer with EXACTLY ONE line in exactly this format, no"
              " explanation, no text before or after:\n"
              "BUCH: fortschritt=ja | schleife=nein | fehlt=<what the answer"
              " still lacks, at most 15 words> | nächstes=<what the round"
              " suggests next, at most 12 words>\n\n"
              "- fortschritt=ja when the round brought the answer nearer: a"
              " new source, a value, a place, an exclusion. fortschritt=nein"
              " when it brought nothing the ledger did not have.\n"
              "- schleife=ja when the round essentially repeats what an"
              " earlier round did — the same search in other words, the same"
              " page again without a new finding.\n"
              "- fehlt=nichts when the question can be answered.\n"
              "Judge honestly; a round without a new source can still be"
              " progress when it read a value."},
    "ledger.question": {"de": "Frage des Nutzers: {question}",
                        "en": "The user asked: {question}"},
    "ledger.previous": {"de": "\nDas Buch bisher:", "en": "\nThe ledger so far:"},
    "ledger.previous_line": {
        "de": "- Runde {round}: fortschritt={progress}, schleife={loop},"
              " fehlt={missing}, nächstes={next}",
        "en": "- round {round}: progress={progress}, loop={loop},"
              " missing={missing}, next={next}"},
    "ledger.moves": {"de": "\nDie jüngste Runde ({n} Aufrufe):",
                     "en": "\nThe newest round ({n} calls):"},
    "ledger.move": {"de": "- {tool}({args}) → {count} Treffer: {result}",
                    "en": "- {tool}({args}) → {count} hits: {result}"},
    "ledger.sources": {"de": "Neue Quellen in dieser Runde: {n}",
                       "en": "New sources in this round: {n}"},
    "ledger.yes": {"de": "ja", "en": "yes"},
    "ledger.no": {"de": "nein", "en": "no"},
    "ledger.missing_unsaid": {"de": "(nicht gesagt)", "en": "(not said)"},
    # The note in front of the lead when the ledger says the research
    # stands still — a prompt change of the stalled research.
    "ledger.replan": {
        "de": "Fortschrittsbuch (automatische Prüfung): die letzten {n}"
              " Runden haben die Recherche nicht vorangebracht. Was noch"
              " fehlt: {missing}. Entscheide jetzt: Entweder antworte aus dem,"
              " was belegt ist, und benenne, was fehlt — oder wähle einen"
              " anderen Weg als bisher (andere Begriffe, ein anderer Bericht,"
              " eine andere Seite). Keine Suche, die du schon gemacht hast.",
        "en": "Progress ledger (automatic check): the last {n} rounds have not"
              " moved the research forward. Still missing: {missing}. Decide"
              " now: either answer from what is backed and name what is"
              " missing — or take a different way than before (other terms,"
              " another report, another page). No search you have already"
              " made."},
    "ledger.replan_swarm": {
        "de": "Fortschrittsbuch (automatische Prüfung): die letzten {n}"
              " Runden haben die Recherche nicht vorangebracht. Was noch"
              " fehlt: {missing}. Entscheide jetzt: Entweder antworte aus dem,"
              " was belegt ist, und benenne, was fehlt — oder plane neu:"
              " rufe delegate mit neuen, anders angesetzten Teilaufgaben auf,"
              " die genau das Fehlende suchen; keine Richtung, die ein Worker"
              " schon hatte.",
        "en": "Progress ledger (automatic check): the last {n} rounds have not"
              " moved the research forward. Still missing: {missing}. Decide"
              " now: either answer from what is backed and name what is"
              " missing — or plan anew: call delegate with new, differently"
              " framed subtasks that search for exactly what is missing; no"
              " direction a worker already had."},
    # The finds several workers cited on their own (2026-11-29), fused by
    # rank — a prompt change of the merged swarm result.
    "delegate.agreed": {
        "de": "Von mehreren Workern unabhängig belegt (zuerst lesen): {finds}",
        "en": "Cited by several workers independently (read first): {finds}"},
    "delegate.agreed_find": {
        "de": "[Quelle {n}] ({workers} Worker)",
        "en": "[Quelle {n}] ({workers} workers)"},
    "delegate.need_tasks": {
        "de": "Mindestens eine Teilaufgabe angeben (tasks).",
        "en": "Give at least one subtask (tasks)."},
    # The head of a merged result (2026-09-26): every find is registered,
    # and where a value or a wording matters the lead reads the cited page
    # itself instead of trusting a digest's paraphrase.
    "delegate.head": {
        "de": "Ergebnisse von {n} Subagenten (alle Funde sind registriert;"
              " wo ein Wert oder ein Wortlaut zählt, die zitierte Seite mit"
              " read_page selbst lesen):",
        "en": "Results from {n} subagents (every find is registered; where a"
              " value or a wording matters, read the cited page yourself with"
              " read_page):"},
    "delegate.sub_label": {"de": "Subagent {i} — {task}",
                           "en": "Subagent {i} — {task}"},
    "delegate.sub_failed": {"de": "(Subagent fehlgeschlagen: {error})",
                            "en": "(subagent failed: {error})"},
    # The tail of a worker's text the merge had to cut to its share of the
    # lead's window (subagents.run_delegate, layer 1 of 2026-09-26). The
    # registry is untouched: every number in the kept part stays valid.
    "delegate.clipped": {
        "de": "[Ergebnis gekürzt: {kept} von {total} Zeichen übernommen, damit"
              " die Zusammenführung ins Kontextfenster passt. Alle Quellen"
              " dieses Workers sind registriert und bleiben zitierbar; die"
              " zitierten Seiten lassen sich mit read_page nachlesen.]",
        "en": "[Result clipped: {kept} of {total} characters kept so the merge"
              " fits the context window. Every source of this worker is"
              " registered and stays citable; the cited pages can be read with"
              " read_page.]"},
    # A worker's final answer is a DIGEST (2026-09-26): findings with their
    # [Quelle N], one line of evidence per source, what was not found, what
    # stays open — not prose; the lead reads the cited pages itself. The tool
    # names are the ones `tools.subagent_tools` announces.
    "subagent.system": {
        "de": "Du bist ein Subagent für EINE eng umrissene Teilaufgabe einer"
              " Recherche in den Berichten der MPA Stuttgart.{holdings}"
              " Nutze die Werkzeuge (search, search_document,"
              " find_figures, read_page, document_info, memory_write,"
              " memory_read), arbeite die Teilaufgabe ab und gib als"
              " ABSCHLIESSENDE Antwort einen Digest in der Sprache der"
              " Teilaufgabe zurück, in genau dieser Form:\n\n"
              "Ergebnis: die Kernaussagen, jede mit [Quelle N] — höchstens"
              " etwa 250 Wörter.\n"
              "Belege: je eine Zeile [Quelle N] — Datei, Seite — was dort"
              " steht (wörtliche Zahlen und Werte).\n"
              "Nicht gefunden: was die Teilaufgabe verlangt und der Bestand"
              " nicht hergibt.\n"
              "Offen: was zu klären bleibt.\n\n"
              "Der Leitagent liest die zitierten Seiten über die Belege selbst"
              " nach; dein Digest trägt Befunde und Kennungen, keine Prosa."
              " Formeln schreibst du in LaTeX: im Text $…$, abgesetzt $$…$$"
              " auf eigenen Zeilen."
              " Antworte, sobald die Teilaufgabe belegt beantwortet ist."
              " Stelle keine Rückfragen, delegiere nicht weiter.",
        "en": "You are a subagent for ONE narrowly scoped subtask of a"
              " research in the reports of MPA Stuttgart.{holdings}"
              " Use the tools (search, search_document, find_figures,"
              " read_page, document_info, memory_write, memory_read), complete"
              " the subtask and return, as your FINAL answer, a digest in the"
              " language of the subtask, in exactly this form:\n\n"
              "Result: the key findings, each with [Quelle N] — at most about"
              " 250 words.\n"
              "Evidence: one line per [Quelle N] — file, page — what it says"
              " there (verbatim numbers and values).\n"
              "Not found: what the subtask asked for and the holdings do not"
              " have.\n"
              "Open: what remains to be settled.\n\n"
              "The lead agent reads the cited pages itself through the"
              " citations; your digest carries findings and identifiers, not"
              " prose. Write formulas in LaTeX: inline $…$, displayed $$…$$"
              " on lines of their own. Answer as soon as the subtask is"
              " answered with evidence. Do not ask questions, do not delegate"
              " further."},
    # The one extra call when the final answer is longer than
    # SUBAGENT_DIGEST_CHARS: the same model, no tools, condense to the form.
    "subagent.condense": {
        "de": "Deine Antwort ist zu lang: erlaubt sind {chars} Zeichen."
              " Verdichte sie jetzt auf die vorgegebene Form — Ergebnis,"
              " Belege, Nicht gefunden, Offen — innerhalb dieser Grenze."
              " Behalte jeden Beleg [Quelle N], der für die Teilaufgabe"
              " zählt, mit Datei, Seite und den wörtlichen Werten; streiche"
              " Prosa, Wiederholungen und Herleitungen. Der Leitagent liest"
              " die zitierten Seiten selbst nach. Keine Werkzeuge, nur der"
              " Digest.",
        "en": "Your answer is too long: {chars} characters are allowed."
              " Condense it now into the given form — Result, Evidence, Not"
              " found, Open — within that limit. Keep every citation"
              " [Quelle N] that matters for the subtask, with file, page and"
              " the verbatim values; drop prose, repetition and derivations."
              " The lead agent reads the cited pages itself. No tools, only"
              " the digest."},
    # The tail of a worker's answer that had to be cut to SUBAGENT_DIGEST_CHARS
    # after all (the condense call failed, or its digest was still too long).
    # The registry is untouched: every number in the kept part stays valid.
    "subagent.digest_cut": {
        "de": "[Digest gekürzt: {kept} von {total} Zeichen übernommen. Alle"
              " Quellen dieses Workers sind registriert und bleiben zitierbar;"
              " die zitierten Seiten lassen sich mit read_page nachlesen.]",
        "en": "[Digest cut: {kept} of {total} characters kept. Every source of"
              " this worker is registered and stays citable; the cited pages"
              " can be read with read_page.]"},
    # Under a question asked with subagents on (2026-11-29, "The lead agent
    # runs the subagents"): the lead may delegate and decides itself whether and
    # how. A prompt change of the swarm tier only.
    "swarm.offered": {
        "de": "\n\n(Subagents sind für diese Frage eingeschaltet: Mit delegate"
              " gibst du eng umrissene Teilaufgaben an Subagenten, die"
              " parallel recherchieren. Du entscheidest selbst, ob und wie"
              " sich das lohnt: delegiere, wenn die Frage in unabhängige"
              " Richtungen zerfällt — mehrere Berichte, Verfahren, Werkstoffe,"
              " Zeiträume oder Teilfragen —, und wähle so viele Richtungen,"
              " wie die Frage hat. Eine Frage, die eine einzelne Suche"
              " beantwortet, beantwortest du selbst. Fehlt nach einer Welle"
              " etwas, darfst du eine weitere schicken.)",
        "en": "\n\n(Subagents are switched on for this question: with delegate"
              " you hand narrowly framed subtasks to subagents that research"
              " in parallel. You decide yourself whether and how that pays"
              " off: delegate when the question splits into independent"
              " directions — several reports, methods, materials, periods or"
              " sub-questions — and choose as many directions as the question"
              " has. A question a single search answers you answer yourself."
              " Where something is missing after a wave, you may send"
              " another.)"},
    # The synthesis note (2026-09-26): the workers' finds are registered, and
    # the lead reads a cited page where a value or a wording matters instead
    # of relying on a digest's paraphrase.
    "swarm.synthesize": {
        "de": "\n\nFühre diese Teilergebnisse jetzt zu einer belegten Antwort auf"
              " die Ausgangsfrage zusammen. Die Funde aller Worker sind"
              " registriert; wo ein Wert oder ein Wortlaut zählt, lies die"
              " zitierte Seite mit read_page selbst nach, statt dich auf die"
              " Wiedergabe im Digest zu verlassen. Recherchiere darüber hinaus"
              " nur dort selbst nach, wo etwas Wesentliches fehlt oder sich"
              " widerspricht.",
        "en": "\n\nNow merge these partial results into an answer to the"
              " original question, with citations. Every worker's finds are"
              " registered; where a value or a wording matters, read the cited"
              " page yourself with read_page instead of relying on the digest's"
              " paraphrase. Beyond that, research yourself only where"
              " something essential is missing or contradicts."},
    "swarm.worker_fallback": {
        "de": "{model} ist nicht bereit — die Teilaufgaben laufen auf {lead}",
        "en": "{model} is not ready — the subtasks run on {lead}"},
    "subagent.empty_partial": {
        "de": "(ohne eigene Antwort nach {steps} Schritten — Teilergebnis)",
        "en": "(no answer of its own after {steps} steps — partial result)"},
    "subagent.finished": {
        "de": "(zum Zusammenführen beendet nach {steps} Schritten — Teilergebnis)",
        "en": "(ended for merging after {steps} steps — partial result)"},
    "subagent.partial_head": {
        "de": "Bis dahin gefunden:",
        "en": "Found so far:"},
    # The report a steered worker gives every SWARM_REPORT_EVERY steps
    # (2026-09-26): asked without tools, read by the person in the chat and
    # the swarm column, and kept in the worker's own conversation.
    "subagent.report": {
        "de": "Zwischenbericht an die Hauptsitzung: Fasse in höchstens {chars}"
              " Zeichen zusammen, wo du stehst — Bisher gefunden (mit den"
              " wörtlichen Werten und [Quelle N]), Offen, Nächster Schritt."
              " Keine Einleitung, keine Werkzeugaufrufe. Danach recherchierst"
              " du weiter.",
        "en": "Interim report to the main session: summarise in at most"
              " {chars} characters where you stand — Found so far (with the"
              " literal values and [Quelle N]), Open, Next step. No preamble,"
              " no tool calls. You continue researching afterwards."},
    "subagent.report_kept": {
        "de": "Dein Zwischenbericht nach Schritt {step} (ältere"
              " Werkzeug-Ergebnisse sind gekürzt, die Quellen bleiben"
              " registriert):\n{text}\nRecherchiere weiter, bis die Teilaufgabe"
              " beantwortet ist.",
        "en": "Your interim report after step {step} (older tool results are"
              " trimmed, the sources stay registered):\n{text}\nContinue"
              " researching until the subtask is answered."},
    # A worker takes stock (2026-09-27; nobody is asked since 2026-11-29):
    # where it stands, in three labelled lines the page lays out; what it is
    # told when it goes on from there — try something new, not a search it
    # made — and when it has to answer (stuck, or at its ceiling).
    "subagent.checkin": {
        "de": "Bestandsaufnahme vor dem Weitersuchen. Antworte in genau"
              " drei Zeilen, zusammen höchstens {chars} Zeichen, ohne"
              " Einleitung und ohne Werkzeugaufrufe:\n"
              "BISHER: was du hast, mit den wörtlichen Werten und [Quelle N]\n"
              "OFFEN: was zur Teilaufgabe noch fehlt\n"
              "WEITER: was du als Nächstes versuchen würdest und warum das"
              " etwas bringen kann — oder „nichts“, wenn weitere Suche nichts"
              " verspricht",
        "en": "Take stock before you search on. Answer in exactly"
              " three lines, together at most {chars} characters, no preamble"
              " and no tool calls:\n"
              "BISHER: what you have, with the literal values and [Quelle N]\n"
              "OFFEN: what the subtask still lacks\n"
              "WEITER: what you would try next and why it could help — or"
              " “nichts” if searching on promises nothing"},
    "subagent.go_on": {
        "de": "Suche von diesem Stand aus weiter. Versuche etwas anderes"
              " als bisher — keine Suche, die du schon gemacht hast.",
        "en": "Search on from this Stand. Try something other than"
              " before — no search you have already made."},
    "subagent.answer_now": {
        "de": "Antworte jetzt. Schreibe deine"
              " Antwort auf die Teilaufgabe aus dem, was du gefunden hast, im"
              " verlangten Format mit [Quelle N]. Keine Werkzeugaufrufe mehr.",
        "en": "Answer now. Write your answer to the"
              " subtask from what you have found, in the format asked for,"
              " with [Quelle N]. No more tool calls."},
    # How the lead reads the last report of a worker that ended early.
    "subagent.last_report": {
        "de": "Letzter Zwischenbericht (Schritt {step}):\n{text}",
        "en": "Last interim report (step {step}):\n{text}"},
    "subagent.partial_empty": {
        "de": "(noch nichts gefunden)",
        "en": "(nothing found yet)"},
    # The swarm's board (2026-09-26). `subagent.board` is appended to the
    # system prompt of a worker that has one — a prompt change, named as
    # such: it tells the worker it is one of several, what `share` is for
    # and how a note reaches it. `subagent.note*` is how a note reads in the
    # worker's conversation; `board.*` is what `share` answers the worker.
    "subagent.board": {
        "de": "\n\nDu bist Worker {me} von {n} desselben Schwarms; die anderen:"
              " {others}. Der Schwarm hat eine TAFEL. Was einem anderen Worker"
              " hilft — eine Fundstelle (Bericht, Seite), ein Wert, wo etwas"
              " steht oder nicht steht —, schreibst du mit share darauf: ein"
              " bis drei Sätze, mit [Quelle N]; `to` nennt die Nummer des"
              " Workers, den es angeht, ohne `to` geht es an alle. Was andere"
              " schreiben, bekommst du vor deinem nächsten Schritt als Notiz"
              " der Tafel; die Stellen darin tragen dann deine Nummern und"
              " dürfen zitiert werden. Teile nicht deine ganze Arbeit, nur was"
              " den anderen fehlt; wiederhole nichts, was schon auf der Tafel"
              " steht. Jede Notiz sagt, was sie ist (`kind`: finding = ein"
              " Fund mit Stelle, contradiction = zwei Stellen widersprechen"
              " sich, open = eine Frage, die ein anderer Worker klären kann)"
              " und worauf sie beruht (`basis`: observed = steht so auf der"
              " Seite, interpreted = deine Schlussfolgerung). Ein Widerspruch"
              " und eine offene Frage gehen auch an den Leitagenten.",
        "en": "\n\nYou are worker {me} of {n} in the same swarm; the others:"
              " {others}. The swarm has a BOARD. Whatever helps another worker"
              " — a place (report, page), a value, where something is or is"
              " not — you write on it with share: one to three sentences, with"
              " [Quelle N]; `to` names the number of the worker it concerns,"
              " without `to` it goes to all. What the others write reaches you"
              " before your next step as a note from the board; the places in"
              " it then carry your numbers and may be cited. Do not share your"
              " whole work, only what the others lack; repeat nothing that is"
              " on the board already. Every note says what it is (`kind`:"
              " finding = a find with its place, contradiction = two places"
              " disagree, open = a question another worker can settle) and"
              " what it rests on (`basis`: observed = the page says so,"
              " interpreted = your conclusion). A contradiction and an open"
              " question also reach the lead agent."},
    "subagent.board_other": {"de": "{n}: {task}", "en": "{n}: {task}"},
    "subagent.note": {
        "de": "Notiz von {sender} auf der Tafel des Schwarms{addressed}"
              " — {kind}:\n{text}",
        "en": "Note from {sender} on the swarm's board{addressed}"
              " — {kind}:\n{text}"},
    # What a note is, and what it rests on (2026-10-13): said to the reader
    # before the note, and to the lead under the digests.
    "subagent.note_kind.finding": {"de": "Fund", "en": "finding"},
    "subagent.note_kind.contradiction": {"de": "Widerspruch", "en": "contradiction"},
    "subagent.note_kind.open": {"de": "offene Frage", "en": "open question"},
    "subagent.note_basis.observed": {"de": "steht so auf der Seite",
                                     "en": "as the page says"},
    "subagent.note_basis.interpreted": {"de": "Schlussfolgerung des Schreibers",
                                        "en": "the writer's conclusion"},
    "delegate.board_head": {
        "de": "Auf der Tafel des Schwarms stehen Widersprüche oder offene"
              " Fragen, die die Antwort klären oder benennen muss — die"
              " zitierte Seite mit read_page nachlesen, wo es darauf"
              " ankommt:",
        "en": "The swarm's board holds contradictions or open questions the"
              " answer has to settle or name — read the cited page with"
              " read_page where it matters:"},
    "delegate.board_line": {
        "de": "- {kind} von {who}{basis}: {text}",
        "en": "- {kind} from {who}{basis}: {text}"},
    "delegate.board_kind.contradiction": {"de": "Widerspruch", "en": "Contradiction"},
    "delegate.board_kind.open": {"de": "Offene Frage", "en": "Open question"},
    "delegate.board_more": {
        "de": "- … und {n} weitere Notizen dieser Art auf der Tafel.",
        "en": "- … and {n} more notes of this kind on the board."},
    # Appended to a report in a swarm with a board (2026-10-15): one find
    # for the others, as a line the code posts (`subagents.board_line`).
    "subagent.report_board": {
        "de": "\nDazu eine letzte Zeile für die Tafel des Schwarms:\n"
              "TAFEL: ein Fund mit [Quelle N], der einem der anderen Worker"
              " bei seiner Teilaufgabe hilft, in einem Satz — „an N:“ davor,"
              " wenn er nur Worker N angeht; „keine“, wenn nichts davon den"
              " anderen fehlt",
        "en": "\nPlus one last line for the swarm's board:\n"
              "BOARD: one find with [Quelle N] that helps one of the other"
              " workers with its subtask, in one sentence — “to N:” in front"
              " when it concerns worker N only; “none” when the others lack"
              " nothing of it"},
    # What stands in a worker's conversation for the rounds a fold took
    # (2026-10-13): its own three lines, under its own numbers.
    "subagent.stand": {
        "de": "Dein Stand nach Schritt {step} — die älteren Schritte sind"
              " hierin zusammengefasst; alle Quellennummern bleiben gültig und"
              " zitierbar, die zitierten Seiten lassen sich mit read_page"
              " erneut lesen; Notizen der Tafel stehen darüber:\n{text}",
        "en": "Your Stand after step {step} — the older steps are summed up"
              " in it; every source number stays valid and citable, the cited"
              " pages can be read again with read_page; the board's notes"
              " stand above:\n{text}"},
    "subagent.note_sender_worker": {"de": "Worker {n}", "en": "worker {n}"},
    "subagent.note_to_you": {"de": " (an dich)", "en": " (to you)"},
    "subagent.note_finds": {
        "de": "Genannte Stellen, in deiner Nummerierung: {finds}",
        "en": "The places it names, under your numbers: {finds}"},
    "subagent.note_find": {"de": "[Quelle {n}] {where}", "en": "[Quelle {n}] {where}"},
    "board.shared": {
        "de": "Auf die Tafel geschrieben, an {to} — wird vor dem nächsten"
              " Schritt gelesen.",
        "en": "Written on the board, to {to} — read before the next step."},
    "board.all": {"de": "alle Worker", "en": "every worker"},
    "board.worker": {"de": "Worker {n}", "en": "worker {n}"},
    "board.empty": {
        "de": "Eine Notiz braucht einen Text; nichts geschrieben.",
        "en": "A note needs a text; nothing written."},
    "board.no_such": {
        "de": "Worker {n} gibt es in diesem Schwarm nicht; nichts geschrieben."
              " Ohne `to` geht eine Notiz an alle.",
        "en": "There is no worker {n} in this swarm; nothing written. Without"
              " `to` a note goes to all."},
    "board.self": {
        "de": "Das bist du selbst; nenne einen anderen Worker oder lass `to`"
              " weg. Nichts geschrieben.",
        "en": "That is you; name another worker or leave `to` out. Nothing"
              " written."},
    "board.finished": {
        "de": "Worker {n} ist schon fertig und liest nichts mehr; nichts"
              " geschrieben.",
        "en": "Worker {n} has already finished and reads nothing more; nothing"
              " written."},
    "supplement": {
        "de": "\n\nZusätzliche Werkzeuge:\n"
              "- memory_write/memory_read: dein Arbeitsspeicher für diese"
              " Recherche (Zwischenergebnisse, Merkposten). Er wird mit"
              " Subagenten geteilt, wenn ein Schwarm läuft, überdauert aber"
              " KEINE andere Recherche.",
        "en": "\n\nAdditional tools:\n"
              "- memory_write/memory_read: your working memory for this research"
              " (intermediate results, reminders). It is shared with subagents"
              " when a swarm runs, but does NOT survive into any other"
              " research."},
}


#: The keys this table had before the staged agent (94a84f44). They are almost
#: all model-facing — the standing supplement, the finalize and steer notes,
#: the subagent's instruction, the search hints — and an English session has
#: always been sent their GERMAN text: the engine carries "en-US", the table
#: says "en", and the lookup never folded one onto the other. Sending them in
#: English now would change the prompt of every English research, the manual
#: tier's included, and move every English eval baseline: a behaviour change
#: that wants its own decision, not a side effect of a lookup fix. So they
#: keep resolving as they always did; see `S`.
_UNFOLDED = frozenset((
    "mem.saved", "mem.empty", "mem.list_head", "mem.too_long",
    "search.mode.hybrid", "search.mode.dense", "search.no_vectors",
    "search.dense_failed", "search.channels", "search.channel.bm25",
    "search.channel.dense", "search.channel.evidence", "search.channel.visual",
    "search.channel.failed", "search.rerank", "search.rerank_failed",
    "finalize.instruction", "steer.note", "steer.aborted_tool", "round.empty",
    "round.think_budget", "round.answer_cut", "round.answer_cut_final",
    "round.context_full", "round.continue", "round.tool_call_broken",
    "round.upstream_failure", "finalize.aborted_tool",
    "compact.stub", "delegate.need_tasks", "delegate.head",
    "delegate.sub_label", "delegate.sub_failed", "subagent.system",
    "supplement"))


def S(key: str, lang: str, **kw) -> str:
    """Look up an engine string (de/en), format with kw. Falls back to de.

    The table is keyed by the primary language ("en"), and the engine carries
    the normalized code ("en-US") — so the code is folded onto its primary
    subtag first. Without that fold every English session got the German
    string; the reasons of the plan door and the rows of a swarm are read by a
    person, in the language of the page. The keys that existed before
    (`_UNFOLDED`) are not folded: an English session keeps the prompt text it
    has always been sent."""
    entry = _STRINGS.get(key, {})
    code = str(lang or "de")
    folded = None if key in _UNFOLDED else entry.get(code.split("-", 1)[0].lower())
    tmpl = entry.get(code) or folded or entry.get("de") or key
    try:
        return tmpl.format(**kw) if kw else tmpl
    except (KeyError, IndexError):
        return tmpl
