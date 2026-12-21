"""Does the prompt fit in the context window — asked before the call, and
answered exactly after it.

A prompt longer than `num_ctx` does not fail. Ollama TRUNCATES it, silently,
and hands the model a chat template with a hole in it — a system block cut in
half, a conversation that starts mid-sentence, an image reference whose image
is gone. What comes back is degenerate output, and it looks exactly like a
model that cannot read the page. That is the third road into a repetition loop
(`mpa_corpus.repetition` describes the other two), and it is the only one that
is a mistake on OUR side of the wire.

Two answers, because neither is enough alone:

  * **Before the call, an estimate.** No tokeniser is available here — the
    model is behind HTTP and its vocabulary is its own — so this is
    characters-per-token arithmetic with a deliberately wide margin. It exists
    to catch the case that is obviously over, not to be right to the token, and
    it is wide enough that a step is never held back by arithmetic when the
    real prompt would have fitted.
  * **After the call, the truth.** The response says how many tokens the prompt
    actually was (`prompt_eval_count`). If that has reached the window, the
    prompt was cut, and whatever came back is an answer to a question nobody
    asked. That check is exact, costs nothing, and is the one that must never
    be skipped.
"""
from __future__ import annotations

#: Characters per token, German prose through a multilingual BPE. Real ratios
#: sit around 3.5-4.5; the low end is used because underestimating the ratio
#: means OVERestimating the token count, and the direction to be wrong in is
#: the one that warns early rather than the one that misses a truncation.
CHARS_PER_TOKEN = 3.0

#: What one page image costs a vision model. Wildly model-dependent (patch
#: size, resolution, whether the server tiles) — this is a working figure for a
#: page at 150 dpi, and it is a floor rather than an average for the same
#: reason the ratio above is.
TOKENS_PER_IMAGE = 1600

#: How far over the estimate has to be before it is treated as a finding. The
#: estimator is coarse, the cost of a false positive is a step that never runs,
#: and the cost of a false negative is caught by the exact check afterwards —
#: so the pre-flight only speaks when it is not a close call.
SLACK = 1.25


class PromptTooLong(ValueError):
    """The prompt cannot fit next to the reserved answer in this window.

    A step error, not a model error: nothing was spent, and what has to change
    is the step's `num_ctx`, its `max_tokens` or how much text it puts in.
    """

    def __init__(self, needed: int, budget: int, num_ctx: int, num_predict: int):
        self.needed, self.budget = needed, budget
        self.num_ctx, self.num_predict = num_ctx, num_predict
        super().__init__(
            f"prompt needs about {needed} tokens, {budget} available "
            f"(num_ctx={num_ctx} minus num_predict={num_predict}) — raise "
            f"num_ctx, lower max_tokens, or send less text")


def estimate_tokens(text: str, images: int = 0) -> int:
    """A deliberately pessimistic token count for a prompt."""
    return int(len(text or "") / CHARS_PER_TOKEN) + images * TOKENS_PER_IMAGE


def budget(num_ctx: int, num_predict: int) -> int:
    """Room for the prompt: the window less the answer we reserved. Never
    negative — a step configured with `max_tokens` above its own `num_ctx` has
    no room at all, and that is the honest number."""
    return max(0, int(num_ctx) - int(num_predict))


def check(prompt: str, *, images: int = 0, num_ctx: int,
          num_predict: int) -> None:
    """Raise `PromptTooLong` when the prompt is clearly past the window."""
    room = budget(num_ctx, num_predict)
    needed = estimate_tokens(prompt, images)
    if needed > room * SLACK:
        raise PromptTooLong(needed, room, int(num_ctx), int(num_predict))


def was_truncated(prompt_tokens: int | None, num_ctx: int) -> bool:
    """The exact answer, read off the response.

    Ollama fills the window and drops the rest, so a prompt that reached the
    window is a prompt that was cut. `>=` and not `==`: the count reported
    covers the template the server built around the messages, and the last
    thing to do with a number this important is to require it to land on the
    boundary exactly.
    """
    return prompt_tokens is not None and int(prompt_tokens) >= int(num_ctx)
