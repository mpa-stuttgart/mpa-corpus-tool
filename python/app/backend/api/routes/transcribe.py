"""Routes: dictation — one recording in, its words out.

The composer's microphone posts a 16-kHz mono WAV here and puts the answer in
the prompt box. Nothing is stored: the bytes are read, transcribed by a house
service (see backend.services.speech) and forgotten — the same treatment an
attached file gets, for the same reason.

`GET /api/speech` is the availability question: the composer needs to know
whether to draw a microphone, and the answer says nothing about the holdings.
Transcribing itself spends a model, so it wants a name, exactly like the
paperclip.
"""
from __future__ import annotations

import asyncio
import logging
import urllib.error

from fastapi import APIRouter, Form, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from backend.i18n import normalize, t
from backend.services import speech

router = APIRouter()
_log = logging.getLogger("backend.transcribe")

#: Upload cap. At 16-kHz mono PCM this is about thirteen minutes — dictation,
#: not a recorded meeting (that is a meeting transcriber's job, with the
#: machinery for it: slicing, speaker context, a running transcript).
MAX_BYTES = 25 * 1024 * 1024

# The configured short-audio service has one processor. Serializing here keeps
# several open browser tabs from turning live dictation into overlapping model
# calls. Waiting happens asynchronously, so health, chat and search stay live.
_TRANSCRIPTION_SLOT = asyncio.Semaphore(1)


@router.get("/api/speech")
def api_speech() -> dict:
    """Whether dictation is configured on this deploy."""
    return {"available": speech.configured()}


@router.post("/api/transcribe")
async def api_transcribe(file: UploadFile, lang: str | None = None,
                         partial: bool = False,
                         context: str = Form(default="")) -> dict:
    """Transcribe ONE recording for the composer.

    Open: a spoken question is a question, and a person who may type one may
    say one. The recording goes to a house service and nowhere else (see
    services/speech.py) — nothing leaves, so there is nothing to audit under a
    name."""
    L = normalize(lang)
    if not speech.configured():
        raise HTTPException(503, t("err.audio.unavailable", L))

    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, t("err.audio.size", L))
    if not raw:
        raise HTTPException(422, t("err.audio.empty", L))

    try:
        async with _TRANSCRIPTION_SLOT:
            text = await run_in_threadpool(
                speech.transcribe, raw, file.filename or "diktat.wav",
                context[-200:])
    except urllib.error.URLError as exc:
        # A service that is down is a deployment problem, and saying which one
        # beats "failed": the composer prints this beside the microphone.
        _log.warning("transcription service unreachable: %s", exc)
        raise HTTPException(502, t("err.audio.service", L)) from None
    except Exception:   # noqa: BLE001 — one recording must answer, not 500
        _log.exception("transcription failed")
        raise HTTPException(502, t("err.audio.service", L)) from None

    # Empty is a normal outcome — silence, or a hallucination that was dropped
    # (see speech.is_ghost). 422 rather than an empty 200, so the composer says
    # "nothing heard" instead of quietly doing nothing on a click.
    if not text and not partial:
        raise HTTPException(422, t("err.audio.silent", L))
    return {"text": text}
