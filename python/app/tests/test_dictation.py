"""Dictation: a spoken question, transcribed in the house.

The two guards are what these tests are really about. Whisper does not answer
silence with an empty string — it answers with the subtitle credits it was
trained on, and a hallucinated sentence dropped into the composer is worse than
no sentence, because it looks like something the speaker said.
"""
from __future__ import annotations

import io
import math
import struct
import wave

import pytest

from backend.services import speech


def _wav(seconds: float = 1.0, amplitude: float = 0.3,
         rate: int = 16000) -> bytes:
    """A sine at `amplitude`, or silence at 0 — 16-bit mono PCM, what the
    browser uploads."""
    frames = int(seconds * rate)
    samples = [
        int(amplitude * 32767 * math.sin(2 * math.pi * 440 * i / rate))
        for i in range(frames)
    ]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


def test_a_recording_is_measured_in_seconds_and_level():
    seconds, rms = speech.measure(_wav(seconds=2.0, amplitude=0.5))
    assert 1.9 < seconds < 2.1
    # A 0.5-amplitude sine has an RMS of 0.5/sqrt(2).
    assert 0.3 < rms < 0.4


def test_something_that_is_not_a_wav_is_not_judged():
    """The silence guard protects against silence; it does not get to refuse
    audio it cannot parse."""
    seconds, rms = speech.measure(b"not a wav at all")
    assert seconds == 0.0
    assert rms == 1.0


def test_silence_never_reaches_the_model(monkeypatch):
    """The cheapest defence against a hallucination is not to ask."""
    def explode(*_a, **_kw):     # pragma: no cover - must not be called
        raise AssertionError("silence was sent to the transcription service")

    monkeypatch.setattr(speech, "BASE", "http://whisper:8081")
    monkeypatch.setattr(speech, "_multipart", explode)
    assert speech.transcribe(_wav(seconds=2.0, amplitude=0.0)) == ""


def test_a_tap_on_the_button_is_not_a_sentence(monkeypatch):
    def explode(*_a, **_kw):     # pragma: no cover - must not be called
        raise AssertionError("a click was sent to the transcription service")

    monkeypatch.setattr(speech, "BASE", "http://whisper:8081")
    monkeypatch.setattr(speech, "_multipart", explode)
    assert speech.transcribe(_wav(seconds=0.1, amplitude=0.5)) == ""


@pytest.mark.parametrize("ghost", [
    "Untertitelung des ZDF, 2020",
    "Vielen Dank für's Zuschauen!",
    "untertitel von stephanie geiges",
    "Thanks for watching!",
])
def test_the_famous_silence_credits_are_dropped(ghost):
    assert speech.is_ghost(ghost)


@pytest.mark.parametrize("note", [
    # Measured against the live service: a 1.5 s tone came back as this.
    " * Musik *\n",
    "[BLANK_AUDIO]",        # whisper.cpp's own word for silence
    "(Applaus)",
    "[Musik]",
])
def test_the_recognizer_describing_the_audio_is_not_a_sentence(note):
    assert speech.is_annotation(note)
    assert speech.is_ghost(note)


@pytest.mark.parametrize("real", [
    "Welche Berichte behandeln Risse in Schweißnähten?",
    # The credit as PART of a sentence has real words around it and stays.
    "Im Video sagt er vielen Dank fürs Zuschauen und zeigt die Naht",
    "Zusammenfassung der Zugversuche an Aluminium",
    # A bracket inside a dictated sentence is not an annotation: the pair has
    # to be the outermost thing in the transcript.
    "(kurz) und dann die Naht am Träger prüfen",
    "Die Probe (siehe Anlage 2) zeigt einen Riss",
])
def test_real_dictation_is_never_dropped(real):
    assert not speech.is_ghost(real)


def test_a_transcript_comes_back_as_text(monkeypatch):
    """The happy path, with the service faked at the HTTP boundary."""
    sent: dict = {}

    class FakeResponse:
        def read(self):
            return b'{"text": "  Pruefbericht zur Kehlnaht  "}'

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    def fake_urlopen(req, timeout=None):
        sent["url"] = req.full_url
        sent["body"] = req.data
        return FakeResponse()

    monkeypatch.setattr(speech, "BASE", "http://whisper:8081")
    monkeypatch.setattr(speech, "API", "whisper.cpp")
    monkeypatch.setattr(speech.urllib.request, "urlopen", fake_urlopen)

    assert speech.transcribe(_wav()) == "Pruefbericht zur Kehlnaht"
    assert sent["url"] == "http://whisper:8081/inference"
    # The language is pinned rather than detected, and the audio rides as a
    # file part — the two things the service actually needs.
    assert b'name="language"' in sent["body"]
    assert b'filename="diktat.wav"' in sent["body"]


def test_the_previous_words_are_sent_as_a_prompt(monkeypatch):
    """Consecutive live slices keep their terminology and sentence boundary."""
    sent: dict = {}

    class FakeResponse:
        def read(self):
            return b'{"text": "und die zweite Haelfte"}'

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    def fake_urlopen(req, timeout=None):
        sent["body"] = req.data
        return FakeResponse()

    monkeypatch.setattr(speech, "BASE", "http://whisper:8081")
    monkeypatch.setattr(speech, "API", "whisper.cpp")
    monkeypatch.setattr(speech.urllib.request, "urlopen", fake_urlopen)

    prompt = "Erste Haelfte mit Pruefbegriff"
    assert speech.transcribe(_wav(), prompt=prompt) == "und die zweite Haelfte"
    assert b'name="prompt"' in sent["body"]
    assert prompt.encode() in sent["body"]


