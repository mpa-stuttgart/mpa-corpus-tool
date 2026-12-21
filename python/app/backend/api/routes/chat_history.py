"""Routes: /api/chats/* — the agent chat history (signed-in only).

Thin controller over backend.services.chat_history. Every endpoint requires a
valid session cookie (require_user -> 401 otherwise); sign-in stays optional for
the rest of the tool. The frontend persists a research thread here as it runs:
create on the first turn (POST /api/chats), append the new message nodes per turn
(POST /api/chats/{id}/nodes, incremental), and flip a pointer on a version switch
(POST /api/chats/{id}/active). A chat is a tree of nodes (edit/retry versions are
sibling branches); stored per node are the user prompts and the agent answer text
— not the reasoning or the live step tree.
"""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request

from backend.api.deps import require_user
from backend.api.models import ChatActiveRequest, ChatCreateRequest, ChatNodesRequest
from backend.data import access
from backend.i18n import normalize, t
from backend.services import chat_history

router = APIRouter()


def _group() -> int | None:
    """The group the asker reads in: a chat begins there, and the history
    lists that group's chats (2026-10-15)."""
    viewer = access.current()
    return viewer.group() if viewer is not None else None


@router.get("/api/chats")
def api_list_chats(request: Request, q: str | None = Query(default=None),
                   limit: int = Query(default=100, ge=1, le=500),
                   offset: int = Query(default=0, ge=0)):
    """The user's chats, newest first; optional substring search over title and
    message content (?q=)."""
    user = require_user(request)
    return {"chats": chat_history.list_chats(user["id"], query=q,
                                             limit=limit, offset=offset,
                                             group_id=_group())}


@router.post("/api/chats")
def api_create_chat(body: ChatCreateRequest, request: Request,
                    background: BackgroundTasks):
    """Open a chat and return it immediately (placeholder title = truncated
    prompt), so its `/chat/:id` URL is live the instant the user submits. The
    LLM-generated title is filled in afterwards by a background task, off the
    response path."""
    user = require_user(request)
    lang = normalize(body.lang)
    chat = chat_history.create_chat(user["id"], body.prompt, lang=lang,
                                    model=body.model, filters=body.filters,
                                    fork_of=body.fork_of, run_id=body.run_id,
                                    group_id=_group())
    background.add_task(chat_history.refine_title, user["id"], chat["id"],
                        body.prompt, lang)
    return {"chat": chat}


@router.get("/api/chats/{chat_id}")
def api_get_chat(chat_id: str, request: Request):
    user = require_user(request)
    try:
        return chat_history.get_chat(user["id"], chat_id)
    except KeyError:
        raise HTTPException(404, t("err.chat.unknown"))


@router.post("/api/chats/{chat_id}/nodes")
def api_add_nodes(chat_id: str, body: ChatNodesRequest, request: Request):
    """Append a turn's new message nodes to the chat tree (incremental)."""
    user = require_user(request)
    try:
        updated_at = chat_history.add_nodes(
            user["id"], chat_id, [n.model_dump() for n in body.nodes])
    except KeyError:
        raise HTTPException(404, t("err.chat.unknown"))
    return {"ok": True, "updated_at": updated_at}


@router.post("/api/chats/{chat_id}/active")
def api_set_active(chat_id: str, body: ChatActiveRequest, request: Request):
    """Switch the active branch at a version point (the `< 1/2 >` switcher)."""
    user = require_user(request)
    try:
        updated_at = chat_history.set_active(
            user["id"], chat_id, body.parent_id, body.child_id)
    except KeyError:
        raise HTTPException(404, t("err.chat.unknown"))
    return {"ok": True, "updated_at": updated_at}


@router.delete("/api/chats/{chat_id}")
def api_delete_chat(chat_id: str, request: Request):
    user = require_user(request)
    try:
        chat_history.delete_chat(user["id"], chat_id)
    except KeyError:
        raise HTTPException(404, t("err.chat.unknown"))
    return {"ok": True}
