"""Subagents — the workers of a swarm the lead agent runs (2026-11-29,
"Subagents führt der Leitagent"): the person switches subagents on for a
question, and the lead decides with its `delegate` tool whether to fan out,
into how many directions and how often. The page watches; nobody steers a
worker from outside.

A subagent is a bounded tool-calling loop with a RESTRICTED toolset (search,
read_page, document_info, memory — no delegate, no ask_user), so it cannot
recurse or block on the user. Each task in `tasks` becomes one subagent, and
they run concurrently on a ThreadPoolExecutor sized for the ENGINE they run on
(`concurrency_for`: a vLLM engine batches, the Ollama pod has one slot).

A wave exists only in the swarm tier (no other turn is offered `delegate`),
and `fanout_profile` says how it runs: every task of the call becomes a
worker, workers without reasoning. A worker of live research reports back
every SWARM_REPORT_EVERY steps (`report`), takes stock every
SWARM_CHECKIN_STEPS steps, answers when it is stuck and has a ceiling of
SWARM_LIVE_MAX_STEPS, at which it writes its answer; a wave nobody watches
(eval, batch) keeps a budget of eight steps and hands back a partial result
at it. Every worker runs as request class "swarm" when a person is waiting
for the research (`llm.worker_class`), so the engine serves the lead's own
rounds first; only such a wave waits for one of MPA_SWARM_MAX_ACTIVE slots.
A worker model outside the house is never taken (`local_worker_model`).

**Finishing.** "Answer now", a course correction or a stream that was left
ends the whole swarm (`swarm_control`): every worker checks before every
model call and between tool calls, and returns what it has — its tool
results, every source it registered — marked as partial. **Progress.** A
worker posts its moves into the swarm's queue; the tools node's thread
drains it into the stream, because the stream writer belongs to that thread
(`run_delegate`). **Finds** (2026-09-26). After every tool result a worker
tells the page what it registered that the page has not seen (`found`: each
find with its address, keyed by `find_key`), so a place can be opened while
the swarm still runs; the merge then says which parent number each key got
(`numbers` on the swarm's `done`). A worker's own numbers never reach the
page — they are renumbered at the merge, and a number that changes under a
reader is worse than none. **Narration.** Each step is handed to the swarm's
narrator too (`narrator.py`), which tells the page in one line where the
worker is heading — on a thread of its own, never in the worker's way.

Memory is SHARED: each subagent gets a copy of the current working memory (it
can read what the main agent noted) and any notes it writes flow back into the
parent memory — scoped to the run, never across chats.

**The workers talk to each other** (2026-09-26). A swarm of two or more
workers in the house has a BOARD (`swarm_control.Board`): a worker writes on
it with `share` — a place with its [Quelle N], a value, where something is or
is not — for every worker or for one, and every worker reads what is new for
it before its next model call. The finds a note
names are registered in the reader's own registry under numbers of its own,
so the reader can cite them and the merge folds them by their key like any
other find; the page is told the note (`swarm`/`note`) and who read it
(`subagent`/`read`).

Citations stay coherent: a subagent numbers its own finds locally
([Quelle 1..]); on return, `_merge_subresult` re-registers each find into the
PARENT registry (getting the real number) and rewrites the subagent's text
local->parent. The merge runs ONCE, in task order, on the tools node's thread —
so the numbering is the same however the workers finished, and the `sources`
channel (which has no reducer) is written in exactly one place.

**A result fits the lead's window** (2026-09-26). The merged text of a wave
is the one tool result without a natural size, and one of 59k tokens against
a window of 65k cost a whole research its synthesis round. The tools node
hands `run_delegate` a budget in characters (`result_chars`: what the lead's
window leaves, `graph._delegate_result_chars`); the label lines stay whole,
every worker's merged text gets a fair share of the rest, and a text longer
than its share is cut at a word boundary and closed with a note saying what
still holds. The registry is untouched by the cut: every number in the kept
part stays valid, and the `numbers` on the swarm's `done` stay complete.

**A worker hands back a digest** (2026-09-26). What a worker returns is a
digest, not prose: findings with their [Quelle N], one line of evidence per
source, what was not found, what stays open (`subagent.system`) — the lead
reads the cited pages itself. A final answer longer than
SUBAGENT_DIGEST_CHARS is condensed ONCE by the same model, without tools
(`subagent.condense`: one more step, one more progress row), and cut at a
word with `subagent.digest_cut` when that is not enough or the call fails
(`_digest`). A stopped or exhausted worker's partial result is not a
digest, and a branch out of the house gets no digest step. **The memory a
worker receives is chosen** (`select_notes`, `memory_context`): the notes
that share the most word stems with its subtask, at most
SUBAGENT_MEMORY_NOTES within SUBAGENT_MEMORY_CHARS, the newest first among
equals — not every note of the research, which was up to MEMORY_MAX_NOTES
× MEMORY_NOTE_CHARS in every worker's prompt.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass

from backend import tracing
from backend.i18n import t
from backend.services.agentgraph import config as C
from backend.services.agentgraph import narrator as narration
from backend.services.agentgraph import (ledger, research_prompts, sources,
                                         swarm_control)
from backend.services.agentgraph.config import S
from backend.services.agentgraph.model import make_llm
from backend.services.agentgraph.tools import (dispatch_readonly,
                                               subagent_tools)
from backend.services.citations import expand_body

_log = logging.getLogger(__name__)

#: A worker's citation, as workers write it. Wider than the lead's
#: `CITE_RE` (2026-10-15, live on the shared vLLM services): a worker
#: carries a page into the bracket (`[Quelle 14, S.4]`), separates with a
#: slash or a semicolon (`[Quelle 16/21]`, `[Quelle 20, S.5; Quelle 19,
#: S.2]`). `CITE_RE` read none of these, so they passed every mapping
#: untouched — the page showed the worker's own number under the swarm's
#: numbering, and the merge handed the lead a number of another registry.
#: Group 1 is the body; `_cite_numbers` reads the source numbers out of it.
_CITE = re.compile(r"\[Quelle\s+(\d[^\[\]\n]{0,80}?)\]")
#: What in a bracket body is a place, not a source: a page, a table, a figure.
_CITE_PLACE = re.compile(
    r"(?:S\.|Seite|p\.|Tab\.|Tabelle|Abb\.|Abbildung)\s*\d+(?:\s*[-–]\s*\d+)?",
    re.I)


def _cite_numbers(body: str) -> list[int]:
    """The source numbers a worker's bracket body names — its places
    (`S.4`) taken out first, then read as `expand_body` reads a list."""
    return expand_body(_CITE_PLACE.sub(" ", body))

#: How often the tools node looks at the pool and drains worker events.
POLL_S = 0.25
#: What a stopped worker hands back of one tool result, and of all of them.
PARTIAL_RESULT_CHARS = 1200
PARTIAL_TOTAL_CHARS = 4000
#: How much of a tool's arguments a progress row carries.
DETAIL_CHARS = 160
#: How many arguments, at most, a progress row carries structured.
DETAIL_ARGS = 12
#: How much of a task the worker row's event carries, and the lead's label
#: of a worker's result — long enough that a row and a label still tell two
#: tasks apart that differ only further on.
TASK_EVENT_CHARS = 600
TASK_LABEL_CHARS = 240
#: How many matched terms a find on the `found` event carries — what the
#: viewer highlights; the registry keeps them all for the merge.
FIND_MATCHES = 12


def find_key(info: dict) -> str:
    """The identity of one registered find, the same in the worker's registry
    and in the parent's: the page keys its ledger by it, and the merge names
    the parent number under it.

    By ADDRESS where the find has one — file, item type, item id: the same
    page found by two workers, or by the keyword and the vector arm, is one
    find. Else by the report and the place as it reads (and the crop's key
    for a figure) — the way the registry itself keys such a find (`sources._key`). Never the worker's
    number: it is local, and the merge hands out another."""
    if info.get("item_type") and info.get("item_id") is not None:
        key = f"{info.get('file_id')}:{info['item_type']}:{info['item_id']}"
    else:
        key = f"{info.get('file') or ''}|{info.get(sources.PLACE) or ''}"
        image_key = (info.get("figure") or {}).get("image_key")
        if image_key:
            key = f"{key}|{image_key}"
    return key


def _find_event(info: dict) -> dict:
    """One find as the `found` event carries it: its key, what it reads as,
    where it points (every address key, None where the find has none) and
    the head of its matched terms. A figure brings its crop. No number — see
    `find_key`."""
    out: dict = {"key": find_key(info), "file": info.get("file"),
                 "place": info.get(sources.PLACE),
                 "matches": list(info.get("matches") or [])[:FIND_MATCHES]}
    for key in sources.ADDRESS_KEYS:
        out[key] = info.get(key)
    if info.get("facts"):
        out["facts"] = info["facts"]
    if info.get("figure"):
        out["figure"] = dict(info["figure"])
    return out


@dataclass(frozen=True)
class FanoutProfile:
    """How one delegate wave of a swarm runs. A wave has no cap: every task
    of the plan runs as a worker (2026-09-26, "nicht auf höchstens 6 je
    Welle begrenzt")."""
    worker_model: str | None
    worker_think: bool
    #: The step budget of a wave nobody watches (eval, batch); None for live
    #: research, whose workers have a ceiling at which they answer
    #: (SWARM_LIVE_MAX_STEPS, `live`).
    max_steps: int | None
    concurrency: int
    request_class: str


def live(request_class: str | None) -> bool:
    """Whether a person waits for a wave sent as `request_class`: a live
    research ("interactive", or its workers' "swarm"). Its workers report,
    take stock and answer at their ceiling; an eval or a batch keeps a step
    budget and hands back a partial result at it."""
    from backend.services.llm import REQUEST_PRIORITY

    return (REQUEST_PRIORITY.get(request_class or "interactive", 0)
            <= REQUEST_PRIORITY["swarm"])


def concurrency_for(model: str | None) -> int:
    """Parallel workers for the engine `model` runs on. A vLLM (compat)
    engine batches continuously: six; the Ollama pod serves one request at a
    time, and the workers run one after the other there."""
    from backend.services.llm import compat_service

    if compat_service(model):
        return max(1, int(C.SWARM_CONCURRENCY_COMPAT))
    return max(1, int(C.SWARM_CONCURRENCY_OLLAMA))


#: The most tasks one `delegate` call runs — and the only bound on a
#: swarm's width: a wave has no cap (2026-09-26), every task becomes a
#: worker, the pool queues what the engine cannot take at once.
WAVE_MAX_TASKS = 24


def wave_tasks(tasks) -> list[str]:
    """The tasks of a `delegate` call as the wave runs them: whitespace
    folded, empty and repeated ones dropped, at most WAVE_MAX_TASKS."""
    out: list[str] = []
    for task in tasks or []:
        task = " ".join(str(task).split())
        if task and task not in out:
            out.append(task)
    return out[:WAVE_MAX_TASKS]


def worker_model_for(lead: str) -> str:
    """The model a worker of this turn runs on: MPA_SUBAGENT_MODEL, else the
    lead — and the lead too when that names a model outside the house
    (`local_worker_model`)."""
    return local_worker_model(C.SUBAGENT_MODEL, lead) or lead


def local_worker_model(wanted: str | None, lead: str | None) -> str | None:
    """The model the backend may hand a wave to: `wanted` (MPA_SUBAGENT_MODEL
    or the turn's worker model), unless it is a model outside the house — an
    Ollama cloud model is served by ollama.com through the very same local
    API, and a worker reads confidential reports. No automatic way out (DSGVO
    decision 2026-07-10): the lead takes the wave, and the log says why."""
    from backend.services.llm import is_external

    if not wanted:
        return lead
    if is_external(wanted):
        _log.warning("worker model %s is outside the house — ignored, the"
                     " wave runs on %s", wanted, lead)
        return lead
    return wanted


def fanout_profile(lead_model: str | None,
                   worker_model: str | None = None,
                   request_class: str | None = None) -> FanoutProfile:
    """The wave of a swarm. Resolved on the tools node's thread — the request
    class is read from its context.

    MPA_SUBAGENT_MODEL (or the turn's worker model) takes the workers, which
    run as "swarm" when a person waits for them (`llm.worker_class`)."""
    from backend.services.llm import worker_class

    klass = request_class or worker_class()
    model = local_worker_model(worker_model or C.SUBAGENT_MODEL, lead_model)
    # A wave of live research has no budget that runs out (2026-09-26): its
    # workers end with their answer — at the latest at their ceiling.
    watched = live(klass)
    return FanoutProfile(model, bool(C.SWARM_WORKER_THINK),
                         None if watched else max(1, int(C.SWARM_WORKER_MAX_STEPS)),
                         concurrency_for(model), klass)


def _args_detail(args: dict) -> str:
    """A tool call's arguments as the MODEL reads them in a partial result."""
    return ", ".join(f"{k}={v}" for k, v in (args or {}).items())[:DETAIL_CHARS]


def _progress_args(args: dict) -> dict:
    """A tool call's arguments for the worker row: the scalar ones, each
    capped. The row labels them in the reader's language, as the lead's tool
    rows do (`toolArgParts` on the page) — a `k=v` string of schema names
    ("material_group=Stahl, year_from=2015") was what it showed before."""
    out: dict = {}
    for key, value in (args or {}).items():
        if len(out) >= DETAIL_ARGS:
            break
        if isinstance(value, (bool, int, float)):
            out[str(key)] = value
        elif isinstance(value, str) and value.strip():
            out[str(key)] = value.strip()[:DETAIL_CHARS]
    return out


def _progress_detail(args: dict) -> str:
    """The same call as plain text, for a page that does not read `args`:
    what it asked (the query, the file and page, the note) — no schema
    names."""
    args = args or {}
    for key in ("query", "note", "text", "url"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:DETAIL_CHARS]
    file = args.get("file")
    if isinstance(file, str) and file.strip():
        page = args.get("page")
        shown = f"{file.strip()} #{page}" if page not in (None, "") else file.strip()
        return shown[:DETAIL_CHARS]
    return ""


def _label(task: str, limit: int) -> str:
    """A task for a row or a label: whole up to `limit`, else its start and
    its end. The end is as often what tells a worker from the others as the
    start — a lead that writes "Untersuche für Bericht 752329 …" and one that
    writes "… — nur für Bericht 752329" both deserve to be told apart."""
    text = " ".join(str(task or "").split())
    if len(text) <= limit:
        return text
    head = limit * 2 // 5
    tail = limit - head - 3
    return f"{text[:head].rstrip()} … {text[-tail:].lstrip()}"


def cut_at_word(text: str, limit: int) -> str:
    """The head of `text` within `limit` characters: whole when it fits, else
    cut at the last word boundary in the second half of the allowance (a
    seam too near the front would throw away what fits), and never inside a
    citation bracket — a `[Quelle` left open at the end is a number the lead
    reads as a source it cannot find. Shared by the merge (layer 1) and the
    round's retry after a refusal (graph, layer 3)."""
    text = str(text or "")
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    head = text[:limit]
    seam = max(head.rfind("\n"), head.rfind(" "))
    if seam > limit // 2:
        head = head[:seam]
    if head.rfind("[") > head.rfind("]"):
        head = head[:head.rfind("[")]
    return head.rstrip()


def _worker_share(result_chars: int, fixed_chars: int, workers: int) -> int:
    """What one worker's text may take of `result_chars`: the budget less
    the label lines, in equal parts — never under DELEGATE_WORKER_MIN_CHARS,
    a share below which a result says nothing."""
    return max(int(C.DELEGATE_WORKER_MIN_CHARS),
               (result_chars - fixed_chars) // max(1, workers))


def _fitted(text: str, share: int, lang: str) -> tuple[str, bool]:
    """A worker's merged text within `share` characters: as it is when it
    fits, else its head (`cut_at_word`) closed with the note that says how
    much is kept and what still holds. The note is reserved at its widest
    (kept can have no more digits than total), so the section never exceeds
    its share. Returns the text and whether it was cut."""
    total = len(text)
    if total <= share:
        return text, False
    widest = S("delegate.clipped", lang, kept=total, total=total)
    head = cut_at_word(text, share - len(widest) - 1)
    note = S("delegate.clipped", lang, kept=len(head), total=total)
    return (f"{head}\n{note}" if head else note), True


def _digest_fitted(text: str, limit: int, lang: str) -> str:
    """A worker's answer within `limit` characters after all: as it is when
    it fits, else its head (`cut_at_word`) closed with `subagent.digest_cut`
    — the note reserved at its widest, as `_fitted` does, so the result
    never exceeds the limit."""
    total = len(text)
    if total <= limit:
        return text
    widest = S("subagent.digest_cut", lang, kept=total, total=total)
    head = cut_at_word(text, limit - len(widest) - 1)
    note = S("subagent.digest_cut", lang, kept=len(head), total=total)
    return f"{head}\n{note}" if head else note


def _digest(answer: str, messages: list, build, run_config,
            model: str | None, lang: str, limit: int, index: int = 0) -> str:
    """The worker's final answer as a digest within `limit` characters
    (SUBAGENT_DIGEST_CHARS). The same model is asked ONCE more, without
    tools and without reasoning — a rewrite needs none, and a chain would
    spend the budget the digest needs — to condense `answer` to the form
    the system prompt demands (`subagent.condense`; `messages` is the
    worker's conversation with its answer at the end, so it condenses what
    it wrote, not what it remembers). What it says is taken when it fits
    and keeps a citation where the answer had one; else — too long still,
    empty, without a citation, or the call failed — the text is cut at a
    word and closed with `subagent.digest_cut`: the registry has every
    find, and the lead reads the pages. Never raises: a worker with an
    answer is not lost over its digest."""
    from langchain_core.messages import HumanMessage

    asked = messages + [HumanMessage(
        content=S("subagent.condense", lang, chars=limit))]
    condensed = ""
    try:
        msg = _invoke_guarded(build, asked, run_config, model)
        condensed = (getattr(msg, "content", "") or "").strip()
    except Exception:   # noqa: BLE001 -- a digest that fails is a cut, not a lost worker
        _log.warning("worker %d: the condense call failed — the answer of %d"
                     " chars is cut to %d", index, len(answer), limit,
                     exc_info=True)
    if condensed and (_CITE.search(condensed) or not _CITE.search(answer)):
        if len(condensed) <= limit:
            _log.info("worker %d: answer of %d chars condensed to %d", index,
                      len(answer), len(condensed))
            return condensed
        _log.warning("worker %d: digest of %d chars still over %d — cut",
                     index, len(condensed), limit)
        return _digest_fitted(condensed, limit, lang)
    _log.warning("worker %d: answer of %d chars cut to %d", index,
                 len(answer), limit)
    return _digest_fitted(answer, limit, lang)


def _reasoning(msg) -> str:
    ak = getattr(msg, "additional_kwargs", None) or {}
    for key in ("reasoning_content", "thinking", "reasoning"):
        if ak.get(key):
            return str(ak[key])
    return ""


def own_words(msg, reg: dict) -> str:
    """What a worker said beside its tool calls (2026-10-15): its reasoning
    where the model gave one, else the text it wrote with the calls — read
    as the page reads a worker (`_readable`: its own numbers become report
    and place), cut at a word to SWARM_THOUGHT_CHARS. Empty when it said
    nothing, which a worker that does not reason mostly does."""
    said = (_reasoning(msg) or str(getattr(msg, "content", "") or "")).strip()
    if not said:
        return ""
    text = re.sub(r"[ \t]{2,}", " ", _readable(said, reg))
    limit = max(0, int(C.SWARM_THOUGHT_CHARS))
    if limit and len(text) > limit:
        text = cut_at_word(text, limit - 1) + "…"
    return text


def _call(llm_obj, messages, run_config):
    """One worker model call, read as a stream: returns (message, broken).

    Streamed so a broken decode (vllm#55766, a run of token 0) is hung up on
    after DEGENERATE_RUN characters, as the lead's round does — asked whole,
    it ran to the worker's full budget of SUBAGENT_NUM_PREDICT tokens first:
    30-60 s of engine time and a pool thread, for a wall of "!". A model
    object that cannot stream is asked whole and checked after."""
    from langchain_core.messages import AIMessage
    from backend.services import llm as L

    if not hasattr(llm_obj, "stream"):
        msg = llm_obj.invoke(messages, config=run_config)
        content = str(getattr(msg, "content", "") or "")
        return msg, (L.looks_degenerate(content)
                     or L.looks_degenerate(_reasoning(msg)))
    acc = None
    said, thought = L.DegenerateWatch(), L.DegenerateWatch()
    broken = False
    stream = llm_obj.stream(messages, config=run_config)
    try:
        for chunk in stream:
            acc = chunk if acc is None else acc + chunk
            if said.feed(str(getattr(chunk, "content", "") or "")) \
                    or thought.feed(_reasoning(chunk)):
                broken = True
                break
    finally:
        # Hung up: the response is closed now, not whenever it is collected
        # (a batch lane's place goes with it).
        close = getattr(stream, "close", None)
        if close is not None:
            close()
    if acc is None:
        return AIMessage(content=""), broken
    # A clean message for the conversation, as the lead's round stores one.
    return AIMessage(content=getattr(acc, "content", "") or "",
                     tool_calls=list(getattr(acc, "tool_calls", None) or []),
                     additional_kwargs=dict(getattr(acc, "additional_kwargs",
                                                    None) or {})), broken


def _invoke_guarded(build, messages, run_config, model: str | None):
    """One worker model call with the vllm#55766 guard: a degenerate answer
    (a run of token 0) is hung up on and asked again ONCE with a fresh cache
    salt, and one that stays degenerate loses the run and carries on. Every
    hit counted."""
    from backend.services import llm as L

    msg, broken = _call(build(None), messages, run_config)
    if not broken:
        return msg
    L.note_degenerate(model, "subagent", outcome="retried")
    retry, broken = _call(build(L.cache_salt()["cache_salt"]), messages,
                          run_config)
    if broken:
        L.note_degenerate(model, "subagent", outcome="failed")
        content = str(getattr(retry, "content", "") or "")
        try:
            retry.content = L.strip_degenerate(content)
            if _reasoning(retry):
                for key in ("reasoning_content", "thinking", "reasoning"):
                    if key in retry.additional_kwargs:
                        retry.additional_kwargs[key] = L.strip_degenerate(
                            str(retry.additional_kwargs[key]))
        except Exception:   # noqa: BLE001 -- an immutable message stays as it is
            pass
        return retry
    L.note_degenerate_outcome("recovered")
    return retry


#: Why a worker's result is partial when nobody stopped it: its step budget.
EXHAUSTED = "exhausted"
#: ... or its answer came back empty (live, 2026-10-15: a worker told to
#: answer now on a branch with nothing to find settled with no text at all).
#: What it gathered and last reported still goes to the merge.
EMPTY = "empty"


# -- the swarm's board (2026-09-26) -------------------------------------------------
#
# The workers of a wave knew nothing of each other: each had its own registry
# and its own copy of the memory, and the only reader of all of them was the
# lead, after the merge. So two workers read the same page twice, and the one
# that found where a value stood could not tell the one still looking for it.
# Now a swarm has a BOARD (`swarm_control.Board`): a worker writes a note on
# it with `share` — a place with its [Quelle N], a value, where something is
# or is not — for every worker or for one; every worker takes what is new for
# it before its next model call, and the finds a
# note names are registered in the reader's own registry under numbers of its
# own, so it can cite them, and the merge folds them by their key like any
# find.

#: The worker's tool. Only a worker of a swarm with a board gets it; the
#: prompt line that explains it is `subagent.board`.
SHARE = "share"
SHARE_TOOL = {"type": "function", "function": {
    "name": SHARE,
    "description": "Eine Erkenntnis auf die Tafel des Schwarms schreiben, die"
                   " einem anderen Worker hilft: eine Fundstelle (Bericht,"
                   " Seite) mit [Quelle N], ein Wert, wo etwas steht oder nicht"
                   " steht, ein Widerspruch zwischen zwei Stellen, eine offene"
                   " Frage an einen anderen Worker. Ein bis drei Sätze. Ohne"
                   " `to` an alle Worker.",
    "parameters": {"type": "object", "properties": {
        "note": {"type": "string",
                 "description": "die Notiz, ein bis drei Sätze, mit [Quelle N]"},
        "kind": {"type": "string",
                 "enum": ["finding", "contradiction", "open"],
                 "description": "finding = ein Fund mit seiner Stelle;"
                                " contradiction = zwei Stellen widersprechen"
                                " sich; open = eine Frage, die ein anderer"
                                " Worker klären kann"},
        "basis": {"type": "string",
                  "enum": ["observed", "interpreted"],
                  "description": "observed = steht so auf der Seite;"
                                 " interpreted = deine Schlussfolgerung aus"
                                 " dem Gelesenen"},
        "to": {"type": "integer",
               "description": "Nummer des Workers (wie in der Liste der"
                              " anderen), den es angeht; weglassen = alle"},
    }, "required": ["note", "kind"]}}}

def cited_finds(text: str, reg: dict) -> list[dict]:
    """The finds a worker's text cites, as `found` carries them (address,
    key, terms), once each, in the order they are cited."""
    info = reg.get("info") or {}
    out: list[dict] = []
    seen: set[str] = set()
    for match in _CITE.finditer(text):
        for no in _cite_numbers(match.group(1)):
            find = info.get(str(no)) or info.get(no)
            if not find:
                continue
            ev = _find_event(find)
            if ev["key"] in seen:
                continue
            seen.add(ev["key"])
            out.append(ev)
    return out


def _share(swarm: swarm_control.Swarm, reg: dict, index: int, args: dict,
           step: int, lang: str) -> str:
    """The `share` tool: the note goes on the board as the page reads it
    (`_readable`: the worker's own numbers become report and place) with the
    finds it cites, for every worker or for the one `to` names — numbered as
    the worker's list of the others numbers them. What the worker is told
    back says whom it reached, or why nothing was written."""
    text = " ".join(str(args.get("note") or "").split())
    if not text:
        return S("board.empty", lang)
    to = args.get("to")
    target = None
    if to not in (None, ""):
        try:
            n = int(to)
        except (TypeError, ValueError):
            return S("board.no_such", lang, n=to)
        target = swarm.worker(n - 1)
        if target is None:
            return S("board.no_such", lang, n=n)
        if target.index == index:
            return S("board.self", lang)
        if target.finished:
            return S("board.finished", lang, n=n)
    text = text[:max(1, int(C.SWARM_NOTE_CHARS))]
    finds = cited_finds(text, reg)[:max(0, int(C.SWARM_NOTE_FINDS))]
    # What the note is and what it rests on (2026-10-13): a finding on the
    # page's own words unless the worker said otherwise.
    kind = swarm_control.note_kind(args.get("kind"))
    basis = swarm_control.note_basis(args.get("basis")) or swarm_control.OBSERVED
    swarm.note(index, target.index if target is not None else None,
               _readable(text, reg), finds, step, kind=kind, basis=basis)
    return S("board.shared", lang,
             to=(S("board.all", lang) if target is None
                 else S("board.worker", lang, n=target.index + 1)))


def _note_message(note: swarm_control.Note, reg: dict, posted: set[str],
                  lang: str, index: int) -> str:
    """A note as it goes into the reader's conversation: who wrote it, for
    whom, its text — and its finds registered under the READER's numbers,
    named so it can cite them. A find the reader had already is its number
    as before; one it had not is marked as told (`posted`): the page knows
    it from its writer, and a second `found` would make it the reader's."""
    sender = S("subagent.note_sender_worker", lang, n=note.sender + 1)
    addressed = S("subagent.note_to_you", lang) if note.to == index else ""
    # What it is, and what it rests on (2026-10-13): the reader is told
    # before it reads a word of it.
    kind = S(f"subagent.note_kind.{note.kind}", lang)
    if note.basis:
        kind = f"{kind}, {S(f'subagent.note_basis.{note.basis}', lang)}"
    text = S("subagent.note", lang, sender=sender, addressed=addressed,
             kind=kind, text=note.text)
    if not note.finds:
        return text
    named: list[str] = []
    for find in note.finds:
        file = str(find.get("file") or "")
        if not file:
            continue
        place = find.get(sources.PLACE)
        n = sources.register(reg, file, place, matches=find.get("matches"),
                             figure=find.get("figure"),
                             **{k: find.get(k) for k in sources.INFO_KEYS})
        posted.add(str(n))
        named.append(S("subagent.note_find", lang, n=n,
                       where=f"{file}, {place}" if place else file))
    if named:
        text += "\n" + S("subagent.note_finds", lang, finds="; ".join(named))
    return text


# -- the interim report (2026-09-26) ---------------------------------------------

def _readable(text: str, reg: dict) -> str:
    """A worker's report as the page reads it: its local [Quelle N] become
    the report and the place they name — a worker's own numbers never reach
    the page, the merge hands out others (`found`). A number the registry
    does not know is dropped with its bracket."""
    info = reg.get("info") or {}

    def named(match) -> str:
        places: list[str] = []
        for no in _cite_numbers(match.group(1)):
            find = info.get(str(no)) or info.get(no)
            if not find:
                continue
            place = find.get(sources.PLACE)
            file = str(find.get("file") or "")
            label = f"{file}, {place}" if place else file
            if label and label not in places:
                places.append(label)
        return f"({'; '.join(places)})" if places else ""

    return re.sub(r"[ \t]+([.,;:])", r"\1", _CITE.sub(named, text)).strip()


#: Why a worker takes stock (2026-09-27): it found nothing new for
#: SWARM_STALL_STEPS calls in a row (it answers), or it walked another
#: SWARM_CHECKIN_STEPS steps (it states its Stand and goes on from it).
STALL, STRETCH = "stall", "stretch"

#: The words that say a board line names nothing.
_NOTHING = frozenset(("keine", "none", "nein", "no", "-", "—"))
#: The line a report in a swarm with a board adds for the others
#: (`subagent.report_board`): "TAFEL: an 2: …", "TAFEL: …" or "TAFEL: keine".
_BOARD_LINE = re.compile(
    r"^[ \t]*(?:\*\*)?(?:TAFEL|BOARD)(?:\*\*)?\s*:\s*(?:\*\*)?\s*"
    r"(?:(?:an|to)\s+(?:Worker\s+)?(\d+)\s*[:,—–-]\s*)?(.*)$",
    re.IGNORECASE | re.MULTILINE)


def board_line(report: str) -> tuple[int | None, str, str]:
    """The note a worker's report puts on the board, and for whom — (worker
    number or None for all, note, the report without that line). An empty
    note where the line says "keine", or where there is no line."""
    target: int | None = None
    note = ""

    def take(match) -> str:
        nonlocal target, note
        value = " ".join(match.group(2).split()).strip().strip('"').strip("„“")
        if value and value.casefold().rstrip(".").strip() not in _NOTHING:
            note = value
            target = int(match.group(1)) if match.group(1) else None
        return ""

    cleaned = _BOARD_LINE.sub(take, report or "")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return target, note, cleaned


#: The `name` of a user-role message in a worker's conversation (2026-10-13):
#: what a fold keeps — a note of the board, a sentence another worker said
#: to this one — and what it drops: a report it kept, the note that it
#: should go on, an older Stand.
NOTE_BOARD, NOTE_REPORT, NOTE_GO_ON, NOTE_STAND = (
    "board", "report", "go_on", "stand")
FOLD_KEEPS = frozenset((NOTE_BOARD,))


def fold_conversation(messages: list, stand: str, step: int, lang: str,
                      keep_rounds: int | None = None) -> tuple[list, int]:
    """A worker's conversation folded onto its Stand (2026-10-13,
    IterResearch: the evolving report as the memory, not the log): the
    system message and the task, every note the board gave the worker
    (FOLD_KEEPS, in their order), ONE message with the three lines it just
    wrote about where it stands (`subagent.stand`, named NOTE_STAND), and
    the newest `keep_rounds` rounds verbatim — a round being a model call
    with its tool results. The registry is untouched: every number the
    Stand cites stays valid. Returns the folded conversation and how many
    messages went; (the same list, 0) where there is nothing to fold."""
    from langchain_core.messages import AIMessage, HumanMessage

    keep = int(C.SWARM_FOLD_KEEP_ROUNDS) if keep_rounds is None else int(keep_rounds)
    keep = max(0, keep)
    head, rest = list(messages[:2]), list(messages[2:])
    starts = [i for i, m in enumerate(rest) if isinstance(m, AIMessage)]
    if len(starts) <= keep:
        return list(messages), 0
    keep_from = starts[-keep] if keep else len(rest)
    kept = [m for m in rest[:keep_from]
            if isinstance(m, HumanMessage) and getattr(m, "name", None) in FOLD_KEEPS]
    dropped = keep_from - len(kept)
    if dropped <= 0:
        return list(messages), 0
    block = HumanMessage(content=S("subagent.stand", lang, step=step, text=stand),
                         name=NOTE_STAND)
    return head + kept + [block] + rest[keep_from:], dropped


def checkin_due(steps: int, asked_at: int, dry: int) -> str | None:
    """Whether a worker of live research takes stock now, and why: never
    twice at one step; a stall first — it is the reason that says the
    most."""
    if steps <= asked_at:
        return None
    stall = int(C.SWARM_STALL_STEPS)
    if stall > 0 and dry >= stall:
        return STALL
    stretch = int(C.SWARM_CHECKIN_STEPS)
    if stretch > 0 and steps - asked_at >= stretch:
        return STRETCH
    return None


def _checkin_text(messages: list, build, run_config, model: str | None,
                  lang: str, reg: dict, index: int = 0) -> tuple[str, str]:
    """Where the worker stands: what it has, what is open, what it would
    try next and why (`subagent.checkin`, three labelled lines) — one call
    of its own model without tools, kept out of its conversation. Returns
    the text twice: with the worker's own numbers (what its Stand is folded
    onto, 2026-10-13) and readable (its numbers become report and place,
    for the page). Empty when the call fails: it goes on all the same."""
    from langchain_core.messages import HumanMessage

    limit = max(200, int(C.SWARM_CHECKIN_CHARS))
    asked = messages + [HumanMessage(content=S("subagent.checkin", lang,
                                               chars=limit))]
    try:
        msg = _invoke_guarded(build, asked, run_config, model)
    except Exception:   # noqa: BLE001 -- going on does not need its text
        _log.warning("worker %d: the stock-taking call failed", index,
                     exc_info=True)
        return "", ""
    text = (getattr(msg, "content", "") or "").strip()
    if len(text) > limit:
        text = cut_at_word(text, limit - 1) + "…"
    return text, _readable(text, reg)


def call_signature(name: str | None, args: dict | None) -> str:
    """One tool call, as two calls with the same tool and the same arguments
    compare equal — however the model ordered the arguments."""
    return json.dumps([name or "", args or {}], sort_keys=True,
                      ensure_ascii=False, default=str)


def step_outcome(step: int, name: str | None, count: int | None,
                 rows: list, result: str, reg: dict, before: int,
                 repeat_of: int | None) -> dict:
    """What one tool call of a worker brought, as the page shows it under
    the step (2026-09-27: "da sieht man doch nicht, was der Agent
    genau gemacht hat"):

      * `hits`: the rows the tool returned, each as the find it registered
        (`_find_event`: key, address, terms — the same key `found` uses, and
        never the worker's number) with the passage it matched and whether
        this very call registered it (`fresh`); at most SWARM_OUTCOME_HITS,
        `more` says how many are left out;
      * `count`: how many hits the tool itself reported, `fresh`: how many
        finds the call added to the worker's registry;
      * `text`: where there are no hits, the head of what the worker read,
        readable (`_readable`: its numbers become report and place);
      * `repeat_of`: the step that already made exactly this call.
    """
    info = reg.get("info") or {}
    cap = max(0, int(C.SWARM_OUTCOME_HITS))
    hits: list[dict] = []
    seen: set[str] = set()
    total = 0
    for row in rows or []:
        if not isinstance(row, dict) or row.get("no") is None:
            continue
        found = info.get(str(row["no"])) or info.get(row["no"])
        if not found:
            continue
        hit = _find_event(found)
        if hit["key"] in seen:
            continue
        seen.add(hit["key"])
        total += 1
        if len(hits) >= cap:
            continue
        if row.get("snippet"):
            hit["snippet"] = str(row["snippet"])
        try:
            hit["fresh"] = int(row["no"]) > before
        except (TypeError, ValueError):
            hit["fresh"] = False
        hits.append(hit)
    ev: dict = {"status": "outcome", "step": step, "tool": name or "",
                "count": count, "fresh": max(0, len(info) - before),
                "hits": hits, "more": max(0, total - len(hits)),
                "repeat_of": repeat_of}
    if not hits:
        limit = max(0, int(C.SWARM_OUTCOME_TEXT_CHARS))
        text = _readable(result or "", reg)
        if limit and len(text) > limit:
            text = cut_at_word(text, limit - 1) + "…"
        if text:
            ev["text"] = text
    return ev


#: What a worker's citation becomes in its answer on the page (2026-09-27):
#: an index into the answer's `cites`, in the order they are first cited.
#: Not the worker's number — the page draws the find's chip in its place,
#: and a marker is nothing anybody reads.
ANSWER_CITE = "⟦{}⟧"


def answer_for_page(text: str, reg: dict, limit: int) -> tuple[str, list[dict], bool]:
    """A finished worker's own answer as the page shows it: its [Quelle N]
    become `⟦i⟧` markers into `cites` — each find as `found` carries it (key,
    address, terms), once, in the order it is first cited. A number the
    registry does not know is dropped with its bracket, as `_readable` drops
    it. Cut at a word to `limit` (0: whole); the flag says whether it was."""
    info = reg.get("info") or {}
    cites: list[dict] = []
    at: dict[str, int] = {}

    def marked(match) -> str:
        marks: list[str] = []
        for no in _cite_numbers(match.group(1)):
            find = info.get(str(no)) or info.get(no)
            if not find:
                continue
            ev = _find_event(find)
            index = at.get(ev["key"])
            if index is None:
                cites.append(ev)
                index = at[ev["key"]] = len(cites)
            mark = ANSWER_CITE.format(index)
            if mark not in marks:
                marks.append(mark)
        return "".join(marks)

    out = re.sub(r"[ \t]+([.,;:])", r"\1", _CITE.sub(marked, text or "")).strip()
    clipped = bool(limit) and len(out) > limit
    if clipped:
        out = cut_at_word(out, limit - 1) + "…"
    return out, cites, clipped


#: The length note of the digest form, echoed into a heading
#: ("Ergebnis (höchstens etwa 250 Wörter):", live 2026-10-15): it is the
#: prompt's, not the worker's, and the page and the merge drop it.
_FORMAT_NOTE = re.compile(
    r"[ \t]*\((?:höchstens|maximal|at most|max\.?)[^()\n]{0,30}"
    r"(?:Wörter|Worte|words)\)", re.IGNORECASE)


def _without_format_notes(text: str) -> str:
    return _FORMAT_NOTE.sub("", text) if text else text


def _report(messages: list, build, run_config, model: str | None, lang: str,
            limit: int, index: int = 0, board: bool = False) -> str:
    """The worker's interim report: its own model, once, without tools and
    without reasoning (`subagent.report`), cut at a word to `limit`. Empty
    when the call fails — a worker is not lost over its report."""
    from langchain_core.messages import HumanMessage

    #: In a swarm with a board, the report also names one find for the
    #: others (2026-10-15): live, no worker ever called `share` on its own,
    #: in two swarms of eight workers; a line in a call it makes anyway
    #: it writes.
    asked = messages + [HumanMessage(content=S(
        "subagent.report", lang,
        chars=limit) + (S("subagent.report_board", lang) if board else ""))]
    try:
        msg = _invoke_guarded(build, asked, run_config, model)
    except Exception:   # noqa: BLE001 -- a report that fails is skipped
        _log.warning("worker %d: the report call failed", index, exc_info=True)
        return ""
    text = (getattr(msg, "content", "") or "").strip()
    if len(text) > limit:
        # The board line comes last, and a model runs over its budget: cut,
        # it went with the cut (live, 2026-10-15, then for the scope lines
        # of a first report). The body is cut, the line stays.
        lines = text.splitlines()

        def held(line: str) -> bool:
            return bool(board and _BOARD_LINE.match(line))

        kept = [line for line in lines if held(line)]
        body = "\n".join(line for line in lines
                         if not held(line)) if kept else text
        text = cut_at_word(body, limit - 1) + "…"
        if kept:
            text += "\n" + "\n".join(kept)
    return text


def _stub_results(messages: list, keep: int, lang: str) -> int:
    """Replace every tool result of the worker's conversation but the
    newest `keep` with the compaction stub — after a report, which holds
    what they said; the registry keeps every source. Returns how many."""
    from langchain_core.messages import ToolMessage

    stub = S("compact.stub", lang)
    at = [i for i, m in enumerate(messages) if isinstance(m, ToolMessage)]
    count = 0
    for i in at[:max(0, len(at) - max(0, keep))]:
        old = messages[i]
        if old.content == stub:
            continue
        messages[i] = ToolMessage(content=stub, tool_call_id=old.tool_call_id)
        count += 1
    return count


def _partial(collected: list[tuple[str, dict, str]], steps: int, cause: str,
             answer: str, lang: str,
             report: tuple[int, str] | None = None) -> str:
    """What a worker that ended early hands back: a label that says why
    (ended for the merge, out of steps, no answer), whatever text
    it had, and the tool results it gathered — they carry the local
    [Quelle N] numbers, which the merge maps onto the parent's."""
    head = (S("subagent.exhausted_partial", lang, steps=steps)
            if cause == EXHAUSTED
            else S("subagent.empty_partial", lang, steps=steps)
            if cause == EMPTY
            else S("subagent.finished", lang, steps=steps))
    lines = [head]
    if answer:
        lines.append(answer)
    if report:
        # What the worker last told the main session: its own reading of
        # the results below, some of which its conversation had stubbed.
        lines.append(S("subagent.last_report", lang, step=report[0],
                       text=report[1]))
    if not collected:
        lines.append(S("subagent.partial_empty", lang))
        return "\n".join(lines)
    # The newest results first into the budget, then back into the order
    # they were found in.
    kept: list[str] = []
    used = 0
    for name, args, result in reversed(collected):
        text = " ".join(str(result or "").split())[:PARTIAL_RESULT_CHARS]
        line = f"- {name}({_args_detail(args)}): {text}"
        if kept and used + len(line) > PARTIAL_TOTAL_CHARS:
            break
        kept.append(line)
        used += len(line)
    lines.append(S("subagent.partial_head", lang))
    lines.extend(reversed(kept))
    return "\n".join(lines)


# -- the memory a worker receives (2026-09-26) ----------------------------------

_TOKEN = re.compile(r"[\wäöüÄÖÜß]+")
#: Words that say nothing about WHAT a note or a subtask is about — articles,
#: pronouns, prepositions, auxiliaries, the question words a subtask opens
#: with — German and English.
_STOP = frozenset((
    "der", "die", "das", "den", "dem", "des", "ein", "eine", "einer", "eines",
    "einem", "einen", "und", "oder", "aber", "auch", "nicht", "kein", "keine",
    "keinen", "keinem", "keiner", "nur", "noch", "schon", "sehr", "sich",
    "sie", "ihm", "ihn", "ihnen", "ist", "sind", "war", "waren", "wird",
    "werden", "wurde", "wurden", "hat", "haben", "hatte", "hatten", "sein",
    "seine", "seiner", "seinem", "seinen", "ihre", "ihrer", "ihrem", "ihren",
    "mit", "von", "vom", "zum", "zur", "aus", "bei", "beim", "nach", "vor",
    "über", "unter", "durch", "für", "gegen", "ohne", "auf", "als", "wie",
    "wenn", "dass", "dann", "dort", "hier", "was", "wer", "wen", "wem",
    "wessen", "wann", "welche", "welcher", "welches", "welchen", "welchem",
    "wieso", "weshalb", "warum", "woher", "wohin", "womit", "wofür", "wozu",
    "worauf", "woraus", "wodurch", "worin", "wieviel", "wieviele", "dies",
    "diese", "dieser", "dieses", "diesen", "diesem", "jene", "jener", "jenes",
    "bis", "seit", "gibt", "etwa", "bzw", "sowie", "bereits", "dabei",
    "dafür", "dazu", "davon", "damit", "darin", "daraus", "darauf", "darüber",
    "dagegen", "daran", "alle", "allen", "aller", "alles", "jede", "jeder",
    "jedes", "jeden", "jedem", "mehr", "mehrere", "einige", "andere",
    "anderen", "laut", "gemäß", "siehe", "vgl",
    "the", "and", "for", "from", "with", "not", "are", "was", "were", "been",
    "being", "has", "have", "had", "this", "that", "these", "those", "its",
    "they", "them", "their", "there", "here", "what", "who", "whom", "whose",
    "when", "where", "which", "why", "how", "all", "each", "every", "any",
    "some", "such", "than", "then", "also", "into", "about", "over", "under",
    "between", "within", "without", "only", "but", "per", "via"))
#: A German ending a stem does without — "Berichte", "Berichten" and
#: "Berichts" are "Bericht". Stripped once, and only from a word that keeps
#: STEM_MIN characters; the stem is then cut to STEM_CHARS, so a compound
#: and its plural meet ("Zugfestigkeit", "Zugfestigkeiten"). A report number
#: has no ending and is itself.
_ENDINGS = ("en", "er", "es", "em", "e", "n", "s")
STEM_MIN = 4
STEM_CHARS = 7


def _stems(text: str) -> set[str]:
    """The word stems of `text` for the overlap of a note and a subtask:
    lower-cased tokens, umlauts kept, stop-words and words under three
    characters dropped (a page number says nothing, a year and a report
    number stay), one ending stripped, the rest cut to STEM_CHARS."""
    out: set[str] = set()
    for word in _TOKEN.findall(str(text or "").lower()):
        if len(word) < 3 or word in _STOP:
            continue
        for ending in _ENDINGS:
            if word.endswith(ending) and len(word) - len(ending) >= STEM_MIN:
                word = word[:-len(ending)]
                break
        out.add(word[:STEM_CHARS])
    return out


def select_notes(notes: list[str], task: str, *, limit: int | None = None,
                 chars: int | None = None) -> tuple[list[str], bool]:
    """The notes of the lead's working memory a worker on `task` is handed:
    all of them, in their order, when they fit `limit` and `chars`
    (SUBAGENT_MEMORY_NOTES, SUBAGENT_MEMORY_CHARS); else the ones that
    share the most word stems with the task, the newest first among equals,
    as many as fit — a note that does not fit the room left is passed over
    for a shorter one further down. Returns the notes and whether they were
    chosen. A note that shares nothing may still be handed over when the
    matching ones leave room: the worker then reads the newest of what the
    lead noted, as it did before."""
    limit = int(C.SUBAGENT_MEMORY_NOTES) if limit is None else int(limit)
    chars = int(C.SUBAGENT_MEMORY_CHARS) if chars is None else int(chars)
    if len(notes) <= limit and sum(len(n) for n in notes) <= chars:
        return list(notes), False
    want = _stems(task)
    order = sorted(range(len(notes)),
                   key=lambda i: (-len(want & _stems(notes[i])), -i))
    chosen: list[str] = []
    used = 0
    for i in order:
        if len(chosen) >= limit:
            break
        if used + len(notes[i]) > chars:
            continue
        chosen.append(notes[i])
        used += len(notes[i])
    return chosen, True


def memory_context(notes: list[str], task: str, lang: str) -> str:
    """The working memory as the worker's task text carries it: a head that
    says what it is — every note (`mem.list_head`), or how many of how many
    fit the subtask (`mem.list_selected`) — and the notes, one line each."""
    chosen, selected = select_notes(notes, task)
    head = (S("mem.list_selected", lang, shown=len(chosen), total=len(notes))
            if selected else S("mem.list_head", lang, n=len(notes)))
    return head + "\n" + "\n".join(f"- {m}" for m in chosen)


def run_subagent(task: str, memory_in: list[str], filters: dict | None,
                 lang: str, model: str | None, think: bool = False,
                 config_id: int | None = None,
                 run_id: int | None = None, *,
                 as_if: dict | None = None,
                 max_steps: int | None = None,
                 num_predict: int | None = None,
                 request_class: str | None = None,
                 swarm: swarm_control.Swarm | None = None,
                 index: int = 0,
                 round_no: int = 0,
                 budget: bool = True,
                 report_every: int = 0) -> dict:
    """Run one subagent over a focused task. Returns its answer, its LOCAL
    source registry, the notes it added to memory, its step count, whether it
    was stopped early (and why) and its wall time. Never raises for a tool
    error (degrades to a note); a hard LLM failure raises to the caller, which
    records it per subtask.

    With a `swarm`, the worker reads the board before every model call and
    checks whether the swarm is finishing; between two tool calls it checks
    again. Its moves are posted to the swarm's queue and handed to the
    swarm's narrator.

    Without a `budget` (a wave of live research) nothing runs out: the
    worker ends with its answer, a finished swarm, or — stuck for
    SWARM_STALL_STEPS calls, or at SWARM_LIVE_MAX_STEPS steps — the answer
    it is told to write from what it has; every SWARM_CHECKIN_STEPS steps
    it takes stock and goes on from its Stand. With `report_every`, it
    reports back every that many steps (`_report`): the report is posted as
    `report`, kept in its conversation in place of the older tool results
    (`_stub_results`), and handed to the lead with a partial result."""
    worker = _Worker(task, memory_in, filters, lang, model, think=think,
                     config_id=config_id, run_id=run_id, as_if=as_if,
                     max_steps=max_steps, num_predict=num_predict,
                     request_class=request_class, swarm=swarm, index=index,
                     round_no=round_no, budget=budget,
                     report_every=report_every)
    return worker.run()


class _Worker:
    """One run of `run_subagent`: its conversation, its registry and the
    counters its loop reads, with the loop cut into named steps."""

    def __init__(self, task: str, memory_in: list[str], filters: dict | None,
                 lang: str, model: str | None, *, think: bool,
                 config_id: int | None, run_id: int | None,
                 as_if: dict | None, max_steps: int | None,
                 num_predict: int | None, request_class: str | None,
                 swarm: swarm_control.Swarm | None, index: int,
                 round_no: int, budget: bool, report_every: int) -> None:
        self.started = time.monotonic()
        self.filters, self.lang, self.model, self.think = (
            filters, lang, model, think)
        self.config_id, self.run_id, self.as_if = config_id, run_id, as_if
        self.request_class, self.swarm = request_class, swarm
        self.index, self.round_no = index, round_no
        self.control = swarm.worker(index) if swarm is not None else None
        if self.control is not None:
            self.control.status = swarm_control.RUNNING
        self.reg = sources.new()
        self.mem = list(memory_in)     # local copy — shared read, isolated write
        self.base = len(memory_in)
        self._open_conversation(task, memory_in)
        self.predict = num_predict or C.SUBAGENT_NUM_PREDICT
        #: Where the worker ends: out of its budget (eval, batch), or at the
        #: ceiling of live research, where it writes its answer (2026-11-29).
        self.budget = budget
        self.cap = int((max_steps or C.SWARM_WORKER_MAX_STEPS) if budget
                       else max(1, int(C.SWARM_LIVE_MAX_STEPS)))
        self.every = max(0, int(report_every or 0))
        #: The last interim report: its step and its text (the worker's own
        #: numbers — the lead's merge maps them, the page gets `_readable`).
        self.report: tuple[int, str] | None = None
        self.reports = 0
        #: What a final answer may run to before it is condensed (`_digest`).
        self.limit = max(0, int(C.SUBAGENT_DIGEST_CHARS))
        # A subagent runs in a pool worker, where LangChain's contextvar-based
        # config propagation does not reach — hence the callbacks explicitly.
        self.run_config = {"callbacks": tracing.langchain_callbacks()}
        self._reset_loop_state(budget)

    def _open_conversation(self, task: str, memory_in: list[str]) -> None:
        """The system prompt, the tools and the first message — with the
        swarm's board where there is one."""
        from langchain_core.messages import HumanMessage, SystemMessage
        from backend.data import access

        lang, swarm, index = self.lang, self.swarm, self.index
        system = (research_prompts.text("subagent.system", lang,
                                        (self.filters or {}).get(access.GROUP))
                  + S("supplement", lang))
        self.tools = subagent_tools()
        #: The swarm's board (2026-09-26), where the swarm has one: the
        #: worker is told it is one of several, gets `share`, and reads what
        #: the others wrote before every model call (`cursor`: how far it
        #: has read).
        self.board = (swarm.board if swarm is not None
                      and self.control is not None
                      and swarm.board_open else None)
        self.cursor = 0
        #: What this worker's reports already put on the board — for whom,
        #: and which finds (or which words, without one): never twice.
        self.boarded: set = set()
        if self.board is not None:
            peers = list(swarm.workers)
            system += S("subagent.board", lang, me=index + 1, n=len(peers),
                        others="; ".join(
                            S("subagent.board_other", lang, n=w.index + 1,
                              task=_label(w.task, TASK_LABEL_CHARS))
                            for w in peers if w.index != index))
            self.tools = self.tools + [SHARE_TOOL]
        context = ""
        if memory_in:
            # Chosen for the subtask, not dumped (2026-09-26,
            # `memory_context`); `mem` stays whole — memory_read lists its
            # newest, and the worker's own notes go back from it in full.
            context = "\n\n" + memory_context(memory_in, task, lang)
        self.messages = [SystemMessage(content=system),
                         HumanMessage(content=task + context)]

    def _reset_loop_state(self, budget: bool) -> None:
        """The counters the loop reads and writes."""
        self.steps = 0
        self.answer = ""
        #: The message that carried the final answer — None while the worker
        #: has none, and for one stopped or out of steps before it gave one.
        self.final = None
        self.stopped = False
        self.exhausted = False
        self.collected: list[tuple[str, dict, str]] = []
        #: The registry numbers the page has been told about (`found`).
        self.posted: set[str] = set()
        #: Every call made so far and the step that made it first — what
        #: says, on the page, that a step repeats an earlier one
        #: (`step_outcome`).
        self.made: dict[str, int] = {}
        #: A worker of live research takes stock (2026-09-27): `dry` counts
        #: the calls in a row that brought nothing new, `asked_at` is the
        #: step it last took stock at. Eval and batch waves have a budget.
        self.dry = 0
        self.asked_at = 0
        self.takes_stock = (self.swarm is not None and self.control is not None
                            and not budget)
        self.narrator = (self.swarm.narrator if self.swarm is not None
                         else None)

    # -- the model, the page, the swarm -----------------------------------

    def build(self, salt: str | None):
        kwargs: dict = {"think": self.think, "tools": self.tools,
                        "num_predict": self.predict}
        if self.request_class:
            kwargs["request_class"] = self.request_class
        if salt:
            kwargs["cache_salt"] = salt
        return make_llm(self.model, **kwargs)

    def build_condense(self, salt: str | None):
        """The condense call's model: the worker's own, without tools and
        without reasoning (`_digest`)."""
        kwargs: dict = {"think": False, "num_predict": self.predict}
        if self.request_class:
            kwargs["request_class"] = self.request_class
        if salt:
            kwargs["cache_salt"] = salt
        return make_llm(self.model, **kwargs)

    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self.started) * 1000)

    def post(self, ev: dict) -> None:
        if self.swarm is not None:
            self.swarm.post({"type": "phase", "node": "subagent",
                             "round": self.round_no, "index": self.index,
                             **ev})

    def stop_requested(self) -> bool:
        return self.swarm is not None and self.swarm.should_stop(self.index)

    def take_stock(self) -> str:
        """Where the worker stands, told to the page as `stand` (2026-11-29;
        until then a question the person answered): its three lines under
        its own numbers — the Stand a fold is made of."""
        raw, shown = _checkin_text(self.messages, self.build_condense,
                                   self.run_config, self.model, self.lang,
                                   self.reg, self.index)
        self.post({"status": "stand", "step": self.steps, "text": shown,
                   "sources": len(self.reg["info"])})
        return raw

    def write_answer_now(self) -> bool:
        """The worker's answer now, from what it has: one call without
        tools, and the worker settles with it as with any. False when the
        call failed — the worker ends like a stopped one."""
        from langchain_core.messages import HumanMessage

        self.steps += 1
        self.progress(self.steps)
        self.messages.append(HumanMessage(
            content=S("subagent.answer_now", self.lang)))
        try:
            msg = _invoke_guarded(self.build_condense, self.messages,
                                  self.run_config, self.model)
        except Exception:   # noqa: BLE001 -- ends like a stop
            _log.warning("worker %d: the answer-now call failed", self.index,
                         exc_info=True)
            self.stopped = True
            return False
        self.answer = (getattr(msg, "content", "") or "").strip()
        self.final = msg
        return True

    def fold(self, stand_text: str) -> None:
        """The conversation onto its Stand (2026-10-13), where there is
        one and something to fold; the page is told how much went."""
        if not C.SWARM_FOLD or not stand_text:
            return
        folded, dropped = fold_conversation(self.messages, stand_text,
                                            self.steps, self.lang)
        if dropped:
            self.messages[:] = folded
            self.post({"status": "folded", "step": self.steps,
                       "dropped": dropped,
                       "kept": max(0, int(C.SWARM_FOLD_KEEP_ROUNDS))})

    def found(self, step: int) -> None:
        """What this step registered that the page has not seen: told once,
        in the order it was found, each find with its address — so a place
        can be opened while the worker goes on. A tool that found nothing
        new says nothing; a term a later search adds to a find already told
        is the merge's business, not a second event."""
        fresh = [info for no, info in self.reg["info"].items()
                 if no not in self.posted]
        if not fresh:
            return
        self.posted.update(str(info["no"]) for info in fresh)
        self.post({"status": "found", "step": step,
                   "finds": [_find_event(info) for info in fresh]})

    # The moment the pool actually starts this worker: announced up front,
    # a worker waits for its place while the engine serializes (Ollama: one
    # at a time), and its row says "queued" until this — its clock starts
    # here, where the server's clock starts too.
    def progress(self, step: int, name: str = "",
                 args: dict | None = None) -> None:
        """What the worker does now, with what it has found so far. An empty
        tool is a model call: the row stops claiming a search that has long
        returned, and its count takes that search's finds."""
        self.post({"status": "progress", "step": step, "tool": name,
                   "detail": _progress_detail(args or {}),
                   "raw_args": _progress_args(args or {}),
                   "sources": len(self.reg["info"]),
                   # Step 0 is the start: the worker's clock begins with it.
                   "elapsed_ms": self.elapsed_ms() if step else 0})

    # -- the loop ---------------------------------------------------------

    def run(self) -> dict:
        from backend.services import llm as L

        self.progress(0)
        klass = self.request_class or L.current_request_class()
        with L.request_class(klass):
            while self._round():
                pass
            self._finish_answer()
        return self._result()

    def _round(self) -> bool:
        """One pass of the loop: what waits for the worker, a question
        where one is due, one model call and its tool calls, a report where
        one is due. False where the worker ends."""
        if self.stop_requested():
            self.stopped = True
            return False
        if self.steps >= self.cap:
            if not self.budget:
                # The ceiling of live research: it answers from what it has.
                # A runaway guard, so reaching it is logged for the
                # comparison lab to count (2026-11-30).
                _log.warning("worker guard reached: %d steps without an"
                             " answer — answering from what it has",
                             self.steps)
                self.post({"status": "ceiling", "step": self.steps})
                self.write_answer_now()
                return False
            # Out of steps without a final answer. What it found goes back
            # like a stopped worker's: the note alone threw the tool results
            # away while their sources were merged and counted, and the lead
            # had to research the subtask again.
            self.exhausted = True
            return False
        if self.board is not None:
            self._read_board()
        reason = (checkin_due(self.steps, self.asked_at, self.dry)
                  if self.takes_stock else None)
        if reason is not None and not self._take_stock_before_searching(reason):
            return False
        self.steps += 1
        self.progress(self.steps)
        msg = _invoke_guarded(self.build, self.messages, self.run_config,
                              self.model)
        tool_calls = getattr(msg, "tool_calls", None) or []
        if not tool_calls:
            self.answer = (getattr(msg, "content", "") or "").strip()
            self.final = msg
            return False
        self.messages.append(msg)
        # What it said beside its calls, as the page shows the lead's
        # reasoning (2026-10-15, "A worker looks like the agent").
        said = own_words(msg, self.reg)
        if said:
            self.post({"status": "thought", "step": self.steps, "text": said})
        self._call_tools(tool_calls)
        if self.stopped:
            return False
        if (self.every and self.steps % self.every == 0
                and not self.stop_requested()):
            return self._report_back()
        return True

    def _read_board(self) -> None:
        """What the others wrote since the worker last looked: into its
        conversation before the call,
        the finds under its own numbers. Told as `read`, so the page can
        say who has seen a note."""
        from langchain_core.messages import HumanMessage

        fresh, self.cursor = self.board.unread(self.index, self.cursor)
        if not fresh:
            return
        for note in fresh:
            self.messages.append(HumanMessage(content=_note_message(
                note, self.reg, self.posted, self.lang, self.index),
                name=NOTE_BOARD))
        self.board.mark_read(self.index, fresh)
        self.post({"status": "read", "step": self.steps + 1,
                   "notes": [note.id for note in fresh]})

    def _take_stock_before_searching(self, reason: str) -> bool:
        """Stuck: it answers from what it has. Far along: it states its
        Stand and goes on from it, not from its log (2026-10-13). False
        where the worker ends."""
        from langchain_core.messages import HumanMessage

        self.asked_at = self.steps
        if reason == STALL:
            self.post({"status": "stalled", "step": self.steps,
                       "dry": self.dry})
            self.write_answer_now()
            return False
        stand_text = self.take_stock()
        if self.stop_requested():
            self.stopped = True
            return False
        self.dry = 0
        self.fold(stand_text)
        self.messages.append(HumanMessage(
            content=S("subagent.go_on", self.lang), name=NOTE_GO_ON))
        return True

    def _call_tools(self, tool_calls: list) -> None:
        for tc in tool_calls:
            if self.stop_requested():
                self.stopped = True
                break
            self._call_tool(tc)

    def _call_tool(self, tc: dict) -> None:
        """One tool call: run, kept in the conversation, its finds told,
        what it brought posted under its step."""
        from langchain_core.messages import ToolMessage

        reg, steps = self.reg, self.steps
        name = tc.get("name")
        args = tc.get("args") or {}
        self.progress(steps, name or "", args)
        before = len(reg["info"])
        count: int | None = None
        rows: list = []
        try:
            if name == SHARE and self.board is not None:
                # The board is the swarm's, not a corpus tool's: it never
                # opens the store, and it needs the swarm.
                result = _share(self.swarm, reg, self.index, args, steps,
                                self.lang)
            else:
                result, count, rows = dispatch_readonly(
                    reg, self.mem, name, args, self.filters, self.lang,
                    self.config_id, run_id=self.run_id, as_if=self.as_if)
        except Exception as exc:  # noqa: BLE001 — a subagent tool error is local
            result = t("agent.tool.error", self.lang, error=exc)
        self.messages.append(ToolMessage(content=result,
                                         tool_call_id=tc.get("id") or name))
        self.collected.append((name or "", args, result))
        self.found(steps)
        # Nothing new: one more call in a row that was dry. "New" is the
        # lead's notion as well (`ledger.dry_call`): the registry grew. A
        # call that cannot bring a source (the board, a memory note) counts
        # neither way.
        dry = ledger.dry_call(name, before, len(reg["info"]))
        if dry is not None:
            self.dry = self.dry + 1 if dry else 0
        # What the call brought, under its step on the page (2026-09-27):
        # its hits, what was new, whether it repeats.
        signature = call_signature(name, args)
        repeat_of = self.made.get(signature)
        if repeat_of is None:
            self.made[signature] = steps
        self.post(step_outcome(steps, name, count, rows, result, reg,
                               before, repeat_of))
        if self.narrator is not None:
            self.narrator.stepped(self.index, name or "", args, result,
                                  len(reg["info"]), steps)

    def _report_back(self) -> bool:
        """Report back to the main session (2026-09-26): one call without
        tools, posted, and kept in the worker's conversation in place of the
        tool results it sums up. True: the worker goes on."""
        text = _report(self.messages, self.build_condense, self.run_config,
                       self.model, self.lang,
                       max(200, int(C.SWARM_REPORT_CHARS)), self.index,
                       board=self.board is not None)
        if text and self.board is not None:
            text = self._board_report(text)
        if text:
            self._keep_report(text)
        return True

    def _board_report(self, text: str) -> str:
        """The board line of a report, put on the board once per reader and
        find (live, 2026-10-15: one worker told another the same parameters
        three times, in new words each report); a note naming no find is
        known by its words. Returns the report without the line."""
        to, note, text = board_line(text)
        seen = (to, tuple(sorted(f.get("key") or ""
                                 for f in cited_finds(note, self.reg)))
                or note)
        if note and seen not in self.boarded:
            self.boarded.add(seen)
            _share(self.swarm, self.reg, self.index,
                   {"note": note, "to": to, "kind": "finding",
                    "basis": "observed"}, self.steps, self.lang)
        return text

    def _keep_report(self, text: str) -> None:
        from langchain_core.messages import HumanMessage

        self.reports += 1
        self.report = (self.steps, text)
        stubbed = _stub_results(
            self.messages, int(C.SWARM_REPORT_KEEP_RESULTS), self.lang)
        self.messages.append(HumanMessage(content=S(
            "subagent.report_kept", self.lang, step=self.steps, text=text),
            name=NOTE_REPORT))
        self.post({"status": "report", "step": self.steps, "n": self.reports,
                   "text": _readable(text, self.reg),
                   "sources": len(self.reg["info"]),
                   "stubbed": stubbed})

    # -- the end ----------------------------------------------------------

    def _finish_answer(self) -> None:
        self.answer = _without_format_notes(self.answer)
        #: The worker's own answer, whole, before any digest: what the page
        #: shows when somebody clicks it (2026-09-27). The digest below is
        #: the lead's reading of it, fitted to the lead's window.
        self.own = self.answer if self.final is not None else ""
        if (self.final is not None and self.limit
                and len(self.answer) > self.limit):
            # The digest step (2026-09-26): one more model call, and one
            # more row for it. A finish that arrives now is not read before
            # the call — the worker has its answer; the call is short, and
            # the worker settles after it as it would have. Not for a stopped or an
            # exhausted worker: its partial result is tool results, not an
            # answer to condense.
            self.steps += 1
            self.progress(self.steps)
            self.answer = _digest(self.answer, self.messages + [self.final],
                                  self.build_condense, self.run_config,
                                  self.model, self.lang, self.limit,
                                  self.index)

    def _result(self) -> dict:
        stopped, exhausted, steps = self.stopped, self.exhausted, self.steps
        answer, lang, report = self.answer, self.lang, self.report
        why = swarm_control.BY_FINISH if stopped else None
        empty = (self.final is not None and not answer and not stopped
                 and not exhausted)
        if empty:
            _log.warning("worker %d: its answer came back empty after %d"
                         " steps; the merge gets its partial result",
                         self.index, steps)
            answer = _partial(self.collected, steps, EMPTY, "", lang, report)
        elif stopped:
            answer = _partial(self.collected, steps, swarm_control.BY_FINISH,
                              answer, lang, report)
        elif exhausted:
            answer = _partial(self.collected, steps, EXHAUSTED, answer, lang,
                              report)
        return {"answer": answer, "reg": self.reg,
                "notes": self.mem[self.base:], "steps": steps,
                "stopped": stopped, "why": why,
                "elapsed_ms": self.elapsed_ms(),
                # Out of steps: settles as done, and the row may say why.
                "exhausted": exhausted,
                # Its own answer, for the page — only where it gave one.
                "own_answer": "" if (stopped or exhausted)
                else (self.own or "")}


