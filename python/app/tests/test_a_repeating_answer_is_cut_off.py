"""What the model door does when the answer starts repeating itself.

The engine-side halves are covered by
`corpus-pipeline/tests/test_a_decoder_loop_is_noticed.py` — the detector, the
sampler presets, the window arithmetic. This is the door those halves meet at:
`backend.services.llm`, which is where the stream gets hung up on, where the
retry gets a different seed, and where a step is failed rather than handed an
answer that would be published as the reading of a page.

The pipeline and a live chat turn get DIFFERENT answers to the same fact, and
that is the substance of it. A pipeline step that can only repeat itself is a
failed step: a looping transcription stored under a `step_key` is indexed,
retrievable and citable, and no row says it is junk. A chat turn is the other
case — the research behind it cost minutes, the good half sits above the loop,
and ending the turn with an internal error throws both away — so there the
repeat is trimmed and the answer stands.
"""
from __future__ import annotations

import json

import pytest

from mpa_corpus import prompt_fit
from mpa_corpus import sampling as sampler

from backend.services import llm


class _Stream:
    """An `_open_post` stand-in: NDJSON lines, iterable and closeable."""

    def __init__(self, chunks):
        self.lines = [json.dumps(c).encode() for c in chunks]
        self.read_to_end = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        for line in self.lines:
            yield line
        self.read_to_end = True


def _content(pieces, **done):
    """A native /api/chat stream: content chunks, then the done frame."""
    return [{"message": {"content": p}} for p in pieces] + [
        {"done": True, "done_reason": done.get("done_reason", "stop"),
         "prompt_eval_count": done.get("prompt_eval_count", 40),
         "eval_count": done.get("eval_count", 12)}]


@pytest.fixture(autouse=True)
def _native_only(monkeypatch):
    """No test here means to reach the OpenAI-compat route — and none of them
    means to reach a socket either."""
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {})


def test_the_stream_is_hung_up_on_rather_than_run_to_the_token_budget(monkeypatch):
    """The saving, and it is the whole reason this route streams.

    A looping call otherwise produces its full `num_predict` — once per item,
    over a whole slice. Here the stream carries 4000 repeats and the reader
    stops long before the end of them.
    """
    stream = _Stream(_content(["Die Kurve zeigt "] + [". "] * 4000))
    monkeypatch.setattr(llm, "_open_post", lambda *a, **kw: stream)

    with pytest.raises(llm.RepeatedAnswer):
        llm.ollama_chat("Beschreibe.", model="qwen3-vl:32b")
    assert not stream.read_to_end


def test_a_retry_gets_a_different_seed(monkeypatch):
    """The thing greedy decoding made impossible.

    At `temperature=0` a retry is the same arithmetic over the same input, so
    it loops identically as many times as it is asked — which is exactly what
    the metadata extractor's three attempts were doing. The draw has to move.
    """
    seeds: list[int] = []
    answers = [_content(["ja nein " * 40]),
               _content(["ja nein " * 40]),
               _content(["Ein Zugversuch an einer Flachprobe."])]

    def fake_open(url, payload, headers, timeout=None):
        seeds.append(payload["options"]["seed"])
        return _Stream(answers[min(len(seeds) - 1, len(answers) - 1)])

    monkeypatch.setattr(llm, "_open_post", fake_open)
    res = llm.ollama_chat("Beschreibe.", model="qwen3-vl:32b")

    assert res.text == "Ein Zugversuch an einer Flachprobe."
    assert res.attempts == 3
    assert len(set(seeds)) == 3, "each attempt must draw differently"
    # …and the FIRST one is still derived from the prompt, so a step that does
    # not loop is reproducible without being greedy.
    assert seeds[0] == sampler.derive_seed("Beschreibe.")


def test_a_step_that_only_repeats_fails_instead_of_publishing(monkeypatch):
    """A failed item sits in the run's error list under the step that produced
    it, where somebody can look at it. A looping one sits in the corpus."""
    monkeypatch.setattr(llm, "_open_post",
                        lambda *a, **kw: _Stream(_content(["ja nein " * 40])))
    with pytest.raises(llm.RepeatedAnswer) as caught:
        llm.ollama_chat("Beschreibe.", model="qwen3-vl:32b")
    assert caught.value.attempts == llm.LOOP_RETRIES + 1
    assert "ja nein" in str(caught.value.loop)


