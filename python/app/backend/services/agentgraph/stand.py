"""The running Stand of a research — a structured summary a small model keeps
beside the transcript, and the compaction swaps in for the rounds it covers
(2026-09-26).

After a swarm's synthesis was refused by the engine: "Wir müssen
smart für das Benutzen von langen Chatverläufen und Agentenschwärmen werden
— schaue dir gängige Techniken bei Anthropic ab." The compaction of that
day could do one thing: stub an old tool result down to a note. A research
of twelve rounds kept two verbatim and forgot the ten before them; the
model then searched what it had already found, or answered without it.

**What a Stand is.** Anthropic's compaction ("Effective context engineering
for AI agents", the compaction docs) replaces older turns with a STRUCTURED
summary that keeps decisions, open points and identifiers and drops the
redundant tool output — here: the question as the person has put and
sharpened it, the findings with their evidence `[Quelle N]`, the evidence
itself by file and place, what is open, what the person said in between,
what was not found. The `[Quelle N]` stand as they stand in the transcript:
the parent registry's numbers are stable within a thread, so the model
reads a page again by its number instead of holding its text (just-in-time
retrieval), and a number the transcript never held is dropped from the
Stand before it can mislead anybody (`_keep_known`, beside the rule in the
prompt).

**Folded in the background, round by round.** Built like the swarm's
narrator (narrator.py), for the same reasons: one daemon thread per
thread of research, a queue of rounds, one model call at a time, the start
of the answer PREFILLED so the small model cannot ramble, every failure
swallowed, MAX_FAILURES in a row and it goes silent — the compaction then
stubs as it always did. A fold is `previous Stand + this round` (the
assistant's comment and calls, each result clipped to STAND_RESULT_CHARS,
the whole digest to STAND_INPUT_CHARS, so it fits the small model's 16k
window) and costs the research nothing anybody waits for: the graph hands
the folder every COMPLETE round when it runs its compaction
(`feed_transcript`), the fold runs while the next round thinks, and the
compaction after that finds it there (`Folder.folds`). The folder keeps
the last STAND_HISTORY folds, because the compaction leaves the newest
COMPACT_KEEP_ROUNDS rounds verbatim and can never use the newest fold.
The folds are persisted with the thread (`State.stand`), so a fresh
process continues the chain instead of starting it over.

**Which model.** MPA_STAND_MODEL, or the narrator's (qwen3:8b on the
second card, the one a research on the vLLM engine leaves idle). Never a
model outside the house: the Stand is made of confidential reports.

**Where the Stand goes.** `apply` replaces everything between the thread's
original question and the end of the newest round the fold covers by ONE
user message — the block, `stand.block` — under the id of the first
message it replaces, so `add_messages` puts it where that message stood;
the rest goes as RemoveMessage. The system message and the original
question stay; so does the question of the current turn where the fold
reaches into it. No assistant call is left without its results and no
result without its call: a round goes whole or not at all.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, field

from backend.data.usage import record as usage
from backend.i18n import DEFAULT as DEFAULT_LANG
from backend.services.agentgraph import config as C, research_prompts
from backend.services.agentgraph.config import S
from backend.services.citations import CITE_RE, expand_body

_log = logging.getLogger(__name__)

#: The `name` of the block message in the transcript — how every reader
#: tells the Stand from a question the person typed.
BLOCK_NAME = "stand"

#: How long a fold may be SILENT (it streams, 2026-10-15): the first may
#: have to load the model; the rest are asides. Not a limit on the fold —
#: under a swarm a Stand took 34-50 s to write, and a limit on the whole
#: call threw one away at 60 s.
FIRST_TIMEOUT_S = 120
TIMEOUT_S = 60
#: Consecutive failures after which the folder stops asking.
MAX_FAILURES = 3
#: How long the thread sleeps when nothing is left to fold, and after how
#: long without work it ends (a folder is re-created from the persisted
#: folds when its thread is asked again).
IDLE_S = 0.25
IDLE_EXIT_S = 600.0
#: What a Stand may be, whatever the model wrote (a guard beside num_predict).
STAND_CHARS = 12000
#: How much of a tool's arguments a fold is shown.
ARGS_CHARS = 200

_TAGS = re.compile(r"</?think>", re.IGNORECASE)


@dataclass
class Fold:
    """One Stand: its text, the newest round it covers (`through`, the id of
    the assistant message that opened that round), how many rounds it
    stands for, who wrote it and what it cost."""
    text: str
    through: str
    rounds: int
    model: str
    ms: int
    folded_tokens: int = 0

    def as_dict(self) -> dict:
        return {"text": self.text, "through": self.through, "rounds": self.rounds,
                "model": self.model, "ms": self.ms,
                "folded_tokens": self.folded_tokens}

    @classmethod
    def from_dict(cls, raw) -> "Fold | None":
        if not isinstance(raw, dict) or not raw.get("text") or not raw.get("through"):
            return None
        try:
            return cls(text=str(raw["text"]), through=str(raw["through"]),
                       rounds=int(raw.get("rounds") or 0),
                       model=str(raw.get("model") or ""),
                       ms=int(raw.get("ms") or 0),
                       folded_tokens=int(raw.get("folded_tokens") or 0))
        except (TypeError, ValueError):
            return None


@dataclass
class Segment:
    """One round as the transcript holds it: the assistant message that
    opened it and everything up to the next one — its tool results, and a
    message the person put in between (a course correction, the next
    question)."""
    ai_id: str
    messages: list = field(default_factory=list)


def is_block(msg) -> bool:
    """Whether `msg` is the Stand's block in a transcript."""
    return getattr(msg, "name", None) == BLOCK_NAME


