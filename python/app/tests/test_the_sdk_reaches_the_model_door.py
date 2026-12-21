"""The model door, entered the way a plugin actually enters it.

Every other test of this door writes the request body by hand, and every one
of them spells `kind` the way the CATALOGUE holds it — `"pdf:transcribe"`,
`"waker:look"`. No plugin ever sends that. The host dispatches a step under the
plugin's OWN name (`executors.remote.declared_kind` strips the prefix, because
a plugin should not have to recognise a name it did not choose), the SDK keeps
that name on the `Step`, and `Step.chat()` sends it back. So the door was
looking up `"transcribe"` in a catalogue that only holds `"pdf:transcribe"` and
answering 404 to every call the feature has ever made — beside a suite that was
entirely green, because the suite went round the SDK rather than through it.

That is what this file is for: it drives the real `Step.chat()` and
`Step.wake_model()` payloads into the real routes. A test that hand-writes the
body cannot fail the way production failed.
"""
from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from mpa_corpus import plugins as contract
from mpa_corpus import runtime, testing
from mpa_plugin_sdk import plugin as sdk

SECRET = "s3cret-for-the-test"

#: What the host puts on the wire for `pdf:transcribe` — see
#: `mpa_corpus.executors.remote.declared_kind`. Spelled out rather than
#: imported so that a change to the dispatch name has to be made here too.
AS_DISPATCHED = "transcribe"


class _Req:
    query_params: dict = {}


class _Answer:
    def __init__(self, text):
        self.ok, self.text, self.error = True, text, None
        self.duration_s = 0.5


class _Recorder:
    def __init__(self):
        self.calls: list[dict] = []

    def chat(self, prompt, images=None, model=None, num_ctx=16384,
             num_predict=2000, temperature=None, think=False, timeout=None,
             base=None, sampling=None, structured=False):
        self.calls.append({"prompt": prompt, "model": model,
                           "images": list(images or ()),
                           "temperature": temperature,
                           "structured": structured})
        return _Answer("Seite 1\n\nZugversuch.")


class _Wire:
    """`urlopen`, answered by the FastAPI route instead of by a socket.

    The SDK builds a real request — URL, headers, JSON body — and this unpacks
    exactly that and hands it to the function the server would call. Anything
    the SDK gets wrong about the body reaches the route unaltered.
    """

    def __init__(self, monkeypatch):
        from backend.api.routes import plugins as route
        self.route = route
        self.status: list[int] = []
        monkeypatch.setattr(sdk.urllib.request, "urlopen", self._open)

    def _open(self, req, timeout=None):    # noqa: ARG002 -- urlopen's signature
        body = json.loads(req.data.decode())
        secret = req.headers.get("X-plugin-secret")
        try:
            if req.full_url.endswith("/wake"):
                out = self.route.api_plugin_wake(body, _Req(),
                                                 x_plugin_secret=secret)
            else:
                out = self.route.api_plugin_chat(body, _Req(),
                                                 x_plugin_secret=secret)
        except HTTPException as exc:
            self.status.append(exc.status_code)
            raise sdk.urllib.error.HTTPError(
                req.full_url, exc.status_code, str(exc.detail), {}, None)
        self.status.append(200)
        return _Body(json.dumps(out).encode())


class _Body:
    def __init__(self, raw):
        self.raw = raw

    def read(self):
        return self.raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture()
def wire(db, monkeypatch):                                      # noqa: F811
    from backend.services.corpus import plugins as host_plugins

    testing.enable_pdf_plugin()
    monkeypatch.setattr(host_plugins.transport(), "secrets",
                        {"pdf": SECRET}, raising=False)
    recorder = _Recorder()
    monkeypatch.setattr(runtime, "chat", lambda: recorder)
    monkeypatch.setattr("backend.services.llm.wait_service_ready",
                        lambda *a, **k: True, raising=False)
    return _Wire(monkeypatch), recorder


def _step(kind=AS_DISPATCHED):
    """A `Step` shaped the way `Plugin.run` shapes one for a dispatched slice."""
    return sdk.Step(kind=kind, step_key="abc", params={"model": "vlm-test"},
                    input_type="mpa/page", output_type="mpa/page",
                    host="http://host.invalid", secret=SECRET,
                    model="vlm-test")


