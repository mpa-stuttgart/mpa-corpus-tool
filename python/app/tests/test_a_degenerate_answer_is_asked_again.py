"""A degenerate answer is asked again, once, off the cache (vllm#55766).

On the GDN hybrid (Qwen3.8) with prefix caching, vLLM 0.28 can produce NaN
logits after a prefix hit, and the sampler then emits token 0 over and over —
Qwen decodes it as "!". Asking again the same way hits the same cached prefix,
and a different seed does not help either; what helps is a request the cache
cannot match, which is what `cache_salt` is for. So a blocking compat call
that comes back as a wall of "!" is sent once more with a fresh salt, every
such answer is logged and counted, and one that is degenerate twice comes back
as a loop — which a batch step fails over and a live turn trims.

The repetition detector does not catch this on its own: "!" has no letter in
it, so it counts as a RULE and needs 240 characters before it is a loop, and
the retry it would then make changes the seed, not the cache.
"""
from __future__ import annotations

import json
import re

import pytest

from backend.services import llm

MODEL = "qwen3.8-27b-int4"
SERVICE = "qwen38-chat-server"
BANG = "!" * 200


@pytest.fixture(autouse=True)
def _compat(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {MODEL: SERVICE})
    monkeypatch.setattr(llm, "BATCH_LANES", {})
    llm.reset_lanes()


def _answers(monkeypatch, *contents, reasoning=None):
    """Answer the compat POST with `contents` in turn; record the payloads."""
    sent: list[dict] = []
    queue = list(contents)

    def fake_post(url, payload, headers, **kw):
        sent.append(payload)
        message = {"content": queue.pop(0) if len(queue) > 1 else queue[0]}
        if reasoning is not None:
            message["reasoning"] = reasoning.pop(0) if reasoning else ""
        return {"choices": [{"message": message}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 64}}

    monkeypatch.setattr(llm, "_post_json_geduldig", fake_post)
    return sent


def _delta(before: dict) -> dict:
    after = llm.degenerate_stats()
    return {k: after[k] - before[k] for k in after}


# --- recognising it --------------------------------------------------------------

def test_a_run_of_token_zero_is_degenerate():
    assert llm.looks_degenerate("!" * 64)
    assert llm.looks_degenerate("Die Probe hält. " + "!" * 70)
    assert llm.looks_degenerate("�" * 64)
    assert llm.looks_degenerate("\x00" * 80)


def test_emphasis_rules_and_ordinary_text_are_not():
    assert not llm.looks_degenerate("!" * 63)
    assert not llm.looks_degenerate("Achtung!!! Die Naht ist gerissen!")
    assert not llm.looks_degenerate("-" * 120)            # a Markdown rule
    assert not llm.looks_degenerate("|" + "=" * 80 + "|")
    assert not llm.looks_degenerate("a" * 200)
    assert not llm.looks_degenerate("")
    assert not llm.looks_degenerate(None)


def test_a_watch_finds_a_run_split_across_deltas():
    watch = llm.DegenerateWatch()
    assert not watch.feed("Antwort: " + "!" * 40)
    assert watch.feed("!" * 30)
    assert watch.found


def test_stripping_leaves_the_text_around_the_run():
    assert llm.strip_degenerate("Anfang " + "!" * 90 + " Ende!") == "Anfang  Ende!"


# --- the blocking compat route -------------------------------------------------------

def test_a_degenerate_answer_is_asked_once_more_with_a_fresh_salt(monkeypatch):
    before = llm.degenerate_stats()
    sent = _answers(monkeypatch, BANG, "S355J2 laut Bericht, Seite 4.")
    msg = llm.chat_raw([{"role": "user", "content": "Welcher Werkstoff?"}],
                       model=MODEL)
    assert msg["content"] == "S355J2 laut Bericht, Seite 4."
    assert len(sent) == 2
    assert "cache_salt" not in sent[0]
    assert re.fullmatch(r"[0-9a-f]{32}", sent[1]["cache_salt"])
    # The salt is the only thing that changes: same seed, same messages.
    assert {k: v for k, v in sent[1].items() if k != "cache_salt"} == sent[0]
    assert _delta(before) == {"hits": 1, "retried": 1, "recovered": 1,
                              "failed": 0}