def test_a_clean_answer_costs_exactly_one_call(monkeypatch):
    calls = []

    def fake_open(url, payload, headers, timeout=None):
        calls.append(payload)
        return _Stream(_content(["Ein Zugversuch an einer Flachprobe."]))

    monkeypatch.setattr(llm, "_open_post", fake_open)
    res = llm.ollama_chat("Beschreibe.", model="qwen3-vl:32b")
    assert len(calls) == 1 and res.attempts == 1
    assert res.text == "Ein Zugversuch an einer Flachprobe."


def test_a_prompt_over_the_window_never_reaches_the_model(monkeypatch):
    """Nothing is spent: this is the one failure of the three that is a
    misconfiguration on our side of the wire."""
    def boom(*a, **kw):
        raise AssertionError("the call must not be made")

    monkeypatch.setattr(llm, "_open_post", boom)
    with pytest.raises(prompt_fit.PromptTooLong):
        llm.ollama_chat("x" * 200_000, model="qwen3-vl:32b", num_ctx=8192)


def test_a_prompt_the_server_cut_is_an_error_after_the_fact(monkeypatch):
    """The estimate is coarse; `prompt_eval_count` is not. A prompt that
    reached the window was truncated, and what came back is an answer to a
    question with a hole in it — which reads exactly like a model that cannot
    read the page."""
    monkeypatch.setattr(
        llm, "_open_post",
        lambda *a, **kw: _Stream(_content(["irgendwas"],
                                          prompt_eval_count=8192)))
    with pytest.raises(prompt_fit.PromptTooLong):
        llm.ollama_chat("kurz", model="qwen3-vl:32b", num_ctx=8192)


def test_a_form_that_ran_out_of_budget_is_an_error_and_prose_is_not(monkeypatch):
    """Half a JSON object is not half an extraction, it is nothing — and the
    caller would report "no readable JSON", which reads as a model that cannot
    follow a schema and is a token budget that was too small. A description cut
    off at 600 tokens is a short description and worth having."""
    monkeypatch.setattr(
        llm, "_open_post",
        lambda *a, **kw: _Stream(_content(['{"customer": "Sied'],
                                          done_reason="length")))

    with pytest.raises(llm.TruncatedAnswer):
        llm.ollama_chat("Extrahiere.", model="qwen3.8-unsloth:27b-q8_0",
                        structured=True)

    res = llm.ollama_chat("Beschreibe.", model="qwen3-vl:32b")
    assert res.done_reason == "length" and res.text.startswith("{")


def test_a_form_is_decoded_by_the_structured_preset(monkeypatch):
    seen: dict = {}

    def fake_open(url, payload, headers, timeout=None):
        seen.update(payload["options"])
        return _Stream(_content(['{"customer": "Siedler"}']))

    monkeypatch.setattr(llm, "_open_post", fake_open)
    llm.ollama_chat("Extrahiere.", model="qwen3.8-unsloth:27b-q8_0",
                    structured=True)
    # Off, because a form is built out of tokens that have to repeat.
    assert seen["repeat_penalty"] == 1.0
    assert seen["min_p"] > 0


def test_an_explicit_temperature_still_wins(monkeypatch):
    """A pinned answer is a legitimate thing to want. What changed is that
    nobody gets it by accident."""
    seen: dict = {}

    def fake_open(url, payload, headers, timeout=None):
        seen.update(payload["options"])
        return _Stream(_content(["knapp"]))

    monkeypatch.setattr(llm, "_open_post", fake_open)
    llm.ollama_chat("Frage", model="qwen3-vl:32b", temperature=0.0)
    assert seen["temperature"] == 0.0


def test_a_live_turn_keeps_its_answer_and_loses_only_the_repeat(monkeypatch):
    """The other half of the rule. `chat()` is the live path, and there a loop
    is trimmed rather than raised over: the good half of the answer is above
    it, and a turn is worth minutes of research."""
    text = "Der Bericht nennt S355J2. " + "ja nein " * 40
    monkeypatch.setattr(
        llm, "_post_json_geduldig",
        lambda *a, **kw: {"message": {"content": text},
                          "prompt_eval_count": 30, "eval_count": 9})
    res = llm.chat([{"role": "user", "content": "Welcher Werkstoff?"}])
    assert res.text == "Der Bericht nennt S355J2. ja nein"


def test_a_cancelled_live_call_closes_its_generation_stream(monkeypatch):
    stream = _Stream(_content(["eins", "zwei", "drei"]))
    monkeypatch.setattr(llm, "_open_post_geduldig",
                        lambda *a, **kw: stream)
    checks = 0

    def cancelled():
        nonlocal checks
        checks += 1
        return checks >= 3

    with pytest.raises(llm.LocalCallCancelled):
        llm.chat([{"role": "user", "content": "Frage"}],
                 cancelled=cancelled)
    assert not stream.read_to_end
