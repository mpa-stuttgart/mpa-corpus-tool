"""Routes: /api/eval/* — the comparison lab (catalog runs, review, verdicts).

Creating and steering runs is admin like the rest of the comparison surface;
reading and voting were open to any signed-in user until 2026-10-14. Since the
corpus is read per group, they are admin too: a catalog run answers out of
every project there is (the eval worker reads as nobody in particular), and
its answers would show a member what their groups do not hold. The page was
admin-only in the browser already. The heavy lifting (answering the
items, judging) happens in backend.services.eval_worker, which derives its
work from the item states; these routes only read and write rows.
"""
from __future__ import annotations

import csv
import io

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from backend.api.deps import require_admin
from backend.api.models import EvalJudgeRequest, EvalReviewRequest, \
    EvalRunRequest
from backend.data import connect, evals
from backend.i18n import normalize, t
from backend.services.llm import is_external
from backend.services.eval_catalog import CatalogError, parse_catalog

router = APIRouter()

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_CONFIGS = 16
BUDGET_BOUNDS = (60, 3600)


def _catalog_or_404(conn, catalog_id: int, lang: str) -> dict:
    catalog = evals.get_catalog(conn, catalog_id)
    if catalog is None:
        raise HTTPException(404, t("err.eval.catalog_unknown", lang))
    return catalog


def _run_or_404(conn, run_id: int, lang: str) -> dict:
    run = evals.get_run(conn, run_id)
    if run is None:
        raise HTTPException(404, t("err.eval.run_unknown", lang))
    return run


# --- Catalogs -------------------------------------------------------------

