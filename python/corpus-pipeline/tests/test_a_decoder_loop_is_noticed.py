"""The two halves of not shipping a repetition loop into the corpus.

The failure this is about: a step's answer stops being content and becomes its
own tail — `". "` four hundred times, one sentence over and over — and gets
stored as the reading of a page. It is then published, indexed, retrievable and
citable, and nothing in the row says it is junk.

Why it happened, and why it happened so reliably: every model call in this
engine decoded at `temperature=0.0`. Greedy decoding makes a repetition cycle a
FIXED POINT — once the loop is the argmax it stays the argmax — and it makes
the obvious remedy useless, because `argmax` over an unchanged input is
unchanged, so an identical retry loops identically as often as it is asked.

`mpa_corpus.sampling` is the half that keeps a decoder out of the cycle,
`mpa_corpus.repetition` the half that notices when it is in one anyway, and
`mpa_corpus.prompt_fit` covers the third road in — a prompt over the window,
which Ollama does not refuse but silently truncates.
"""
from __future__ import annotations

import pytest

from mpa_corpus import nodes as node_types
from mpa_corpus import prompt_fit, repetition
from mpa_corpus import sampling as sampler


# --- the detector -------------------------------------------------------------

def test_a_repeated_tail_is_found_with_its_shortest_period():
    loop = repetition.find_loop("Die Probe ist unauffällig." + " ja nein" * 20)
    assert loop is not None
    # The shortest true period, not a multiple of it: `ja nein ja nein` would
    # be just as valid an answer arithmetically and says less about what
    # happened.
    assert loop.unit == " ja nein" and loop.repeats == 20


def test_prose_and_a_small_form_are_not_findings():
    """The guard that makes this usable at all.

    Real text repeats — a table has similar rows, JSON has `", "` between every
    pair, an author has habits. What separates those from a decoder cycle is
    how MUCH of the tail the repeat covers, which is why the finding needs both
    a count and a span.
    """
    assert repetition.find_loop(
        "Der Werkstoff ist S355J2, geprüft nach DIN EN ISO 5817.") is None
    assert repetition.find_loop('{"a": 1, "b": 2, "c": 3, "d": 4}') is None


def test_a_repeat_is_only_a_finding_at_the_end():
    """Anchored at the tail on purpose: a decoder that has fallen into a cycle
    does not come out of it, so the cycle is always what the answer ENDS with.
    A phrase that came round four times and was then left behind is an author,
    not a fault."""
    assert repetition.find_loop(
        "ja nein " * 8 + "Danach folgt ein längerer, ganz normaler Absatz "
        "über die Zugprobe und ihre Bruchdehnung.") is None


def test_a_horizontal_rule_on_a_page_is_not_a_loop():
    """The false positive that would have cost real readings.

    A transcription that ends with sixty underscores under a table heading is a
    page doing what pages do — and failing the step over it would throw away a
    good reading of a real page. So a unit with no letter and no digit in it
    has to cover far more ground before it counts. A decoder that has fallen
    into a punctuation cycle clears that easily: it does not stop at sixty, it
    runs to the token budget.
    """
    assert repetition.find_loop("Ende des Abschnitts.\n" + "_" * 60) is None
    assert repetition.find_loop("Tabelle 3\n" + "-" * 80) is None
    # …and the real thing is still caught.
    assert repetition.find_loop("Die Kurve zeigt " + ". " * 400) is not None
    assert repetition.find_loop("x" + "_" * 300) is not None


def test_trimming_counts_against_the_text_it_is_given():
    """A `LoopWatch` only ever sees a bounded tail, so its `repeats` is a count
    of what it could look at. Trusting it would leave the rest of the repeats
    standing in the trimmed answer."""
    text = "Der Werkstoff ist S355. " + "ja nein " * 200
    short = repetition.Loop(unit="ja nein ", repeats=4)   # an under-count
    assert repetition.trim(text, short) == "Der Werkstoff ist S355. ja nein "


def test_the_watch_hangs_up_partway_through_a_stream():
    """What the streaming reader uses. The point is not detection — the
    post-hoc search would find it too — it is detection EARLY: a call that runs
    to its full `num_predict` producing nothing costs the whole token budget,
    once per item, over a whole slice."""
    watch = repetition.LoopWatch()
    assert watch.feed("Die Abbildung zeigt einen Zugversuch. ") is False
    fired = any(watch.feed(". ") for _ in range(200))
    assert fired and watch.looping


def test_the_surplus_is_trimmed_and_one_occurrence_stays():
    text = "Der Werkstoff ist S355. " + "ja nein " * 30
    assert repetition.trim(text, repetition.find_loop(text)) == \
        "Der Werkstoff ist S355. ja nein "


# --- the sampler --------------------------------------------------------------

def test_no_preset_is_greedy():
    """The whole point. `temperature=0.0` is the documented way to make this
    model family repeat itself endlessly, and it was the default on every model
    node in the catalogue."""
    assert sampler.PROSE.temperature > 0
    assert sampler.STRUCTURED.temperature > 0


