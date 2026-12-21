"""The pipeline editor's routes: node kinds, pipelines, their graphs, the
validation and previews of a draft, the cleanup and the dry run."""
from __future__ import annotations

from fastapi import HTTPException, Request

from backend.api.deps import require_admin
from backend.api.models import (
    AspectPreviewRequest,
    PipelineDryRunRequest,
    PipelineGraphRequest,
    PipelineRequest,
)
from backend.data import access, connect, counts
from backend.i18n import DEFAULT as DEFAULT_LANG
from backend.i18n import normalize, t
from mpa_corpus import aspects as aspect_gates
from mpa_corpus import content, domains, fields, work
from mpa_corpus import graph as pipelines
from mpa_corpus import nodes as node_types

from ._common import (
    _domain,
    _domain_pipelines,
    _dry_run_detail,
    _inherits,
    _log,
    _machine_pipeline,
    _require_scope,
    _target_in_scope,
    require_machine,
    router,
)


def _as_dicts(items) -> list[dict]:
    return [i.model_dump() if hasattr(i, "model_dump") else dict(i)
            for i in (items or [])]


def _payload(conn, pipeline: dict, active_id: int,
             until: float | None = None) -> dict:
    """A pipeline with per-node progress — the same numbers the live stream
    pushes, so the editor and the status header can never disagree.

    The numbers come off the counter (`backend.data.counts`): a node it has
    not counted by `until` is left out of `progress`, and its card draws
    without a bar until the stream brings one."""
    if until is None:
        until = counts.deadline()
    progress = {}
    is_active = pipeline["id"] == active_id
    for node in pipeline["nodes"]:
        try:
            prog = counts.progress(conn, pipeline, node, is_active, until)
        except Exception as exc:   # noqa: BLE001 -- a broken draft must still render
            prog = {"total": 0, "done": 0, "pending": 0, "error": str(exc)}
        if prog is not None:
            progress[node["node_id"]] = prog
    # The GATE per node — which aspects keep this step alive for a file
    # (`mpa_corpus.aspects`). Served rather than recomputed in the browser: it
    # is an inference over the WHOLE graph, and two answers to "does this run"
    # is exactly the ambiguity this codebase keeps removing. `null` is ALWAYS,
    # which the canvas draws as its own state — a node nothing gates is not the
    # same as one whose aspects happen to be granted, and telling them apart is
    # how somebody finds the step they forgot to annotate.
    gates = aspect_gates.gates(pipeline.get("nodes") or [],
                               pipeline.get("edges") or [])
    # Keys with a leading underscore are the engine's memos on the dict
    # (`aspects.gates_for` keeps `_gates`, frozensets), not part of the
    # pipeline; the live stream serialises this with `json.dumps` and stopped
    # on the first one.
    public = {k: v for k, v in pipeline.items() if not k.startswith("_")}
    return {**public, "active": is_active,
            "nodes": [{**n, "item_type": _artefact_of(pipeline, n),
                       "makes": _makes_of(n),
                       "declared_aspects": _declared_aspects(n),
                       "gate": _gate_of(gates, n)}
                      for n in pipeline["nodes"]],
            "progress": progress,
            "aspect_catalog": pipelines.aspect_order(aspect_gates.catalog(
                pipeline.get("nodes") or [])),
            "edge_counts": _edge_counts(conn, pipeline, until),
            "newest_run": _newest_run(conn, pipeline),
            "draft_run": _draft_run(conn, pipeline)}


def _newest_run(conn, pipeline: dict) -> dict | None:
    """The run the editor's dataset button points at. Carried here so that
    opening the editor does not fetch the runs page's whole payload — its
    history and live tallies — for one id, one ordinal and one flag."""
    from mpa_corpus import runs as runs_data
    try:
        return runs_data.newest(conn, pipeline["id"])
    except Exception:                       # noqa: BLE001 -- the canvas still draws
        _log.debug("newest run of pipeline %s unreadable", pipeline.get("id"),
                   exc_info=True)
        return None


