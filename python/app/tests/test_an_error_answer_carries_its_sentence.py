"""An error answer is read, not just counted.

`urllib.error.HTTPError.__str__` is the status line and nothing else. That
string is what a failing step writes against its item, what the run view shows
and what an operator has to work from — and "HTTP Error 500: Internal Server
Error" identifies nothing at all. The sentence naming the failure is in the
body, which nobody reads unless one place reads it.

Half of this was done on 2026-08-25 (cb52d05) for the JSON door to a plugin.
The half it missed was the doors carrying BYTES — and those are the ones a
drawing goes through, so a crop a plugin could not draw came back as the status
line, every scheduler pass, while the sentence stayed in the plugin's log. The
model doors had the same hole and it had never been noticed, because the
suspicion always fell on the model.

Two shapes, one rule (`backend.services.http_detail`):

- A plugin's failure is WRAPPED — another service's error is not this process's
  HTTP error, and dressing it as one invites a handler to treat it as one.
- A model's failure is RE-RAISED as itself with the sentence folded in, because
  the cold-start patience around it tells a 503 from a 500 by `exc.code`, and
  wrapping would take that away.
"""
from __future__ import annotations

import io
import urllib.error

import pytest

from backend.services import http_detail, llm
from backend.services.corpus import plugins as host_plugins


def _http_error(code=500, body=b'{"detail":"no such rectangle"}',
                msg="Internal Server Error"):
    return urllib.error.HTTPError("http://plugin/media", code, msg, {},
                                  io.BytesIO(body))


def _transport(monkeypatch, exc):
    def _open(req, timeout=None):    # noqa: ARG001 -- urlopen's signature
        raise exc

    monkeypatch.setattr(host_plugins.urllib.request, "urlopen", _open)
    return host_plugins.HttpTransport(where={"pdf": "http://plugin"},
                                      secrets={"pdf": "s"})


# --- what the body says, whatever shape it is in ------------------------------

@pytest.mark.parametrize("body,expected", [
    (b'{"detail":"no such rectangle"}', "no such rectangle"),
    (b'{"error":"model not found"}', "model not found"),
    (b"plain text failure", "plain text failure"),
    (b"", "Internal Server Error"),
])
def test_the_sentence_is_found_in_every_shape_a_body_comes_in(body, expected):
    assert expected in http_detail.detail(_http_error(body=body))


def test_reading_a_failure_never_becomes_a_second_failure():
    """This runs while an error is being reported. A body that cannot be read
    must give the status line back, not replace the interesting error with a
    boring one."""
    class _Unreadable(io.BytesIO):
        def read(self, *_a):
            raise OSError("connection reset while reading the body")

    broken = urllib.error.HTTPError("http://plugin/media", 500,
                                    "Internal Server Error", {}, _Unreadable())
    assert http_detail.detail(broken) == "Internal Server Error"


def test_a_body_is_cut_to_a_sentence_and_not_a_stack_trace():
    long = ("Traceback (most recent call last):\n" + "  frame\n" * 400).encode()
    assert len(http_detail.detail(_http_error(body=long))) <= http_detail.LIMIT


# --- the plugin doors, bytes included -----------------------------------------

def test_the_drawing_door_says_what_the_plugin_said(monkeypatch):
    """`invoke_bytes` is the door a crop comes through. It was the one that
    charged an item with a status line."""
    transport = _transport(monkeypatch, _http_error())
    with pytest.raises(RuntimeError) as caught:
        transport.invoke_bytes("pdf", "/media", {"content_type": "pdf/figure"})
    assert "no such rectangle" in str(caught.value)
    assert "500" in str(caught.value)


def test_the_upload_door_says_it_too(monkeypatch):
    transport = _transport(monkeypatch, _http_error(
        body=b'{"detail":"no room on the mount"}'))
    with pytest.raises(RuntimeError, match="no room on the mount"):
        transport.put_bytes("pdf", "/content/x", b"bytes")


def test_the_download_door_says_it_too(monkeypatch):
    """A generator: the failure happens on the first step, not at the call."""
    transport = _transport(monkeypatch, _http_error(
        body=b'{"detail":"that generation is gone"}'))
    with pytest.raises(RuntimeError, match="that generation is gone"):
        list(transport.get_bytes("pdf", "/content/x"))


def test_the_json_door_still_says_it(monkeypatch):
    """The half that was already done. It goes through the same helper now."""
    transport = _transport(monkeypatch, _http_error(
        body=b'{"detail":"host unreachable from the plugin"}', code=503))
    with pytest.raises(RuntimeError, match="host unreachable from the plugin"):
        transport.invoke("pdf", "/run", {"kind": "pdf:extract"})


# --- the model door -----------------------------------------------------------

def test_the_model_door_keeps_its_error_and_gains_the_sentence(monkeypatch):
    """Same type, same code — the patience around it branches on both — and a
    string that now names the failure."""
    def _open(req, timeout=None):    # noqa: ARG001
        raise _http_error(body=b'{"error":"model \'qwen3.6:35b-a3b\' not found"}')

    monkeypatch.setattr(llm.urllib.request, "urlopen", _open)
    with pytest.raises(urllib.error.HTTPError) as caught:
        llm._post_json("http://ollama/api/chat", {}, {})
    assert caught.value.code == 500
    assert "not found" in str(caught.value)
    assert "HTTP Error 500" in str(caught.value)


def test_the_cold_start_patience_still_sees_a_503(monkeypatch):
    """The reason the model door re-raises instead of wrapping: a 503 out of
    the orchestrator means "the pod is coming up", and that decision is made on
    `exc.code` after this helper has touched the error."""
    answers = [_http_error(code=503, body=b"upstream not ready",
                           msg="Service Unavailable"),
               None]

    def _open(req, timeout=None):    # noqa: ARG001
        answer = answers.pop(0)
        if answer is not None:
            raise answer
        return io.BytesIO(b'{"message": {"content": "ok"}}')

    monkeypatch.setattr(llm.urllib.request, "urlopen", _open)
    monkeypatch.setattr(llm.time, "sleep", lambda _s: None)
    monkeypatch.setattr(llm, "wake_service", lambda *a, **k: None)
    assert llm._post_json_geduldig("http://ollama/api/chat", {}, {}) == {
        "message": {"content": "ok"}}