def test_a_form_is_decoded_without_a_repetition_penalty():
    """JSON is built out of tokens that HAVE to repeat — every field name,
    every quote, every `, `. A penalty hard enough to break a decoder loop is
    hard enough to close a string early or invent a key. What keeps a
    structured step out of a cycle instead is the `min_p` floor with a little
    temperature above it."""
    assert sampler.STRUCTURED.repeat_penalty == 1.0
    assert sampler.STRUCTURED.min_p > 0
    # Prose has the opposite trade: the penalty is the cheap protection, and
    # nothing about language needs a token to come round again.
    assert sampler.PROSE.repeat_penalty > 1.0


def test_a_seed_is_derived_from_the_prompt_and_survives_a_restart():
    """Leaving greedy decoding costs reproducibility unless something replaces
    it, and here a `step_key` is a PROMISE that the same configuration over the
    same input produced the row being read. `hash()` would not do: Python salts
    it per process, so the same page would decode differently after a
    restart."""
    assert sampler.derive_seed("Lies die Seite.") == \
        sampler.derive_seed("Lies die Seite.")
    assert sampler.derive_seed("Lies die Seite.") != \
        sampler.derive_seed("Lies die andere Seite.")
    assert sampler.PROSE.seeded("x").seed == sampler.derive_seed("x")
    # An explicit seed is left alone.
    pinned = sampler.Sampling(seed=17)
    assert pinned.seeded("anything").seed == 17


def test_a_retry_asks_for_a_different_draw():
    """The one thing greedy decoding made impossible."""
    first = sampler.PROSE.seeded("Lies die Seite.")
    second = first.escalate(1)
    assert second.seed != first.seed
    assert second.temperature > first.temperature
    # And it stops climbing. A step that needs a wild sampler to produce
    # non-repeating text has a broken prompt or a broken input, and hiding that
    # turns a loud failure into a quiet bad answer.
    assert first.escalate(9).temperature <= 0.9


def test_every_model_node_carries_the_whole_sampler():
    """A sampler decides what came out, so all of it is a step parameter and
    all of it is in the fingerprint (`test_step_contract` holds the numbers).
    Half a sampler in the catalogue would mean the other half came from
    whatever Modelfile the deployment happens to have pulled."""
    knobs = {"temperature", "top_p", "top_k", "min_p", "repeat_penalty",
             "repeat_last_n", "presence_penalty"}
    for kind in ("vision.describe", "vision.structure", "llm.extract",
                 "llm.classify", "llm.review", "llm.crosscheck",
                 "docgraph.link"):
        params = node_types.get(kind).params
        assert knobs <= set(params), kind
        assert params["temperature"].default > 0, kind
        # In the fingerprint, every one of them.
        assert all(params[k].affects_output for k in knobs), kind


def test_the_three_form_producing_nodes_take_the_structured_preset():
    for kind in ("llm.extract", "llm.classify", "docgraph.link"):
        assert node_types.get(kind).params["repeat_penalty"].default == 1.0, kind
    for kind in ("vision.describe", "vision.structure", "llm.review"):
        assert node_types.get(kind).params["repeat_penalty"].default > 1.0, kind


def test_params_fall_back_to_their_own_preset_not_the_other_one():
    """A graph stored before the sampler existed has none of these keys. It
    must not quietly acquire the PROSE penalty on a step that answers JSON."""
    got = sampler.from_params({}, fallback=sampler.STRUCTURED)
    assert got == sampler.STRUCTURED
    got = sampler.from_params({"temperature": 0.4}, fallback=sampler.STRUCTURED)
    assert got.temperature == 0.4 and got.repeat_penalty == 1.0


# --- the window ---------------------------------------------------------------

def test_a_prompt_over_the_window_is_a_step_error_before_anything_is_spent():
    with pytest.raises(prompt_fit.PromptTooLong):
        prompt_fit.check("x" * 200_000, num_ctx=16384, num_predict=2000)


def test_the_estimate_leaves_room_to_be_wrong():
    """It is characters-per-token arithmetic against a tokeniser that lives
    behind HTTP. The cost of a false positive is a step that never runs; the
    cost of a false negative is caught exactly, afterwards, off
    `prompt_eval_count`. So the pre-flight only speaks when it is not close."""
    prompt_fit.check("x" * 40_000, num_ctx=16384, num_predict=2000)


def test_a_prompt_that_reached_the_window_was_cut():
    """The exact half. Ollama does not refuse an oversized prompt, it fills the
    window and drops the rest — and a chat template with a hole in it is one of
    the reliable roads into a repetition loop."""
    assert prompt_fit.was_truncated(16384, 16384) is True
    assert prompt_fit.was_truncated(16400, 16384) is True
    assert prompt_fit.was_truncated(1200, 16384) is False
    # Nothing reported is not evidence of fitting.
    assert prompt_fit.was_truncated(None, 16384) is False