def _draft_run(conn, pipeline: dict) -> dict | None:
    """Where the draft stands against the runs — what the editor's two buttons
    need: `current` is the run whose graph the draft already is (nothing to
    save then), `target` the run a save would write into (`runs.save_target`),
    with whether it is the data state in use. None while unreadable."""
    from mpa_corpus import runs as runs_data
    try:
        current = runs_data.current(conn, pipeline["id"])
        target = runs_data.save_target(conn, pipeline["id"])
    except Exception:                       # noqa: BLE001 -- the canvas still draws
        _log.debug("draft state of pipeline %s unreadable", pipeline.get("id"),
                   exc_info=True)
        return None
    return {"current": int(current["id"]) if current else None,
            "target": None if target is None else {
                "id": int(target["id"]), "number": target["number"],
                "status": target["status"],
                "adopted": runs_data.is_adopted(conn, int(target["id"]))}}


def _gate_of(gates: dict, node: dict):
    """One node's gate for the wire: `None` for ALWAYS, else the names in
    reading order (`graph.aspect_order`)."""
    gate = gates.get(node["node_id"], aspect_gates.ALWAYS)
    return None if gate == aspect_gates.ALWAYS else pipelines.aspect_order(gate)


def _declared_aspects(node: dict):
    """What this node DECLARES, resolved kind-then-instance, per channel.

    Beside `gate` and not instead of it, because the editor needs both and they
    answer different questions: this one is what somebody typed (or what the
    plugin shipped) and is editable, the gate is what the graph concluded and is
    not. Showing only the gate would make an inherited value look like an
    annotation, and clearing it would appear to do nothing."""
    try:
        nt = node_types.get(node["kind"])
    except KeyError:
        nt = None
    declared = aspect_gates.declared_of(node, nt)
    if not declared:
        return None
    if set(declared) == {aspect_gates.BASE}:
        return pipelines.aspect_order(declared[aspect_gates.BASE])
    return {channel: pipelines.aspect_order(names)
            for channel, names in sorted(declared.items())}


def _artefact_of(pipeline: dict, node: dict) -> str:
    """WHAT this node works on — the resolved content type, not the facet.

    A kind that declares a facet (`*item`, `*described`) names a QUESTION, and
    the answer comes from the topology (`work.item_type`). The editor drew the
    question: a card over the crops of a report said `*described`, which names
    nothing a person can look for. Resolved here rather than in the browser, so
    one answer — the derivation's — stands behind the label, the schedule and
    the graph's own refusals."""
    try:
        return work.item_type(pipeline, node)
    except Exception:                       # noqa: BLE001
        return ""


def _makes_of(node: dict) -> str:
    """WHICH type this node produces, empty when it works in place.

    What tells a MAKER from a step that merely reads the type — the same
    distinction `work.upstream_item_types` turns on, and what lets the canvas
    draw where a node's items came from."""
    try:
        nt = node_types.get(node["kind"])
    except KeyError:
        return ""
    return nt.output_type or ""


def _edge_counts(conn, pipeline: dict, until: float) -> dict:
    """How many items left through each outcome port. For a branching node this
    is the interesting number — it says whether the classification actually
    keeps the expensive branch small.

    Off the counter like every other number on a card (`backend.data.counts`),
    one count per port: a port not counted by `until` is left out, and its
    edge draws without a number until the stream brings one."""
    out: dict[str, int] = {}
    scoped, scoped_params = _target_in_scope(pipeline)
    for node in pipeline["nodes"]:
        # A kind nobody registered — its plugin is down, refused, or renamed
        # under a stored graph — has no ports to count and must not take the
        # whole listing down with it: the editor answered "Internal Server
        # Error" and drew an empty canvas the moment one plugin was missing at
        # startup. The scheduler skips such a node under `unknown_kind`; so
        # does this.
        try:
            nt = node_types.get(node["kind"])
            ports = node_types.outputs_of(node["kind"], node["params"])
        except KeyError:
            continue
        if len(ports) <= 1 and not nt.dynamic_outputs:
            continue
        for port in ports:
            try:
                n = counts.count(
                    conn, "SELECT COUNT(*) FROM step_results"
                    f" WHERE step_key = ? AND outcome = ?{scoped}",
                    (node["step_key"], port, *scoped_params), until)
            except counts.CountFailed:
                continue
            if n:
                out[f"{node['node_id']}:{port}"] = n
    return out