def _merge_subresult(parent_reg: dict, parent_memory: list[str],
                     sub: dict) -> tuple[str, dict[str, int]]:
    """Fold one subagent result into the parent: re-register its sources (real
    numbers), rewrite its [Quelle N] local→parent, append its memory notes.
    Returns the text and what each of the worker's finds is numbered now,
    keyed as the page knows them (`find_key`) — the ledger's numbers."""
    remap: dict[str, int] = {}
    numbers: dict[str, int] = {}
    for local_no_str, info in sub["reg"]["info"].items():
        pn = sources.register(parent_reg, info["file"], info.get("place"),
                              matches=info.get("matches"),
                              figure=info.get("figure"),
                              **{k: info.get(k) for k in sources.INFO_KEYS})
        remap[local_no_str] = pn
        numbers[find_key(info)] = pn
    def _remap(m):
        # A bracket may hold a list/range (`[Quelle 1-3]`); remap every local
        # number and re-emit as an explicit comma list, since the parent numbers
        # need not stay contiguous.
        mapped = [str(remap.get(str(n), n)) for n in _cite_numbers(m.group(1))]
        return f"[Quelle {', '.join(mapped)}]"

    text = _CITE.sub(_remap, sub["answer"])
    for note in sub["notes"]:
        if note not in parent_memory:
            parent_memory.append(note)
    return text, numbers


