"""The DATA STATE a read runs against — a narrow view of one pipeline.

A retrieval has to scope itself: which vectors, which pictures, which
metadata. Rows are keyed by the STEP that produced them, so scoping means
holding a handful of `step_key`s — and that is what this module hands out.
`page_vector_step`, `meta_step` and the rest are looked up once, from the first
node of the matching kind, and every read path takes them as given.

    backend.services.agentgraph.tools   -> resolve_data_state(run_id, config_id)
                                           (the state a turn retrieves against)
    backend.data.search                 -> the primary state's step keys
                                           (`search.shared.with_state`)

It used to be called a model configuration, and it used to be one: until
2026-08-13 a `model_configs` row was a named triple of VLM, metadata and
embedding model, and a read scoped itself by a model NAME. That could not work
once the analysis was a graph — two states can share a model and hold different
results, because what went in was different text. The three model slots that
remain are for the two questions that really are about a model: which one to
embed a QUERY with, so it lands in the same space as the stored vectors, and
which one to name in a display. Everything else scopes by step.

Read-only. Nothing writes through here; a pipeline is edited in the editor.
"""
from __future__ import annotations

import os

from backend.data import connect
from mpa_corpus import fields
from mpa_corpus import graph as pipelines

#: The cross-encoder a data state reranks with when its pipeline names none
#: (2026-11-29: "the reranker as default in every pipeline"). Fusion recalls,
#: the cross-encoder orders, and it is the one judge that reads every
#: candidate the same way whatever level the file was analysed at — so a
#: pipeline that does not say otherwise gets it. Taken only where it is
#: served (`MPA_OPENAI_COMPAT_MODELS` names it); empty switches the default
#: off. A pipeline that says `reranker_model: ""` reranks with nothing.
RERANKER_DEFAULT = os.environ.get("MPA_RERANKER_MODEL",
                                  "qwen3-reranker-8b").strip()


def reranker_of(retrieval_params: dict | None) -> str:
    """The text reranker a data state uses: what its pipeline names (empty
    = none), else RERANKER_DEFAULT where that is served, else none."""
    rp = retrieval_params if isinstance(retrieval_params, dict) else {}
    if "reranker_model" in rp:
        return str(rp.get("reranker_model") or "").strip()
    if not RERANKER_DEFAULT:
        return ""
    from backend.services.llm import compat_service

    return RERANKER_DEFAULT if compat_service(RERANKER_DEFAULT) else ""

RETRIEVAL_MODES = pipelines.RETRIEVAL_MODES
DEFAULT_NAME = pipelines.DEFAULT_NAME

# Which node kind supplies which of the three model slots the facade shows.
_SLOT_KINDS = {
    "vlm_model": "vision.describe",
    "meta_model": "llm.extract",
    "embed_model": "store.item",
}


def _step(pipeline: dict, kind: str) -> str:
    """step_key of the first node of a kind — how a read path scopes itself to
    the primary pipeline's data now that rows are keyed by step and not by
    model. Two pipelines can share an embedding model and still hold different
    vectors (different text underneath), so the model tag is no longer a key."""
    for n in pipeline["nodes"]:
        if n["kind"] == kind:
            return n["step_key"]
    return ""


