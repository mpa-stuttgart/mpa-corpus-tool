"""Routes: feedback from the rail (2026-11-24).

  POST   /api/feedback                 a note and where it was written — anyone
                                       signed in
  GET    /api/feedback/mine            what the asker sent, and whether it
                                       was dealt with (2026-11-26)
  GET    /api/admin/feedback           every note — the global admin
  PUT    /api/admin/feedback/{id}      close it or open it again
  DELETE /api/admin/feedback/{id}      remove it for good

Thin controller over backend.data.feedback. Dictation in the dialog goes
through `/api/transcribe` like every other field; nothing here touches audio.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from backend.api.deps import require_admin, require_user
from backend.api.models import FeedbackDoneRequest, FeedbackRequest
from backend.data import feedback
from backend.i18n import normalize, t

router = APIRouter()


def _fail(exc: feedback.FeedbackError, lang: str) -> HTTPException:
    status = 404 if exc.code == "not_found" else 422
    return HTTPException(status, t(f"err.feedback.{exc.code}", lang))


@router.post("/api/feedback")
def api_send_feedback(body: FeedbackRequest, request: Request,
                      lang: str | None = None) -> dict:
    L = normalize(lang)
    user = require_user(request, L)
    try:
        return {"id": feedback.submit(user, body.text, body.location)}
    except feedback.FeedbackError as exc:
        raise _fail(exc, L) from None


@router.get("/api/feedback/mine")
def api_my_feedback(request: Request, lang: str | None = None) -> dict:
    user = require_user(request, normalize(lang))
    return {"feedback": feedback.list_of(user["id"])}


@router.get("/api/admin/feedback")
def api_list_feedback(request: Request, lang: str | None = None) -> dict:
    require_admin(request, normalize(lang))
    return {"feedback": feedback.list_all()}


@router.put("/api/admin/feedback/{feedback_id}")
def api_set_feedback_done(feedback_id: int, body: FeedbackDoneRequest,
                          request: Request, lang: str | None = None) -> dict:
    L = normalize(lang)
    user = require_admin(request, L)
    try:
        return {"feedback": feedback.set_done(feedback_id, body.done, user)}
    except feedback.FeedbackError as exc:
        raise _fail(exc, L) from None


@router.delete("/api/admin/feedback/{feedback_id}")
def api_delete_feedback(feedback_id: int, request: Request,
                        lang: str | None = None) -> dict:
    L = normalize(lang)
    require_admin(request, L)
    try:
        feedback.delete(feedback_id)
    except feedback.FeedbackError as exc:
        raise _fail(exc, L) from None
    return {"ok": True}