#: How often a background load of an Ollama worker model is tried (20 s
#: apart, `llm.ollama_warmup`): a pod that was asleep takes a while to answer.
WARM_RETRIES = 10
#: Worker models being made ready in the background right now — one load
#: each, however many waves find the model cold meanwhile.
_WARMING: set[str] = set()
_WARMING_LOCK = threading.Lock()


def warm_worker_model(model: str, lang: str) -> bool:
    """Make a sleeping worker model ready, in the background. False when a
    load of it is already under way.

    A compat engine serves one model, and starting its pod is loading it.
    The Ollama pod serves many, and starting it loads none: a worker model
    that was not resident was "woken" on every wave, found cold again on the
    next, handed its wave to the lead each time — and nothing ever sent it a
    request, so it was never used at all. So an Ollama worker model is
    loaded, with the context its workers will ask for (`OLLAMA_NUM_CTX`, as
    `model.make_llm` does — another one would load it twice)."""
    with _WARMING_LOCK:
        if model in _WARMING:
            return False
        _WARMING.add(model)

    def run() -> None:
        from backend.services import llm

        try:
            slug = llm.compat_service(model)
            if slug:
                llm.wake_service(lang, slug)
                return
            reason = llm.wake_service(lang, "ollama")
            if reason:
                _log.warning("worker model %s: the Ollama pod does not start"
                             " (%s)", model, reason)
                return
            waited = llm.ollama_warmup(model, llm.OLLAMA_NUM_CTX,
                                       retries=WARM_RETRIES)
            _log.info("worker model %s loaded in %.1f s", model, waited)
        except Exception:   # noqa: BLE001 -- warming is a courtesy
            _log.warning("worker model %s could not be loaded", model,
                         exc_info=True)
        finally:
            with _WARMING_LOCK:
                _WARMING.discard(model)

    threading.Thread(target=run, name="warm-worker-model", daemon=True).start()
    return True


