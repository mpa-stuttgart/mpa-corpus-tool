"""Shared building blocks of the route modules (controller layer).

Path display, LLM error translation, SSE delivery, import-token check and the
UTC timestamp — in one place, so the route files stay lean and do not duplicate
one another.
"""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.error

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

from backend.data.store.config import IMPORT_TOKEN
from backend.i18n import DEFAULT as DEFAULT_LANG, t
from backend.services import auth

_log = logging.getLogger("backend.api")


def optional_user(request: Request) -> dict | None:
    """Who is asking, if anybody — and no refusal either way.

    The login gate (`backend.api.gate`) has already resolved the session for
    every `/api` request and keeps the answer on the request; a route called
    outside the app (a test calling the function) looks the cookie up."""
    from backend.api.gate import STATE_KEY

    scope = getattr(request, "scope", None)
    held = (scope.get("state") or {}) if isinstance(scope, dict) else {}
    if STATE_KEY in held:
        return held[STATE_KEY]
    cookies = getattr(request, "cookies", None) or {}
    return auth.user_for_token(cookies.get(auth.COOKIE_NAME))


def require_user(request: Request, lang: str = DEFAULT_LANG) -> dict:
    """Resolve the session to a user or raise 401.

    Since 2026-10-14 the gate in front of the API already refuses a request
    without a session to everything but the probe, the sign-in and static
    assets, so this is the guard for a route that needs the PERSON itself:
    their chats, their comparisons, the files they put into a chat. Which
    projects they may read is not decided here but by the gate's viewer
    (`backend.data.access`); what they may change by `require_project`. The
    machine that derives the corpus is not the corpus — pipelines, runs,
    step results and traces are admin (`require_admin`)."""
    user = optional_user(request)
    if user is None:
        raise HTTPException(401, t("err.auth.required", lang))
    return user


def require_admin(request: Request, lang: str = DEFAULT_LANG) -> dict:
    """Resolve the session cookie to an ADMIN user or raise (401 signed-out,
    403 signed-in but not admin) — the guard for the document-management admin
    surface (documents, analysis settings, user management). The first account
    is admin by bootstrap (backend.services.auth.register)."""
    user = require_user(request, lang)
    if not user.get("isAdmin"):
        raise HTTPException(403, t("err.admin.required", lang))
    return user

def require_comparer(request: Request, lang: str = DEFAULT_LANG) -> dict:
    """The guard of the direct comparison (2026-12-14): the global admin, the
    admins of the group one reads in, and its members once its admins opened
    the comparison to them (`access.may_compare`) — else 403."""
    user = require_user(request, lang)
    from backend.data import access, connect
    conn = connect()
    try:
        allowed = access.may_compare(conn, user)
    finally:
        conn.close()
    if not allowed:
        raise HTTPException(403, t("err.comparison.forbidden", lang))
    return user


def require_machine(request: Request, lang: str = DEFAULT_LANG, *,
                    pipeline_id: int | None = None,
                    run_id: int | None = None) -> dict:
    """The guard of the analysis machine (2026-10-15): pipelines, runs, the
    steps and what they made. A group's admins change their group's (each
    group analyses its holdings with pipelines of its own, its DOMAIN,
    `mpa_corpus.domains`); the global admin all of them. The pipeline or run
    named decides the group; naming neither, the group the asker reads in.
    Another group's pipeline does not exist for one (404); one's own group
    as a member is a refusal (403)."""
    user = require_user(request, lang)
    if user.get("isAdmin"):
        return user
    from mpa_corpus import domains, runs

    from backend.data import access, connect
    conn = connect()
    try:
        groups: set[int | None] = set()
        if pipeline_id is not None:
            if conn.execute("SELECT 1 FROM pipelines WHERE id = ?",
                            (int(pipeline_id),)).fetchone() is None:
                raise HTTPException(404, t("err.pipeline.unknown", lang))
            groups.add(access.group_of_domain(
                conn, domains.of_pipeline(conn, pipeline_id)))
        if run_id is not None:
            run = runs.get_run(conn, run_id)
            if run is None:
                raise HTTPException(404, t("err.run.unknown", lang))
            groups.add(access.group_of_domain(
                conn, domains.of_pipeline(conn, run["pipeline_id"])))
        if not groups:
            viewer = access.current()
            groups.add(viewer.group() if viewer is not None
                       else access.current_group(conn, user))
        for group in groups:
            role = access.group_role(conn, user, group) \
                if group is not None else None
            if role is None:
                raise HTTPException(404, t("err.pipeline.unknown", lang))
            if role != access.ADMIN:
                raise HTTPException(403, t("err.admin.required", lang))
    finally:
        conn.close()
    return user