@router.get("/api/admin/pipeline/node-types")
def api_node_types(request: Request) -> dict:
    """The node registry: ports, parameters, defaults and which parameters
    affect the output. The editor builds its inspector forms from this, so the
    two cannot drift apart."""
    require_machine(request, DEFAULT_LANG)
    # The content types travel with it: a node declares which type it reads and
    # which it produces, and the editor needs the registry to name those types
    # and to tell whether an edge between two of them is even meaningful. Once
    # a plugin contributes a type (stage 3) its name arrives the same way,
    # rather than needing a translation the interface does not have.
    # The fields travel with them for the same reason: an attribute node
    # writes a FIELD, and a form that offers a free-text key where a registry
    # exists is a form that produces typos nothing ever reports.
    #
    # The GLOBAL half of the registry only — the five built-ins and whatever
    # the enabled plugins declare. A pipeline's own fields are rows in its own
    # nodes (`fields` parameter, since 2026-08-29), so the editor already holds
    # them: it is drawing the graph they are declared in. Answering with the
    # merge would mean this endpoint had to be told which graph is open, and
    # would go stale the moment somebody typed a row into it.
    return {"node_types": node_types.schema_json(),
            "content_types": content.json(),
            "fields": fields.json(),
            "retrieval_modes": list(pipelines.RETRIEVAL_MODES)}


@router.get("/api/admin/pipelines")
def api_list_pipelines(request: Request, scope: str | None = None) -> dict:
    _require_scope(request, DEFAULT_LANG, scope)
    conn = connect()
    try:
        domain = _domain(conn, scope)
        active = pipelines.active_pipeline(conn, domain)
        # No wait: the editor opens on the graph, and the stream it subscribes
        # to next brings every number the counter has reached by then.
        until = counts.deadline(0.0)
        return {"pipelines": [_payload(conn, p, active["id"], until)
                              for p in _domain_pipelines(conn, domain)],
                "active_id": active["id"],
                "used_run_id": _used_run_id(conn, domain),
                # A group without a pipeline of its own analyses with the
                # default one; the editor says so and offers to make its own.
                "inherits": _inherits(conn, domain),
                # The group read in — whose page "make our own" is asked of.
                "group_id": (access.current().group()
                             if access.current() is not None else None),
                "retrieval_modes": list(pipelines.RETRIEVAL_MODES)}
    finally:
        conn.close()


def _used_run_id(conn, domain: int | None) -> int | None:
    """The run the domain's research reads — what the dataset button compares
    the newest run against."""
    from mpa_corpus import runs as runs_data
    return runs_data.used_id(conn, domain)


@router.get("/api/admin/pipelines/{pipeline_id}")
def api_get_pipeline(pipeline_id: int, request: Request) -> dict:
    require_machine(request, DEFAULT_LANG, pipeline_id=pipeline_id)
    conn = connect()
    try:
        pipeline = pipelines.get_pipeline(conn, pipeline_id)
        active = pipelines.active_pipeline(conn, pipeline.get("domain"))
        return _payload(conn, pipeline, active["id"])
    finally:
        conn.close()


@router.post("/api/admin/pipelines")
def api_create_pipeline(body: PipelineRequest, request: Request,
                        lang: str | None = None,
                        scope: str | None = None) -> dict:
    """A new pipeline. Without an explicit graph it starts as a copy of
    `copy_of` (or of the primary one) — usually exactly one node is meant to
    change, and everything the copy shares is then reused rather than
    recomputed."""
    _require_scope(request, normalize(lang), scope)
    if body.copy_of:
        require_machine(request, normalize(lang), pipeline_id=body.copy_of)
    conn = connect()
    try:
        # In the group the asker reads in (`mpa_corpus.domains`).
        domain = _domain(conn, scope)
        graph_nodes = _as_dicts(body.nodes) if body.nodes is not None else None
        edges = _as_dicts(body.edges) if body.edges is not None else None
        if graph_nodes is None:
            base = pipelines.get_pipeline(
                conn, body.copy_of or pipelines.primary_id(conn, domain))
            graph_nodes, edges = base["nodes"], base["edges"]
        try:
            pipeline = pipelines.create(
                conn, body.name or "", graph_nodes, edges or [],
                body.retrieval or "hybrid", body.description,
                retrieval_params=body.retrieval_params, domain=domain)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        active = pipelines.active_pipeline(conn, domain)
        # A save does not wait for counts: the stream brings them.
        return _payload(conn, pipeline, active["id"], counts.deadline(0.0))
    finally:
        conn.close()