def _ready_worker_model(profile: FanoutProfile, lead: str | None,
                        lang: str) -> tuple[str | None, str | None]:
    """The model this wave's workers actually run on, and why not the one
    asked for. A dedicated worker model that is asleep is made ready in the
    background (`warm_worker_model`) and the lead takes the wave — waiting
    four minutes for a cold start is exactly what the fan-out exists to
    avoid."""
    wanted = profile.worker_model
    if not wanted or not lead or wanted == lead:
        return wanted or lead, None
    from backend.services.llm import model_cold

    try:
        cold = model_cold(wanted)
    except Exception:   # noqa: BLE001 -- the status check is a courtesy
        cold = False
    if not cold:
        return wanted, None
    warm_worker_model(wanted, lang)
    return lead, S("swarm.worker_fallback", lang, model=wanted, lead=lead)


def run_delegate(parent_reg: dict, parent_memory: list[str], args: dict,
                 filters: dict | None, lang: str, model: str | None,
                 emit=None, round_no: int = 0,
                 config_id: int | None = None,
                 run_id: int | None = None,
                 profile: FanoutProfile | None = None,
                 as_if: dict | None = None,
                 outcome: dict | None = None,
                 question: str = "",
                 result_chars: int | None = None) -> tuple[str, int]:
    """The `delegate` tool: fan `tasks` out to concurrent subagents, then merge
    results in task order into the parent registry/memory. Returns the
    combined tool-message text and the number of subagents that ran; an
    `outcome` dict is filled with how the swarm ended (`finish_cause`: None
    when every worker finished on its own, "finish" when the swarm was
    ended early).

    `result_chars` is the budget the merged text has to fit (what the lead's
    window leaves, `graph._delegate_result_chars`; None = unbounded, as it
    was before 2026-09-26): the label lines stay whole, every worker's text
    gets a fair share of the rest (`_worker_share`), and a longer one is cut
    at a word boundary and closed with `delegate.clipped`. The cut comes
    AFTER the merge, so the registry holds every find and every number in
    the kept part is valid — what the lead loses is prose, never a source.

    `emit` is the tools node's stream writer and is only ever called from
    THIS thread. The pool threads post into the swarm's queue; this thread
    waits on the futures with a short timeout (not `as_completed`, which
    would hold every event back until a worker finishes) and drains the queue
    between waits. What the stream sees, in order:

      swarm active -> subagent active (each) -> progress / found / thought /
      outcome / report / stand / stalled / ceiling (live)
      -> swarm note (a worker wrote on the board) / subagent read (a worker
      took notes into its conversation)
      -> subagent done | stopped | error (each) -> swarm done (with `numbers`:
      what every find told as `found` is numbered after the merge)

    A wave in live research takes one of MPA_SWARM_MAX_ACTIVE slots first and
    says so while it waits. An eval's fan-out takes none.

    A worker the pool cannot start yet is announced `queued` and reports its
    start (`progress`, step 0). A
    narrator (`narrator.for_swarm`) tells the page where each worker is
    heading while somebody watches (`narration` events), and the head says
    which model it runs on (`narrator`)."""
    emit = emit or (lambda _ev: None)
    profile = profile or fanout_profile(model)
    tasks = wave_tasks(args.get("tasks"))
    if not tasks:
        return S("delegate.need_tasks", lang), 0
    wave = _Wave(parent_reg, parent_memory, tasks, filters, lang, model, emit,
                 round_no, config_id, run_id, profile, as_if, question)
    swarm = wave.swarm
    with swarm_control.running(swarm):
        wave.run_workers()
        for ev in swarm.drain():
            emit(ev)
        text, summary, n_workers = wave.merge(result_chars)
    if outcome is not None:
        outcome["finish_cause"] = swarm.finish_cause
    _log.info("swarm round %s: %d workers on %s (concurrency %d) in %d ms,"
              " %d new sources", round_no, n_workers, wave.worker_model,
              wave.concurrency, summary["ms"], summary["sources"])
    return text, n_workers


