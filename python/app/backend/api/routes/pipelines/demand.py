"""Demands: one thing, now."""
from __future__ import annotations

from fastapi import HTTPException, Request

from backend.api.models import DemandRequest
from backend.data import access, app_settings, connect
from backend.i18n import normalize
from mpa_corpus import content, demand

from ._common import (
    require_machine,
    router,
)
from .runs import _expire_runs


# --- Demands: one thing, now ---------------------------------------------------

def _demand_setup(conn, body: DemandRequest
                  ) -> tuple[dict, dict, list[dict], dict]:
    """The run a demand is served in, its graph, the plans, and the anchor's
    file.

    The ADOPTED run's graph, never the pipeline head: a demand is asked because
    somebody is reading the corpus, and what they read is the adopted state
    (`settings.dataStateRunId`). Computing into any other version puts the
    answer somewhere the question cannot see it.
    """
    from mpa_corpus import runs as run_ledger

    # The adopted run of the group the asker reads in (`mpa_corpus.domains`).
    run = demand.adopted_run(conn, domain=access.current_domain(conn))
    pipeline = run_ledger.as_pipeline(conn, run)
    if pipeline is None:
        raise HTTPException(409, "the adopted run has no graph")
    row = conn.execute(
        "SELECT id, content_version, part_type, name FROM files WHERE id = ?",
        (int(body.file_id),)).fetchone()
    if row is None:
        raise HTTPException(404, f"no file {body.file_id}")
    part = row["part_type"] or content.PAGE
    if body.page is None:
        anchor = demand.Anchor(content.FILE, int(row["id"]))
    else:
        anchor = demand.part_at(conn, int(row["id"]),
                                int(row["content_version"] or 1), part,
                                int(body.page))
        if anchor is None:
            raise HTTPException(404, f"no page {body.page}")
    plans = demand.plan_what(conn, pipeline, body.what, part, anchor,
                             active=True)
    return run, pipeline, plans, dict(row)


def _loaded() -> set[str]:
    """Which models are resident. Unanswerable is not an error — every step then
    prices as cold, which errs towards asking."""
    from mpa_corpus import llm
    try:
        return set(llm.loaded_models())
    except Exception:      # noqa: BLE001
        return set()


def _demand_body(body: DemandRequest, plans: list[dict], row: dict,
                 priced: dict) -> dict:
    return {"what": body.what, "file_id": int(row["id"]),
            "file": row.get("name"), "page": body.page,
            "items": priced["items"], "unknown": priced["unknown"],
            "models": priced["models"], "cold": priced["cold"],
            "steps": [{"node_id": step["node_id"], "kind": step["kind"],
                       "model": step["model"], "items": step["count"],
                       "final": step["final"]}
                      for plan in plans for step in plan["steps"]]}


@router.post("/api/admin/demand/preview")
def api_demand_preview(body: DemandRequest, request: Request,
                       lang: str | None = None) -> dict:
    """What computing this thing would cost, without computing it.

    Two numbers answering two questions. `items` is how much work is open right
    now, and `unknown` says it is a FLOOR — how many crops cutting a page will
    find is not knowable before the page is cut, so the surface says "12 pages,
    then whatever that finds" instead of inventing a total. `cold` is the models
    that are not resident, which is the number that goes in the sentence a
    person is asked before any of it is paid for.
    """
    require_machine(request, normalize(lang))
    conn = connect()
    try:
        _run, _pipeline, plans, row = _demand_setup(conn, body)
        priced = demand.cost_of(plans, loaded=_loaded())
        return {**_demand_body(body, plans, row, priced),
                "needs_confirmation": bool(priced["cold"])}
    except demand.Refused as refused:
        raise HTTPException(409, refused.reason) from refused
    finally:
        conn.close()


@router.post("/api/admin/demand")
def api_demand(body: DemandRequest, request: Request,
               lang: str | None = None) -> dict:
    """Compute it. Synchronously, because somebody is waiting for the answer.

    The cold-model brake is enforced HERE and not only in the surface that
    asks: an agent holds this route too, and "ask before paying 300 seconds of
    GPU" is a rule about the resource and not about the dialog. With
    `accept_cold` the answer has been given and it runs.

    Not queued and not handed to the scheduler. A demand is a chain over a
    handful of items and the executors take an explicit id list already; going
    through the backlog would mean waiting behind thirteen thousand crops for
    twelve. What it computes lands under the ordinary step keys, so the
    scheduler sees finished work — the counters move, and nothing is computed
    twice.
    """
    user = require_machine(request, normalize(lang))
    conn = connect()
    try:
        run, pipeline, plans, row = _demand_setup(conn, body)
        priced = demand.cost_of(plans, loaded=_loaded())
        if priced["cold"] and not body.accept_cold:
            raise HTTPException(409, {"reason": "cold_model",
                                      **_demand_body(body, plans, row, priced)})
        paused = app_settings.get_setting("models_paused", conn) == "1"
        # Kept beside what it computes, so the rows can say they were asked
        # for (`demand.open_request`).
        asked = demand.open_request(
            conn, run_id=int(run["id"]), what=body.what,
            anchor=plans[0]["anchor"], file_id=int(row["id"]),
            via=demand.VIA_BUTTON, asked_by=user.get("username"))
        did = 0
        for plan in plans:
            did += int(demand.serve(conn, pipeline, plan, active=True,
                                    models_paused=paused,
                                    demand_id=asked)["items"])
        _expire_runs()  # the counters must move on the next poll
        return {"served": True, "items": did, "file_id": int(row["id"])}
    except demand.Refused as refused:
        raise HTTPException(409, refused.reason) from refused
    finally:
        conn.close()