@router.put("/api/admin/pipelines/{pipeline_id}")
def api_update_pipeline(pipeline_id: int, body: PipelineRequest,
                        request: Request, lang: str | None = None) -> dict:
    require_machine(request, normalize(lang), pipeline_id=pipeline_id)
    conn = connect()
    try:
        try:
            pipeline = pipelines.update_meta(
                conn, pipeline_id,
                body.model_dump(exclude_none=True, exclude={"nodes", "edges",
                                                            "copy_of"}))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        active = pipelines.active_pipeline(conn, pipeline.get("domain"))
        # A save does not wait for counts: the stream brings them.
        return _payload(conn, pipeline, active["id"], counts.deadline(0.0))
    finally:
        conn.close()


@router.put("/api/admin/pipelines/{pipeline_id}/graph")
def api_save_graph(pipeline_id: int, body: PipelineGraphRequest,
                   request: Request, lang: str | None = None) -> dict:
    """Save nodes, edges AND layout. Saving never deletes a result: the
    fingerprints are recomputed, and what a step no longer needs falls away only
    through the cleanup, once no pipeline references it."""
    require_machine(request, normalize(lang), pipeline_id=pipeline_id)
    conn = connect()
    try:
        graph_nodes = _as_dicts(body.nodes)
        edges = _as_dicts(body.edges)
        try:
            pipeline = pipelines.save_graph(conn, pipeline_id, graph_nodes, edges)
        except (ValueError, KeyError) as exc:
            raise HTTPException(400, str(exc))
        active = pipelines.active_pipeline(conn, pipeline.get("domain"))
        # A save does not wait for counts: the stream brings them.
        return _payload(conn, pipeline, active["id"], counts.deadline(0.0))
    finally:
        conn.close()


@router.post("/api/admin/pipelines/{pipeline_id}/validate")
def api_validate(pipeline_id: int, body: PipelineGraphRequest,
                 request: Request) -> dict:
    require_machine(request, DEFAULT_LANG, pipeline_id=pipeline_id)
    nodes, edges = _as_dicts(body.nodes), _as_dicts(body.edges)
    problems = pipelines.validate(nodes, edges)
    # Warnings never make a graph un-publishable: a problem is a graph that
    # cannot work, a warning is one that works and throws something away.
    # A model the orchestrator cannot serve is a warning drawn as an ERROR: the
    # step would fail, but whether it can is the orchestrator's state this
    # minute, and a graph is not refused over a service that may be back in
    # one. `node_problems` puts each problem on the card it is about.
    from backend.api.routes.models import model_warnings
    return {"ok": not problems, "problems": problems,
            "node_problems": pipelines.problem_nodes(problems, nodes),
            "warnings": pipelines.warnings(nodes, edges,
                                           _lowest_level(pipeline_id))
                        + model_warnings(nodes)}


def _lowest_level(pipeline_id: int) -> str | None:
    """The cheapest level this pipeline's group offers — the one no vision
    model may serve (`graph.vision_at`). None where nothing can be read, and
    the warning falls back to the seed's `minimal`."""
    from mpa_corpus import aspects, domains
    conn = connect()
    try:
        levels = aspects.configured_levels(
            conn, pipelines.SEED_LEVELS, domains.of_pipeline(conn, pipeline_id))
        return levels[0]["id"] if levels else None
    except Exception:   # noqa: BLE001 -- a warning, not a reason to fail
        return None
    finally:
        conn.close()