def test_a_plugins_own_name_for_its_step_reaches_the_model(wire):
    """The regression. `step.chat()` sends the name the host dispatched under;
    the host puts its own namespace back on, because the host is what owns
    that namespace."""
    net, recorder = wire

    answer = _step().chat("Lies die Seite", images=[b"hello"])

    assert net.status == [200]
    assert answer.ok and answer.text.startswith("Seite 1")
    [call] = recorder.calls
    assert call["prompt"] == "Lies die Seite"
    assert call["model"] == "vlm-test"


def test_a_plugin_may_wake_a_service_under_its_own_name(wire):
    """The other door, and the same fault: waking is what spending costs before
    it starts, so a plugin that may not spend may not wake — but one that MAY
    must not be turned away over a prefix."""
    net, recorder = wire

    _step().wake_model()

    assert net.status == [200]
    assert recorder.calls == []


def test_the_prefixed_name_keeps_working(wire):
    """Nothing that used to be accepted stops being accepted. A caller that
    already qualified the kind — every hand-written test of this door, and any
    plugin that learned to work around the fault — is unaffected."""
    net, _ = wire

    assert _step(kind="pdf:transcribe").chat("Lies die Seite").ok
    assert net.status == [200]


def test_a_plugin_still_cannot_spend_as_somebody_elses_step(wire):
    """The namespace is applied with the ASKER's id, so qualifying a bare name
    can never reach another plugin's step. A fully qualified foreign one keeps
    the prefix it was sent with and is refused, exactly as before."""
    net, recorder = wire
    contract.enable(contract.parse({
        "id": "other", "contract": "1.0", "version": "1",
        "analysis": {"nodes": [
            {"kind": "think", "input_type": "mpa/file", "model_param": "model",
             "params": {"model": {"type": "model", "default": "m"}}}]}}))

    answer = _step(kind="other:think").chat("Lies die Seite")

    assert net.status == [403]
    assert not answer.ok
    assert recorder.calls == []


def test_a_step_that_declared_no_model_is_still_refused(wire):
    """Declare-then-do keeps its teeth: `pdf:figures` is deterministic geometry
    and declares no model parameter, so it may not spend one under its bare
    name either."""
    net, recorder = wire

    answer = _step(kind="figures").chat("Beschreib das Bild")

    assert net.status == [400]
    assert not answer.ok
    assert recorder.calls == []


def test_an_answer_that_arrived_is_reported_as_ok(wire):
    """`ports.Chat` reports a failed call by RAISING, so a port that returned
    has succeeded — and the deployment's own one returns an `LLMResult`, which
    carries text, model and timing and no `ok` field at all.

    Defaulting that missing field to False made every successful call read as a
    failure, which the SDK hands on as `Answer(ok=False)` and `pdf:transcribe`
    turns into `error: null` on every page it reads. It was invisible only
    because the 404 above meant no call ever got this far."""
    from mpa_corpus import runtime

    class _LikeLLMResult:
        """The deployment's own shape (`backend.services.llm.LLMResult`): text,
        provider, model, timing — and deliberately no `ok`."""
        text = "Seite 1\n\nZugversuch."
        provider, model, duration_s = "lokal", "vlm-test", 0.5

    class _Chat:
        def chat(self, *a, **k):
            return _LikeLLMResult()

    net, _ = wire
    monkeypatch_chat = runtime.chat
    runtime.chat = lambda: _Chat()
    try:
        answer = _step().chat("Lies die Seite")
    finally:
        runtime.chat = monkeypatch_chat

    assert net.status == [200]
    assert answer.ok, "an answer that arrived is not a failed call"
    assert answer.text.startswith("Seite 1")


def test_a_port_that_reports_its_own_failure_is_believed(wire, monkeypatch):
    """False stays reachable. A port that carries `ok` and says False means it,
    and the handler must be able to tell that from a good answer."""
    from mpa_corpus import runtime

    class _Refused:
        ok, text, error, duration_s = False, "", "no VRAM", 0.1

    class _Chat:
        def chat(self, *a, **k):
            return _Refused()

    net, _ = wire
    monkeypatch.setattr(runtime, "chat", lambda: _Chat())

    answer = _step().chat("Lies die Seite")

    assert net.status == [200]
    assert not answer.ok
    assert answer.error == "no VRAM"


def test_a_name_no_plugin_declared_is_refused(wire):
    net, recorder = wire

    answer = _step(kind="invented").chat("Lies die Seite")

    assert net.status and net.status[0] in (403, 404)
    assert not answer.ok
    assert recorder.calls == []
