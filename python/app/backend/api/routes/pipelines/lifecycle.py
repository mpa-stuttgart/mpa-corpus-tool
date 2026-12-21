"""The run lifecycle: adopt, start, save, resume, stop, forget, pause."""
from __future__ import annotations

from fastapi import HTTPException, Request

from backend.api.models import PipelinePauseRequest
from backend.data import connect
from backend.i18n import normalize, t
from mpa_corpus import graph as pipelines

from ._common import (
    _log,
    _pipeline_or_404,
    require_machine,
    router,
)
from .runs import _expire_runs


@router.post("/api/admin/runs/{run_id}/activate")
def api_activate_run(run_id: int, request: Request,
                     lang: str | None = None) -> dict:
    """Adopt a completed run as THE data state the tool retrieves against.

    Deliberate by construction: nothing adopts a run by itself, least of all
    finishing it — whether a new state is better than the one in use is what a
    comparison run answers, and that is a person's reading. The primary pipeline
    follows along, because the metadata views resolve it in SQL."""
    lang = normalize(lang)
    # The marker must move on the next poll (`_on_run` expires the cache).
    run = _on_run(request, lang, run_id,
                  lambda conn, runs_data: runs_data.activate(conn, run_id),
                  lambda exc: HTTPException(400, t("err.run.not_ready", lang)))
    _log.info("data state adopted: run %s (pipeline %s)",
              run["id"], run["pipeline_id"])
    return {"used_run_id": run["id"], "pipeline_id": run["pipeline_id"]}


def _on_run(request: Request, lang: str, run_id: int, act, refused):
    """Do `act(conn, runs_data)` to one run for somebody admitted to it: an
    unknown run is a 404, a refusal (ValueError) whatever `refused` makes of
    it, and what happened shows on the next poll."""
    require_machine(request, lang, run_id=run_id)
    from mpa_corpus import runs as runs_data
    conn = connect()
    try:
        try:
            done = act(conn, runs_data)
        except KeyError:
            raise HTTPException(404, t("err.run.unknown", lang))
        except ValueError as exc:
            raise refused(exc)
        _expire_runs()
        return done
    finally:
        conn.close()


def _valid_pipeline(conn, pipeline_id: int) -> dict:
    """The pipeline's draft, refused while it has real problems."""
    pipeline = _pipeline_or_404(conn, pipeline_id)
    problems = pipelines.validate(pipeline["nodes"], pipeline["edges"])
    if problems:
        raise HTTPException(400, "; ".join(problems[:3]))
    return pipeline


# --- The run lifecycle: start, stop, resume, forget ---------------------------
#
# Four buttons and one rule between them: saving the graph is not starting it.
# The editor writes the draft as it is edited (there is no save button any
# more); what computes is a RUN, and a run is a snapshot of the draft taken
# when somebody pressed start. That is what makes "run this version" askable,
# what lets a finished run take a file that arrived after it, and what keeps a
# historic version reproducible instead of merely remembered.

@router.post("/api/admin/pipelines/{pipeline_id}/run")
def api_start_run(pipeline_id: int, request: Request,
                  lang: str | None = None) -> dict:
    """Start the draft: snapshot the graph and set it computing.

    Refused for a graph with real problems — `validate` is advisory while a
    draft is being drawn, and stops being advisory the moment the machine is
    asked to spend a GPU on it. Warnings do not refuse: they name waste, and
    waste is the operator's to accept."""
    lang = normalize(lang)
    require_machine(request, lang, pipeline_id=pipeline_id)
    from mpa_corpus import runs as runs_data
    conn = connect()
    try:
        pipeline = _valid_pipeline(conn, pipeline_id)
        existing = runs_data.current(conn, pipeline_id)
        if existing is not None and existing["status"] == runs_data.OPEN:
            # The same version is already computing. Answering with it rather
            # than opening a twin: two runs on one graph share every step key,
            # so the second would be a row that can never differ from the first.
            run = existing
        elif existing is not None:
            run = runs_data.resume(conn, existing["id"])
        else:
            run = runs_data.start(conn, pipeline)
        _expire_runs()
        return {"run_id": run["id"], "status": run["status"],
                "pipeline_id": pipeline_id}
    finally:
        conn.close()


