"""What a file's steps did, and recomputing a pipeline or a step."""
from __future__ import annotations

from fastapi import HTTPException, Request

from backend.api.models import PipelineRecomputeRequest, StepRecomputeRequest
from backend.data import connect
from backend.i18n import normalize, t
from mpa_corpus import graph as pipelines
from mpa_corpus import nodes as node_types
from mpa_corpus import work

from ._common import (
    _drop_results,
    _log,
    _machine_pipeline,
    _pipeline_or_404,
    _result_rows_sql,
    require_machine,
    router,
)
from .failures import (
    _RETRY_MAX_IDS,
    _node_of,
)
from .runs import (
    _expire_runs,
    _file_in_scope,
)
from .vectors import _files_scope_sql


@router.get("/api/admin/pipelines/{pipeline_id}/files/{file_id}/steps")
def api_file_steps(pipeline_id: int, file_id: int, request: Request,
                   run: int | None = None,
                   lang: str | None = None) -> dict:
    """What this pipeline has done to ONE file, step by step.

    The general form of the three chips the holdings page used to show — text,
    OCR, metadata — each of which was a named table queried a named way, so a
    pipeline that did anything else showed nothing about it and a step a plugin
    contributed could not appear at all. Here the steps are the pipeline's own
    and each is counted where its completion says its rows are.

    Asked per FILE and on demand: the list route stays cheap, and the answer is
    only ever wanted for the one file somebody is looking at.

    Counted by `work.progress`, the same derivation the run view and the
    scheduler use, restricted to this file. It used to count with SQL of its
    own — items of the type against rows carrying this step's key — and that
    answer parted company with the scheduler's in two ways at once. The
    denominator counted every pipeline's items where the numerator counted only
    this step's, so a finished figure step read `110/330` the day a second
    pipeline detected its own crops. And neither half knew about the router, so
    every step of the branch a file never took stood at `0/1` for ever, which
    reads as work outstanding on a file that is finished."""
    with _machine_pipeline(request, lang, pipeline_id, run) as (conn, pipeline):
        if conn.execute("SELECT 1 FROM files WHERE id = ?",
                        (file_id,)).fetchone() is None \
                or not _file_in_scope(conn, pipeline, file_id):
            raise HTTPException(404, t("err.doc.not_found", normalize(lang)))
        is_active = pipeline["id"] == pipelines.primary_id(
            conn, pipeline.get("domain"))
        out = []
        for node in pipeline["nodes"]:
            nt = node_types.get(node["kind"])
            if nt.completion == node_types.C_NONE:
                continue      # decides something, leaves nothing behind
            counts = work.progress(conn, pipeline, node, active=is_active,
                                   file_id=file_id)
            out.append({"node_id": node["node_id"],
                        "label": node.get("label") or node["node_id"],
                        "kind": node["kind"],
                        "done": int(counts["done"]),
                        "total": int(counts["total"])})
        return {"file_id": file_id, "pipeline": pipeline["name"], "steps": out}


@router.post("/api/admin/pipelines/{pipeline_id}/recompute")
def api_pipeline_recompute(pipeline_id: int, body: PipelineRecomputeRequest,
                           request: Request, run: int | None = None,
                           lang: str | None = None) -> dict:
    """Re-analyse: drop every step's results for named files, or for the whole
    pipeline, and let the scheduler compute them again.

    This is the general form of what used to be `POST /api/admin/reindex`,
    which knew a set of node kinds by name ("vlm" meant page text plus figures)
    and hand-wrote the deletion per completion type. Both of those go stale:
    the first the day a pipeline gains a node the list does not mention, the
    second the day a completion gains a table. Here the node catalogue answers
    both questions — which steps exist, and where each keeps its rows.

    `human.review` is skipped rather than refused: a person's decisions are
    reopened one at a time in the review dialog, and a document-wide
    re-analysis that erased them would be doing something nobody asked for."""
    require_machine(request, normalize(lang), pipeline_id=pipeline_id, run_id=run)
    if not body.everything and not body.file_ids:
        raise HTTPException(400, "nothing to recompute")
    conn = connect()
    try:
        pipeline = _pipeline_or_404(conn, pipeline_id, run)
        ids = list(dict.fromkeys(int(i) for i in (body.file_ids or [])))
        ids = ids[:_RETRY_MAX_IDS]
        dropped = 0
        touched: list[str] = []
        for node in pipeline["nodes"]:
            if node["kind"] == "human.review":
                continue
            nt = node_types.get(node["kind"])
            item_type = work.item_type(pipeline, node)
            if body.everything:
                scope_sql, params = "", ()
            else:
                scope_sql = _files_scope_sql(item_type, "{col}", len(ids))
                params = tuple(ids)
            went = _drop_results(conn, node, nt, item_type, scope_sql, params)
            if went:
                dropped += went
                touched.append(node["node_id"])
        conn.commit()
        _log.info("recompute: pipeline %s — %d results dropped across %d steps",
                  pipeline_id, dropped, len(touched))
        _expire_runs()  # the counters must move on the next poll
        return {"pipeline": pipeline["name"], "dropped": dropped,
                "steps": touched}
    finally:
        conn.close()


@router.post("/api/admin/pipelines/{pipeline_id}/steps/{node_id}/recompute")
def api_step_recompute(pipeline_id: int, node_id: str,
                       body: StepRecomputeRequest, request: Request,
                       run: int | None = None,
                       lang: str | None = None) -> dict:
    """Throw a step's stored results away so the scheduler computes them
    again. This is the route for results that are DONE but wrong — metadata
    extracted from a half-finished transcription, descriptions from a
    mis-grounded prompt. Deleting the step's own rows is all it takes: the
    same derivation that makes deleting an error row a retry makes deleting a
    result row a recompute. Downstream steps keep their rows (their
    fingerprints did not change), exactly as if the step ran twice.

    Refused for human.review — deleting a person's decisions wholesale has no
    workflow behind it; single decisions reopen in the review dialog."""
    with _machine_pipeline(request, lang, pipeline_id, run) as (conn, pipeline):
        node = _node_of(pipeline, node_id)
        nt = node_types.get(node["kind"])
        if node["kind"] == "human.review":
            raise HTTPException(400, "human decisions are reopened one by one"
                                     " in the review dialog, not recomputed")
        item_type = work.item_type(pipeline, node)
        if _result_rows_sql(node, nt, item_type) is None:
            raise HTTPException(400, f"nothing stored to recompute: {node_id}")
        if not body.everything and not body.target_ids:
            raise HTTPException(400, "nothing to recompute")
        ids = [int(i) for i in (body.target_ids or [])][:_RETRY_MAX_IDS]
        scope_sql = "" if body.everything else \
            f" AND {{col}} IN ({','.join('?' for _ in ids)})"
        reset = _drop_results(conn, node, nt, item_type, scope_sql, tuple(ids))
        conn.commit()
        _log.info("recompute: pipeline %s step %s — %d results dropped",
                  pipeline_id, node_id, reset)
        _expire_runs()  # the counters must move on the next poll
        return {"reset": reset,
                "pending": work.pending_count(conn, pipeline, node)}