@router.post("/api/admin/pipelines/{pipeline_id}/preview")
def api_preview(pipeline_id: int, body: PipelineGraphRequest,
                request: Request) -> dict:
    """What this change would cost — per step whose fingerprint moves, how many
    items the new step still has to compute: in the analysis scope (the
    estimate) and over every item of the type (the upper bound).

    Off the counter like every other number in the editor
    (`backend.data.counts`): a statement not counted within the deadline comes
    back as None with `counting`, and the page asks again."""
    require_machine(request, DEFAULT_LANG, pipeline_id=pipeline_id)
    conn = connect()
    try:
        until = counts.deadline()

        def count(sql: str, params: list) -> int | None:
            return counts.count(conn, sql, params, until)

        try:
            return pipelines.cost_preview(conn, pipeline_id,
                                          _as_dicts(body.nodes),
                                          _as_dicts(body.edges), count=count)
        except (ValueError, KeyError, counts.CountFailed) as exc:
            raise HTTPException(400, str(exc))
    finally:
        conn.close()


@router.post("/api/admin/pipelines/{pipeline_id}/aspect-preview")
def api_aspect_preview(pipeline_id: int, body: AspectPreviewRequest,
                       request: Request, run: int | None = None,
                       lang: str | None = None) -> dict:
    """What a chosen set of aspects would keep alive.

    The question a person actually has before annotating anything, and the one
    the gate rule is too indirect to answer in the head: it is an inference over
    the whole graph, and at a hundred nodes nobody traces it by eye.

    Three states per node, and the third is the one worth having:

      * `runs`   — the gate intersects the chosen set,
      * `off`    — it does not,
      * `always` — nothing gates it at all, so it runs for every file whatever
        anybody chooses. These are the nodes somebody FORGOT to annotate, and
        they are what eats the saving. A person hunting for why a selective
        project still costs everything is looking for exactly this list.

    A lookup over the graph and nothing else, so its cost does not grow with
    the corpus. It used to carry a backlog per node — a COUNT over every item
    of the node's type — which nothing on the page showed, and the picker asks
    again on every level the pointer rests on. The backlog is the runs page's
    number and stays there.

    Also the two coverage answers, because they are wrong in ways that look
    right: an aspect in the selection that NO node serves (reads as "analysed",
    is nothing), and a node whose input cannot deliver an aspect it is gated for
    (`graph.warnings`, code `aspect_uncovered`). Computed by
    `graph.aspect_runs`; the project page asks the same of the active graph
    through the project (`/api/projects/{id}/aspects/runs`), for whoever
    manages it.
    """
    with _machine_pipeline(request, lang, pipeline_id, run) as (_conn, pipeline):
        pass    # the graph is all this reads; the connection closes first
    return pipelines.aspect_runs(pipeline, body.aspects)


@router.delete("/api/admin/pipelines/{pipeline_id}")
def api_delete_pipeline(pipeline_id: int, request: Request,
                        lang: str | None = None) -> dict:
    require_machine(request, normalize(lang), pipeline_id=pipeline_id)
    conn = connect()
    try:
        domain = domains.of_pipeline(conn, pipeline_id)
        try:
            pipelines.delete(conn, pipeline_id)
        except KeyError:
            raise HTTPException(404, t("err.config.unknown", normalize(lang)))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        active = pipelines.active_pipeline(conn, domain)
        until = counts.deadline(0.0)    # the stream brings the numbers
        return {"pipelines": [_payload(conn, p, active["id"], until)
                              for p in _domain_pipelines(conn, domain)],
                "active_id": active["id"],
                "used_run_id": _used_run_id(conn, domain)}
    finally:
        conn.close()


@router.get("/api/admin/cleanup")
def api_cleanup_preview(request: Request, lang: str | None = None) -> dict:
    """What a cleanup would remove, counted through the very same predicates
    that would remove it.

    Not per pipeline, because the question is not one: what is collectable is
    what NO pipeline references any more, and that is a property of the
    instance. See `graph.gc`."""
    require_admin(request, normalize(lang))
    conn = connect()
    try:
        return {"removes": pipelines.gc(conn, dry_run=True)}
    finally:
        conn.close()


