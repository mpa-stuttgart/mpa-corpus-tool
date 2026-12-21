"""Routes: /api/auth/* — session-based sign-in and account management.

Thin controller over backend.services.auth. On login/register a random session
token is issued and set as an HttpOnly cookie; the client sends it back
automatically (fetch credentials: 'include'). Since 2026-10-14 every other
`/api` route needs the session (`backend.api.gate`); these are the open door to
it. `me` says who is signed in and which groups they belong to.

The error DETAIL carries the machine code (auth.AuthError.code); the frontend
maps the HTTP status to a localized message (see js/app/src/stores/auth.ts), the
same split mdeo-cloud uses.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from backend.api.models import (LoginRequest, PasswordChangeRequest,
                                RegisterRequest)
from backend.i18n import normalize, t
from backend.services import auth

router = APIRouter()

# AuthError.code -> HTTP status. Everything else is a 500 (unexpected).
_STATUS = {
    "taken": 409,
    "bad_username": 400,
    "weak_password": 400,
    "wrong_password": 400,
    "invalid_credentials": 401,
    "registration_disabled": 403,
    # No server of the directory answered: the sign-in may work in a minute.
    "directory_unavailable": 503,
    # A directory account's password is the directory's to change.
    "directory_account": 409,
}


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=auth.COOKIE_NAME,
        value=token,
        max_age=auth.SESSION_TTL_S,
        httponly=True,          # not readable from JS — mitigates XSS token theft
        samesite="lax",         # sent on top-level navigations, blocks CSRF cross-site POSTs
        secure=auth.COOKIE_SECURE,  # HTTPS-only in the deploy (MPA_AUTH_COOKIE_SECURE=1)
        path=auth.COOKIE_PATH,  # MPA_BASE_PATH: the page's own path, "/" at the root
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=auth.COOKIE_NAME, path=auth.COOKIE_PATH)


def _current_user(request: Request) -> dict:
    user = auth.user_for_token(request.cookies.get(auth.COOKIE_NAME))
    if user is None:
        raise HTTPException(401, "not_authenticated")
    return user


def _with_groups(user: dict) -> dict:
    """The user with the groups they belong to and their role in each — what
    the account dialog lists — and the group they read in with the groups
    they may switch to (`contexts`, 2026-10-15), which decides the rail's
    group-admin section and the switcher, and whether they may compare there
    (`canCompare`)."""
    from backend.data import access, connect

    conn = connect()
    try:
        groups = access.memberships(conn, user["id"])
        contexts = access.contexts(conn, user)
        current = access.current_group(conn, user)
        # Whether the rail offers the direct comparison (2026-12-14).
        compare = access.may_compare(conn, user)
    finally:
        conn.close()
    return {**user, "groups": groups, "contexts": contexts, "group": current,
            "canCompare": compare}


@router.get("/api/auth/registration")
def api_registration():
    """Whether the sign-in card offers to register: only where self-service
    is switched on (MPA_AUTH_ALLOW_REGISTRATION=1), or on an instance with no
    account yet, whose first account becomes its admin."""
    return {"open": auth.registration_open()}


@router.get("/api/auth/methods")
def api_methods():
    """The ways in the sign-in card offers (2026-11-06): a local account, a
    directory account — and what the card calls it — and registering."""
    return auth.methods()


@router.post("/api/auth/register")
def api_register(body: RegisterRequest, response: Response):
    try:
        user, token = auth.register(body.username, body.password)
    except auth.AuthError as exc:
        raise HTTPException(_STATUS.get(exc.code, 400), exc.code)
    _set_session_cookie(response, token)
    return {"user": _with_groups(user)}


@router.post("/api/auth/login")
def api_login(body: LoginRequest, response: Response):
    try:
        user, token = auth.login(body.username, body.password, body.method)
    except auth.AuthError as exc:
        raise HTTPException(_STATUS.get(exc.code, 401), exc.code)
    _set_session_cookie(response, token)
    return {"user": _with_groups(user)}


@router.post("/api/auth/logout")
def api_logout(request: Request, response: Response):
    auth.logout(request.cookies.get(auth.COOKIE_NAME))
    _clear_session_cookie(response)
    return {"ok": True}


@router.get("/api/auth/me")
def api_me(request: Request):
    return _with_groups(_current_user(request))


class GroupContextRequest(BaseModel):
    group_id: int


@router.put("/api/auth/group")
def api_set_group(body: GroupContextRequest, request: Request,
                  lang: str | None = None):
    """Read in another group from now on — one the person may enter
    (`access.contexts`). Answers with the user, as `me` does."""
    from backend.data import access, connect

    user = _current_user(request)
    conn = connect()
    try:
        ok = access.set_current_group(conn, user, body.group_id)
    finally:
        conn.close()
    if not ok:
        raise HTTPException(403, t("err.group.not_enterable", normalize(lang)))
    return _with_groups(user)


@router.put("/api/auth/password")
def api_change_password(body: PasswordChangeRequest, request: Request,
                        response: Response):
    user = _current_user(request)
    try:
        auth.change_password(user["id"], body.currentPassword, body.newPassword)
    except auth.AuthError as exc:
        raise HTTPException(_STATUS.get(exc.code, 400), exc.code)
    # change_password revoked all sessions — re-issue one for this device so the
    # user stays signed in where they changed it.
    _, token = auth.login(user["username"], body.newPassword, auth.LOCAL)
    _set_session_cookie(response, token)
    return {"ok": True}
