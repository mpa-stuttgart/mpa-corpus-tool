"""The analysis scope: the installation's levels, and what a change of a
project's aspects would stop or start."""
from __future__ import annotations

from fastapi import HTTPException, Request

from backend.api.models import AspectPreviewRequest
from backend.data import access, connect
from backend.i18n import normalize, t
from mpa_corpus import graph as pipelines

from ._common import (
    AspectChangeIn,
    AspectLevelsIn,
    _levels_payload,
    _project_or_404,
    _project_pipeline,
    require_machine,
    require_project,
    router,
)


@router.get("/api/admin/aspect-levels")
def api_aspect_levels(request: Request, pipeline_id: int | None = None,
                      lang: str | None = None) -> dict:
    """The analysis levels as a group's admin edits them — one list per group
    (2026-10-15), the same one the projects page and the pipeline editor
    open."""
    lang = normalize(lang)
    require_machine(request, lang, pipeline_id=pipeline_id)
    conn = connect()
    try:
        return _levels_payload(conn, pipeline_id)
    finally:
        conn.close()


@router.put("/api/admin/aspect-levels")
def api_set_aspect_levels(body: AspectLevelsIn, request: Request,
                          pipeline_id: int | None = None,
                          lang: str | None = None) -> dict:
    """Replace the levels, or (`levels: null`) go back to the seed's.

    Changes no file: a level is an aspect, and a project stores the aspect
    names it wants. Renaming or rewording a level renames it everywhere;
    removing one only takes it out of the pickers, and a project still wanting
    that aspect shows it by its name."""
    from mpa_corpus import aspects as aspect_gates
    lang = normalize(lang)
    user = require_machine(request, lang, pipeline_id=pipeline_id)
    conn = connect()
    try:
        # A group that inherits the default pipeline reads the default levels;
        # changing those is the default pipeline's admins' (2026-10-25).
        viewer = access.current()
        if (pipeline_id is None and not (user or {}).get("isAdmin")
                and viewer is not None
                and access.inherits(conn, viewer.group())):
            raise HTTPException(403, t("err.admin.required", lang))
        try:
            aspect_gates.store_levels(conn, body.levels,
                                      access.current_domain(conn))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        conn.commit()
        return _levels_payload(conn, pipeline_id)
    finally:
        conn.close()


@router.post("/api/projects/{project_id}/aspects/preview")
def api_preview_aspect_change(project_id: int, body: AspectChangeIn,
                              request: Request,
                              lang: str | None = None) -> dict:
    """How many documents a proposed annotation would stop analysing, and for
    what — asked before the change, so lowering a level on a project of
    thousands of files is something a person confirms and not something they
    find out about. Counted against the active graph's gates
    (`aspects.preview_change`)."""
    from mpa_corpus import aspects as aspect_gates
    lang = normalize(lang)
    conn = connect()
    try:
        _project_or_404(conn, project_id, lang)
        require_project(conn, request, project_id, "manage", lang)
        pipeline = _project_pipeline(conn, project_id)
        try:
            out = aspect_gates.preview_change(
                conn, project_id, body.aspects, file_id=body.file_id,
                pipeline=pipeline)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        kinds = {n["node_id"]: n["kind"]
                 for n in (pipeline or {}).get("nodes") or []}
        for step in out["steps"]:
            step["kind"] = kinds.get(step["node_id"], "")
        return out
    finally:
        conn.close()


@router.post("/api/projects/{project_id}/aspects/runs")
def api_aspect_runs(project_id: int, body: AspectPreviewRequest,
                    request: Request, lang: str | None = None) -> dict:
    """What a set of aspects would keep running, for who chooses this
    project's scope — the "what runs" card beside the picker.

    The admin route (`/api/admin/pipelines/{id}/aspect-preview`) answers it
    for any pipeline and stays the machine's; this one answers for the active
    graph only and is asked THROUGH the project, so who manages it — a
    group's admin — sees the card before choosing (2026-10-15). It reads the
    graph and no corpus row (`graph.aspect_runs`): nothing of this or another
    project is counted."""
    lang = normalize(lang)
    conn = connect()
    try:
        _project_or_404(conn, project_id, lang)
        require_project(conn, request, project_id, "manage", lang)
        pipeline = _project_pipeline(conn, project_id)
    finally:
        conn.close()
    return pipelines.aspect_runs(pipeline or {}, body.aspects)
