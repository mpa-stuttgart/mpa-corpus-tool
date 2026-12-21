"""Degenerate repetition — the loop a decoder falls into and cannot leave.

A transformer that has just emitted `A B` attends to that pair when it sees the
next `A`, so the second `B` is more likely than the first was, and the third
more likely than the second. That is positive feedback, and with a sampler that
has no noise in it — `temperature=0`, i.e. `argmax` — a cycle is a FIXED POINT:
once the loop is the best continuation it stays the best continuation, forever.
Which is why the observed cycles are short (a handful of tokens) and why a
retry of the identical call reproduces them exactly, character for character.

`mpa_corpus.sampling` is the half that keeps a decoder out of the loop. This
module is the half that notices it is in one, and it exists because the first
half is a probability and not a guarantee: a quantised model on a page of
repetitive input still gets there sometimes.

Two callers, one function:

  * **While the answer streams**, a `LoopWatch` is fed the deltas and says when
    to hang up. That is the one that pays for itself — a step that loops runs
    to its `num_predict` otherwise, and on a slice of forty pages that is forty
    times the whole token budget spent producing nothing.
  * **After a blocking answer**, `find_loop` on the finished text — the
    OpenAI-compatible route does not stream here, and a plugin's answer arrives
    whole.

The detector works on CHARACTERS, not tokens, deliberately: the host does not
have the tokeniser of a model it reaches over HTTP, and a loop is just as
visible without one.
"""
from __future__ import annotations

from dataclasses import dataclass

#: Shortest cycle worth reporting is one character (`.........`); the longest is
#: a sentence-sized block. Beyond that a repeat is far more likely to be real
#: content — a table with genuinely similar rows — than a decoder cycle.
MAX_PERIOD = 240

#: How often the unit has to come round. Four is well past what prose does by
#: accident and still catches a loop within a few dozen tokens.
MIN_REPEATS = 4

#: …and how much text those repeats have to cover together. This is what keeps
#: legitimate short repetition out: `", "` four times over is 8 characters and
#: says nothing, the same `", "` sixty times over is a decoder that has stopped
#: producing content.
MIN_SPAN = 48

#: The same bar for a unit with no letter or digit in it, and it is much
#: higher — because that is what a RULE is. A transcription that ends with
#: `"_" x 60` under a table heading is a page doing what pages do, and failing
#: the step over it would lose a good reading of a real page. A decoder that
#: has fallen into a punctuation cycle does not stop at sixty: it runs to the
#: token budget, so it clears this comfortably.
MIN_SPAN_RULE = 240


@dataclass(frozen=True)
class Loop:
    """A cycle found at the END of a piece of text: the unit, how often it came
    round, and how much of the tail it covers."""

    unit: str
    repeats: int

    @property
    def span(self) -> int:
        return len(self.unit) * self.repeats

    def __str__(self) -> str:      # for the log line and the step error
        unit = self.unit if len(self.unit) <= 60 else self.unit[:57] + "..."
        return f"{unit!r} x{self.repeats}"


def _is_rule(unit: str) -> bool:
    """A separator rather than content: no letter and no digit in it."""
    return not any(ch.isalnum() for ch in unit)


def find_loop(text: str, *, min_repeats: int = MIN_REPEATS,
              max_period: int = MAX_PERIOD,
              min_span: int = MIN_SPAN,
              min_span_rule: int = MIN_SPAN_RULE) -> Loop | None:
    """The repeating unit at the tail of `text`, or None.

    Anchored at the END on purpose. A cycle a decoder has fallen into is one it
    does not come out of, so it is always the tail that repeats — and a phrase
    that occurs four times spread over a long answer is an author's habit, not
    a decoder fault. Anchoring is also what makes this cheap enough to run on
    every chunk of a stream.

    The period is searched ASCENDING, so `abab...` reports `ab` rather than
    `abab`: the shortest true period is the one that says what happened.
    """
    if not text:
        return None
    window = text[-(max_period * min_repeats):]
    n = len(window)
    for period in range(1, min(max_period, n // min_repeats) + 1):
        unit = window[-period:]
        # An all-whitespace period is not a finding: trailing newlines are how
        # plenty of models end an answer, and " " x 200 is a formatting quirk.
        if not unit.strip():
            continue
        repeats = 1
        while (repeats + 1) * period <= n and \
                window[n - (repeats + 1) * period:n - repeats * period] == unit:
            repeats += 1
        span = period * repeats
        needed = min_span_rule if _is_rule(unit) else min_span
        if repeats >= min_repeats and span >= needed:
            return Loop(unit, repeats)
    return None


class LoopWatch:
    """Fed the deltas of a streaming answer; says when to hang up.

    Keeps only the tail it needs, and checks on a stride rather than per chunk —
    a native Ollama stream delivers roughly a token at a time, and running the
    period search on every one of them would cost more than the tokens saved.
    """

    #: Characters of new text between two searches. Small enough that a tight
    #: loop is caught within a few tokens of becoming provable, large enough
    #: that the search runs once per stride and not once per token.
    STRIDE = 64

    def __init__(self, *, min_repeats: int = MIN_REPEATS,
                 max_period: int = MAX_PERIOD, min_span: int = MIN_SPAN,
                 min_span_rule: int = MIN_SPAN_RULE):
        self._min_repeats = min_repeats
        self._max_period = max_period
        self._min_span = min_span
        self._min_span_rule = min_span_rule
        self._tail = ""
        self._since = 0
        self.loop: Loop | None = None

    @property
    def looping(self) -> bool:
        return self.loop is not None

    def feed(self, delta: str) -> bool:
        """Add streamed text. True once a loop is proven — from then on the
        caller should stop reading and close the response."""
        if not delta or self.loop is not None:
            return self.loop is not None
        # Enough tail to prove the widest finding either bar can ask for.
        keep = max(self._max_period * (self._min_repeats + 1),
                   self._min_span_rule + self._max_period)
        self._tail = (self._tail + delta)[-keep:]
        self._since += len(delta)
        if self._since < self.STRIDE:
            return False
        self._since = 0
        self.loop = find_loop(self._tail, min_repeats=self._min_repeats,
                              max_period=self._max_period,
                              min_span=self._min_span,
                              min_span_rule=self._min_span_rule)
        return self.loop is not None

    def finish(self) -> Loop | None:
        """Run the search once more on what is left over — a short answer can
        end before the first stride is full."""
        if self.loop is None:
            self.loop = find_loop(self._tail, min_repeats=self._min_repeats,
                                  max_period=self._max_period,
                                  min_span=self._min_span,
                                  min_span_rule=self._min_span_rule)
        return self.loop


def trim(text: str, loop: Loop | None) -> str:
    """`text` with a detected loop's surplus repeats removed — one occurrence of
    the unit is left standing.

    For the place where a loop must not be raised over. A pipeline step that
    can only repeat itself is a failed step, because the alternative is a
    looping page transcription published, indexed and cited as the reading of
    that page. A live chat turn is the other case: the research behind it cost
    minutes, the good half of the answer is above the loop, and ending the turn
    with an internal error throws away both. Cutting the tail keeps what the
    model actually said and drops what it merely said again.
    """
    if loop is None or not loop.unit:
        return text
    # Recounted against THIS text rather than taken from `loop.repeats`. A
    # `LoopWatch` only ever sees a bounded tail, so its count is of what it
    # could look at and not of what the answer holds — trusting it would leave
    # the rest of the repeats standing in the trimmed text.
    unit, end = loop.unit, len(text)
    while end >= 2 * len(unit) and text[end - len(unit):end] == unit:
        end -= len(unit)
    return text[:end + len(unit)]