def _as_config(pipeline: dict) -> dict:
    out = {"id": pipeline["id"], "name": pipeline["name"],
           "retrieval": pipeline["retrieval"],
           "retrieval_params": pipeline.get("retrieval_params") or None,
           "created_at": pipeline["created_at"],
           # Step keys the read paths scope by (the descriptions and, since
           # the document graph, the evidence family). The page and picture
           # vectors are in `vector_channels` below — the scalars stay for the
           # embedding inventory, which shows an operator what a run's vectors
           # are.
           "describe_step": _step(pipeline, "vision.describe"),
           "page_vector_step": _step(pipeline, "store.item"),
           "item_vector_step": _step(pipeline, "store.item"),
           # Whose PROJECTION a keyword search reads and whose facets it
           # filters by. Lists, because a graph publishes once per part type —
           # the same reason `vector_channels` is one. Without them a research
           # pointed at a second pipeline read the primary one's text, which is
           # the half of a data state that was missing while only the primary
           # pipeline was allowed to project at all.
           "text_steps": pipelines.projection_steps(pipeline),
           "attribute_steps": pipelines.attribute_projection_steps(pipeline),
           # WHICH FACTS this state has at all. A field is declared by the step
           # that states it (2026-08-29), so the answer to "what does this
           # corpus know about a file" is a property of the graph and moves
           # when the data state does — which is the whole point: a research
           # pointed at a pipeline that reads contracts is filtered by the
           # facts a contract has, and the filter bar shows those.
           "fields": fields.json(pipeline),
           "evidence_step": _step(pipeline, "docgraph.assemble"),
           "evidence_vector_step": _step(pipeline, "embed.evidence"),
           "visual_vector_step": _step(pipeline, "embed.visual"),
           "visual_model": pipelines.first_model(pipeline, "embed.visual"),
           # Every vector channel the graph computes, one per content type —
           # the list form of `page_vector_step`/`item_vector_step`, each of
           # which could only ever name one. No retrieval path reads the
           # scalars any more.
           "vector_channels": pipelines.vector_channels(pipeline),
           # Every set of pictures the graph MAKES, one per (type, maker) —
           # what a browse of "the graphics in this report" goes through, and
           # what the picture search arms are built from. There used to be a
           # scalar `figure_step` beside it naming the one detection, and it
           # was read wherever the answer was assumed to be a crop.
           "picture_sources": pipelines.picture_sources(pipeline),
           "meta_step": _step(pipeline, "llm.extract")}
    for slot, kind in _SLOT_KINDS.items():
        out[slot] = pipelines.first_model(pipeline, kind)
    # A pipeline may transcribe pages with a vision model and describe figures
    # with none; fall back so the slot is never empty for a display. Asked of
    # the graph and not of a kind name — the step that reads a page as a
    # picture is a plugin's since 2026-08-24, and its kind carries whatever id
    # the deployment registered that plugin under.
    if not out["vlm_model"]:
        out["vlm_model"] = pipelines.first_visual_model(pipeline)
    if not out["embed_model"]:
        out["embed_model"] = pipelines.first_model(pipeline, "store.item")
    return out


def active_config(conn=None) -> dict:
    """The primary pipeline of the asker's group as a data state — what the
    app reads live."""
    from backend.data import access

    own = conn is None
    conn = conn or connect()
    try:
        return _as_config(pipelines.active_pipeline(
            conn, access.current_domain(conn)))
    finally:
        if own:
            conn.close()


def get_config(config_id: int | str | None, conn=None) -> dict:
    """One pipeline as a data state; an unknown/empty id returns the primary
    one, so a stale id can be passed through without failing."""
    own = conn is None
    conn = conn or connect()
    try:
        return _as_config(pipelines.get_pipeline(conn, config_id))
    finally:
        if own:
            conn.close()


