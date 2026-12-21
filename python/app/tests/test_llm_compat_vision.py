"""The image route to the OpenAI-compat vision services (vLLM behind the
orchestrator).

The pipeline's structure/crosscheck nodes call `ollama_chat` with a crop; for
models from MPA_OPENAI_COMPAT_MODELS that call must leave the house in OpenAI
shape (data: URLs in content parts), come back as an LLMResult, and never carry
a reasoning chain into a stored figure statement — the crosscheck verdict is a
regex over the answer, and a chain discussing "Widerspruch" must not trip it.
"""
from __future__ import annotations


from backend.services import llm


class _stream:
    """An `_open_post` stand-in: NDJSON lines, iterable and closeable, which is
    all the streaming reader asks of a response."""

    def __init__(self, chunks):
        import json
        self._lines = [json.dumps(c).encode() for c in chunks]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(self._lines)


def test_deploy_mapping_parses_to_both_services():
    # Pins a two-service mapping string.
    raw = ("paddleocr-vl=paddleocr-vl-server,"
           "phi4-reasoning-vision=phi4-vision-server")
    assert llm._parse_compat(raw) == {
        "paddleocr-vl": "paddleocr-vl-server",
        "phi4-reasoning-vision": "phi4-vision-server",
    }


def test_vision_messages_carry_images_as_data_urls():
    msgs = llm._compat_vision_messages("Lies die Achsen ab.", ["QUJD", "REVG"])
    assert len(msgs) == 1 and msgs[0]["role"] == "user"
    parts = msgs[0]["content"]
    assert [p["type"] for p in parts] == ["image_url", "image_url", "text"]
    assert parts[0]["image_url"]["url"] == "data:image/png;base64,QUJD"
    assert parts[-1]["text"] == "Lies die Achsen ab."


def test_vision_messages_without_image_stay_a_plain_string():
    # The crosscheck's compare call is text-only and vLLM accepts the simple
    # shape; wrapping it in parts would be gratuitous.
    msgs = llm._compat_vision_messages("A oder B?", None)
    assert msgs == [{"role": "user", "content": "A oder B?"}]


def test_strip_think_removes_the_chain_and_nothing_else():
    text = ("<think>Hier steht WIDERSPRUCH als Erwägung.</think>EINIG\n"
            "<think>zweiter Block</think>Rest")
    assert llm._strip_think(text) == "EINIG\nRest"
    assert llm._strip_think("kein Block") == "kein Block"


def test_ollama_chat_routes_compat_models_and_strips_the_chain(monkeypatch):
    seen: dict = {}

    def fake_compat_chat(model, slug, messages, tools, max_tokens,
                         sampling, timeout, lang, span_name="llm.chat",
                         prompt_text=None, think=None):
        seen.update(model=model, slug=slug, messages=messages, tools=tools,
                    max_tokens=max_tokens, span=span_name, think=think,
                    sampling=sampling, prompt_text=prompt_text)
        return ({"role": "assistant",
                 "content": "<think>erst prüfen</think> EINIG"},
                {"prompt_tokens": 11, "completion_tokens": 3}, None, 1)

    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS",
                        {"phi4-reasoning-vision": "phi4-vision-server"})
    monkeypatch.setattr(llm, "_compat_chat", fake_compat_chat)

    res = llm.ollama_chat("Beschreibe die Abbildung.", images=["QUJD"],
                          model="phi4-reasoning-vision", num_predict=800)

    assert seen["slug"] == "phi4-vision-server"
    assert seen["model"] == "phi4-reasoning-vision"
    assert seen["tools"] is None and seen["max_tokens"] == 800
    assert seen["span"] == "llm.ollama_chat"
    parts = seen["messages"][0]["content"]
    assert parts[0]["type"] == "image_url" and parts[1]["type"] == "text"
    assert res.text == "EINIG"
    assert res.provider == "lokal" and res.model == "phi4-reasoning-vision"
    assert res.prompt_tokens == 11 and res.completion_tokens == 3
    # A prose call, so the prose preset — and not greedy, which is what this
    # door sent for as long as `temperature` defaulted to 0.0.
    assert seen["sampling"].temperature > 0
    # Seeded from the PROMPT and not from the assembled message parts: those
    # carry the image as base64, and a seed derived from a megabyte of it
    # costs more than the call it makes reproducible.
    assert seen["prompt_text"] == "Beschreibe die Abbildung."


def test_ollama_models_do_not_take_the_compat_route(monkeypatch):
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS",
                        {"phi4-reasoning-vision": "phi4-vision-server"})

    def boom(*a, **kw):
        raise AssertionError("compat route must not be taken for Ollama models")

    monkeypatch.setattr(llm, "_compat_chat", boom)

    def fake_open(url, payload, headers, timeout=None):
        assert url.endswith("/api/chat")
        assert payload["messages"][0]["images"] == ["QUJD"]
        # The native route streams since 2026-08-29 — not to show progress,
        # but so a repetition loop can be hung up on rather than run to the
        # full token budget. See `llm._ollama_once`.
        assert payload["stream"] is True
        return _stream([
            {"message": {"content": "eine Kurve"}},
            {"done": True, "done_reason": "stop",
             "prompt_eval_count": 5, "eval_count": 2},
        ])

    monkeypatch.setattr(llm, "_open_post", fake_open)
    res = llm.ollama_chat("Beschreibe.", images=["QUJD"], model="qwen3-vl:32b")
    assert res.text == "eine Kurve"
    assert res.done_reason == "stop" and res.attempts == 1
    assert res.prompt_tokens == 5 and res.completion_tokens == 2


def test_the_native_route_sends_a_whole_sampler_and_a_derived_seed(monkeypatch):
    """The options block, which used to be three keys with `temperature: 0.0`
    among them.

    Greedy decoding is what this model family documents as the way to produce
    endless repetitions, and it is also what made a retry pointless: `argmax`
    over an unchanged input is unchanged, so the same call loops the same way
    as often as it is asked. Every knob now travels, and the seed is derived
    from the prompt — so a step is reproducible WITHOUT being greedy, which is
    the property greedy decoding was standing in for.
    """
    monkeypatch.setattr(llm, "OPENAI_COMPAT_MODELS", {})
    seen: dict = {}

    def fake_open(url, payload, headers, timeout=None):
        seen.update(payload["options"])
        return _stream([{"message": {"content": "gut"}}, {"done": True}])

    monkeypatch.setattr(llm, "_open_post", fake_open)
    llm.ollama_chat("Lies die Seite.", model="qwen3-vl:32b")

    assert seen["temperature"] > 0
    for knob in ("top_p", "top_k", "min_p", "repeat_penalty", "repeat_last_n"):
        assert knob in seen, knob
    from mpa_corpus import sampling as sampler
    assert seen["seed"] == sampler.derive_seed("Lies die Seite.")