def _is_ai(msg) -> bool:
    return str(getattr(msg, "type", "") or "") in ("ai", "AIMessageChunk")


def _is_human(msg) -> bool:
    return str(getattr(msg, "type", "") or "") == "human"


def _is_tool(msg) -> bool:
    return str(getattr(msg, "type", "") or "") == "tool"


def segments(messages: list) -> list[Segment]:
    """The rounds of a transcript, in order. A round is complete when the
    next one has begun (the caller feeds `segments(...)[:-1]`); the last one
    may still be growing."""
    out: list[Segment] = []
    for msg in messages:
        if _is_ai(msg) and getattr(msg, "id", None):
            out.append(Segment(ai_id=str(msg.id), messages=[msg]))
        elif out:
            out[-1].messages.append(msg)
    return out


def _chars(messages: list) -> int:
    total = 0
    for m in messages:
        total += len(str(getattr(m, "content", "") or ""))
        for tc in (getattr(m, "tool_calls", None) or []):
            total += len(str(tc.get("args", "")))
    return total


def numbers_in(text: str) -> set[int]:
    """Every `[Quelle N]` a text names."""
    out: set[int] = set()
    for m in CITE_RE.finditer(text or ""):
        out.update(expand_body(m.group(1)))
    return out


def _keep_known(text: str, known: set[int]) -> str:
    """The text with every `[Quelle N]` the transcript never held taken
    out — a number the model made up would open the wrong page, or none."""
    def fix(m: re.Match) -> str:
        nums = [n for n in expand_body(m.group(1)) if n in known]
        if not nums:
            return ""
        return "[Quelle " + ", ".join(str(n) for n in nums) + "]"
    cleaned = CITE_RE.sub(fix, text or "")
    return re.sub(r"[ \t]+\n", "\n", re.sub(r"  +", " ", cleaned))


def clean(answer: str, lang: str, known: set[int]) -> str:
    """The Stand as the transcript gets it: the prefilled start glued on
    where the model continued it (a service that ignored the prefill
    answers with the whole Stand), no tags, only known numbers, capped."""
    text = _TAGS.sub("", answer or "").strip()
    head = S("stand.prefill", lang).strip()
    if not text.upper().startswith(head.upper()):
        text = S("stand.prefill", lang) + text
    text = _keep_known(text, known).strip()
    if len(text) > STAND_CHARS:
        text = text[:STAND_CHARS].rstrip() + "…"
    return text


