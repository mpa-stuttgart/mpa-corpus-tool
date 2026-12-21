"""Route: POST /api/agent — agentic research (tool calling, followup flow)."""
from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, Request

from backend.api.deps import (_llm_http_error, _sse_response, optional_user,
                              require_comparer, require_user)
from backend.api.models import AgentRequest
from backend.data.query_log import log_query
from backend.i18n import normalize, t
from backend.services import chat_history, comparison_history

router = APIRouter()


def _refuse_external(model: str | None, lang: str) -> None:
    """Nothing leaves the house (2026-10-14): a model that would carry the
    question out of it — an Ollama cloud model, `llm.is_external` — is no
    model a turn may run on, whoever names it. The catalog never offers
    one; this is the same rule where a request could name one anyway."""
    from backend.services.llm import is_external

    if is_external(model):
        raise HTTPException(400, t("err.model.external", lang, model=model))


@router.post("/api/agent")
def api_agent(req: AgentRequest, request: Request):
    """Agentic research (multi-step, tool calling), fully local, on the LangGraph
    engine (backend.services.agentgraph — DB checkpoints, working memory,
    subagents). session_id == thread_id. Can pause with status 'followup' — then
    continue with session_id + answer. The language is fixed when the research
    starts; continuations keep the session's language.

    resume_chat_id (signed-in) rebuilds a fresh thread from a persisted chat when
    the original checkpoint is gone, then applies `answer` as the next turn — so a
    chat loaded from the history can be continued with context.
    resume_comparison_id + resume_column_id do the same for one column of a stored
    comparison: its transcript has the chat's node shape, so a reopened column is
    continued through the very same rebuild."""
    from backend.services import agentgraph as ag

    lang = normalize(req.lang)
    _refuse_external(req.model, lang)
    # The composer's switch (2026-11-29): the lead may delegate.
    subagents = bool(req.subagents)
    # Signed in is somebody: the turn carries the name for what it does — a
    # requested analysis is kept beside the rows it computed, with who asked
    # (`demand.open_request`), and a chat sees the files put into it by that
    # person. Carrying a name arms nothing.
    turn_user = optional_user(request) if request is not None else None
    # How the data state is read (a comparison column limited to some
    # analysis levels). Only where a thread starts: a live thread keeps the
    # reading it was opened with, as it keeps its run.
    as_if = req.as_if.model_dump(exclude_none=True) if req.as_if else None
    # Reading as if, continuing a stored column and a column of one are the
    # comparison's own (2026-12-14): whoever may compare in the group one
    # reads in.
    if request is not None and (as_if or _comparison(req)):
        require_comparer(request, lang)

    resume_stored = req.resume_chat_id or (req.resume_comparison_id
                                           and req.resume_column_id)
    if resume_stored and not req.session_id:
        return _resume_stored(ag, req, request, lang, as_if, subagents)
    if req.session_id:  # continuation of a live thread (session_id == thread_id)
        return _continue_thread(ag, req, lang, turn_user, subagents)
    return _start_turn(ag, req, lang, as_if, turn_user, subagents)


def _comparison(req: AgentRequest) -> bool:
    """A column of the direct comparison: marked by the panel, or a stored
    column being continued. Only where a thread starts — a live thread keeps
    what it was opened as."""
    return bool(req.comparison or req.resume_comparison_id)


def _resume_stored(ag, req: AgentRequest, request: Request, lang: str,
                   as_if: dict | None, subagents: bool):
    """Continue a persisted chat (signed-in): rebuild a fresh thread from the
    stored transcript, then apply `answer`. From the result on, the new
    thread_id is live (subsequent turns come back through session_id). A
    stored COMPARISON column takes the same path: its transcript is the chat
    node shape without the branching, so it needs no rebuild of its own."""
    user = require_user(request, lang)
    try:
        chat = (chat_history.get_chat(user["id"], req.resume_chat_id)
                if req.resume_chat_id else
                comparison_history.column_transcript(
                    user["id"], req.resume_comparison_id, req.resume_column_id))
    except KeyError:
        raise HTTPException(404, t("err.chat.unknown" if req.resume_chat_id
                                   else "err.comparison.unknown", lang))
    if req.stream:
        return _sse_response(
            ag.resume_from_chat_events(chat, req.answer or "",
                                       model=req.model, think=req.think,
                                       references=req.references,
                                       run_id=req.run_id, as_if=as_if,
                                       user=user, subagents=subagents,
                                       comparison=_comparison(req)),
            lang=lang)
    try:
        return ag.resume_from_chat(chat, req.answer or "", model=req.model,
                                   think=req.think, references=req.references,
                                   run_id=req.run_id, as_if=as_if,
                                   user=user, subagents=subagents,
                                   comparison=_comparison(req))
    except Exception as exc:
        raise _llm_http_error(exc, lang)


def _continue_thread(ag, req: AgentRequest, lang: str, turn_user,
                     subagents: bool):
    """The next turn of a live thread (session_id == thread_id); an unknown
    thread is a clean 404."""
    if req.stream:
        try:  # eager KeyError (unknown thread) -> clean 404
            events = ag.resume_turn_events(req.session_id, req.answer or "",
                                           references=req.references,
                                           finalize=req.finalize,
                                           steer=req.steer,
                                           user=turn_user,
                                           subagents=subagents)
        except KeyError:
            raise HTTPException(404, t("err.agent.session_unknown", lang))
        return _sse_response(events, lang=lang)
    try:
        return ag.resume_turn(req.session_id, req.answer or "",
                              references=req.references, finalize=req.finalize,
                              steer=req.steer, user=turn_user, subagents=subagents)
    except KeyError:
        raise HTTPException(404, t("err.agent.session_unknown", lang))
    except Exception as exc:
        raise _llm_http_error(exc, lang)


def _start_turn(ag, req: AgentRequest, lang: str, as_if: dict | None,
                turn_user, subagents: bool):
    """A new research: the first turn of a fresh thread, logged once."""
    if not req.question.strip():
        raise HTTPException(400, t("err.question.empty", lang))
    question = req.question.strip()
    # A plain dict since 2026-08-29: what the filter bar narrows a research to
    # is keyed by FIELD ID, and which ids exist is the data state's answer.
    # `search._filter_sql` drops a key this state does not declare, which is
    # the reading a saved link needs anyway.
    filters = {k: v for k, v in (req.filters or {}).items()
               if v not in (None, "")} or None
    t0 = time.time()

    def log_result(result: dict | None) -> None:
        # Only the research start is logged — the question is what matters for
        # rating and benchmark; continuations are steering.
        if result is None:
            return
        log_query("agent", question, filters=filters,
                  hits=len(result.get("sources") or []),
                  empty=result.get("status") == "done" and not result.get("sources"),
                  hint=f"status={result.get('status')}", duration_s=time.time() - t0)

    if req.stream:
        return _sse_response(
            ag.run_turn_events(question, model=req.model, filters=filters,
                               think=req.think, lang=lang, references=req.references,
                               run_id=req.run_id, as_if=as_if,
                               user=turn_user, subagents=subagents,
                               comparison=_comparison(req)),
            log_fn=log_result, lang=lang)
    try:
        result = ag.run_turn(question, model=req.model, filters=filters,
                             think=req.think, lang=lang, references=req.references,
                             run_id=req.run_id, as_if=as_if,
                             user=turn_user, subagents=subagents,
                             comparison=_comparison(req))
    except Exception as exc:
        raise _llm_http_error(exc, lang)
    log_result(result)
    return result