def test_a_chain_of_token_zero_is_caught_as_well(monkeypatch):
    """The NaN does not care whether the model was reasoning."""
    sent = _answers(monkeypatch, "", "Antwort",
                    reasoning=[BANG, "kurz überlegt"])
    msg = llm.chat_raw([{"role": "user", "content": "Frage"}], model=MODEL)
    assert len(sent) == 2 and "cache_salt" in sent[1]
    assert msg["content"] == "Antwort" and msg["thinking"] == "kurz überlegt"


def test_twice_degenerate_is_not_asked_a_third_time(monkeypatch):
    before = llm.degenerate_stats()
    sent = _answers(monkeypatch, "Die Antwort ist " + BANG)
    msg = llm.chat_raw([{"role": "user", "content": "Frage"}], model=MODEL)
    assert len(sent) == 2
    # A live turn keeps what it said and loses the run.
    assert "!!!" not in msg["content"]
    assert msg["content"].startswith("Die Antwort ist")
    assert _delta(before) == {"hits": 2, "retried": 1, "recovered": 0,
                              "failed": 1}


def test_a_batch_step_fails_over_it_rather_than_storing_it(monkeypatch):
    """A page reading of two hundred exclamation marks would be published,
    indexed and cited; a failed item sits in the run's error list."""
    _answers(monkeypatch, BANG)
    with pytest.raises(llm.RepeatedAnswer) as raised:
        llm.ollama_chat("Lies die Seite", model=MODEL)
    assert raised.value.attempts == 2
    assert raised.value.loop.unit == "!"


def test_a_clean_answer_is_sent_once_without_a_salt(monkeypatch):
    before = llm.degenerate_stats()
    sent = _answers(monkeypatch, "Antwort")
    llm.chat([{"role": "user", "content": "Frage"}], model=MODEL)
    assert len(sent) == 1 and "cache_salt" not in sent[0]
    assert _delta(before) == {"hits": 0, "retried": 0, "recovered": 0,
                              "failed": 0}


def test_the_salt_helper_and_the_counter_for_the_agent_stream():
    """What the agent's own streaming paths use: they detect the run
    themselves and ask again through LangChain's `extra_body`."""
    salt = llm.cache_salt()
    assert set(salt) == {"cache_salt"} and len(salt["cache_salt"]) == 32
    assert llm.cache_salt() != salt
    before = llm.degenerate_stats()
    llm.note_degenerate(MODEL, "agent.stream", outcome="retried")
    llm.note_degenerate_outcome("recovered")
    assert _delta(before) == {"hits": 1, "retried": 1, "recovered": 1,
                              "failed": 0}


# --- the stream ------------------------------------------------------------------

class _SSE:
    def __init__(self, deltas):
        self.lines = []
        for delta in deltas:
            chunk = {"choices": [{"index": 0, "delta": delta}]}
            self.lines.append(f"data: {json.dumps(chunk)}\n".encode())
            self.lines.append(b"\n")
        self.lines.append(b"data: [DONE]\n")
        self.read = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        for line in self.lines:
            self.read += 1
            yield line


def test_a_stream_hangs_up_on_a_run_and_strips_it(monkeypatch):
    before = llm.degenerate_stats()
    tail = [{"content": "!" * 16}] * 30
    resp = _SSE([{"content": "Die Probe"}, {"content": " hält."}] + tail)
    monkeypatch.setattr(llm, "_open_post_geduldig",
                        lambda url, payload, headers, **kw: resp)
    events = list(llm.chat_stream([{"role": "user", "content": "Frage"}],
                                  model=MODEL))
    assert events[-1]["message"]["content"] == "Die Probe hält."
    # Hung up after the run was proven, not at the end of the stream.
    assert resp.read < len(resp.lines)
    assert _delta(before)["hits"] == 1