def test_the_openai_form_posts_where_vllm_listens(monkeypatch):
    sent: dict = {}

    class FakeResponse:
        def read(self):
            return b'{"text": "Zugversuch"}'

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    def fake_urlopen(req, timeout=None):
        sent["url"] = req.full_url
        sent["body"] = req.data
        return FakeResponse()

    monkeypatch.setattr(speech, "BASE", "http://asr:8000/v1")
    monkeypatch.setattr(speech, "API", "openai")
    monkeypatch.setattr(speech, "MODEL", "qwen3-asr-1.7b")
    monkeypatch.setattr(speech.urllib.request, "urlopen", fake_urlopen)

    assert speech.transcribe(_wav()) == "Zugversuch"
    assert sent["url"] == "http://asr:8000/v1/audio/transcriptions"
    assert b"qwen3-asr-1.7b" in sent["body"]


@pytest.mark.parametrize("api, key, expected", [
    ("openai", "s3cret", "Bearer s3cret"),
    ("openai", "", None),
    # whisper.cpp has no notion of a key; one set for it is not sent.
    ("whisper.cpp", "s3cret", None),
])
def test_a_whisperx_key_travels_as_a_bearer_token(monkeypatch, api, key,
                                                   expected):
    sent: dict = {}

    class FakeResponse:
        def read(self):
            return b'{"text": "Kerbschlag"}'

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    def fake_urlopen(req, timeout=None):
        sent["auth"] = req.get_header("Authorization")
        return FakeResponse()

    monkeypatch.setattr(speech, "BASE", "http://whisperx:8000/v1")
    monkeypatch.setattr(speech, "API", api)
    monkeypatch.setattr(speech, "API_KEY", key)
    monkeypatch.setattr(speech.urllib.request, "urlopen", fake_urlopen)

    assert speech.transcribe(_wav()) == "Kerbschlag"
    assert sent["auth"] == expected


def test_without_a_service_the_composer_draws_no_microphone(monkeypatch, sign_in):
    """`/api/speech` is what the button hangs on — an unconfigured deploy
    answers "no" instead of offering a click that fails."""
    from fastapi.testclient import TestClient

    from backend.api import app

    monkeypatch.setattr(speech, "BASE", "")
    with TestClient(app) as client:
        sign_in(client)
        res = client.get("/api/speech")
    assert res.status_code == 200
    assert res.json() == {"available": False}


def test_a_dictated_question_reaches_the_composer(db, monkeypatch):
    """End to end through the route: WAV in, words out."""
    from fastapi.testclient import TestClient

    from backend.api import app

    monkeypatch.setattr(speech, "BASE", "http://whisper:8081")
    monkeypatch.setattr(
        speech, "transcribe",
        lambda raw, filename="diktat.wav", prompt="":
        "Welche Berichte behandeln Risse?")

    with TestClient(app) as client:
        res = client.post("/api/auth/register",
                          json={"username": "admin",
                                "password": "hunter2hunter2"})
        assert res.status_code == 200, res.text
        res = client.post("/api/transcribe?lang=de",
                          files={"file": ("diktat.wav", _wav(), "audio/wav")})
    assert res.status_code == 200, res.text
    assert res.json()["text"] == "Welche Berichte behandeln Risse?"


def test_silence_answers_with_a_reason_not_an_empty_box(db, monkeypatch):
    """A click that heard nothing has to SAY so — an empty 200 would look
    like a button that does nothing."""
    from fastapi.testclient import TestClient

    from backend.api import app

    monkeypatch.setattr(speech, "BASE", "http://whisper:8081")
    monkeypatch.setattr(speech, "transcribe",
                        lambda raw, filename="diktat.wav", prompt="": "")

    with TestClient(app) as client:
        res = client.post("/api/auth/register",
                          json={"username": "admin",
                                "password": "hunter2hunter2"})
        assert res.status_code == 200, res.text
        res = client.post("/api/transcribe?lang=de",
                          files={"file": ("diktat.wav", _wav(amplitude=0.0),
                                          "audio/wav")})
    assert res.status_code == 422
    assert "Mikrofon" in res.json()["detail"]


def test_silence_in_a_live_slice_is_an_empty_success(db, monkeypatch, sign_in):
    """A pause between spoken slices is normal and must not end dictation."""
    from fastapi.testclient import TestClient

    from backend.api import app

    monkeypatch.setattr(speech, "BASE", "http://whisper:8081")
    monkeypatch.setattr(speech, "transcribe",
                        lambda raw, filename="diktat.wav", prompt="": "")

    with TestClient(app) as client:
        sign_in(client)
        res = client.post(
            "/api/transcribe?lang=de&partial=1",
            files={"file": ("diktat.wav", _wav(amplitude=0.0), "audio/wav")},
        )

    assert res.status_code == 200, res.text
    assert res.json() == {"text": ""}


def test_a_live_slice_passes_the_previous_context(db, monkeypatch, sign_in):
    """Only the bounded tail is forwarded when one live slice follows another."""
    from fastapi.testclient import TestClient

    from backend.api import app

    received: dict = {}

    def fake_transcribe(raw, filename="diktat.wav", prompt=""):
        received["raw"] = raw
        received["filename"] = filename
        received["prompt"] = prompt
        return "naechster Abschnitt"

    monkeypatch.setattr(speech, "BASE", "http://whisper:8081")
    monkeypatch.setattr(speech, "transcribe", fake_transcribe)
    context = "Anfang " + ("x" * 210)

    with TestClient(app) as client:
        sign_in(client)
        res = client.post(
            "/api/transcribe?lang=de&partial=1",
            files={"file": ("live.wav", _wav(), "audio/wav")},
            data={"context": context},
        )

    assert res.status_code == 200, res.text
    assert res.json() == {"text": "naechster Abschnitt"}
    assert received["filename"] == "live.wav"
    assert received["prompt"] == context[-200:]
    assert received["raw"].startswith(b"RIFF")
