"""Dictation — spoken words into the composer, in the house.

The microphone in the composer records, the browser hands over 16-kHz mono WAV,
and this is the client to whatever transcribes it. Same GDPR line as everything
else: the audio goes to a house service and nowhere else. A question asked out
loud is as confidential as one typed, and a hosted transcription API would be
the one door in this tool through which a recording naming a customer leaves
without ever passing a release card.

No ffmpeg here. The browser resamples to 16-kHz mono PCM before uploading (see
`js/app/src/lib/audio.ts`) — which is what every engine below wants anyway, and
which keeps a native dependency out of the backend image.

**Two wire formats**, because the house has one service today and will likely
have a different one tomorrow:

- ``whisper.cpp`` (default) — ``POST {base}/inference``, multipart ``file``.
  A whisper.cpp server (e.g. ggml large-v3-turbo on a GPU) can simply be
  pointed at; nothing new has to be built to switch dictation on.
- ``openai`` — ``POST {base}/audio/transcriptions``, the format vLLM and every
  hosted API speak, for a Qwen3-ASR or Voxtral service behind the orchestrator,
  or a WhisperX server with an OpenAI-compatible front (base ending in
  ``/v1``). ``MPA_WHISPER_API_KEY`` is sent as a bearer token where set.

Both answer ``{"text": …}``, so only the path and a form field differ.

**Silence is not transcribed, and that is a feature.** Whisper does not return
an empty string for a recording with nothing in it — it returns its training
data. In German that is a small, famous set of subtitle credits ("Untertitelung
des ZDF", "Vielen Dank für's Zuschauen"), and a hallucinated sentence dropped
into the composer is worse than no sentence at all, because it looks like
something the speaker said. Two guards: a recording whose level never rises
above room tone is never sent, and a transcript that consists ENTIRELY of one
of those credits is dropped. Neither guard touches a transcript that has real
words in it.
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import urllib.error
import urllib.request
import uuid
import wave

import numpy as np

_log = logging.getLogger("backend.speech")

#: Address of the transcription service. Empty = the capability is off, and the
#: composer shows no microphone at all rather than a button that fails on click.
BASE = os.environ.get("MPA_WHISPER_BASE", "").rstrip("/")
#: Which wire format that address speaks — "whisper.cpp" or "openai".
API = os.environ.get("MPA_WHISPER_API", "whisper.cpp").strip().lower()
#: Model name. Only the OpenAI-compatible form carries one; a whisper.cpp
#: process serves the single model it was started with.
MODEL = os.environ.get("MPA_WHISPER_MODEL", "whisper-large-v3-turbo")
#: A bearer key for the OpenAI-compatible form, where the service wants one
#: (a WhisperX server behind a gateway, say); empty = no Authorization header.
API_KEY = os.environ.get("MPA_WHISPER_API_KEY", "").strip()
#: Dictation is short and interactive: a minute of speech transcribes in a few
#: seconds, so a request outstanding longer than this is a service that is
#: down, not one that is thinking.
TIMEOUT_S = int(os.environ.get("MPA_WHISPER_TIMEOUT", "120"))
#: The language spoken here. "auto" lets the model detect it, which is worse
#: for German dictation than saying so: half a sentence of English jargon
#: ("post weld heat treatment") is enough to flip a whole transcript over.
LANG = os.environ.get("MPA_WHISPER_LANG", "de").strip()

#: Below this RMS (0..1) a recording is room tone. Whisper answers silence with
#: its training data, so the cheapest defence is not to ask. The threshold is
#: the one a meeting transcriber has used on real office microphones.
SILENCE_RMS = 0.005
#: And under this length there is nothing to say either — a mis-click on the
#: microphone, not a sentence.
MIN_SECONDS = 0.35

#: What Whisper says when it has heard nothing: subtitle credits from its
#: training data. Matched against the WHOLE transcript, normalized — a
#: transcript that merely CONTAINS one of these has real words around it and is
#: kept as it is.
_GHOSTS = frozenset((
    "untertitelung des zdf",
    "untertitel im auftrag des zdf",
    "untertitel von stephanie geiges",
    "untertitel der amara org community",
    "untertitelung aufgrund der amara org community",
    "vielen dank fur s zuschauen",
    "vielen dank furs zuschauen",
    "vielen dank fur ihre aufmerksamkeit",
    "das war s",
    "copyright wdr",
    "mehr infos auf www br de",
    "subtitles by the amara org community",
    "thanks for watching",
    "thank you for watching",
    "you",
))


def configured() -> bool:
    """Whether this deploy has a transcription service at all."""
    return bool(BASE)


def _normalize(text: str) -> str:
    """Down to bare words for the ghost comparison: no case, no punctuation,
    no umlauts — the credits come back in a dozen spellings and they are all
    the same sentence. A trailing year goes too ("Untertitelung des ZDF, 2020"
    is the same ghost as the 2017 one), which costs nothing: a real dictation
    ending in a year has words in front of it that no credit matches."""
    flat = (text.lower()
            .replace("ä", "a").replace("ö", "o").replace("ü", "u")
            .replace("ß", "ss"))
    flat = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", flat)).strip()
    return re.sub(r"\s*\d{4}$", "", flat)


def is_annotation(text: str) -> bool:
    """Whether a transcript is the RECOGNIZER describing the audio instead of
    quoting it — ``[BLANK_AUDIO]`` (whisper.cpp's word for silence), ``* Musik
    *``, ``(Applaus)``.

    Measured, not guessed: a 1.5 s tone posted to the live service came back as
    ``" * Musik *\\n"``. Such a note is wrapped in stars or brackets from end to
    end, which is the whole test — a dictated question may CONTAIN a bracket,
    but nobody speaks one that opens on the first character and closes on the
    last.
    """
    flat = text.strip()
    if len(flat) < 2:
        return False
    return ((flat[0], flat[-1]) in (("*", "*"), ("[", "]"), ("(", ")"))
            # …and nothing outside it: "(kurz) und dann die Naht" opens and
            # closes early, so the pair must be the outermost one.
            and flat.find(flat[-1], 1) == len(flat) - 1)


def is_ghost(text: str) -> bool:
    """Whether a transcript is one of Whisper's silence hallucinations and
    NOTHING else. Compared whole, never as a substring: the same words inside
    a longer sentence are something a person said."""
    return _normalize(text) in _GHOSTS or is_annotation(text)


def measure(audio: bytes) -> tuple[float, float]:
    """Seconds and RMS level (0..1) of a PCM WAV — enough to tell a recording
    from a room. A file that is not the 16-bit PCM we expect is reported as
    loud: this guard exists to protect against silence, not to refuse audio it
    does not recognize."""
    try:
        with wave.open(io.BytesIO(audio)) as w:
            rate = w.getframerate() or 16000
            width = w.getsampwidth()
            frames = w.getnframes()
            raw = w.readframes(frames)
    except (wave.Error, EOFError):
        return 0.0, 1.0
    seconds = frames / float(rate)
    if width != 2 or not raw:
        return seconds, 1.0
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if not samples.size:
        return seconds, 0.0
    return seconds, float(np.sqrt(np.mean(samples * samples)))


def _multipart(fields: dict[str, str], filename: str,
               audio: bytes) -> tuple[bytes, str]:
    """One file plus a few string fields as multipart/form-data.

    Hand-rolled because the house speaks HTTP through urllib (no requests, no
    httpx) and `llm._post_json` only knows JSON. Audio is the one payload here
    that cannot reasonably be a JSON string."""
    boundary = uuid.uuid4().hex
    out = bytearray()
    for name, value in fields.items():
        out += (f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n").encode()
    out += (f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; '
            f'filename="{filename}"\r\n'
            "Content-Type: audio/wav\r\n\r\n").encode()
    out += audio
    out += f"\r\n--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


def transcribe(audio: bytes, filename: str = "diktat.wav",
               prompt: str = "") -> str:
    """The spoken words of one recording, or "" when there were none.

    Raises when the service is unconfigured or unreachable — that is a broken
    deployment and the composer says so; an empty answer is a normal outcome
    (someone pressed the button and said nothing) and is not an error.
    """
    if not configured():
        raise RuntimeError(
            "no transcription service configured — set MPA_WHISPER_BASE")

    seconds, rms = measure(audio)
    if seconds < MIN_SECONDS or rms < SILENCE_RMS:
        # Never ask a model about silence: it answers with subtitle credits.
        _log.info("dictation: %.2f s at RMS %.4f — not sent", seconds, rms)
        return ""

    if API == "openai":
        url = f"{BASE}/audio/transcriptions"
        fields = {"model": MODEL, "response_format": "json"}
    else:
        url = f"{BASE}/inference"
        fields = {"response_format": "json"}
    if LANG and LANG != "auto":
        fields["language"] = LANG
    # The tail of the preceding live slice smooths terminology and sentence
    # boundaries. Both supported wire formats understand this optional field.
    prompt = (prompt or "").strip()[-200:]
    if prompt:
        fields["prompt"] = prompt

    body, content_type = _multipart(fields, filename, audio)
    headers = {"Content-Type": content_type}
    if API == "openai" and API_KEY:
        headers["Authorization"] = f"Bearer {API_KEY}"
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers=headers)
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        payload = resp.read().decode("utf-8", errors="replace")
    try:
        text = (json.loads(payload).get("text") or "").strip()
    except (json.JSONDecodeError, AttributeError):
        # whisper.cpp with response_format=text answers the bare transcript.
        text = payload.strip()

    if is_ghost(text):
        _log.info("dictation: dropped a silence hallucination (%r)", text[:60])
        return ""
    return text