@router.post("/api/admin/pipelines/{pipeline_id}/save")
def api_save_run(pipeline_id: int, request: Request,
                 lang: str | None = None) -> dict:
    """Save the draft INTO the pipeline's run (`runs.save_target`: the data
    state in use, else the newest run) instead of starting a new one beside
    it. The run recomputes what changed and drops what only its old graph
    held (`runs.revise`). Refused like a start for a graph with problems, and
    a 409 while there is no run to save into — then the draft is started."""
    lang = normalize(lang)
    require_machine(request, lang, pipeline_id=pipeline_id)
    from mpa_corpus import runs as runs_data
    conn = connect()
    try:
        pipeline = _valid_pipeline(conn, pipeline_id)
        target = runs_data.save_target(conn, pipeline_id)
        if target is None:
            raise HTTPException(409, t("err.run.nothing_to_save", lang))
        try:
            run, removed = runs_data.revise(conn, target["id"], pipeline)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        _expire_runs()
        return {"run_id": run["id"], "status": run["status"],
                "pipeline_id": pipeline_id,
                "removed": sum(removed.values())}
    finally:
        conn.close()


@router.post("/api/admin/runs/{run_id}/resume")
def api_resume_run(run_id: int, request: Request,
                   lang: str | None = None) -> dict:
    """Put a finished or halted run back to work — on what it never did, and on
    the files that have appeared since. Its graph is untouched: this is the
    same version meeting a bigger corpus, which is exactly why the run had to
    carry its graph in the first place."""
    run = _on_run(request, normalize(lang), run_id,
                  lambda conn, runs_data: runs_data.resume(conn, run_id),
                  lambda exc: HTTPException(400, str(exc)))
    return {"run_id": run["id"], "status": run["status"]}


@router.post("/api/admin/runs/{run_id}/stop")
def api_stop_run(run_id: int, request: Request,
                 lang: str | None = None) -> dict:
    """Halt a run where it stands. It keeps its graph, its results and its pin,
    so it stays adoptable and resumable — what it loses is the slot. New work
    does not undo it: a stop that a new file could lift would not be one.
    Refused for the data state in use, which keeps itself up to date; holding
    it back is the pipeline's pause."""
    lang = normalize(lang)
    run = _on_run(request, lang, run_id,
                  lambda conn, runs_data: runs_data.stop(conn, run_id),
                  lambda exc: HTTPException(409, t("err.run.adopted_stop",
                                                   lang)))
    return {"run_id": run["id"], "status": run["status"]}


@router.delete("/api/admin/runs/{run_id}")
def api_delete_run(run_id: int, request: Request,
                   lang: str | None = None) -> dict:
    """Forget a run.

    The results are not deleted here: they are step-keyed, other runs may share
    them, and what nothing references any more belongs to the cleanup, which
    this starts the clock on. Refused for the adopted state — deleting what the
    tool retrieves against would answer every research out of a fallback nobody
    chose."""
    _on_run(request, normalize(lang), run_id,
            lambda conn, runs_data: runs_data.delete(conn, run_id),
            lambda exc: HTTPException(400, str(exc)))
    return {"deleted": run_id}


@router.post("/api/admin/pipelines/{pipeline_id}/pause")
def api_pause(pipeline_id: int, body: PipelinePauseRequest, request: Request,
              lang: str | None = None) -> dict:
    require_machine(request, normalize(lang), pipeline_id=pipeline_id)
    conn = connect()
    try:
        try:
            p = pipelines.set_paused(conn, pipeline_id, bool(body.paused))
        except KeyError:
            raise HTTPException(404, f"unknown pipeline: {pipeline_id}")
        _expire_runs()  # the toggle must show on the next poll
        return {"id": p["id"], "paused": bool(p["paused"])}
    finally:
        conn.close()
