"""The lead keeps a progress ledger (2026-10-13).

MAST ("Why do multi-agent LLM systems fail?", NeurIPS 2025) counted the
failures of 1,642 traces across seven frameworks: the most frequent single
mode is STEP REPETITION (15.7 %), then reasoning that does not match the
action (13.2 %) and an agent unaware that it is done (12.4 %). The lead of
this research had one brake against the first: `graph.STALLED_ROUNDS`, which
forces the answer after two rounds of nothing but EXACT repeats of earlier
calls. A round that asks the same thing in other words, reads a page it has
read and learns nothing, or searches on without the research moving is not
an exact repeat, and the brake does not see it. Magentic-One (Microsoft,
2024; "Magentic orchestration" in the Agent Framework, 1.0 in July 2026)
keeps a PROGRESS LEDGER for that: after every round the orchestrator says
whether the task is satisfied, whether progress is being made and whether
it is in a loop, and a run of rounds without progress makes it re-plan.

Here the ledger is kept by a small model, not by the lead: one prefilled
line after every round of tool calls — did the round bring the research
forward, does it repeat itself, what is still missing, what comes next —
asked beside the round's own cost (`ask`, the pattern of progress.py and
narrator.py: a digest rather than the transcript, a prefilled start, a stop
at the line break, every failure swallowed). What the model is shown is the
question, the ledger so far, the round's calls with the head of what came
back and how many NEW sources it registered — the one mechanical fact that
says the most.

**An empty round needs no judge** (2026-12-04). Following the stuck
detector of OpenHands, the obvious cases are settled without a model call
(`mechanical`): a round whose calls were all exact repeats of earlier calls,
or one whose calls brought no new source (the registry did not grow), is a
dry round directly, with a mechanical entry (`Entry.mechanical`, no model,
logged as "settled mechanically"). A round that registered new sources is
still put to the model, because new sources do not mean progress. "New" is
the same here and for a worker of live research (`dry_call`, its
SWARM_STALL_STEPS): a call that grew the registry brought something new, one
that did not was dry; a call that cannot bring a source at all (a note on
the board, a memory note, a requested analysis, a question to the person)
counts neither way. A round made only of such calls goes to the model as
before.

**What the ledger does.** `dry_rounds` counts the rounds in a row the ledger
judged as not moving (no progress, or a loop). At LEDGER_STALL_ROUNDS the
lead is told, in front of its next round, that the research stands still —
with what the ledger says is missing — and is asked to plan anew or to
answer (`ledger.replan`); in the swarm tier the note asks for a new wave
framed differently, for exactly what is missing, so a re-plan is not six
more workers on the same dead ground. At
LEDGER_FORCE_ROUNDS the answer is forced, as the exact-repeat brake forces
it. A round the ledger judged as moving resets the count. A ledger that
could not judge (the model did not answer) changes nothing: silence is no
evidence.

**Which model.** MPA_LEDGER_MODEL, or the Stand's (MPA_STAND_MODEL, else
the narrator's); never a model outside the house. In the deployment that is
the same 27B model the agent runs on (`qwen3.8-27b-int4` in the Helm
values), not a small one on a card of its own. Empty and no Stand
model: no ledger, the exact-repeat brake stays. Only where somebody reads
the research — the interactive and the swarm request classes; an eval's
rounds are judged by its judge, not by a ledger.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass

from backend.data.usage import record as usage
from backend.i18n import DEFAULT as DEFAULT_LANG
from backend.services.agentgraph import config as C, research_prompts
from backend.services.agentgraph.config import S

_log = logging.getLogger(__name__)

#: The start of the line, handed to the model (see progress.PREFILL).
PREFILL = "BUCH: fortschritt="
#: One line, and nothing after it.
STOP = ["\n"]
#: A whole line that IS the ledger line, anywhere in a text.
_LINE = re.compile(r"^[ \t]*buch\s*:[^\n]*$", re.IGNORECASE | re.MULTILINE)
#: The first call may have to load the model.
FIRST_TIMEOUT_S = 90
#: What a field may be, whatever the model wrote.
FIELD_CHARS = 160
#: What one call's result the digest carries, and how many calls.
RESULT_CHARS = 240
MOVES = 6
#: How many entries the ledger keeps in the state, and shows the model.
HISTORY = 6
SHOWN = 3

_PROGRESS = ("fortschritt", "progress", "moved")
_LOOP = ("schleife", "loop", "wiederholung", "repeat")
_MISSING = ("fehlt", "missing", "offen", "open")
_NEXT = ("nächstes", "naechstes", "next", "dann")
_YES = ("ja", "yes", "true", "1", "j", "y")
_NO = ("nein", "no", "false", "0", "n")
_TAGS = re.compile(r"</?think>", re.IGNORECASE)

#: The calls that cannot bring a source, because they do not read the
#: holdings: a note on the board, a memory note, a requested analysis, a
#: question to the person. They count neither as dry nor as new — for the
#: lead's rounds and for a worker's stall rule alike.
NOT_A_SEARCH = frozenset({"share", "memory_write", "memory_read",
                          "request_analysis", "ask_user"})


@dataclass
class Entry:
    """One line of the ledger: the round it judges, whether the round moved
    the research (`progress`), whether it repeats itself (`loop`) — each
    True, False or None for "the model did not say" — what is missing, what
    comes next, how many new sources the round registered and how many
    calls it made, who wrote the line and in how long."""
    round: int
    progress: bool | None
    loop: bool | None
    missing: str
    next: str
    new_sources: int = 0
    calls: int = 0
    model: str = ""
    ms: int = 0
    #: Settled without a model (2026-12-04): the round brought no new
    #: source, or repeated earlier calls only (`mechanical`).
    mechanical: bool = False

    def as_dict(self) -> dict:
        out = {"round": self.round, "progress": self.progress,
               "loop": self.loop, "missing": self.missing, "next": self.next,
               "new_sources": self.new_sources, "calls": self.calls,
               "model": self.model, "ms": self.ms}
        if self.mechanical:
            out["mechanical"] = True
        return out

    @classmethod
    def from_dict(cls, raw) -> "Entry | None":
        if not isinstance(raw, dict) or "round" not in raw:
            return None
        try:
            return cls(round=int(raw["round"]),
                       progress=_tri(raw.get("progress")),
                       loop=_tri(raw.get("loop")),
                       missing=str(raw.get("missing") or ""),
                       next=str(raw.get("next") or ""),
                       new_sources=int(raw.get("new_sources") or 0),
                       calls=int(raw.get("calls") or 0),
                       model=str(raw.get("model") or ""),
                       ms=int(raw.get("ms") or 0),
                       mechanical=bool(raw.get("mechanical")))
        except (TypeError, ValueError):
            return None

    @property
    def moving(self) -> bool | None:
        """Whether the round moved the research: progress and no loop; None
        when the ledger said neither."""
        if self.progress is None and self.loop is None:
            return None
        if self.loop is True:
            return False
        return bool(self.progress)

    def event(self, dry: int, stalled: bool, forced: bool) -> dict:
        return {"type": "phase", "node": "ledger", "status": "done",
                "round": self.round, "progress": self.progress,
                "loop": self.loop, "missing": self.missing, "next": self.next,
                "new_sources": self.new_sources, "calls": self.calls,
                "model": self.model, "ms": self.ms, "dry": dry,
                "stalled": stalled, "forced": forced,
                **({"mechanical": True} if self.mechanical else {})}


def _tri(value) -> bool | None:
    return None if value is None else bool(value)


def _flag(value: str) -> bool | None:
    folded = value.casefold().strip(". ")
    if folded in _YES:
        return True
    if folded in _NO:
        return False
    return None


def parse(line: str) -> dict:
    """One ledger line into `{progress, loop, missing, next}` — forgiving:
    a missing field stays unsaid or empty, an unknown one is ignored."""
    body = line.split(":", 1)[1] if ":" in line else ""
    out: dict = {"progress": None, "loop": None, "missing": "", "next": ""}
    for part in body.split("|"):
        key, sep, value = part.partition("=")
        if not sep:
            continue
        key = key.strip().casefold()
        value = value.strip().strip('"').strip("'")
        if value.startswith("<") and value.endswith(">"):
            value = value[1:-1].strip()
        value = value[:FIELD_CHARS]
        if key in _PROGRESS:
            out["progress"] = _flag(value)
        elif key in _LOOP:
            out["loop"] = _flag(value)
        elif key in _MISSING:
            out["missing"] = "" if value.casefold() in ("nichts", "nothing", "-") else value
        elif key in _NEXT:
            out["next"] = value
    return out


def read(text: str) -> dict | None:
    """The first ledger line anywhere in `text`, parsed."""
    hit = _LINE.search(_TAGS.sub("", text or ""))
    return parse(hit.group(0)) if hit else None


def digest(question: str, previous: list[Entry], moves: list[dict],
           new_sources: int, lang: str = DEFAULT_LANG) -> str:
    """What the ledger model is shown: the question, the newest SHOWN
    entries of the ledger, the round's calls with the head of each result,
    and how many new sources the round registered."""
    lines = [S("ledger.question", lang, question=(question or "").strip())]
    if previous:
        lines.append(S("ledger.previous", lang))
        for entry in previous[-SHOWN:]:
            lines.append(S("ledger.previous_line", lang, round=entry.round,
                           progress=_word(entry.progress, lang),
                           loop=_word(entry.loop, lang),
                           missing=entry.missing or "-", next=entry.next or "-"))
    lines.append(S("ledger.moves", lang, n=len(moves)))
    for move in moves[-MOVES:]:
        result = " ".join(str(move.get("result") or "").split())[:RESULT_CHARS]
        lines.append(S("ledger.move", lang, tool=move.get("tool") or "?",
                       args=str(move.get("args") or "")[:160],
                       count=(move.get("count") if move.get("count") is not None
                              else "?"),
                       result=result))
    lines.append(S("ledger.sources", lang, n=int(new_sources)))
    return "\n".join(lines)


def _word(flag: bool | None, lang: str) -> str:
    if flag is None:
        return "?"
    return S("ledger.yes" if flag else "ledger.no", lang)


def ledger_model() -> str | None:
    """The model the ledger is kept by, or None when it is off: none named
    and no Stand model, or one named outside the house."""
    from backend.services.agentgraph import stand
    from backend.services.llm import is_external

    if not C.LEDGER:
        return None
    model = (C.LEDGER_MODEL or "").strip()
    if not model:
        return stand.stand_model()
    if is_external(model):
        _log.warning("the ledger model %s is a model outside the house — the"
                     " lead keeps no ledger", model)
        return None
    return model


def ask(model: str, question: str, previous: list[Entry], moves: list[dict],
        new_sources: int, lang: str = DEFAULT_LANG,
        first_call: bool = False, group: int | None = None) -> dict | None:
    """One line from the ledger model, parsed, or None when it would not
    say. Never raises."""
    from backend.services import llm

    timeout = int(max(C.LEDGER_TIMEOUT_S, FIRST_TIMEOUT_S if first_call else 0))
    try:
        with llm.request_class("swarm"), \
                usage.spending(usage.LEDGER, group):
            message = llm.chat_raw(
                [{"role": "system", "content": research_prompts.text(
                    "ledger.system", lang, group)},
                 {"role": "user", "content": digest(question, previous, moves,
                                                    new_sources, lang)},
                 {"role": "assistant", "content": PREFILL}],
                model=model, max_tokens=int(C.LEDGER_NUM_PREDICT), think=False,
                timeout=timeout, lang=lang, stop=STOP)
    except Exception:   # noqa: BLE001 -- a ledger may never cost a round
        _log.warning("the ledger model %s did not answer — this round goes"
                     " unjudged", model, exc_info=True)
        return None
    text = str(message.get("content") or "")
    return read(text) or read(PREFILL + text)


def dry_call(name: str | None, before: int, after: int) -> bool | None:
    """Whether one call brought nothing new: True where the registry did not
    grow (`before` → `after` sources), False where it did, None for a call
    that cannot bring a source (NOT_A_SEARCH). The one notion of "new" for
    the lead's rounds and a worker's stall rule."""
    if (name or "") in NOT_A_SEARCH:
        return None
    return after <= before


def mechanical(round_no: int, moves: list[dict], all_repeats: bool,
               new_sources: int) -> Entry | None:
    """The entry for a round that needs no judge, or None where the model
    is to be asked: a round whose calls were all exact repeats of earlier
    calls, or whose calls brought no new source, is dry without a model
    call. A round that registered new sources is the model's to judge, and
    so is one without a single call that reads the holdings."""
    if not all_repeats and (new_sources > 0 or all(
            dry_call(m.get("tool"), 0, 0) is None for m in moves)):
        return None
    return Entry(round=round_no, progress=False,
                 loop=True if all_repeats else None, missing="", next="",
                 new_sources=max(0, int(new_sources)), calls=len(moves),
                 mechanical=True)


def judge(question: str, previous: list[dict], moves: list[dict],
          new_sources: int, lang: str, round_no: int,
          model: str | None = None, group: int | None = None) -> Entry | None:
    """The ledger's entry for `round_no`, or None when there is no ledger
    or the model would not say."""
    model = model or ledger_model()
    if model is None:
        return None
    entries = [e for e in (Entry.from_dict(raw) for raw in previous or []) if e]
    started = time.monotonic()
    said = ask(model, question, entries, moves, new_sources, lang,
               first_call=all(e.mechanical for e in entries), group=group)
    if said is None:
        return None
    entry = Entry(round=round_no, progress=said["progress"], loop=said["loop"],
                  missing=said["missing"], next=said["next"],
                  new_sources=int(new_sources), calls=len(moves), model=model,
                  ms=int((time.monotonic() - started) * 1000))
    _log.info("ledger round %d: progress=%s loop=%s new_sources=%d missing=%r"
              " (%s, %d ms)", round_no, entry.progress, entry.loop,
              entry.new_sources, entry.missing, model, entry.ms)
    return entry


def dry_after(dry: int, entry: Entry | None) -> int:
    """The count of rounds in a row that did not move the research, after
    `entry`: one more for a round judged as standing still, zero for one
    judged as moving, unchanged where the ledger said nothing."""
    if entry is None or entry.moving is None:
        return max(0, int(dry))
    return 0 if entry.moving else max(0, int(dry)) + 1


def stalls(dry: int) -> bool:
    """Whether `dry` rounds in a row call for the note to the lead: at
    LEDGER_STALL_ROUNDS, and at every multiple after it."""
    stall = max(0, int(C.LEDGER_STALL_ROUNDS))
    return stall > 0 and dry >= stall and dry % stall == 0


def forces(dry: int) -> bool:
    """Whether `dry` rounds in a row force the answer."""
    force = max(0, int(C.LEDGER_FORCE_ROUNDS))
    return force > 0 and dry >= force


def stall_note(entry: Entry, dry: int, lang: str, swarm: bool,
               previous: list[dict] | None = None) -> str:
    """What the lead is told when the research stands still: how many
    rounds, what the ledger says is missing — after a mechanical round, what
    the newest entry of the model said — and what to do: plan anew (in the
    swarm tier: a differently framed wave) or answer."""
    said = [e.missing for e in (Entry.from_dict(raw) for raw in previous or [])
            if e and e.missing]
    missing = entry.missing or (said[-1] if said else "") \
        or S("ledger.missing_unsaid", lang)
    return S("ledger.replan_swarm" if swarm else "ledger.replan", lang,
             n=dry, missing=missing)


def keep(previous: list[dict], entry: Entry) -> list[dict]:
    """The ledger with `entry` appended, the newest HISTORY kept."""
    out = [raw for raw in (previous or []) if isinstance(raw, dict)]
    out.append(entry.as_dict())
    return out[-max(1, HISTORY):]