def digest(previous: Fold | None, segment_messages: list, round_no: int,
           lang: str = DEFAULT_LANG) -> str:
    """What one fold is shown: the Stand so far and the round — the
    assistant's comment and calls, each result clipped, a message from the
    person as such, an answer as such. Bounded as a whole
    (STAND_INPUT_CHARS): the fold has to fit the small model's window."""
    lines = [S("stand.previous", lang, text=previous.text) if previous
             else S("stand.none", lang), S("stand.round", lang, n=round_no)]
    results = [m for m in segment_messages if _is_tool(m)]
    per_result = C.STAND_RESULT_CHARS
    if results:
        # A round of many results shares the budget; the head of each is
        # what says whether it found anything.
        per_result = max(400, min(C.STAND_RESULT_CHARS,
                                  C.STAND_INPUT_CHARS // len(results)))
    for m in segment_messages:
        content = " ".join(str(getattr(m, "content", "") or "").split())
        if _is_ai(m):
            calls = getattr(m, "tool_calls", None) or []
            if calls:
                if content:
                    lines.append(S("stand.comment", lang, text=content[:2000]))
                for tc in calls:
                    args = ", ".join(f"{k}={v}" for k, v in (tc.get("args") or {}).items())
                    lines.append(S("stand.call", lang, tool=tc.get("name") or "?",
                                   args=args[:ARGS_CHARS]))
            elif content:
                lines.append(S("stand.answer", lang, text=content[:per_result]))
        elif _is_tool(m):
            text = content
            if len(text) > per_result:
                cut = len(text) - per_result
                text = text[:per_result].rstrip() + " " + S("stand.clipped", lang, cut=cut)
            lines.append(S("stand.result", lang, tool=getattr(m, "name", None) or "?",
                           text=text))
        elif _is_human(m) and not is_block(m) and content:
            lines.append(S("stand.note", lang, text=content[:2000]))
    return "\n".join(lines)


def fold_once(previous: Fold | None, segment_messages: list, through: str,
              lang: str, model: str, calls_before: int = 0,
              group: int | None = None) -> Fold | None:
    """One fold, blocking: the new Stand for `previous` plus this round, or
    None when the model would not say. Never raises."""
    from backend.services import llm

    known = numbers_in(previous.text) if previous else set()
    for m in segment_messages:
        known |= numbers_in(str(getattr(m, "content", "") or ""))
    round_no = (previous.rounds if previous else 0) + 1
    started = time.monotonic()
    timeout = FIRST_TIMEOUT_S if calls_before == 0 else TIMEOUT_S
    try:
        with llm.request_class("swarm"), \
                usage.spending(usage.STAND, group):
            message = llm.chat_raw(
                [{"role": "system", "content": research_prompts.text(
                    "stand.system", lang, group)},
                 {"role": "user", "content": digest(previous, segment_messages,
                                                    round_no, lang)},
                 {"role": "assistant", "content": S("stand.prefill", lang)}],
                model=model, max_tokens=C.STAND_TOKENS, think=False,
                timeout=timeout, lang=lang, streamed=True)
    except Exception:   # noqa: BLE001 -- a fold may never cost a round
        _log.warning("stand: %s did not fold round %d", model, round_no,
                     exc_info=True)
        return None
    text = clean(str(message.get("content") or ""), lang, known)
    if len(text) <= len(S("stand.prefill", lang)):
        _log.info("stand: %s wrote no Stand for round %d", model, round_no)
        return None
    folded = (previous.folded_tokens if previous else 0) + _chars(segment_messages) // 4
    return Fold(text=text, through=through, rounds=round_no, model=model,
                ms=int((time.monotonic() - started) * 1000), folded_tokens=folded)


class Folder:
    """The folder of one thread of research. Fed by the graph (cheap, any
    thread), folding on its own thread, read by the compaction."""

    def __init__(self, thread_id: str, lang: str, model: str,
                 folds: list[Fold] | None = None, group: int | None = None):
        self.thread_id = thread_id
        self.lang = lang
        self.model = model
        self.group = group
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self._closed = threading.Event()
        self._folds: list[Fold] = list(folds or [])[-max(1, C.STAND_HISTORY):]
        self._queue: list[Segment] = []
        self._fed: set[str] = set()
        self._synced = False
        self._calls = 0
        self._failures = 0
        self._thread: threading.Thread | None = None

    # -- fed by the graph -------------------------------------------------------

    def feed_transcript(self, segs: list[Segment]) -> int:
        """Hand the folder every complete round it has not seen; how many
        were queued. The first call after a start marks what the persisted
        fold already covers, so a fresh process does not fold it twice."""
        complete = segs[:-1]
        queued = 0
        with self._lock:
            if not self._synced:
                self._synced = True
                through = self._folds[-1].through if self._folds else None
                if through is not None:
                    for seg in complete:
                        self._fed.add(seg.ai_id)
                        if seg.ai_id == through:
                            break
                    else:
                        # Covered rounds no longer in the transcript (the
                        # block stands for them): nothing to mark.
                        self._fed.clear()
            for seg in complete:
                if seg.ai_id in self._fed:
                    continue
                self._fed.add(seg.ai_id)
                self._queue.append(seg)
                queued += 1
            if queued:
                self._idle.clear()
        if queued:
            self._wake.set()
        return queued

    def folds(self) -> list[Fold]:
        with self._lock:
            return list(self._folds)

    @property
    def busy(self) -> bool:
        """A round queued or a fold in flight."""
        return not self._idle.is_set() and not self._closed.is_set()

    def wait(self, timeout: float) -> bool:
        """Wait for the folds in flight, at most `timeout` seconds."""
        return self._idle.wait(timeout)

    # -- the thread -----------------------------------------------------------------

    def start(self) -> "Folder":
        # In the scope of the turn that started it (a comparison's Stand is
        # the comparison's, `usage.carried`).
        self._thread = threading.Thread(target=usage.carried(self._run),
                                        name="stand-folder", daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        self._closed.set()
        self._idle.set()
        self._wake.set()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    def _run(self) -> None:
        idle_since = time.monotonic()
        try:
            while not self._closed.is_set():
                with self._lock:
                    seg = self._queue.pop(0) if self._queue else None
                if seg is not None:
                    self._fold(seg)
                    idle_since = time.monotonic()
                    continue
                self._idle.set()
                if time.monotonic() - idle_since > IDLE_EXIT_S:
                    self._closed.set()
                    break
                self._wake.wait(IDLE_S)
                self._wake.clear()
        except Exception:   # noqa: BLE001 -- the folder may never take a research down
            _log.warning("stand folder stopped", exc_info=True)
        finally:
            self._closed.set()
            self._idle.set()

    def _fold(self, seg: Segment) -> None:
        if self._failures >= MAX_FAILURES:
            return
        previous = self._folds[-1] if self._folds else None
        fold = fold_once(previous, seg.messages, seg.ai_id, self.lang,
                         self.model, calls_before=self._calls, group=self.group)
        self._calls += 1
        if fold is None:
            self._failures += 1
            if self._failures >= MAX_FAILURES:
                _log.warning("stand: %s failed %d times — this thread goes on"
                             " without a Stand", self.model, self._failures)
            return
        self._failures = 0
        with self._lock:
            self._folds.append(fold)
            del self._folds[:-max(1, C.STAND_HISTORY)]
        _log.info("stand: round %d folded by %s in %d ms (%d chars)",
                  fold.rounds, fold.model, fold.ms, len(fold.text))


# -- the registry ---------------------------------------------------------------------------

_FOLDERS: dict[str, Folder] = {}
_LOCK = threading.Lock()


def stand_model() -> str | None:
    """The model the Stand is written by, or None when it is off: none named
    and no narrator, or one named outside the house."""
    from backend.services.agentgraph import narrator
    from backend.services.llm import is_external

    model = (C.STAND_MODEL or "").strip()
    if not model:
        return narrator.narrator_model()
    if is_external(model):
        _log.warning("the stand model %s is a model outside the house — the"
                     " transcript keeps no Stand", model)
        return None
    return model


def for_thread(thread_id: str | None, lang: str,
               seed: dict | None = None,
               group: int | None = None) -> Folder | None:
    """The folder of `thread_id`, started if need be from the folds the
    thread persisted (`seed`, State.stand). None outside a graph run, and
    None when the Stand is off."""
    if not thread_id:
        return None
    model = stand_model()
    if model is None:
        return None
    with _LOCK:
        folder = _FOLDERS.get(thread_id)
        if folder is not None and not folder.closed:
            return folder
        folds = [f for f in (Fold.from_dict(raw) for raw in
                             ((seed or {}).get("folds") or [])) if f]
        if folder is not None and folder.folds():
            # The thread's own folder ended idle: its folds are the newest.
            folds = folder.folds()
        folder = _FOLDERS[thread_id] = Folder(thread_id, lang, model, folds,
                                              group).start()
        return folder


def persisted(folder: Folder | None) -> dict | None:
    """What the state keeps of a folder: its folds."""
    if folder is None:
        return None
    folds = folder.folds()
    return {"folds": [f.as_dict() for f in folds]} if folds else None


def reset() -> None:
    """Forget every folder (tests)."""
    with _LOCK:
        for folder in _FOLDERS.values():
            folder.close()
        _FOLDERS.clear()


# -- applying a fold to a transcript ---------------------------------------------------------

def _openers(messages: list) -> list[int]:
    """The indices of the questions the person typed to open a turn: a
    user message right after the system message, or after an assistant
    message without tool calls (an answer). Never the block, never a
    course correction between two rounds."""
    out: list[int] = []
    for i, m in enumerate(messages):
        if not _is_human(m) or is_block(m):
            continue
        prev = messages[i - 1] if i else None
        if prev is None or str(getattr(prev, "type", "") or "") == "system" or (
                _is_ai(prev) and not (getattr(prev, "tool_calls", None) or [])):
            out.append(i)
    return out


def coverage(messages: list, fold: Fold) -> tuple[int, int] | None:
    """The range `[start, end]` of `messages` the fold stands for: from the
    message after the thread's original question to the last message of the
    round the fold reaches (`through`). None when that round is not in the
    transcript any more."""
    openers = _openers(messages)
    if not openers:
        return None
    start = openers[0] + 1
    through = next((i for i, m in enumerate(messages)
                    if getattr(m, "id", None) == fold.through and _is_ai(m)), None)
    if through is None or through < start:
        return None
    end = through
    while end + 1 < len(messages) and not _is_ai(messages[end + 1]):
        end += 1
    return start, end


def apply(messages: list, fold: Fold, lang: str) -> tuple[list, list, list] | None:
    """The fold put into a transcript: `(update, after, replaced)` — the
    messages to write through add_messages (the block under the id of the
    first message it replaces, RemoveMessage for the rest), the transcript
    as it reads afterwards, and the messages the block replaced. None when
    the fold covers nothing the transcript holds."""
    from langchain_core.messages import HumanMessage, RemoveMessage

    span = coverage(messages, fold)
    if span is None:
        return None
    start, end = span
    openers = _openers(messages)
    keep = {openers[-1]} if openers[-1] > openers[0] else set()
    replaced = [i for i in range(start, end + 1) if i not in keep]
    if not replaced:
        return None
    first = messages[replaced[0]]
    block_id = getattr(first, "id", None)
    if not block_id:
        return None
    block = HumanMessage(content=S("stand.block", lang, rounds=fold.rounds,
                                   model=fold.model, s=f"{fold.ms / 1000:.1f}",
                                   text=fold.text),
                         id=block_id, name=BLOCK_NAME)
    update: list = [block]
    for i in replaced[1:]:
        mid = getattr(messages[i], "id", None)
        if mid:
            update.append(RemoveMessage(id=mid))
    after: list = []
    for i, m in enumerate(messages):
        if i == replaced[0]:
            after.append(block)
        elif i in replaced:
            continue
        else:
            after.append(m)
    return update, after, [messages[i] for i in replaced]
