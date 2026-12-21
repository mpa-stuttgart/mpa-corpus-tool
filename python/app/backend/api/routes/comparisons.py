"""Routes: /api/comparisons/* — history of the direct comparison.

Thin controller over backend.services.comparison_history, built like the chat
history it mirrors: every endpoint requires a person who may compare in the
group they read in (require_comparer, 2026-12-14: the global admin, the
group's admins, its members once the admins opened it to them; 401 signed out,
403 otherwise), and the frontend persists a comparison as it runs rather than
in one closing write — create on the shared start (POST /api/comparisons),
append each column's turns as they finish (POST .../columns/{cid}/nodes), and
keep the column set in step with the view (POST/DELETE .../columns/{cid}).

A column's transcript is cleared, not rewritten, when its panel resets or its
model/data state changes: mixing two setups under one column would make the
stored comparison say something that never ran.
"""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request

from backend.api.deps import require_comparer
from backend.api.models import (ComparisonColumnIn, ComparisonCreateRequest,
                                ComparisonNodesRequest)
from backend.i18n import normalize, t
from backend.services import comparison_history

router = APIRouter()


@router.get("/api/comparisons")
def api_list_comparisons(request: Request, q: str | None = Query(default=None),
                         limit: int = Query(default=100, ge=1, le=500),
                         offset: int = Query(default=0, ge=0)):
    """The user's comparisons, newest first; optional substring search over title
    and turn content (?q=)."""
    user = require_comparer(request)
    return {"comparisons": comparison_history.list_comparisons(
        user["id"], query=q, limit=limit, offset=offset)}


@router.post("/api/comparisons")
def api_create_comparison(body: ComparisonCreateRequest, request: Request,
                          background: BackgroundTasks):
    """Open a comparison and return it immediately (placeholder title = truncated
    prompt), so its `/compare/:id` URL is live the instant the run starts. The
    LLM-generated title follows in a background task, off the response path."""
    user = require_comparer(request)
    lang = normalize(body.lang)
    comparison = comparison_history.create_comparison(
        user["id"], body.prompt, lang=lang, filters=body.filters,
        columns=[c.model_dump() for c in body.columns])
    background.add_task(comparison_history.refine_title, user["id"],
                        comparison["id"], body.prompt, lang)
    return {"comparison": comparison}


@router.get("/api/comparisons/{comparison_id}")
def api_get_comparison(comparison_id: str, request: Request):
    """A stored comparison with its columns and each column's transcript — what
    the view rebuilds itself from."""
    user = require_comparer(request)
    try:
        return comparison_history.get_comparison(user["id"], comparison_id)
    except KeyError:
        raise HTTPException(404, t("err.comparison.unknown"))


@router.post("/api/comparisons/{comparison_id}/columns")
def api_save_column(comparison_id: str, body: ComparisonColumnIn, request: Request):
    """Add a column, or update the axes of one (model, data state, position)."""
    user = require_comparer(request)
    try:
        updated_at = comparison_history.save_column(
            user["id"], comparison_id, body.model_dump())
    except KeyError:
        raise HTTPException(404, t("err.comparison.unknown"))
    return {"ok": True, "updated_at": updated_at}


@router.delete("/api/comparisons/{comparison_id}/columns/{column_id}")
def api_delete_column(comparison_id: str, column_id: str, request: Request):
    """Remove a column and its transcript (the panel's X)."""
    user = require_comparer(request)
    try:
        updated_at = comparison_history.delete_column(
            user["id"], comparison_id, column_id)
    except KeyError:
        raise HTTPException(404, t("err.comparison.unknown"))
    return {"ok": True, "updated_at": updated_at}


@router.delete("/api/comparisons/{comparison_id}/columns/{column_id}/nodes")
def api_clear_column(comparison_id: str, column_id: str, request: Request):
    """Drop a column's transcript, keeping the column: the panel's reset, and the
    forced reset when its model or data state changes."""
    user = require_comparer(request)
    try:
        updated_at = comparison_history.clear_column(
            user["id"], comparison_id, column_id)
    except KeyError:
        raise HTTPException(404, t("err.comparison.unknown"))
    return {"ok": True, "updated_at": updated_at}


@router.post("/api/comparisons/{comparison_id}/columns/{column_id}/nodes")
def api_add_nodes(comparison_id: str, column_id: str,
                  body: ComparisonNodesRequest, request: Request):
    """Append a turn's new message nodes to one column (incremental)."""
    user = require_comparer(request)
    try:
        updated_at = comparison_history.add_nodes(
            user["id"], comparison_id, column_id,
            [n.model_dump() for n in body.nodes])
    except KeyError:
        raise HTTPException(404, t("err.comparison.column_unknown"))
    return {"ok": True, "updated_at": updated_at}


@router.delete("/api/comparisons/{comparison_id}")
def api_delete_comparison(comparison_id: str, request: Request):
    user = require_comparer(request)
    try:
        comparison_history.delete_comparison(user["id"], comparison_id)
    except KeyError:
        raise HTTPException(404, t("err.comparison.unknown"))
    return {"ok": True}
