"""The login gate: every `/api` request is somebody's, or it is refused.

Until 2026-10-14 reading the corpus was open — a reader who had not signed in
was still a reader. With groups that stopped making sense: who may see a
project is a property of a PERSON, and a corpus that answers anybody answers
the person who may see the least with everything. So the gate stands in front
of the whole API, one place, and refuses what is not explicitly open — a route
that forgets to ask is closed, not open.

For every request it lets through it says who is asking (`access.Viewer`,
a context variable), so every query the route makes inside it reads as that
person (`access.visible_of`, `shared.holdings_sql`) without each route having
to pass a user down.

Open without a session:

* the probe (`/api/health`) and the sign-in itself (`/api/auth/*`);
* static assets: a plugin's browser module and its files;
* the import door, which takes its own token (`deps.check_import_or_admin`);
* any request presenting a plugin's secret: a plugin analyses every file and
  reads as nobody in particular (`Viewer.unrestricted`).

A websocket (the directory agent's `/api/connect`) authenticates itself and is
not an HTTP request; the gate leaves it alone.

One installation has no sign-in at all (`auth.NO_AUTH`, MPA_AUTH_NONE): a
single-box appliance, where every request reads as that box's one account and
nothing is refused. Off by default; with it off this file behaves exactly as
it did (`test_everything_needs_a_sign_in.py` walks every route).
"""
from __future__ import annotations

import json
import re
from http.cookies import SimpleCookie

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers

from backend.data import access
from backend.i18n import normalize, t

#: Paths open without a session (matched against the whole path).
OPEN_PATHS = re.compile(
    r"^/api/(?:health"
    r"|auth/.*"
    r"|plugins/[^/]+/(?:ui\.js|ui\.css|ui/.*)"
    r"|import/.*)$")

#: Where the gate keeps the user it resolved, for `deps.optional_user`.
STATE_KEY = "access_user"


def is_open(path: str) -> bool:
    return bool(OPEN_PATHS.match(path))


def _cookie(headers: Headers, name: str) -> str | None:
    raw = headers.get("cookie")
    if not raw:
        return None
    jar = SimpleCookie()
    try:
        jar.load(raw)
    except Exception:   # noqa: BLE001 -- a malformed header is no session
        return None
    morsel = jar.get(name)
    return morsel.value if morsel is not None else None


def _lang(scope) -> str:
    query = (scope.get("query_string") or b"").decode("latin-1")
    match = re.search(r"(?:^|&)lang=([^&]+)", query)
    return normalize(match.group(1) if match else None)


class LoginGate:
    """Pure ASGI, so a streamed answer (an agent turn) runs inside the context
    the gate set, to its last event."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return
        from backend.services import auth
        from backend.services.corpus import plugins as plugin_host

        headers = Headers(scope=scope)
        user = None
        if plugin_host.plugin_for_secret(headers.get("x-plugin-secret")):
            viewer = access.Viewer(None, unrestricted=True)
        else:
            token = _cookie(headers, auth.COOKIE_NAME)
            # An installation without a sign-in has no cookie to wait for
            # (`auth.NO_AUTH`): ask anyway, and the one account answers. Read
            # per request, not bound at import, so a test can set it.
            if token or auth.NO_AUTH:
                user = await run_in_threadpool(auth.user_for_token, token)
            if user is None and not is_open(scope["path"]):
                body = json.dumps({"detail": t("err.auth.required",
                                               _lang(scope))}).encode("utf-8")
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"content-length",
                                         str(len(body)).encode())]})
                await send({"type": "http.response.body", "body": body})
                return
            viewer = access.Viewer(user)
        scope.setdefault("state", {})[STATE_KEY] = user
        token = access.view_as(viewer)
        try:
            await self.app(scope, receive, send)
        finally:
            access.reset(token)


__all__ = ["LoginGate", "OPEN_PATHS", "STATE_KEY", "is_open"]
