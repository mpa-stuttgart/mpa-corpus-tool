"""Routes: /api/admin/methods — the analysis methods side by side.

One read, admin-only like the rest of the comparison tool: per run, whether its
vectors are really through and what the run is made of (see
backend.data.methods). Synchronous on purpose: counting every run's scope is a
pass over the corpus per step and belongs in the threadpool, never on the loop
the health probe answers on.
"""
from __future__ import annotations

from fastapi import APIRouter, Request

from backend.api.deps import require_admin
from backend.data import connect, methods

router = APIRouter()


@router.get("/api/admin/methods")
def api_methods(request: Request, fresh: bool = False) -> dict:
    require_admin(request)
    return methods.overview(connect, fresh=fresh)