class _Wave:
    """One `run_delegate`: the swarm, its workers' model and pool, and the
    merge of what they found into the lead's registry and memory."""

    def __init__(self, parent_reg: dict, parent_memory: list[str],
                 tasks: list[str], filters: dict | None, lang: str,
                 model: str | None, emit, round_no: int,
                 config_id: int | None, run_id: int | None,
                 profile: FanoutProfile, as_if: dict | None,
                 question: str) -> None:
        from backend.data import access

        self.parent_reg, self.parent_memory = parent_reg, parent_memory
        self.tasks, self.filters, self.lang = tasks, filters, lang
        self.emit, self.round_no = emit, round_no
        self.config_id, self.run_id = config_id, run_id
        self.profile, self.as_if = profile, as_if
        self.swarm = swarm_control.Swarm(swarm_control.current_thread_id(),
                                         round_no, tasks)
        self.worker_model, self.worker_note = _ready_worker_model(
            profile, model, lang)
        self.concurrency = (concurrency_for(self.worker_model)
                            if self.worker_model != profile.worker_model
                            else profile.concurrency)
        self.started = time.monotonic()
        self.before = len(parent_reg.get("info") or {})
        # Only a wave somebody waits for takes a slot — the slot keeps two
        # swarms from sharing one engine at once; how many workers a wave
        # has is the plan's. An eval's fan-out starts at once.
        self.capped = profile.request_class == "swarm"
        # The active-span context is a contextvar and does not travel into a
        # worker thread, so the parent is captured HERE (in the tools node,
        # where tool.delegate is current) and adopted explicitly inside the
        # worker — otherwise every subagent would open its own orphan root
        # trace instead of nesting under the turn.
        self.parent_span = tracing.current_span()
        self.results: dict[int, dict | Exception] = {}
        self.teller = narration.for_swarm(
            self.swarm.post, lang, round_no, tasks, profile.request_class,
            question, group=(filters or {}).get(access.GROUP))
        self.swarm.narrator = self.teller

    def traced_subagent(self, task: str, index: int) -> dict:
        """One worker, counted as a worker of the turn's group
        (`backend.data.usage`) — a pool thread starts without the turn's
        scope, so the group comes from the filters."""
        from backend.data import access
        from backend.data.usage import record
        with record.spending(record.WORKER,
                             (self.filters or {}).get(access.GROUP)):
            return self._traced_subagent(task, index)

    def _traced_subagent(self, task: str, index: int) -> dict:
        profile = self.profile
        with tracing.child(f"subagent[{index}]", tracing.AGENT,
                           self.parent_span) as span:
            tracing.set_inputs(span, {"task": task, "index": index,
                                      "model": self.worker_model,
                                      "think": profile.worker_think,
                                      "request_class": profile.request_class,
                                      "filters": self.filters,
                                      "memory": self.parent_memory})
            res = run_subagent(task, self.parent_memory, self.filters,
                               self.lang, self.worker_model,
                               profile.worker_think,
                               self.config_id, self.run_id, as_if=self.as_if,
                               max_steps=profile.max_steps,
                               request_class=profile.request_class,
                               swarm=self.swarm, index=index,
                               round_no=self.round_no,
                               budget=profile.max_steps is not None,
                               report_every=(C.SWARM_REPORT_EVERY
                                             if profile.max_steps is None
                                             else 0))
            tracing.set_outputs(span, {"answer": res["answer"],
                                       "steps": res["steps"],
                                       "stopped": res["stopped"],
                                       "sources": len(res["reg"]["info"]),
                                       "notes": res["notes"]})
            return res

    def settle(self, i: int, outcome: dict | Exception) -> None:
        """Record a worker's end and put it on the stream."""
        self.results[i] = outcome
        control = self.swarm.workers[i]
        if isinstance(outcome, Exception):
            control.settle(swarm_control.ERROR)
            ev = {"type": "phase", "node": "subagent", "status": "error",
                  "round": self.round_no, "index": i, "error": str(outcome)}
        else:
            control.settle(swarm_control.STOPPED if outcome["stopped"]
                           else swarm_control.DONE)
            ev = self._done_event(i, control, outcome)
        control.outcome = ev
        self.emit(ev)
        if self.teller is not None:
            self.teller.settled(i, control.status, ev.get("steps"),
                                ev.get("sources"))

    def _done_event(self, i: int, control, outcome: dict) -> dict:
        """The event of a worker that ended without an error."""
        ev = {"type": "phase", "node": "subagent",
              "status": control.status, "round": self.round_no, "index": i,
              "steps": outcome["steps"],
              "sources": len(outcome["reg"]["info"]),
              "elapsed_ms": outcome["elapsed_ms"]}
        if outcome.get("exhausted"):
            # Done, but out of steps: the row says so — what it found went
            # back, and the lead knows the subtask is not finished.
            ev["exhausted"] = True
        if outcome.get("own_answer") and not outcome["stopped"]:
            # Its own answer (2026-09-27): a worker is a search of its own,
            # and a click on it shows what it found out — citations as
            # markers into the finds they name, never its numbers.
            text, cites, clipped = answer_for_page(
                outcome["own_answer"], outcome["reg"],
                max(0, int(C.SWARM_ANSWER_CHARS)))
            if text:
                ev["answer"] = text
                ev["cites"] = cites
                if clipped:
                    ev["answer_clipped"] = True
        return ev

    def run_workers(self) -> None:
        """Take a slot where the wave needs one, announce the swarm and its
        workers, and run the pool — or settle every worker as finished
        where the wave was finished while it waited."""
        swarm, emit, round_no = self.swarm, self.emit, self.round_no
        slot = False
        if self.capped:
            def waiting(active: int, cap: int) -> None:
                emit({"type": "phase", "node": "swarm", "status": "waiting",
                      "round": round_no, "active": active, "cap": cap})
            slot = swarm_control.acquire_slot(swarm.finishing.is_set, waiting)
        try:
            self._announce()
            if self.capped and not slot:
                # Finished while it waited for a place: nothing ran.
                for i in range(len(self.tasks)):
                    self.settle(i, {"answer": _partial(
                        [], 0, swarm_control.BY_FINISH, "", self.lang),
                        "reg": sources.new(), "notes": [], "steps": 0,
                        "stopped": True, "why": swarm_control.BY_FINISH,
                        "elapsed_ms": 0})
            else:
                _run_pool(swarm, self.tasks, self.traced_subagent,
                          self.settle, emit, self.concurrency, self.lang,
                          round_no)
        finally:
            if slot:
                swarm_control.release_slot()
            if self.teller is not None:
                self.teller.close()

    def _announce(self) -> None:
        # `think`: whether the workers reason. The swarm tier's do not by
        # default (MPA_SWARM_WORKER_THINK), and the answer is built on their
        # results — the head says so.
        teller = self.teller
        active_ev = {"type": "phase", "node": "swarm", "status": "active",
                     "round": self.round_no, "workers": len(self.tasks),
                     "worker_model": self.worker_model,
                     "concurrency": self.concurrency,
                     "think": bool(self.profile.worker_think),
                     "narrator": teller.model if teller is not None else None}
        if self.worker_note:
            active_ev["note"] = self.worker_note
        self.emit(active_ev)
        # Announce every subagent before the pool starts, so the UI shows
        # them all at once (index ties an event to its row). The pool starts
        # them in order, so the ones past `concurrency` wait for a place —
        # said as `queued`, until their own start event.
        for i, task in enumerate(self.tasks):
            ev = {"type": "phase", "node": "subagent", "status": "active",
                  "round": self.round_no, "index": i,
                  "task": _label(task, TASK_EVENT_CHARS)}
            if i >= self.concurrency:
                ev["queued"] = True
            self.emit(ev)

    def merge(self, result_chars: int | None) -> tuple[str, dict, int]:
        """Every worker's result into the lead's registry and memory, fitted
        to `result_chars`; the swarm's `done` with its numbers is emitted.
        Returns the tool-message text, the summary and the worker count."""
        lang = self.lang
        workers = list(self.swarm.workers)
        lines = [S("delegate.head", lang, n=len(workers))]
        sections, numbers = self._sections(workers)
        texts = [text for _, text in sections if text is not None]
        #: The finds several workers cited on their own (2026-11-29), fused
        #: by rank: where the lead reads first.
        agreed = agreed_line(texts, lang)
        if agreed:
            lines.append(agreed)
        #: What the board holds that the lead has to settle (2026-10-13):
        #: the contradictions and the open questions, under the digests.
        board_lines = _board_digest(self.swarm, lang)
        share = None
        if result_chars is not None and texts:
            fixed = sum(len(line) + 1 for line in lines) + sum(
                len(line) + 1 for head, _ in sections for line in head) + sum(
                len(line) + 1 for line in board_lines)
            share = _worker_share(int(result_chars), fixed, len(texts))
        clipped = 0
        for head, text in sections:
            lines.extend(head)
            if text is None:
                continue
            if share is not None:
                text, cut = _fitted(text, share, lang)
                clipped += int(cut)
            lines.append(text)
        lines.extend(board_lines)
        if clipped:
            _log.warning("swarm round %s: %d of %d worker results clipped to"
                         " %d chars each — %d chars merged, %d allowed",
                         self.round_no, clipped, len(texts), share,
                         sum(len(text) for text in texts), result_chars)
        summary = {"type": "phase", "node": "swarm", "status": "done",
                   "round": self.round_no, "workers": len(workers),
                   "ms": int((time.monotonic() - self.started) * 1000),
                   "sources": (len(self.parent_reg.get("info") or {})
                               - self.before),
                   "numbers": numbers}
        self.swarm.summary = summary
        self.emit(summary)
        return "\n".join(lines), summary, len(workers)

    def _sections(self, workers: list
                  ) -> tuple[list[tuple[list[str], str | None]], dict]:
        """Each worker's section — its label lines, and its merged text
        (None where it failed) — and what every find told as `found` is
        numbered after the merge, keyed as the page knows it. One map for
        the swarm: the key is the find's identity, so two workers on the
        same page share it and its number. The texts are fitted to the
        budget only once every merge has run, so the cut never touches the
        registry."""
        lang = self.lang
        numbers: dict[str, int] = {}
        sections: list[tuple[list[str], str | None]] = []
        for i, control in enumerate(workers, 1):
            res = self.results.get(i - 1)
            head = ["\n" + S("delegate.sub_label", lang, i=i,
                             task=_label(control.task, TASK_LABEL_CHARS))]
            if isinstance(res, Exception) or res is None:
                head.append(S("delegate.sub_failed", lang, error=res))
                sections.append((head, None))
                continue
            text, numbered = _merge_subresult(self.parent_reg,
                                              self.parent_memory, res)
            numbers.update(numbered)
            sections.append((head, text))
        return sections, numbers