def _from_run(conn, run: dict) -> dict:
    """A run as a configuration: the run's OWN GRAPH decides what is retrieved,
    the pipeline row only supplies the name the state is shown under. Never the
    head, and never the two mixed — a state that were half this version's keys
    and half the draft's would answer out of two different corpora at once.

    Only reached for a selectable run (`runs.is_selectable`), which is exactly
    one that has both a pin and that graph."""
    pin = run.get("config") or {}
    out = _as_config(pipelines.get_pipeline(conn, run["pipeline_id"]))
    for key in ("describe_step", "page_vector_step",
                "item_vector_step", "evidence_step", "evidence_vector_step",
                "visual_vector_step", "meta_step",
                "vlm_model", "meta_model", "embed_model", "visual_model"):
        out[key] = pin.get(key, "")
    # The channels, the declarations and the projection keys all come out of
    # the run's OWN graph — never out of the head, which would be worse than
    # nothing: it would retrieve out of vectors this run never made.
    #
    # And never out of the pin either, though the pin carries a copy of all
    # three. A run's graph is the very graph the pin was computed over, so for
    # a correct pin this is the same list, read now instead of then. What
    # reading it now does not preserve is a WRONG one: the maker of a channel
    # was resolved without naming the type until 2026-08-28, so every crop
    # channel ever pinned names the divider, and a copy of a computation is
    # where a fixed bug goes on answering.
    from mpa_corpus import runs as runs_data
    own_graph = runs_data.as_pipeline(conn, run)
    out["vector_channels"] = pipelines.vector_channels(own_graph)
    out["fields"] = fields.json(own_graph)
    out["text_steps"] = pipelines.projection_steps(own_graph)
    out["attribute_steps"] = pipelines.attribute_projection_steps(own_graph)
    # The picture makers stay off the pin for a different reason: a pin is
    # data, and the rename wrote the old scalar `figure_step` out as a list of
    # sources rather than building one at read time — naming a content type in
    # the host, forever, for pictures the host does not make.
    out["picture_sources"] = pin.get("picture_sources") or []
    out["retrieval"] = pin.get("retrieval") or out["retrieval"]
    if "retrieval_params" in pin:
        out["retrieval_params"] = pin.get("retrieval_params") or None
    out["run_id"] = run["id"]
    out["run_number"] = run.get("number")
    return out


#: `resolve_data_state` without a domain named: the asker's.
ASKER = object()


def resolve_data_state(conn=None, run_id: int | str | None = None,
                       config_id: int | str | None = None,
                       as_if: dict | None = None,
                       domain=ASKER, anywhere: bool | None = None) -> dict:
    """The data state a research retrieves against. Four steps, first hit wins:

      1. the RUN the request names — its pin addresses exactly the rows that run
         produced, whatever the graph looks like today,
      2. the pipeline a comparison column names (`config_id`) — its head, which
         is how the lab picks an arm until its ledger learns runs,
      3. the adopted run (app_settings.active_run_id),
      4. the primary pipeline's head, for an install that has not finished a run
         yet.

    A stale, unknown or unpinned run falls through rather than failing — the
    same tolerance get_config() has always had for a stale configuration id.

    `as_if` narrows the state to the holdings as they would be under other
    conditions (`seen_as_if`).

    All of it in one DOMAIN (2026-10-15, `mpa_corpus.domains`): a group reads
    its own analysis. `domain` names it; left out, it is the domain of the
    group the request's asker reads in. A run or pipeline named from another
    domain falls through like a stale one — except for the global admin, whose
    comparison lab sets pipelines of every group side by side (`anywhere`,
    left out: whether the request's asker is that admin; a caller outside any
    request that names no domain is trusted)."""
    own = conn is None
    conn = conn or connect()
    try:
        from mpa_corpus import domains, runs

        from backend.data import access
        viewer = access.current()
        if anywhere is None:
            anywhere = (viewer is None and domain is ASKER) or (
                viewer is not None and (viewer.unrestricted or bool(
                    viewer.user and (viewer.user.get("isAdmin")
                                     or viewer.user.get("is_admin")))))
        if domain is ASKER:
            domain = access.current_domain(conn)

        def mine(pipeline_id) -> bool:
            return anywhere or domains.of_pipeline(conn, pipeline_id) == domain

        run = runs.get_run(conn, run_id)
        if run is not None and runs.is_selectable(run) \
                and mine(run["pipeline_id"]):
            return seen_as_if(_from_run(conn, run),
                              runs.as_pipeline(conn, run), as_if)
        if config_id not in (None, "", 0) and mine(config_id):
            head = pipelines.get_pipeline(conn, config_id)
            return seen_as_if(_as_config(head), head, as_if)
        adopted = runs.used(conn, domain)
        if adopted is not None:
            return seen_as_if(_from_run(conn, adopted),
                              runs.as_pipeline(conn, adopted), as_if)
        head = pipelines.active_pipeline(conn, domain)
        return seen_as_if(_as_config(head), head, as_if)
    finally:
        if own:
            conn.close()


