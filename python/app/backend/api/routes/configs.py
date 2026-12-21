"""Route: /api/configs — which data states a research can retrieve against.

The open counterpart of the admin routes: which runs of which pipeline exist,
which one is adopted, and what each of them was computed with. What MAKES those
states — the pipeline editor, the scheduler, the runs view — sits behind
/api/admin/*; this route carries nothing that could change one.
"""
from __future__ import annotations

from fastapi import APIRouter

from backend.data import configs, connect
from mpa_corpus import domains, graph as pipelines, runs

router = APIRouter()


@router.get("/api/configs")
def api_public_configs() -> dict:
    """The data states a research can retrieve against: the RUNS, each named
    after the pipeline it came out of and its place in that pipeline's history.
    The pipeline is the origin badge here, not the choice — two runs of the same
    one are two states, and telling them apart is the whole point.

    Every run is listed, whatever its status. A running one is selectable too
    since 0059 — its graph is frozen when it starts, so its pin is the same on
    its first slice as on its last, and what changes while it runs is how much
    stands under those keys. That used to be a rule ("only a closed run") and
    it was a rule about the PIN, which was taken from the head at close and did
    not exist before it.

    Open like the search itself — a state's name, its embedding model and its
    retrieval mode are not admin material.

    `configs`/`active_id` are the pipelines behind those runs, still shipped
    because the comparison lab picks its arms per PIPELINE until its ledger
    learns runs (eval_run_configs.config_id).

    Each run names the aspects its graph serves (`aspects`), and the levels
    come along with their words (`aspect_levels`, every one the deployment
    defines): a comparison column reads a state as if it had been analysed
    for only some of them (`configs.seen_as_if`), and which ones a state can
    be limited to is a question about ITS graph, not today's."""
    from mpa_corpus import aspects as aspect_gates

    from backend.data import access

    conn = connect()
    try:
        # The group the asker reads in (`mpa_corpus.domains`): its runs, its
        # adopted one, its levels. The global admin's comparison lab sets
        # every group's side by side, so the admin sees them all.
        domain = access.current_domain(conn)
        viewer = access.current()
        everything = viewer is not None and bool(
            viewer.user and viewer.user.get("isAdmin"))
        adopted = runs.used(conn, domain)
        used_id = adopted["id"] if adopted else None
        # A run that never got a pin shows its pipeline's head beside it for
        # orientation only — `selectable` is false and nothing retrieves from it.
        heads = {cfg["id"]: cfg for cfg in configs.list_configs(conn)}
        out = []
        for run in runs.list_all(conn):
            if not everything and domains.of_pipeline(
                    conn, run["pipeline_id"]) != domain:
                continue
            pin = run.get("config") or heads.get(run["pipeline_id"]) or {}
            out.append({"run_id": run["id"],
                        "pipeline_id": run["pipeline_id"],
                        "pipeline_name": run["pipeline_name"],
                        "number": run["number"],
                        "status": run["status"],
                        "selectable": runs.is_selectable(run),
                        "used": run["id"] == used_id,
                        "started_at": run["started_at"],
                        "finished_at": run["finished_at"],
                        "embed_model": pin.get("embed_model") or "",
                        "retrieval": pin.get("retrieval") or "",
                        "aspects": pipelines.aspect_order(aspect_gates.catalog(
                            (run.get("graph") or {}).get("nodes") or []))})
        active = pipelines.active_pipeline(conn, domain)
        if not everything:
            heads = {i: cfg for i, cfg in heads.items()
                     if domains.of_pipeline(conn, i) == domain}
        return {"runs": out, "used_run_id": used_id,
                "aspect_levels": aspect_gates.configured_levels(
                    conn, pipelines.SEED_LEVELS, domain),
                "configs": [{"id": cfg["id"], "name": cfg["name"],
                             "embed_model": cfg["embed_model"],
                             "retrieval": cfg["retrieval"],
                             "active": cfg["id"] == active["id"]}
                            for cfg in heads.values()],
                "active_id": active["id"]}
    finally:
        conn.close()