# Display path of the original documents (feedback from the department
# 2026-07-10): relpath within the report holdings, optionally with the prefix
# of the actual storage location (network drive), e.g.
# MPA_PFAD_PREFIX="\\\\mpa-server\\WPS\\Berichte\\" — set the prefix including
# the trailing separator, it is only prepended.
PATH_PREFIX = os.environ.get("MPA_PFAD_PREFIX", "")


def _path(relpath: str | None) -> str | None:
    if not relpath:
        return None
    return PATH_PREFIX + relpath if PATH_PREFIX else relpath


def _llm_http_error(exc: Exception, lang: str = DEFAULT_LANG) -> HTTPException:
    """Translate LLM errors into meaningful HTTP errors — the UI shows detail
    in the error banner, a bare 500 helps no one. The message is localized to
    the request language (the RuntimeError from llm.py is already localized)."""
    if isinstance(exc, RuntimeError):
        return HTTPException(503, str(exc))
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (502, 503, 504):
            # The LLM client already sat out the cold start for minutes — if
            # the error reaches here, something is genuinely stuck.
            return HTTPException(503, t("err.llm.stuck", lang))
        return HTTPException(502, t("err.llm.http", lang, code=exc.code,
                                    reason=exc.reason))
    if isinstance(exc, urllib.error.URLError):
        return HTTPException(502, t("err.llm.unreachable", lang, reason=exc.reason))
    if isinstance(exc, TimeoutError):
        return HTTPException(504, t("err.llm.timeout", lang))
    raise exc


class _SSEResponse(StreamingResponse):
    """A StreamingResponse that says when its client has gone.

    Starlette notices the disconnect (`listen_for_disconnect`) and cancels the
    task that streams — but a sync generator waiting in the threadpool for its
    next event is not closed by that, and stays suspended until garbage
    collection. For an agent turn that meant the research (a whole swarm of
    subagents) ran on to its end for nobody. The hook lets the stream's own
    runs go (`swarm_control.let_go`) the moment the client leaves."""

    def __init__(self, content, on_disconnect=None, **kwargs):
        super().__init__(content, **kwargs)
        self._on_disconnect = on_disconnect

    async def listen_for_disconnect(self, receive) -> None:
        await super().listen_for_disconnect(receive)
        # Returning at all means the client left before the stream ended:
        # a stream that ends first cancels this listener instead.
        if self._on_disconnect is not None:
            try:
                self._on_disconnect()
            except Exception:   # noqa: BLE001 -- a hook must not break the response
                _log.warning("the disconnect hook of a stream failed",
                             exc_info=True)