@router.post("/api/eval/catalogs")
async def api_upload_catalog(request: Request, filename: str,
                             name: str | None = None,
                             lang: str | None = None) -> dict:
    """Upload a question catalog as the raw request body (the import-endpoint
    pattern — no multipart dependency). `filename` decides the parser, the
    optional `name` the display name."""
    lang = normalize(lang)
    require_admin(request, lang)
    data = await request.body()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, t("err.eval.catalog_too_large", lang,
                                   mb=MAX_UPLOAD_BYTES // (1024 * 1024)))
    try:
        questions, warnings = parse_catalog(filename, data)
    except CatalogError as exc:
        raise HTTPException(400, t(exc.key, lang, **exc.kwargs))
    display = (name or "").strip() or filename.rsplit(".", 1)[0]
    conn = connect()
    try:
        user = require_admin(request, lang)
        catalog = evals.create_catalog(conn, display, filename, questions,
                                       user)
    finally:
        conn.close()
    catalog["warnings"] = [t(key, lang, **kw) for key, kw in warnings]
    return catalog


@router.get("/api/eval/catalogs")
def api_list_catalogs(request: Request, lang: str | None = None) -> dict:
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        return {"catalogs": evals.list_catalogs(conn)}
    finally:
        conn.close()


@router.get("/api/eval/catalogs/{catalog_id}")
def api_get_catalog(catalog_id: int, request: Request,
                    lang: str | None = None) -> dict:
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        return _catalog_or_404(conn, catalog_id, lang)
    finally:
        conn.close()


@router.delete("/api/eval/catalogs/{catalog_id}")
def api_delete_catalog(catalog_id: int, request: Request,
                       lang: str | None = None) -> dict:
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        _catalog_or_404(conn, catalog_id, lang)
        if not evals.delete_catalog(conn, catalog_id):
            raise HTTPException(409, t("err.eval.catalog_in_use", lang))
        return {"ok": True}
    finally:
        conn.close()


# --- Runs -----------------------------------------------------------------

def _config_row(cfg, known: dict, active: dict, lang: str) -> dict:
    """Validate one column of the run against the model/data-state catalogs;
    returns the row create_run stores. Columns are always local agents."""
    model = cfg.model.strip()
    if not model:
        raise HTTPException(400, t("err.eval.no_configs", lang))
    if is_external(model):
        # Nothing leaves the house: a cloud model is no candidate.
        raise HTTPException(400, t("err.model.external", lang, model=model))
    config_name = None
    if cfg.config_id is not None:
        if cfg.config_id not in known:
            raise HTTPException(400, t("err.eval.bad_config", lang,
                                       id=cfg.config_id))
        config_name = known[cfg.config_id]["name"]
    label = (cfg.label or "").strip() or \
        f"{model} · {config_name or active['name']}"
    return {"model": model, "config_id": cfg.config_id,
            "config_name": config_name or active["name"],
            "label": label, "think": cfg.think, "provider": None,
            "effort": None}


@router.post("/api/eval/runs")
def api_create_run(req: EvalRunRequest, request: Request) -> dict:
    lang = normalize(req.lang)
    user = require_admin(request, lang)
    if not req.configs:
        raise HTTPException(400, t("err.eval.no_configs", lang))
    if len(req.configs) > MAX_CONFIGS:
        raise HTTPException(400, t("err.eval.too_many_configs", lang,
                                   max=MAX_CONFIGS))

    # The judge: the richer `judge` block wins over the plain judge_model.
    # Always a local model; only the creator's guidance travels as an option.
    judge_model = (req.judge_model or "").strip() or None
    judge_guidance = None
    if req.judge is not None:
        judge_model = (req.judge.model or "").strip() or judge_model
        judge_guidance = (req.judge.guidance or "").strip() or None
    if is_external(judge_model):
        raise HTTPException(400, t("err.model.external", lang,
                                   model=judge_model))

    conn = connect()
    try:
        catalog = _catalog_or_404(conn, req.catalog_id, lang)
        from backend.data import configs as model_configs
        known = {c["id"]: c for c in model_configs.list_configs(conn)}
        active = model_configs.active_config(conn)
        rows = [_config_row(cfg, known, active, lang) for cfg in req.configs]
        options: dict = {"lang": lang}
        if req.filters:
            filters = {k: v for k, v in req.filters.items()
                       if v not in (None, "")}
            if filters:
                options["filters"] = filters
        if req.item_budget_s:
            lo, hi = BUDGET_BOUNDS
            options["item_budget_s"] = max(lo, min(hi, int(req.item_budget_s)))
        if judge_guidance:
            options["judge"] = {"guidance": judge_guidance}
        name = (req.name or "").strip() or catalog["name"]
        run = evals.create_run(conn, req.catalog_id, name, rows, judge_model,
                               options, user)
        return run
    finally:
        conn.close()


@router.get("/api/eval/runs")
def api_list_runs(request: Request, lang: str | None = None) -> dict:
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        return {"runs": evals.list_runs(conn)}
    finally:
        conn.close()


@router.get("/api/eval/runs/{run_id}")
def api_get_run(run_id: int, request: Request,
                lang: str | None = None) -> dict:
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        return _run_or_404(conn, run_id, lang)
    finally:
        conn.close()


def _move_run(run_id: int, request: Request, lang: str,
              frm: tuple[str, ...], to: str) -> dict:
    """Move a run from one status to another (and only from that one); the
    answer is the run as it now stands."""
    require_admin(request, lang)
    conn = connect()
    try:
        run = _run_or_404(conn, run_id, lang)
        if run["status"] in frm:
            evals.set_run_status(conn, run_id, to)
        return _run_or_404(conn, run_id, lang)
    finally:
        conn.close()


@router.post("/api/eval/runs/{run_id}/pause")
def api_pause_run(run_id: int, request: Request,
                  lang: str | None = None) -> dict:
    return _move_run(run_id, request, normalize(lang), ("running",), "paused")


@router.post("/api/eval/runs/{run_id}/resume")
def api_resume_run(run_id: int, request: Request,
                   lang: str | None = None) -> dict:
    return _move_run(run_id, request, normalize(lang), ("paused",), "running")


@router.post("/api/eval/runs/{run_id}/cancel")
def api_cancel_run(run_id: int, request: Request,
                   lang: str | None = None) -> dict:
    """Cancel between items — the item in flight finishes and is stored (a
    computed answer is worth keeping), nothing further starts."""
    return _move_run(run_id, request, normalize(lang), ("running", "paused"),
                     "cancelled")


@router.delete("/api/eval/runs/{run_id}")
def api_delete_run(run_id: int, request: Request,
                   lang: str | None = None) -> dict:
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        run = _run_or_404(conn, run_id, lang)
        if run["status"] in ("running", "paused"):
            raise HTTPException(409, t("err.eval.run_active", lang))
        evals.delete_run(conn, run_id)
        return {"ok": True}
    finally:
        conn.close()


@router.post("/api/eval/runs/{run_id}/judge")
def api_judge_run(run_id: int, req: EvalJudgeRequest,
                  request: Request, lang: str | None = None) -> dict:
    """Queue a (re-)judge pass; the worker executes it. Replaces the previous
    automatic verdicts, never the human ones."""
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        run = _run_or_404(conn, run_id, lang)
        model = (req.model or "").strip() or run["judge_model"]
        if not model:
            raise HTTPException(400, t("err.eval.no_judge_model", lang))
        evals.set_judge_state(conn, run_id, "pending", model=model)
        return _run_or_404(conn, run_id, lang)
    finally:
        conn.close()


# --- Review ---------------------------------------------------------------

@router.get("/api/eval/runs/{run_id}/questions")
def api_run_questions(run_id: int, request: Request,
                      lang: str | None = None) -> dict:
    lang = normalize(lang)
    user = require_admin(request, lang)
    conn = connect()
    try:
        _run_or_404(conn, run_id, lang)
        return {"questions": evals.questions_overview(conn, run_id,
                                                      user["id"])}
    finally:
        conn.close()


@router.get("/api/eval/runs/{run_id}/questions/{question_id}")
def api_question_detail(run_id: int, question_id: int, request: Request,
                        lang: str | None = None) -> dict:
    lang = normalize(lang)
    user = require_admin(request, lang)
    conn = connect()
    try:
        _run_or_404(conn, run_id, lang)
        detail = evals.question_detail(conn, run_id, question_id, user["id"])
        if detail is None:
            raise HTTPException(404, t("err.eval.question_unknown", lang))
        return detail
    finally:
        conn.close()


@router.post("/api/eval/runs/{run_id}/questions/{question_id}/review")
def api_save_review(run_id: int, question_id: int, req: EvalReviewRequest,
                    request: Request, lang: str | None = None) -> dict:
    lang = normalize(lang)
    user = require_admin(request, lang)
    if req.verdict not in evals.REVIEW_VERDICTS:
        raise HTTPException(400, t("err.eval.bad_verdict", lang))
    conn = connect()
    try:
        _run_or_404(conn, run_id, lang)
        best = req.best_item_id if req.verdict == "pick" else None
        if req.verdict == "pick":
            row = conn.execute(
                "SELECT id FROM eval_items WHERE id = ? AND run_id = ?"
                " AND question_id = ?",
                (int(best or 0), run_id, question_id)).fetchone()
            if row is None:
                raise HTTPException(400, t("err.eval.review_target", lang))
        evals.save_review(conn, run_id, question_id, user, best,
                          req.verdict, (req.notes or "").strip() or None,
                          req.revealed)
        detail = evals.question_detail(conn, run_id, question_id, user["id"])
        return detail or {"ok": True}
    finally:
        conn.close()


# --- Results --------------------------------------------------------------

@router.get("/api/eval/runs/{run_id}/results")
def api_run_results(run_id: int, request: Request,
                    lang: str | None = None) -> dict:
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        results = evals.results(conn, run_id)
        if results is None:
            raise HTTPException(404, t("err.eval.run_unknown", lang))
        return results
    finally:
        conn.close()


@router.get("/api/eval/runs/{run_id}/export.csv")
def api_run_export(run_id: int, request: Request,
                   lang: str | None = None) -> Response:
    """The leaderboard plus the question x configuration matrix as CSV —
    semicolon-separated (the German Excel default), UTF-8 with BOM so Excel
    reads the umlauts."""
    lang = normalize(lang)
    require_admin(request, lang)
    conn = connect()
    try:
        results = evals.results(conn, run_id)
        if results is None:
            raise HTTPException(404, t("err.eval.run_unknown", lang))
        detail_rows = conn.execute(
            "SELECT q.position, q.question, c.label, i.status, i.duration_s,"
            "       i.answer"
            " FROM eval_items i"
            " JOIN eval_questions q ON q.id = i.question_id"
            " JOIN eval_run_configs c ON c.id = i.run_config_id"
            " WHERE i.run_id = ? ORDER BY q.position, c.position",
            (int(run_id),)).fetchall()
    finally:
        conn.close()

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", lineterminator="\n")
    writer.writerow(["Konfiguration", "Modell", "Datenstand", "Antworten",
                     "Fehler", "Stimmen (Mensch)", "Soll-Punkte (Ø)",
                     "richtig", "teilweise", "falsch", "Rang (Ø)",
                     "Rang 1", "Dauer (Ø s)"])
    for cfg in results["configs"]:
        writer.writerow([
            cfg["label"], cfg["model"], cfg["config_name"] or "",
            cfg["done"], cfg["errors"], cfg["human_picks"],
            cfg["gt"]["avg_score"] if cfg["gt"]["avg_score"] is not None else "",
            cfg["gt"]["richtig"], cfg["gt"]["teilweise"], cfg["gt"]["falsch"],
            cfg["rank"]["avg_rank"] if cfg["rank"]["avg_rank"] is not None else "",
            cfg["rank"]["firsts"],
            round(cfg["avg_duration_s"], 1) if cfg.get("avg_duration_s") else ""])
    writer.writerow([])
    writer.writerow(["Frage-Nr", "Frage", "Konfiguration", "Status",
                     "Dauer (s)", "Antwort"])
    for row in detail_rows:
        writer.writerow([
            row["position"], row["question"], row["label"], row["status"],
            round(row["duration_s"], 1) if row["duration_s"] else "",
            (row["answer"] or "").replace("\r", " ").replace("\n", " ")])
    data = "﻿" + buf.getvalue()   # BOM so Excel decodes UTF-8
    return Response(content=data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             f'attachment; filename="vergleichslauf-{run_id}.csv"'})
