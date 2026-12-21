"""Routes: /api/admin/analysis-* — the live state of the worker, and the one
switch that is not a property of a pipeline.

What used to be here was an analysis SETTINGS surface: which models, the OCR
language, a pause toggle per kind of work, and buttons that re-analysed a
hard-coded set of node kinds. Every one of those is a property of a NODE of a
pipeline and is edited where the pipeline is — the OCR language on the node
that recognises, the models on the nodes that spend them, re-analysis as
`recompute` on a step or on a pipeline. A second place to set them was a second
answer to the same question, and it went stale the day a pipeline grew a node
it did not know.

What is left is `models_paused`: hold every step that spends a MODEL, so the
GPU goes to the live chat while the rest of the analysis carries on. It is a
property of no single pipeline — it is about the machine — and it is expressed
as a property of the KIND (`NodeType.model_param`), not as a list of names.

The running state comes from /api/admin/analysis-stream (SSE, throttled
server-side to one message per `STREAM_INTERVAL` and only on change): worker
state, pending work, how far the primary pipeline has got, and the per-node
progress of every pipeline, so the graph in the editor moves live from the
same source the header counts come from. /api/admin/analysis-status returns it once.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from backend.api.deps import require_admin, require_machine
from backend.api.models import AnalysisSettingsRequest
from backend.api.routes.pipelines import _payload
from backend.data import access, app_settings, connect, counts
from mpa_corpus import graph as pipelines
from backend.i18n import normalize, t
from mpa_corpus import scheduler as analysis_worker
from mpa_corpus import nodes as node_types

_log = logging.getLogger("backend.api")

router = APIRouter()



def _settings_payload(conn) -> dict:
    """The one operating switch that is not a property of a pipeline.

    Everything else that used to be here — which models, which OCR language,
    what to re-analyse — belongs to a NODE of a pipeline and is edited where
    the pipeline is. What is left is a brake across all of them: hold every
    step that spends a model, so the GPU goes to the live chat."""
    s = app_settings.get_settings(conn)
    return {"models_paused": s["models_paused"] == "1"}


def _totals(conn, pipeline: dict, progress: dict | None = None) -> dict:
    """How far a pipeline has got, over every step that has anything to
    complete.

    The general form of the four fixed stages this used to publish (metadata,
    graphics, page vectors, figure vectors), which were four node kinds named
    in this file. A pipeline whose work happens in a kind that list did not
    mention reported itself finished while it ran — and the day a plugin
    contributes a step, no list here could have known its name.

    `done` is capped per step: the denominators grow with the holdings, so a
    step can briefly report more done than total, and summing that overshoots
    100 %.

    Summed from `progress` when the caller has already drawn the pipeline
    (`_payload`, node id → numbers), else asked of the counter. A node not
    counted yet adds nothing until it is."""
    if progress is None:
        until = counts.deadline()
    done = total = 0
    for node in pipeline["nodes"]:
        # A kind nobody registered (its plugin down or refused at startup)
        # has no progress to report; it must not fail the whole status. The
        # scheduler skips such a node under `unknown_kind` — so does this.
        try:
            nt = node_types.get(node["kind"])
        except KeyError:
            continue
        if nt.completion == node_types.C_NONE:
            continue
        if progress is not None:
            p = progress.get(node["node_id"])
        else:
            try:
                p = counts.progress(conn, pipeline, node, True, until)
            except Exception:      # noqa: BLE001 -- its card says why
                p = None
        if not p or p.get("error"):
            continue
        done += min(int(p["done"]), int(p["total"]))
        total += int(p["total"])
    return {"done": done, "total": total}


@router.get("/api/admin/analysis-settings")
def api_get_analysis_settings(request: Request) -> dict:
    require_admin(request)
    conn = connect()
    try:
        return _settings_payload(conn)
    finally:
        conn.close()


@router.put("/api/admin/analysis-settings")
def api_put_analysis_settings(body: AnalysisSettingsRequest, request: Request,
                              lang: str | None = None) -> dict:
    require_admin(request, normalize(lang))
    updates: dict[str, str] = {}
    if body.models_paused is not None:
        updates["models_paused"] = "1" if body.models_paused else "0"
    conn = connect()
    try:
        for key, value in updates.items():
            try:
                app_settings.set_setting(key, value, conn)
            except KeyError:
                raise HTTPException(
                    400, t("err.setting.invalid", normalize(lang), key=key))
        return _settings_payload(conn)
    finally:
        conn.close()


def _status_payload(conn, pipeline: dict | None = None,
                    totals: dict | None = None) -> dict:
    """Worker state (busy, paused, what is installed here, last error) plus how
    far the PRIMARY pipeline has got."""
    pipeline = pipeline or pipelines.active_pipeline(
        conn, access.current_domain(conn))
    if totals is None:
        totals = _totals(conn, pipeline)
    settings = app_settings.get_settings(conn)
    st = analysis_worker.status()
    st["pipeline"] = {"id": pipeline["id"], "name": pipeline["name"],
                      "retrieval": pipeline["retrieval"]}
    st["paused"] = {"models": settings["models_paused"] == "1"}
    st["progress"] = totals
    st["pending"] = {
        "index": int(st.get("index", {}).get("pending") or 0),
        "analysis": max(0, totals["total"] - totals["done"]),
    }
    return st


@router.get("/api/admin/analysis-status")
def api_analysis_status(request: Request) -> dict:
    """One-off read of the same state /api/admin/analysis-stream keeps sending
    (initial fill and fallback without SSE)."""
    require_machine(request)
    conn = connect()
    try:
        return _status_payload(conn)
    finally:
        conn.close()


# --- Live status (SSE) --------------------------------------------------------
#
# One stream per client, throttled server-side to STREAM_INTERVAL, and the
# counting pass shared across ALL clients (process cache with _SNAPSHOT_TTL).
# Only what has changed is sent — plus a keepalive so proxies do not close the
# connection.

STREAM_INTERVAL = 3.0
_SNAPSHOT_TTL = 2.8
_KEEPALIVE_TICKS = 15

_snapshot_lock = threading.Lock()
#: Per domain (`mpa_corpus.domains`): a group sees its own pipelines.
_snapshot_cache: dict[int | None, tuple[float, dict]] = {}


def _snapshot(domain: int | None = None) -> dict:
    """The complete live state (worker + every pipeline with per-node progress),
    at most once per _SNAPSHOT_TTL for the whole process. The lock serializes
    the clients on purpose — ten open streams must not trigger ten counting
    passes over the index."""
    with _snapshot_lock:
        ts, data = _snapshot_cache.get(domain, (0.0, None))
        now = time.monotonic()
        if data is not None and now - ts < _SNAPSHOT_TTL:
            return data
        conn = connect()
        try:
            active = pipelines.active_pipeline(conn, domain)
            # No wait: the stream sends what the counter has and the next
            # tick what it has since; a stream is never what holds a page.
            until = counts.deadline(0.0)
            all_pipelines = [_payload(conn, p, active["id"], until)
                             for p in pipelines.list_pipelines(conn)
                             if p.get("domain") == domain]
            drawn = next((p for p in all_pipelines
                          if p["id"] == active["id"]), None)
            payload = {
                "status": _status_payload(
                    conn, active,
                    _totals(conn, active, drawn["progress"]) if drawn else None),
                "pipelines": all_pipelines,
                "active_id": active["id"],
            }
        finally:
            conn.close()
        _snapshot_cache[domain] = (now, payload)
        return payload


@router.get("/api/admin/analysis-stream")
async def api_analysis_stream(request: Request):
    """Live status as server-sent events: worker state, pending work and the
    per-node progress of EVERY pipeline in one message — the header of the
    documents page and the graph in the pipeline editor hang off the same
    stream. One event per change, at most one per `STREAM_INTERVAL`. The
    numbers are the counter's (`backend.data.counts`): the stream never waits
    for a count, it sends the next one when it is there."""
    require_machine(request)
    conn = connect()
    try:
        domain = access.current_domain(conn)
    finally:
        conn.close()

    async def gen():
        # The browser handles the reconnect; 3 s is enough for a backend restart
        # without hammering during an outage.
        yield "retry: 3000\n\n"
        last: str | None = None
        quiet = 0
        while not await request.is_disconnected():
            try:
                data = json.dumps(await run_in_threadpool(_snapshot, domain),
                                  ensure_ascii=False, sort_keys=True)
            except Exception as exc:   # noqa: BLE001
                # A hiccup in the DB must not end the stream — report it and
                # carry on, the next pass catches the state up.
                _log.warning("analysis stream: state not readable — %s", exc)
                data = None
            if data is not None and data != last:
                last, quiet = data, 0
                yield f"data: {data}\n\n"
            else:
                quiet += 1
                if quiet >= _KEEPALIVE_TICKS:
                    quiet = 0
                    yield ": keepalive\n\n"
            await asyncio.sleep(STREAM_INTERVAL)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "Connection": "keep-alive",
                                      "X-Accel-Buffering": "no"})