def _sse_response(events, log_fn=None, lang: str = DEFAULT_LANG) -> StreamingResponse:
    """Deliver an event generator as Server-Sent Events (pattern: data: JSON
    lines, terminated with data: [DONE]). The client reads via fetch +
    ReadableStream (EventSource cannot POST). Errors mid-stream can no longer
    change an HTTP status — they arrive as an error event with the same detail
    text as in the non-stream path (localized to lang).

    An agent turn names the graph run it drives in its `session` event
    (`run`, taken out before the event goes on the wire). When the client
    leaves early, exactly those runs are let go — never another run of the
    same thread, which a continuation may already have started."""
    runs: list[str] = []

    def gen():
        result = None
        try:
            for ev in events:
                if ev.get("type") == "result":
                    result = ev
                if ev.get("type") == "session" and ev.get("run"):
                    ev = dict(ev)
                    runs.append(str(ev.pop("run")))
                yield "data: " + json.dumps(ev, ensure_ascii=False) + "\n\n"
        except Exception as exc:
            # The status code is gone once streaming has begun — but the server
            # log must not be: without this line a failing run leaves no trace
            # on the backend at all (the client gets the event, nobody else).
            _log.exception("SSE stream failed mid-run")
            try:
                detail = _llm_http_error(exc, lang).detail
            except HTTPException as he:
                detail = he.detail
            except Exception:
                detail = t("err.internal", lang, error=exc)
            yield ("data: " + json.dumps({"type": "error", "detail": detail},
                                         ensure_ascii=False) + "\n\n")
        else:
            if log_fn is not None:
                log_fn(result)
        yield "data: [DONE]\n\n"

    def let_go() -> None:
        if not runs:
            return
        from backend.services.agentgraph import swarm_control
        for token in runs:
            swarm_control.let_go(token, "disconnected")

    return _SSEResponse(gen(), on_disconnect=let_go,
                        media_type="text/event-stream",
                        headers={"Cache-Control": "no-cache",
                                 "X-Accel-Buffering": "no"})


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _check_import_token(token: str | None, lang: str = DEFAULT_LANG) -> None:
    if not IMPORT_TOKEN:
        raise HTTPException(503, t("err.import.disabled", lang))
    if token != IMPORT_TOKEN:
        raise HTTPException(401, t("err.import.token", lang))


def check_import_or_admin(request: Request, token: str | None,
                          lang: str = DEFAULT_LANG) -> None:
    """Allow the mutating import endpoints for EITHER a valid import token (the
    headless mass-import script, X-Import-Token) OR a signed-in admin (the
    admin Documents page uploads via the session cookie). So the same endpoints
    serve both the bootstrap script and the UI."""
    user = auth.user_for_token(request.cookies.get(auth.COOKIE_NAME))
    if user is not None and user.get("isAdmin"):
        return
    _check_import_token(token, lang)


def _plugin_asks(request) -> bool:
    from backend.services.corpus import plugins as plugin_host

    return request is not None and bool(plugin_host.plugin_for_secret(
        (getattr(request, "headers", None) or {}).get("X-Plugin-Secret")))


def readable_or_404(conn, file_id: int, request: Request | None,
                    lang: str = DEFAULT_LANG) -> None:
    """The asker may read the file — a holding of a project they see, or a
    file they put into a chat — else 404, as if it did not exist
    (`uploads.readable`). A plugin presenting its secret reads it: it is the
    one analysing it."""
    from backend.services.corpus import uploads

    if _plugin_asks(request):
        return
    user = optional_user(request) if hasattr(request, "cookies") else None
    if not uploads.readable(conn, int(file_id), user):
        raise HTTPException(404, t("err.doc.unknown", lang))


def item_readable_or_404(conn, item_type: str, item_id: int,
                         request: Request | None,
                         lang: str = DEFAULT_LANG) -> None:
    """`readable_or_404` for the file an item belongs to."""
    from backend.services.corpus import uploads

    if _plugin_asks(request):
        return
    user = optional_user(request) if hasattr(request, "cookies") else None
    if not uploads.item_readable(conn, item_type, int(item_id), user):
        raise HTTPException(404, t("err.doc.unknown", lang))


def require_project(conn, request: Request, project_id: int, needed: str,
                    lang: str = DEFAULT_LANG) -> dict:
    """The asker may do `needed` ('read' | 'write' | 'manage') to the project,
    or the request ends: 401 signed out, 404 when they may not even see it
    (a project one may not read does not exist for one), 403 when they see it
    and may not change it. Returns the user. `access.project_level` says who
    may do what."""
    from backend.data import access

    user = require_user(request, lang)
    level = access.project_level(conn, user, int(project_id))
    if level is None:
        raise HTTPException(404, t("err.project.unknown", lang))
    if not access.allows(level, needed):
        raise HTTPException(403, t("err.project.forbidden", lang))
    return user