#: How many agreed finds the merged result names, at most.
AGREED_FINDS = 8


def agreed_finds(texts: list[str]) -> list[tuple[int, int]]:
    """The parent numbers that two or more workers cite, fused by the rank
    each worker cites them at (reciprocal rank fusion, as the retrieval
    fuses its arms: a worker's first citation is its strongest), each with
    how many workers cite it — best first, at most AGREED_FINDS. A worker
    counts a find once. Workers that found the same page on their own are
    the swarm's best evidence and the cheapest check: one `read_page`."""
    from backend.data.embeddings import K_RRF

    score: dict[int, float] = {}
    cited_by: dict[int, int] = {}
    for text in texts:
        order: list[int] = []
        for match in _CITE.finditer(text or ""):
            for n in _cite_numbers(match.group(1)):
                if n not in order:
                    order.append(n)
        for rank, n in enumerate(order):
            score[n] = score.get(n, 0.0) + 1.0 / (K_RRF + rank + 1)
            cited_by[n] = cited_by.get(n, 0) + 1
    agreed = [n for n in score if cited_by[n] >= 2]
    agreed.sort(key=lambda n: (-score[n], n))
    return [(n, cited_by[n]) for n in agreed[:AGREED_FINDS]]


def agreed_line(texts: list[str], lang: str) -> str:
    """The merged result's line naming the agreed finds, or ""."""
    agreed = agreed_finds(texts)
    if not agreed:
        return ""
    return S("delegate.agreed", lang, finds=", ".join(
        S("delegate.agreed_find", lang, n=n, workers=k) for n, k in agreed))


