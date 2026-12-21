"""Routes: /api/admin/users/* — user management (admin only).

Thin controller over backend.services.auth. Guarded by deps.require_admin (401
signed-out, 403 signed-in but not admin). Backs the admin user-management UI:
list accounts, show one with its groups, create one (2026-10-14: registration is off, the global admin
makes the accounts until an identity provider does), grant/revoke admin,
delete an account. Two safety rails live in
the service: the last admin cannot be demoted/deleted, and an admin cannot
delete their own account here (another admin does that).
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from backend.api.deps import require_admin
from backend.api.models import CreateUserRequest, SetAdminRequest
from backend.i18n import normalize, t
from backend.services import auth

router = APIRouter()

# AuthError.code -> (HTTP status, i18n key). Everything else is a 400.
_STATUS = {
    "user_not_found": (404, "err.user.not_found"),
    "last_admin": (409, "err.user.last_admin"),
    "cannot_delete_self": (409, "err.user.cannot_delete_self"),
    "taken": (409, "err.user.taken"),
    "bad_username": (400, "err.user.bad_username"),
    "weak_password": (400, "err.user.weak_password"),
    "local_disabled": (409, "err.user.local_disabled"),
    "not_a_person": (400, "err.user.not_a_person"),
}


def _fail(exc: auth.AuthError, lang: str) -> HTTPException:
    status, key = _STATUS.get(exc.code, (400, "err.internal"))
    return HTTPException(status, t(key, lang, error=exc.code))


@router.get("/api/admin/users")
def api_list_users(request: Request) -> dict:
    require_admin(request)
    return {"users": auth.list_users()}


@router.get("/api/admin/users/{user_id}")
def api_user_detail(user_id: str, request: Request, lang: str | None = None) -> dict:
    """One account for the detail panel: its groups, and what the directory
    sign-ins said about it (`auth.user_detail`)."""
    require_admin(request, normalize(lang))
    try:
        return {"user": auth.user_detail(user_id)}
    except auth.AuthError as exc:
        raise _fail(exc, normalize(lang))


@router.post("/api/admin/users")
def api_create_user(body: CreateUserRequest, request: Request,
                    lang: str | None = None) -> dict:
    """An account for somebody else, with a first password they change
    themselves. It belongs to no group yet."""
    require_admin(request, normalize(lang))
    try:
        user = auth.create_user(body.username, body.password, body.isAdmin)
    except auth.AuthError as exc:
        raise _fail(exc, normalize(lang))
    return {"user": user}


@router.put("/api/admin/users/{user_id}")
def api_set_admin(user_id: str, body: SetAdminRequest, request: Request,
                  lang: str | None = None) -> dict:
    require_admin(request, normalize(lang))
    try:
        user = auth.set_admin(user_id, body.isAdmin)
    except auth.AuthError as exc:
        raise _fail(exc, normalize(lang))
    return {"user": user}


@router.delete("/api/admin/users/{user_id}")
def api_delete_user(user_id: str, request: Request,
                    lang: str | None = None) -> dict:
    admin = require_admin(request, normalize(lang))
    try:
        auth.delete_user(user_id, acting_user_id=admin["id"])
    except auth.AuthError as exc:
        raise _fail(exc, normalize(lang))
    return {"ok": True}
