"""Where a research stands, asked of the model that is running it.

A research turn is minutes of tool rows, and the two questions somebody
watching it has are "what is it doing" and "is this going anywhere". Neither is
answerable from the outside: a tool row says a search ran, not whether its hits
carry the question. Only the model that just read the results knows that.

**It has to be asked.** The first build of this put the rule in the standing
instruction — write one marker line before you work — and peeled the line back
out of the token stream. Measured against the real model (qwen3.6:35b-a3b,
2026-09-07) it never arrived: a research round produces a tool call and NO
content at all, and the reasoning was about search terms, not about status. An
instruction at the end of a two-thousand-word prompt, addressed to an output
channel the round does not use, is a hope. So the question is put to the model
directly, in its own short call, about the round that just ended (`ask` below,
started by `graph.agent_node`).

What comes back is one line:

    FORTSCHRITT: fund=nein | jetzt=Suche nach Rührreibschweißen | nächstes=Bericht 2019-045 lesen | nähe=mitte

The last field (2026-09-27) is how near the answer is — `anfang`, `mitte` or
`fast` — which is the one thing about the remaining way only the model can
say. The page turns it into a word and a three-step meter, never a clock.

**It runs BESIDE the round, never in front of it.** The second build did stand
it in the research's path, where the searches had just come back and the next
round had not started — the moment the question is most answerable. Measured
live, that cost 13-24 s on a turn whose rounds think for twenty: the research
nearly doubled in order to narrate itself. It is a thread now, started with the
round and put on the stream the moment it returns (`graph.flush_aside`), which
also lands it mid-thinking — the minute somebody is actually watching a spinner.

The verdict is deliberately three-valued: `True` (a usable trail in the
holdings), `False` (nothing so far) and `None` (the model did not say, or the
call failed). Only a plain `False` is a statement.

The call is an ASIDE and is treated like one throughout: a tight token budget,
a digest rather than the transcript (so it costs the same on a service without
a prefix cache), a prefilled answer so the model cannot spend the budget
introducing itself, and every failure in it swallowed. A research must never
end, or wait, because the thing that narrates it fell over.
"""
from __future__ import annotations

import logging
import re
import time

from backend.data.usage import record as usage
from backend.i18n import DEFAULT as DEFAULT_LANG, t
from backend.services.agentgraph import research_prompts

_log = logging.getLogger(__name__)

#: Field names, per meaning. Both locales, because a model asked for German
#: keys in an English conversation will hand back the English ones.
_FOUND = ("fund", "found", "treffer")
_DOING = ("jetzt", "now", "doing")
_NEXT = ("nächstes", "naechstes", "next", "dann")
#: How near the answer is (2026-09-27, "A user gets a feeling for how long
#: it will still take"): the one thing about the remaining way that only
#: the model can say — the page turns it into words, never into a clock.
_STAGE = ("nähe", "naehe", "near", "stage", "stand")

_YES = ("ja", "yes", "true", "1", "j", "y")
_NO = ("nein", "no", "false", "0", "n")

#: The three answers to "how near": the search has just begun, it is reading
#: and checking, or the next round can write the answer.
STAGES = ("start", "middle", "near")
_STAGE_WORDS = {
    "start": ("anfang", "start", "beginn", "begin", "early"),
    "middle": ("mitte", "middle", "mittendrin", "midway"),
    "near": ("fast", "fast fertig", "near", "nah", "fertig", "ende", "end",
             "done", "almost", "almost done"),
}

#: What a field is allowed to be. Eight words was the instruction; this is the
#: guard against a model that writes a paragraph into a status line.
FIELD_CHARS = 120

#: The aside's budget. The line costs 27 tokens; this is that plus slack, and
#: deliberately far too little for an essay. It is also the latency knob — a
#: 35B model on the pod writes ~15 tokens a second, so every token allowed here
#: is time the research does not spend researching.
NUM_PREDICT = 64

#: How long the aside may hang before the research goes on without it.
TIMEOUT_S = 30

#: How long a finished round waits for its own narration. The aside runs beside
#: the round and has normally landed long before it; this is only for a round
#: that came back faster than the sentence about it, and it is deliberately
#: short — the research is what somebody is waiting for.
JOIN_S = 2.0

#: How much of one tool result the digest carries. A status is judged on
#: whether the hits look usable, which the head of the result already says.
RESULT_CHARS = 300

#: How many of the round's moves the digest carries, newest last.
MOVES = 4

#: What the model is handed as the start of its own answer, so the line cannot
#: come out misspelled, prefaced or missing. Measured 2026-09-07: asked for the
#: line cold, qwen3.6 wrote "FORTSCHRIFT:" — Fortschritt and Fortschrift are one
#: keystroke apart in German — and the round before that spent all 120 tokens
#: introducing itself before reaching the format at all. Prefilled, the model
#: has nothing left to do but fill in the fields: 27 tokens, under two seconds,
#: and the marker is ours rather than its.
PREFILL = "FORTSCHRITT: fund="

