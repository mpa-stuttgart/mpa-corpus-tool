"""Routes: what a group uses (2026-12-16, `backend.data.usage`).

* `GET /api/groups/{id}/usage?from=&to=` — one group's storage, model tokens
  and pipeline time, for who manages the group (its admins, the global
  admin); a group one is not in is 404 like every group door.
* `GET /api/admin/usage?from=&to=` — every group side by side, the chat
  uploads as a row of their own and what belongs to no group: the global
  admin's.
* `POST …/usage/recount` — take a storage snapshot now, in the background.

`from` and `to` are a date (`2026-12-01`, midnight UTC) or a point in time
(ISO 8601); without them the last seven days. Nothing here scans the corpus:
the figures are the usage tables (`backend.data.usage.report`).
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request

from backend.api.deps import require_admin, require_user
from backend.api.routes.groups import _group_or_404, _may_manage
from backend.data import connect
from backend.data.usage import flush, record, report, storage
from backend.i18n import normalize, t

router = APIRouter()

#: The period without `from`: the last week.
DEFAULT_DAYS = 7


def _instant(raw: str, lang: str) -> float:
    try:
        when = datetime.fromisoformat(raw.strip())
    except ValueError:
        raise HTTPException(400, t("err.usage.bad_period", lang)) from None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.timestamp()


def period(start: str | None, end: str | None, lang: str) -> tuple[float, float]:
    """`[from, to)` in epoch seconds, at most the retention long."""
    stop = _instant(end, lang) if end else time.time()
    begin = (_instant(start, lang) if start
             else stop - DEFAULT_DAYS * 86400)
    if begin >= stop:
        raise HTTPException(400, t("err.usage.bad_period", lang))
    return max(begin, stop - record.RETENTION_DAYS * 86400), stop


@router.get("/api/groups/{group_id}/usage")
def api_group_usage(group_id: int, request: Request, lang: str | None = None,
                    start: str | None = Query(None, alias="from"),
                    end: str | None = Query(None, alias="to")) -> dict:
    """What a group used in the period — for who manages it."""
    lang = normalize(lang)
    user = require_user(request, lang)
    begin, stop = period(start, end, lang)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
        flush.flush()
        return report.group_report(conn, int(group_id), begin, stop)
    finally:
        conn.close()


@router.post("/api/groups/{group_id}/usage/recount")
def api_group_usage_recount(group_id: int, request: Request,
                            lang: str | None = None) -> dict:
    """Count what the groups hold again, now (the snapshot is everybody's:
    one count serves every group)."""
    lang = normalize(lang)
    user = require_user(request, lang)
    conn = connect()
    try:
        _group_or_404(conn, group_id, lang)
        _may_manage(conn, user, group_id, lang)
    finally:
        conn.close()
    return {"started": storage.recount_in_background(), **storage.state()}


@router.get("/api/admin/usage")
def api_installation_usage(request: Request, lang: str | None = None,
                           start: str | None = Query(None, alias="from"),
                           end: str | None = Query(None, alias="to")) -> dict:
    """Every group side by side — the global admin's."""
    lang = normalize(lang)
    require_admin(request, lang)
    begin, stop = period(start, end, lang)
    conn = connect()
    try:
        flush.flush()
        return report.installation_report(conn, begin, stop)
    finally:
        conn.close()


@router.post("/api/admin/usage/recount")
def api_installation_usage_recount(request: Request,
                                   lang: str | None = None) -> dict:
    lang = normalize(lang)
    require_admin(request, lang)
    return {"started": storage.recount_in_background(), **storage.state()}