def _board_digest(swarm: swarm_control.Swarm, lang: str) -> list[str]:
    """The notes of the board the lead has to settle (2026-10-13): every
    contradiction and every open question, as the page reads them, with
    who wrote it and what it rests on — within SWARM_BOARD_DIGEST_CHARS,
    the newest first to go. A finding is in its writer's digest already.
    Nothing for a swarm without
    a board, or a board without such notes."""
    if not swarm.board_open:
        return []
    notes = swarm.board.of_kinds((swarm_control.CONTRADICTION, swarm_control.OPEN))
    if not notes:
        return []
    limit = max(200, int(C.SWARM_BOARD_DIGEST_CHARS))
    lines = ["", S("delegate.board_head", lang)]
    used = sum(len(line) + 1 for line in lines)
    for note in notes:
        who = S("board.worker", lang, n=note.sender + 1)
        basis = (S(f"subagent.note_basis.{note.basis}", lang) if note.basis
                 else "")
        line = S("delegate.board_line", lang,
                 kind=S(f"delegate.board_kind.{note.kind}", lang), who=who,
                 basis=f" ({basis})" if basis else "",
                 text=" ".join(note.text.split()))
        if used + len(line) + 1 > limit:
            lines.append(S("delegate.board_more", lang,
                           n=len(notes) - (len(lines) - 2)))
            break
        lines.append(line)
        used += len(line) + 1
    return lines