#: A whole line that IS the marker, anywhere in a text. Deliberately loose about
#: how the word ends: this also has to read a line the model wrote itself, on a
#: service that ignored the prefill, and that spelling is not reliable.
_LINE = re.compile(r"^[ \t]*fortschri\w*:[^\n]*$", re.IGNORECASE | re.MULTILINE)


def _stage_of(value: str) -> str | None:
    """`anfang` / `mitte` / `fast` (or their English) into one of STAGES;
    anything else is unsaid."""
    folded = value.casefold().strip(". ")
    for stage, words in _STAGE_WORDS.items():
        if folded in words:
            return stage
    return None


def parse(line: str) -> dict:
    """One marker line into `{found, doing, next, stage}`.

    Forgiving on purpose: a missing field stays empty, an unknown one is
    ignored, and a `fund=` the model filled with something else leaves the
    verdict unsaid rather than inventing one — as does a `nähe=` that is none
    of the three words.
    """
    body = line.split(":", 1)[1] if ":" in line else ""
    out: dict = {"found": None, "doing": "", "next": "", "stage": None}
    for part in body.split("|"):
        key, sep, value = part.partition("=")
        if not sep:
            continue
        key = key.strip().casefold()
        value = value.strip().strip('"').strip("'")
        # The prompt writes its slots as `<was du gerade tust>`, and a model
        # now and then hands the brackets back around its answer (seen live,
        # 2026-09-07: "<Aluminium/Stahl geprüft>"). They are punctuation from
        # the instruction, not from the status.
        if value.startswith("<") and value.endswith(">"):
            value = value[1:-1].strip()
        value = value[:FIELD_CHARS]
        if key in _FOUND:
            folded = value.casefold()
            if folded in _YES:
                out["found"] = True
            elif folded in _NO:
                out["found"] = False
        elif key in _DOING:
            out["doing"] = value
        elif key in _NEXT:
            out["next"] = value
        elif key in _STAGE:
            out["stage"] = _stage_of(value)
    return out


def read(text: str) -> dict | None:
    """The first marker line anywhere in *text*, parsed.

    Not `text.startswith`: a model asked for one line will now and then wrap it
    in a sentence, or open with a blank line, and the answer is still there.
    """
    hit = _LINE.search(text or "")
    return parse(hit.group(0)) if hit else None


def digest(question: str, moves: list[dict], lang: str = DEFAULT_LANG) -> str:
    """What the aside is shown: the question, and what the round just did.

    Deliberately NOT the transcript. Re-sending the whole conversation would
    ride on the prefix cache of an Ollama service and cost a full prompt
    evaluation on one without — for a line of status. A few hundred tokens
    answer both halves of the question just as well: what was asked, what was
    tried, and what came back.
    """
    lines = [t("agent.progress.question", lang, question=(question or "").strip())]
    if moves:
        lines.append(t("agent.progress.moves", lang))
    for move in moves[-MOVES:]:
        result = " ".join(str(move.get("result") or "").split())[:RESULT_CHARS]
        lines.append(t("agent.progress.move", lang,
                       tool=move.get("tool") or "?",
                       args=str(move.get("args") or "")[:160],
                       count=move.get("count") if move.get("count") is not None else "?",
                       result=result))
    return "\n".join(lines)


def ask(model: str | None, question: str, moves: list[dict],
        lang: str = DEFAULT_LANG, group: int | None = None) -> dict | None:
    """Ask the running model where it stands. None when it would not say.

    The line is PREFILLED (see {@link PREFILL}): the model is handed the start
    of its own answer and continues it, which is what turns "please use this
    format" from a request into the only thing it can do.

    Never raises. The model service being slow, unreachable or in a mood is not
    a reason to lose a research that is otherwise working — the composer falls
    back to its own clock when no status arrives (`AgentProgressHint`).
    """
    from backend.services import llm

    started = time.time()
    try:
        with usage.spending(usage.PROGRESS, group):
            message = llm.chat_raw(
                [{"role": "system", "content": research_prompts.text(
                    "agent.progress_ask", lang, group)},
                 {"role": "user", "content": digest(question, moves, lang)},
                 {"role": "assistant", "content": PREFILL}],
                model=model, max_tokens=NUM_PREDICT, think=False,
                timeout=TIMEOUT_S, lang=lang)
        text = str(message.get("content") or "")
    except Exception:   # noqa: BLE001 -- an aside may not cost the round
        _log.warning("the progress aside failed — the turn carries on",
                     exc_info=True)
        return None
    # The continuation first, the whole answer second: a service that ignored
    # the prefill (an OpenAI-compatible one may) answers with the full line,
    # and gluing the prefix onto THAT would parse `fund=FORTSCHRITT`.
    said = read(text) or read(PREFILL + text)
    _log.info("progress aside: %s in %.2fs", said, time.time() - started)
    return said
