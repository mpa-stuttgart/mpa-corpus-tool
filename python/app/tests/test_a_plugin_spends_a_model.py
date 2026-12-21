"""A plugin may spend a model — through the host, and only if it said it would.

Reading a page as a picture was the engine's `vlm.page_transcribe` until
2026-08-24, and it could not move: the contract carried no way for a plugin to
reach a model. It is `pdf:transcribe` now, and `POST /api/plugins/model/chat`
is what made that possible.

The door is deliberately the host's rather than an endpoint each plugin holds,
and the reasons are testable rather than tasteful: the deployment's brake can
only hold calls it can see, "no page image leaves the house" is a promise the
host makes about a confidential corpus, and an endpoint configured once per
plugin gets configured wrong once. What is tested here is the part a test can
reach — who may call it, and what they must have declared first.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from mpa_corpus import plugins as contract
from mpa_corpus import runtime, testing

SECRET = "s3cret-for-the-test"


class _Req:
    query_params: dict = {}


class _Answer:
    def __init__(self, text):
        self.ok, self.text, self.error = True, text, None
        self.duration_s = 0.5


class _Recorder:
    """A `ports.Chat` that records instead of answering. What reaches it is
    what the host decided to send, which is the point of the test."""

    def __init__(self):
        self.calls: list[dict] = []

    def chat(self, prompt, images=None, model=None, num_ctx=16384,
             num_predict=2000, temperature=None, think=False, timeout=None,
             base=None, sampling=None, structured=False):
        self.calls.append({"prompt": prompt, "images": list(images or ()),
                           "model": model, "num_ctx": num_ctx,
                           "num_predict": num_predict,
                           "temperature": temperature,
                           "structured": structured})
        return _Answer("Seite 1\n\nZugversuch.")


@pytest.fixture()
def host(db, monkeypatch):                                      # noqa: F811
    """The plugin registry with a secret this test can present."""
    from backend.services.corpus import plugins as host_plugins

    testing.enable_pdf_plugin()
    monkeypatch.setattr(host_plugins.transport(), "secrets",
                        {"pdf": SECRET}, raising=False)
    recorder = _Recorder()
    current = runtime.current()
    monkeypatch.setattr(runtime, "chat", lambda: recorder)
    # The door wakes the model's service before the call; no service is
    # here to wake.
    from backend.services import llm
    monkeypatch.setattr(llm, "ensure_awake", lambda *a, **kw: None)
    del current
    return recorder


def _call(body, secret=SECRET):
    from backend.api.routes import plugins as route
    return route.api_plugin_chat(body, _Req(), x_plugin_secret=secret)


def _body(**over):
    out = {"kind": "pdf:transcribe", "step_key": "abc", "prompt": "Lies die Seite",
           "model": "vlm-test", "num_ctx": 16384, "num_predict": 4000,
           "images": ["aGVsbG8="]}
    out.update(over)
    return out


def test_a_declared_step_reaches_the_model(host):
    """The whole point, and the shape of it: the plugin sends a prompt and a
    picture, the host spends its own model, and the answer comes back as
    text."""
    out = _call(_body())

    assert out["ok"] and out["text"].startswith("Seite 1")
    [call] = host.calls
    assert call["prompt"] == "Lies die Seite"
    assert call["images"] == ["aGVsbG8="]
    # What the plugin asked for, not a house default: the model picker in the
    # editor is the parameter this rides on.
    assert call["model"] == "vlm-test"
    assert call["num_ctx"] == 16384 and call["num_predict"] == 4000


def test_nobody_without_the_secret_gets_a_model(host):
    """Not a user-facing door and it does not accept a session: a request with
    no known plugin secret is refused rather than sent to a login."""
    for secret in (None, "", "guessed"):
        with pytest.raises(HTTPException) as raised:
            _call(_body(), secret=secret)
        assert raised.value.status_code == 403
    assert host.calls == []


def test_a_plugin_cannot_spend_a_model_as_somebody_elses_step(host):
    """The kind is namespaced by the HOST when it enables a manifest, so this
    compares what the deployment decided against who is asking — never what the
    caller claims about itself."""
    contract.enable(contract.parse({
        "id": "other", "contract": "1.0", "version": "1",
        "analysis": {"nodes": [
            {"kind": "think", "input_type": "mpa/file", "model_param": "model",
             "params": {"model": {"type": "model", "default": "m"}}}]}}))

    with pytest.raises(HTTPException) as raised:
        _call(_body(kind="other:think"))
    assert raised.value.status_code == 403
    assert host.calls == []


def test_a_step_that_did_not_declare_a_model_is_refused(host):
    """Declare-then-do, and here it has teeth.

    The brake that hands the GPU to the chat reads `model_param` BEFORE the
    step is dispatched — so a step spending a model without declaring one is a
    step the operator cannot stop. Refusing the call is what keeps the
    declaration from being decorative; `pdf:figures` is deterministic geometry
    and declares none."""
    with pytest.raises(HTTPException) as raised:
        _call(_body(kind="pdf:figures"))
    assert raised.value.status_code == 400
    assert host.calls == []


def test_a_kind_nobody_registered_is_refused_before_a_model_is_touched(host):
    with pytest.raises(HTTPException) as raised:
        _call(_body(kind="pdf:invented"))
    assert raised.value.status_code in (403, 404)
    assert host.calls == []


def test_more_pictures_than_a_model_reads_are_refused_rather_than_buffered(host):
    """The one place in this contract where bytes travel in a request body, so
    the one place that needs a cap: a handler looping a hundred crops into one
    call would otherwise take the host's memory with it."""
    from backend.api.routes import plugins as route

    huge = "A" * (route.MODEL_PAYLOAD_LIMIT + 1)
    with pytest.raises(HTTPException) as raised:
        _call(_body(images=[huge]))
    assert raised.value.status_code == 413
    assert host.calls == []