def _run_pool(swarm: swarm_control.Swarm, tasks: list[str], work, settle,
              emit, concurrency: int, lang: str, round_no: int = 0) -> None:
    """Run the workers and keep the stream fed while they do. A worker that
    was stopped before its turn in the pool is cancelled there and settles at
    once as stopped, instead of when a place frees up."""
    with ThreadPoolExecutor(max_workers=max(1, concurrency),
                            thread_name_prefix="subagent") as ex:
        futs = {}
        # Each worker in the turn's usage scope (a comparison's workers are
        # the comparison's, `record.carried`).
        from backend.data.usage import record
        for i, task in enumerate(tasks):
            futs[ex.submit(record.carried(work), task, i)] = i
        pending = set(futs)
        while pending:
            done, pending = wait(pending, timeout=POLL_S,
                                 return_when=FIRST_COMPLETED)
            for ev in swarm.drain():
                emit(ev)
            for fut in sorted(done, key=futs.get):
                i = futs[fut]
                if fut.cancelled():
                    continue
                try:
                    settle(i, fut.result())
                except Exception as exc:  # noqa: BLE001 — record, don't sink the batch
                    settle(i, exc)
            for fut in list(pending):
                i = futs[fut]
                if swarm.should_stop(i) and fut.cancel():
                    pending.discard(fut)
                    settle(i, {"answer": _partial([], 0, swarm_control.BY_FINISH,
                                                  "", lang),
                               "reg": sources.new(), "notes": [], "steps": 0,
                               "stopped": True, "why": swarm_control.BY_FINISH,
                               "elapsed_ms": 0})