@router.post("/api/admin/cleanup")
def api_cleanup(request: Request, lang: str | None = None) -> dict:
    """Collect now, instead of waiting for the sweep.

    Takes exactly what the sweep takes — the results of steps no pipeline has
    any more — and nothing a live pipeline could still use. What a step of a
    CURRENT pipeline produced stays, intermediates included: those are kept for
    the next run and are invisible to retrieval either way, so keeping them
    costs disk and nothing else."""
    require_admin(request, normalize(lang))
    conn = connect()
    try:
        return {"removed": pipelines.gc(conn)}
    finally:
        conn.close()


@router.post("/api/admin/pipelines/{pipeline_id}/dry-run")
def api_dry_run(pipeline_id: int, body: PipelineDryRunRequest,
                request: Request, lang: str | None = None) -> dict:
    """Run ONE node on ONE real item and return what happened, storing nothing.

    The graph comes from the request, not from the database, so an unsaved edit
    can be tried out. The transaction is rolled back afterwards — a dry run must
    not be able to write a half-finished prompt into the corpus.
    """
    require_machine(request, normalize(lang), pipeline_id=pipeline_id)
    from mpa_corpus import runner

    graph_nodes = _as_dicts(body.nodes)
    edges = _as_dicts(body.edges)
    try:
        keys = pipelines.compute_keys(graph_nodes, edges)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    node = next((n for n in graph_nodes if n["node_id"] == body.node_id), None)
    if node is None:
        raise HTTPException(404, f"unknown node: {body.node_id}")
    node = {**node, "step_key": keys[node["node_id"]]}
    pipeline = {"id": pipeline_id, "name": "dry-run", "nodes":
                [{**n, "step_key": keys[n["node_id"]]} for n in graph_nodes],
                "edges": edges}

    conn = connect()
    try:
        item_id = body.item_id
        if item_id is None:
            candidates = work.next_items(conn, pipeline, node, 1)
            if not candidates:
                # Nothing PENDING is the normal case for a finished step — take
                # any item in scope so the prompt can still be tried.
                item_id = _any_item(conn, pipeline, node)
            else:
                item_id = candidates[0]
        if item_id is None:
            raise HTTPException(400, "no item available for this node")
        started = __import__("time").monotonic()
        try:
            result = runner.run(conn, pipeline, node, [int(item_id)])
        except Exception as exc:   # noqa: BLE001
            conn.rollback()
            return {"ok": False, "item_id": item_id, "error": str(exc)}
        detail = _dry_run_detail(conn, pipeline, node, int(item_id))
        conn.rollback()      # nothing a dry run does may survive
        return {"ok": True, "item_id": item_id,
                "outcome": result.get(int(item_id)),
                "ms": int((__import__("time").monotonic() - started) * 1000),
                **detail}
    finally:
        conn.close()


def _any_item(conn, pipeline: dict, node: dict) -> int | None:
    """Any item this node could read, for trying a step that has nothing left
    pending.

    Off the type's DECLARED storage rather than a map of the three built-ins:
    the kind may be polymorphic (`nodes.ANY_VISUAL`), and then there is no
    input type to look up — the table is whatever the graph resolved the node
    to, a plugin's rows in `items` as readily as `figures`.
    """
    item_type = work.item_type(pipeline, node)
    store = content.storage(item_type)
    where, params = [], []
    if store.where:
        where.append(store.where.format(alias="t"))
        params.extend(store.params)
    # A crop from a DIFFERENT detection is not in scope here either. No source
    # upstream means the items are structural and all of them are.
    if store.step_column:
        source = work.item_source_key(pipeline, node["node_id"], item_type)
        if source:
            where.append(f"t.{store.step_column} = ?")
            params.append(source)
    row = conn.execute(
        f"SELECT t.{store.id_column} AS id FROM {store.table} t"
        + (" WHERE " + " AND ".join(where) if where else "")
        + f" ORDER BY t.{store.id_column} DESC LIMIT 1", params).fetchone()
    return row["id"] if row else None