def seen_as_if(state: dict, graph: dict | None, as_if: dict | None) -> dict:
    """A data state narrowed to the holdings AS IF they had been analysed only
    for some aspects, or without what was computed on request.

    `as_if` has two keys, each optional:

    * `aspects` — the names a file would want. What a step outside what they
      open computed is left out (`aspects.open_steps`), per channel: a
      publisher whose text half is shut, a vector channel whose vector half is.
      A published text also needs the aspects of the step whose WORDS it is
      (`item_text.source_step`), which is the row-level half, read by
      `search.shared.as_if_sql`. A preset level is just a named set of these.
    * `requested` — False leaves out what a request computed for a file whose
      scope did not want it (`item_demands`, `in_scope = 0`). What a request
      merely computed before the scheduler got there stays: the run would hold
      it too.

    It can only take away. What the holdings do not have — a level above what
    was computed — is not simulated. And it reaches the retrieval (the keyword
    ladder and the dense arms, through `search_state`); an address read, the
    picture browse and the facets read the state as they always did. A step
    that read another's text as context (metadata over a transcription) counts
    by its own gate: whose words a statement ABOUT a text is built from is not
    recorded.
    """
    if not as_if or graph is None:
        return state
    from mpa_corpus import aspects

    out = dict(state)
    view: dict = {"requested": as_if.get("requested") is not False}
    names = as_if.get("aspects")
    if names is not None:
        granted = frozenset(str(n) for n in names)
        opened = aspects.open_steps(graph, granted)
        embedded = aspects.open_steps(graph, granted, "vector")
        view["aspects"] = sorted(granted)
        view["open"] = sorted(opened)
        out["text_steps"] = [k for k in out.get("text_steps") or []
                             if k in opened]
        channels = []
        for channel in out.get("vector_channels") or []:
            channel = dict(channel)
            if channel.get("source_step") and \
                    channel["source_step"] not in opened:
                continue
            if channel.get("vector_step") not in embedded:
                channel["vector_step"] = ""
            if channel.get("visual_step") not in opened:
                channel["visual_step"] = ""
            if channel["vector_step"] or channel["visual_step"]:
                channels.append(channel)
        out["vector_channels"] = channels
        out["picture_sources"] = [
            source for source in out.get("picture_sources") or []
            if source.get("source_step") in opened]
    out["as_if"] = view
    return out


def search_state(config: dict | None) -> dict:
    """A data state as the search reads it — what rides in the filter dict.

    Two lists out of the dozen keys a state carries, because the retrieval asks
    the projection two questions: whose text is this, and whose facets. The
    rest of a state is for the dense arms and the display, which take it
    directly. `None` for the attribute steps means the LIVE answer, the row the
    primary pipeline writes without a key — what a state pinned before the
    projection was step-keyed has to mean, and what a caller with no state at
    all gets."""
    config = config or {}
    return {"text_steps": list(config.get("text_steps") or []),
            "attribute_steps": list(config.get("attribute_steps") or [])
            or None,
            # Three lists now. The catalogue rides along because every rung of
            # the ladder, the filter compiler and the query language need to
            # know which fields EXIST, and resolving that per rung would ask
            # the database a dozen times for one search — the same reason the
            # step keys ride along rather than being looked up.
            "fields": list(config.get("fields") or []),
            # And a narrowing, where the state is one (`seen_as_if`).
            **({"as_if": config["as_if"]} if config.get("as_if") else {})}


def list_configs(conn=None) -> list[dict]:
    own = conn is None
    conn = conn or connect()
    try:
        return [_as_config(p) for p in pipelines.list_pipelines(conn)]
    finally:
        if own:
            conn.close()


def gc(conn=None, dry_run: bool = False) -> dict[str, int]:
    """Delegates to the pipeline cleanup — same contract as before: what no
    pipeline references any more is deleted, and nothing else. `dry_run` counts
    it instead, through the same predicates."""
    own = conn is None
    conn = conn or connect()
    try:
        return pipelines.gc(conn, dry_run=dry_run)
    finally:
        if own:
            conn.close()
