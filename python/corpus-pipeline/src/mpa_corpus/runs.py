"""Runs — a version of a pipeline, and the thing that actually computes.

A run carries its own graph. That is the whole model, and everything below
follows from it:

  * The head graph in `pipeline_nodes` is a DRAFT. The editor writes it as it
    is edited and nothing computes from it — a draft that started itself is why
    "run this version" was never a thing anybody could ask for.
  * Starting a run snapshots the draft (`graph`, `graph_key`) and sets it
    going. From then on the run computes THAT graph, whatever happens to the
    draft afterwards. An edit takes nothing away from a run any more, which is
    why `supersede` is gone.
  * The run whose `graph_key` equals the draft's is the CURRENT one. When there
    is none, the draft has not been started, and that is a state the runs page
    shows with a button rather than a silence.
  * A run that has computed everything closes as `done`. The ADOPTED one
    reopens itself whenever its graph owes something again — a file arrived,
    a file changed, a stop from before it was adopted — because it is the data
    state every research reads, and that state is kept up to date by itself.
    Every other closed run waits for `resume`.
  * `stop` halts one deliberately. It sticks: a stopped run is not reopened by
    new work, only by a person. The adopted run cannot be stopped — holding
    the data state back is the pipeline's pause, which says so everywhere.
  * A change to the draft reaches a run in one of two ways (2026-10-25):
    `start` takes it as a NEW run beside the old one, which keeps its state;
    `revise` writes it INTO an existing run, which recomputes what changed and
    drops what only its old graph held. The second is how the data state in
    use follows an edit without becoming a different run.

Results are keyed by step, never by run — a run NAMES its keys, it does not own
copies. Two runs that share a step share its results, and that is what makes
going back free and comparison possible: two runs of the same pipeline differ
exactly where an edit re-keyed a step between them.

Adopting a run (`activate`) is a deliberate act, never a consequence of
finishing: which state is the better one is what a comparison is for.

Numbering ("Lauf 1", "Lauf 2") is positional per pipeline, assigned at read
time — the table stores no counter that could go stale.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time

_log = logging.getLogger("mpa_corpus.runs")

OPEN = "running"
DONE = "done"
#: Halted by a person, part way. Resumable, and NOT reopened by new work — a
#: stop is an instruction, and one that new files could undo would not be one.
STOPPED = "stopped"

_FIELDS = ("id, pipeline_id, status, started_at, finished_at, summary, config,"
           " graph, graph_key")
_FIELDS_R = ", ".join(f"r.{c}" for c in _FIELDS.split(", "))

# What a data state is made of: which step each read path filters by. The
# metadata step is pinned although only the models answer for it today — a pin
# is frozen with the graph, so a key not taken then can never be recovered.
# Old pins simply lack the newer keys; readers fall back to "" (no channel).
_PIN_STEPS = {"describe_step": "vision.describe",
              "page_vector_step": "store.item",
              "item_vector_step": "store.item",
              "evidence_step": "docgraph.assemble",
              "evidence_vector_step": "embed.evidence",
              "visual_vector_step": "embed.visual",
              "meta_step": "llm.extract"}

# The model triple the configuration facade shows, derived from the first node
# of each kind — the same lossy view it has always given.
_PIN_MODELS = {"vlm_model": "vision.describe",
               "meta_model": "llm.extract",
               "embed_model": "store.item",
               "visual_model": "embed.visual"}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _decode(row, number: int | None = None) -> dict:
    """A run row with its JSON columns unpacked; a broken one degrades to None
    rather than taking the whole ledger down."""
    run = dict(row)
    if number is not None:
        run["number"] = number
    for field in ("summary", "config", "graph"):
        if run.get(field):
            try:
                run[field] = json.loads(run[field])
            except ValueError:
                run[field] = None
    return run


# --- The graph a run computes -------------------------------------------------

def _aspects_of(node: dict) -> str:
    """A node's aspect declaration, canonically, for `graph_key`. Sorted and
    flattened to a string so that two spellings of the same declaration — a
    bare list and a base-channel map — never read as two versions."""
    from mpa_corpus import aspects as aspect_gates
    parsed = aspect_gates.normalise(node.get("aspects"))
    if not parsed:
        return ""
    return ";".join(f"{c}:{','.join(sorted(v))}"
                    for c, v in sorted(parsed.items()))


def graph_key(graph_nodes: list[dict], edges: list[dict]) -> str:
    """A fingerprint of what a graph COMPUTES — the node ids with their kinds
    and step keys, and the wiring.

    Layout is deliberately not in it (positions, waypoints) and neither is a
    label: moving a card or renaming it changes no result, so it must not make
    the draft look like a different version and ask to be started again.
    """
    body = {
        # `aspects` is in here and NOT in `step_key`, which is the same split
        # the ports have. Annotating changes WHICH FILES a step is computed for,
        # so the draft really is a different version and the runs page should
        # offer to start it — but it changes no step's identity, so starting
        # recomputes nothing (see `pipelines_differ`). A start, not a bill.
        "nodes": sorted((n["node_id"], n["kind"], n.get("step_key") or "",
                         _aspects_of(n))
                        for n in graph_nodes),
        # A precedence only where one is set, so a graph that sets none keeps
        # the key it had before edges could carry one.
        "edges": sorted((e["from_node"], e.get("from_port") or "out",
                         e["to_node"], e.get("to_port") or "in",
                         *((int(e["precedence"]),) if e.get("precedence")
                           else ()))
                        for e in edges),
    }
    raw = json.dumps(body, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def snapshot(pipeline: dict) -> dict:
    """The graph of a pipeline as a run keeps it: nodes, edges, and the two
    retrieval settings, which the pin reads and which live on the pipeline row
    where they could otherwise move under a finished run."""
    return {"nodes": [dict(n) for n in pipeline.get("nodes") or ()],
            "edges": [dict(e) for e in pipeline.get("edges") or ()],
            "retrieval": pipeline.get("retrieval") or "hybrid",
            "retrieval_params": pipeline.get("retrieval_params"),
            # The description its keys were computed with (`mpa_corpus.
            # holdings`): the runner substitutes exactly this text.
            "holdings": pipeline.get("holdings") or ""}


def as_pipeline(conn, run: dict) -> dict | None:
    """The run's graph in the shape everything else takes a pipeline in —
    `work`, `runner`, `graph.warnings`, the payload.

    The id stays the PIPELINE's: a run is a version of that pipeline, and every
    per-pipeline surface (the picker, the name in a log line, the pause switch)
    means the pipeline. What the run adds is `run_id` beside it.
    """
    graph = run.get("graph")
    if not isinstance(graph, dict) or not graph.get("nodes"):
        return None
    row = conn.execute(
        "SELECT id, name, description, paused, domain, created_at, updated_at"
        " FROM pipelines WHERE id = ?", (int(run["pipeline_id"]),)).fetchone()
    if row is None:
        return None
    return {"id": row["id"], "name": row["name"],
            "description": row["description"], "paused": bool(row["paused"]),
            "domain": None if row["domain"] is None else int(row["domain"]),
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "retrieval": graph.get("retrieval") or "hybrid",
            "retrieval_params": graph.get("retrieval_params"),
            "holdings": graph.get("holdings") or "",
            "run_id": int(run["id"]), "run_status": run["status"],
            "nodes": graph["nodes"], "edges": graph["edges"]}


def _step(pipeline: dict, kind: str) -> str:
    """step_key of the first node of a kind, "" when the graph has none."""
    for node in pipeline.get("nodes") or []:
        if node.get("kind") == kind:
            return node.get("step_key") or ""
    return ""


def _pin(pipeline: dict) -> dict | None:
    """The data state this graph computes into — frozen with the graph, at the
    moment the run is started.

    It used to be frozen at CLOSE, because until 0059 the graph could move
    under a run and only the finish had a version to describe. It cannot any
    more, so the pin is written once and never edited — which is also what
    makes a run adoptable while it is still filling up.

    Never raises: a pin that failed would leave a run without a data state
    nobody could ever choose, for a reason no surface could show.
    """
    from mpa_corpus import graph as pipelines
    try:
        pin = {name: _step(pipeline, kind) for name, kind in _PIN_STEPS.items()}
        for slot, kind in _PIN_MODELS.items():
            pin[slot] = pipelines.first_model(pipeline, kind)
        # A pipeline may transcribe pages with a vision model and describe no
        # figure at all — the fallbacks the config facade has always used.
        pin["vlm_model"] = (pin["vlm_model"]
                            or pipelines.first_visual_model(pipeline))
        pin["embed_model"] = (pin["embed_model"]
                              or pipelines.first_model(pipeline, "store.item"))
        # The picture channels as a LIST — see `graph.vector_channels`. Pinned
        # with the rest because a channel is (type, source step, vector step)
        # and all three move when the graph is edited; a run that retrieved
        # against the head's channels would answer out of a state it never
        # computed.
        pin["vector_channels"] = pipelines.vector_channels(pipeline)
        # And the MAKERS as a list, for the same reason.
        pin["picture_sources"] = pipelines.picture_sources(pipeline)
        # Whose PROJECTION this run wrote — the keys a keyword search and a
        # facet filter scope themselves by. Pinned for the same reason the
        # channels are: every pipeline publishes its own reading since
        # 2026-08-26, so "the text of this run" is a step key and not "whatever
        # the primary pipeline shows today".
        pin["text_steps"] = pipelines.projection_steps(pipeline)
        pin["attribute_steps"] = pipelines.attribute_projection_steps(pipeline)
        pin["retrieval"] = pipeline.get("retrieval") or "hybrid"
        if pipeline.get("retrieval_params"):
            pin["retrieval_params"] = pipeline["retrieval_params"]
        pin["pinned_at"] = _now()
        return pin
    except Exception:      # noqa: BLE001 -- a pin must never block a start
        _log.warning("pin failed for pipeline %s", pipeline.get("id"),
                     exc_info=True)
        return None


def is_selectable(run: dict) -> bool:
    """Whether a research can retrieve against this run: it has a pin AND the
    graph that pin was taken over.

    Both, because the graph is what the state is actually read out of — the
    channels it embedded into, the fields it declared, the steps it published
    under. The pin is a copy of that same calculation, kept for the model
    triple the configuration facade shows.

    A running run used to be excluded on the grounds that it was "still
    moving". What moved was the PIN — it was taken from the head at close, so
    before the close there was nothing to point at. A run's graph is frozen
    when it starts now, so its keys are the same on its first slice as on its
    last; what changes while it runs is how much stands under them, which the
    page shows as a number rather than hiding behind a rule.
    """
    return bool(run.get("config")) and isinstance(run.get("graph"), dict)


def current(conn, pipeline_id: int) -> dict | None:
    """The run of the DRAFT — the newest one whose graph is the head graph.

    None means the draft has never been started (or has been edited since),
    which is what puts the start button on the runs page. Undoing an edit
    brings the old run back as the current one, because it is the same graph:
    same keys, same results, nothing to recompute.
    """
    from mpa_corpus import graph as pipelines
    head = pipelines.graph_of(conn, int(pipeline_id))
    if not head["nodes"]:
        return None
    key = graph_key(head["nodes"], head["edges"])
    for run in list_runs(conn, pipeline_id):
        if run.get("graph_key") == key:
            return run
    return None


def list_runs(conn, pipeline_id: int) -> list[dict]:
    """All runs of a pipeline, newest first, each with its ordinal `number`."""
    rows = conn.execute(
        f"SELECT {_FIELDS} FROM pipeline_runs WHERE pipeline_id = ? ORDER BY id",
        (int(pipeline_id),)).fetchall()
    out = [_decode(row, number) for number, row in enumerate(rows, start=1)]
    out.reverse()
    return out


def newest(conn, pipeline_id: int) -> dict | None:
    """The newest run of a pipeline as the editor's dataset button names it —
    id, ordinal and whether it can be adopted — without decoding the whole
    ledger the way `list_runs` does; None while it never ran."""
    row = conn.execute(
        f"SELECT {_FIELDS} FROM pipeline_runs WHERE pipeline_id = ?"
        " ORDER BY id DESC LIMIT 1", (int(pipeline_id),)).fetchone()
    if row is None:
        return None
    number = conn.execute(
        "SELECT COUNT(*) FROM pipeline_runs WHERE pipeline_id = ?",
        (int(pipeline_id),)).fetchone()[0]
    run = _decode(row, int(number))
    return {"id": run["id"], "number": run["number"],
            "selectable": is_selectable(run)}


def list_all(conn) -> list[dict]:
    """Every run of every pipeline, newest first, each with its ordinal number
    and the name of the pipeline it came out of — the ledger the data-state
    pickers read. The pipeline name is the origin badge there, not the choice."""
    rows = conn.execute(
        f"SELECT {_FIELDS_R}, p.name AS pipeline_name"
        f" FROM pipeline_runs r JOIN pipelines p ON p.id = r.pipeline_id"
        f" ORDER BY r.pipeline_id, r.id").fetchall()
    seen: dict[int, int] = {}
    out = []
    for row in rows:
        run = _decode(row)
        number = seen.get(run["pipeline_id"], 0) + 1
        seen[run["pipeline_id"]] = number
        run["number"] = number
        out.append(run)
    out.sort(key=lambda r: int(r["id"]), reverse=True)
    return out


def get_run(conn, run_id: int | str | None) -> dict | None:
    """One run with its ordinal number and decoded pin, or None."""
    if run_id in (None, "", 0):
        return None
    try:
        rid = int(run_id)
    except (TypeError, ValueError):
        return None
    row = conn.execute(f"SELECT {_FIELDS} FROM pipeline_runs WHERE id = ?",
                       (rid,)).fetchone()
    if row is None:
        return None
    run = _decode(row)
    # Same positional numbering as list_runs, without reading the whole ledger.
    run["number"] = conn.execute(
        "SELECT COUNT(*) FROM pipeline_runs WHERE pipeline_id = ? AND id <= ?",
        (int(run["pipeline_id"]), rid)).fetchone()[0]
    return run


def used(conn, domain: int | None = None) -> dict | None:
    """The adopted data state of a domain (`mpa_corpus.domains`) — the run a
    research there retrieves against unless it names another. None while none
    is adopted (or the adopted one lost its pin), which sends the resolution
    back to the domain's primary pipeline's head."""
    run = get_run(conn, used_id(conn, domain))
    return run if run is not None and is_selectable(run) else None


def used_id(conn, domain: int | None = None) -> int | None:
    """The adopted run's id of a domain, without decoding the row — asked once
    per scheduler tick to decide who writes the LIVE projection."""
    from mpa_corpus import domains
    from mpa_corpus import settings as app_settings
    raw = app_settings.get_setting(domains.setting_key("active_run_id", domain),
                                   conn)
    try:
        return int(raw) if raw else None
    except (TypeError, ValueError):
        return None


def adopted_ids(conn) -> set[int]:
    """The adopted run of every domain."""
    from mpa_corpus import domains
    out = {used_id(conn, domain) for domain in domains.known(conn)}
    return {i for i in out if i is not None}


def is_adopted(conn, run_id: int) -> bool:
    """Whether a run is the data state of its domain."""
    return int(run_id) in adopted_ids(conn)


# --- Starting, stopping, resuming ---------------------------------------------

def start(conn, pipeline: dict) -> dict:
    """Snapshot the pipeline's graph and set it computing.

    The one place a run comes into being. It does not stop whatever else is
    running in the same pipeline: two versions may compute side by side (that
    is what a comparison needs), and halting one is `stop`.
    """
    graph = snapshot(pipeline)
    if not graph["nodes"]:
        raise ValueError("an empty graph has nothing to run")
    key = graph_key(graph["nodes"], graph["edges"])
    pin = _pin(pipeline)
    now = _now()
    conn.execute(
        "INSERT INTO pipeline_runs (pipeline_id, status, started_at, graph,"
        " graph_key, config) VALUES (?,?,?,?,?,?)",
        (int(pipeline["id"]), OPEN, now,
         json.dumps(graph, ensure_ascii=False), key,
         json.dumps(pin, ensure_ascii=False) if pin else None))
    conn.commit()
    row = conn.execute(
        "SELECT id FROM pipeline_runs WHERE pipeline_id = ? ORDER BY id DESC"
        " LIMIT 1", (int(pipeline["id"]),)).fetchone()
    _log.info("run started: pipeline %s (graph %s)", pipeline["name"], key)
    # Starting a version is the moment the old keys are done being interesting,
    # so it is the moment to sweep — the operator's button for this is gone.
    # `sweep_retired` and not `gc`: the grace stays, because a start is also
    # the moment somebody is most likely to change their mind, and because a
    # run holds its own graph's keys anyway (`pinned_keys`), so what is
    # collectable here is what no run ever claimed. Never raises — a cleanup
    # that took the start down with it would be a worse trade than a full disk.
    try:
        from mpa_corpus import graph as pipelines
        pipelines.sweep_retired(conn)
    except Exception:      # noqa: BLE001
        _log.warning("cleanup after start failed", exc_info=True)
    return get_run(conn, row["id"])


def resume(conn, run_id: int) -> dict:
    """Put a finished or halted run back to work — on what it never did, and on
    the files that have appeared since. Its graph is untouched: resuming is not
    an edit, it is the same version meeting a bigger corpus."""
    run = get_run(conn, run_id)
    if run is None:
        raise KeyError(run_id)
    if run["status"] == OPEN:
        return run
    # Same as the reopen above: the summary described a run that had ended,
    # and this one has not.
    conn.execute("UPDATE pipeline_runs SET status = ?, finished_at = NULL,"
                 " summary = NULL WHERE id = ?", (OPEN, int(run_id)))
    conn.commit()
    _log.info("run resumed: %s", run_id)
    return get_run(conn, run_id)


def save_target(conn, pipeline_id: int) -> dict | None:
    """The run a SAVE of the draft writes into: the data state in use when it
    is a version of this pipeline, else the pipeline's newest run. None while
    the pipeline never ran — then the only way forward is `start`.

    The adopted run first, because that is the run an edit is usually meant
    for: the results everybody reads, kept in step with the graph that makes
    them. The newest one otherwise, because it is the version the draft was
    last started as."""
    from mpa_corpus import domains
    adopted = get_run(conn, used_id(conn, domains.of_pipeline(conn, pipeline_id)))
    if adopted is not None and int(adopted["pipeline_id"]) == int(pipeline_id):
        return adopted
    listed = list_runs(conn, pipeline_id)
    return listed[0] if listed else None


def revise(conn, run_id: int, pipeline: dict) -> tuple[dict, dict[str, int]]:
    """Write the pipeline's draft INTO an existing run, and set it computing.

    The other half of `start`. A new run keeps the old state beside it; this
    one changes the state itself: the run takes the draft's graph and pin, and
    from the next tick it computes whatever the new graph is missing — a step
    whose parameters moved has a new key and nothing under it yet. What only
    the OLD graph held is dropped straight away (`gc` over those keys), not
    after the day of grace: that grace is for an edit somebody may take back,
    and saving into a run is the decision that the old version is not wanted.
    `gc` never takes a key anything still holds — the draft, another run —
    so a step another version shares keeps its results.

    The run keeps its id, its number and its adoption. A research that named
    it reads the new graph from now on, while the changed steps fill up.

    Returns the run and what was removed, per table.
    """
    from mpa_corpus import graph as pipelines
    run = get_run(conn, run_id)
    if run is None:
        raise KeyError(run_id)
    if int(run["pipeline_id"]) != int(pipeline["id"]):
        raise ValueError("a run takes only its own pipeline's draft")
    graph = snapshot(pipeline)
    if not graph["nodes"]:
        raise ValueError("an empty graph has nothing to run")
    old = run.get("graph") if isinstance(run.get("graph"), dict) else {}
    old_keys = {str(n.get("step_key")) for n in old.get("nodes") or ()
                if n.get("step_key")}
    new_keys = {str(n.get("step_key")) for n in graph["nodes"]
                if n.get("step_key")}
    key = graph_key(graph["nodes"], graph["edges"])
    pin = _pin(pipeline)
    # The summary goes for the same reason it goes on a reopen: it counted the
    # old graph at its end, and this run has neither any more.
    conn.execute(
        "UPDATE pipeline_runs SET status = ?, finished_at = NULL, summary = NULL,"
        " graph = ?, graph_key = ?, config = ? WHERE id = ?",
        (OPEN, json.dumps(graph, ensure_ascii=False), key,
         json.dumps(pin, ensure_ascii=False) if pin else None, int(run_id)))
    conn.commit()
    removed: dict[str, int] = {}
    dropped = old_keys - new_keys
    if dropped:
        try:
            removed = pipelines.gc(conn, keys=dropped)
            pipelines.note_retired(conn)
        except Exception:      # noqa: BLE001 -- the save stands; the sweep catches up
            _log.warning("cleanup after saving run %s failed", run_id,
                         exc_info=True)
    _log.info("run revised: %s (pipeline %s, graph %s, %d step(s) dropped)",
              run_id, pipeline["name"], key, len(dropped))
    return get_run(conn, run_id), removed


def revise_preview(conn, pipeline_id: int) -> dict | None:
    """What saving the pipeline's draft as it stands and revising the run a
    save targets would do, written nowhere: the nodes whose key moves and the
    rows `revise` would drop at once. None while the pipeline never ran.

    The draft's keys are computed again, as `graph.save_graph` computes them,
    so a plugin whose version moved shows here before anything is saved — a
    stored draft keeps the keys it was written with. A key moves for more
    than its own step: keys chain downstream, so a divider's new version
    re-keys everything below it, and `revise` collects all of it at once
    (950,564 rows for a one-line plaintext fix on 2026-12-20)."""
    from mpa_corpus import graph as pipelines, holdings
    target = save_target(conn, pipeline_id)
    if target is None:
        return None
    draft = pipelines.get_pipeline(conn, pipeline_id)
    new = pipelines.compute_keys(
        draft["nodes"], draft["edges"],
        holdings.sentence(pipelines._domain_of_pipeline(conn, pipeline_id)))
    old_graph = target.get("graph") if isinstance(target.get("graph"), dict) else {}
    old = {str(n["node_id"]): str(n.get("step_key") or "")
           for n in old_graph.get("nodes") or ()}
    kinds = {str(n["node_id"]): n["kind"] for n in draft["nodes"]}
    moved = [{"node_id": node, "kind": kinds[node], "from": old.get(node) or None,
              "to": key} for node, key in sorted(new.items())
             if old.get(node) != key]
    live = set(new.values()) | {
        str(r["step_key"]) for r in conn.execute(
            "SELECT step_key FROM pipeline_nodes WHERE pipeline_id != ?",
            (int(pipeline_id),))}
    for row in conn.execute("SELECT id, graph FROM pipeline_runs WHERE id != ?",
                            (int(target["id"]),)):
        try:
            graph = json.loads(row["graph"] or "null")
        except ValueError:
            continue
        if isinstance(graph, dict):
            live.update(str(n["step_key"]) for n in graph.get("nodes") or ()
                        if n.get("step_key"))
    dropped = {k for k in old.values() if k} - set(new.values())
    removed = (pipelines.gc(conn, dry_run=True, keys=dropped, live=live)
               if dropped else {})
    return {"run_id": int(target["id"]), "moved": moved,
            "dropped": sorted(dropped),
            "removed": {t: n for t, n in removed.items() if n}}


def stop(conn, run_id: int) -> dict:
    """Halt a run where it stands. It keeps its graph, its results, its pin AND
    its numbers, so it stays adoptable, resumable and readable — what it loses
    is the slot.

    The numbers are frozen here for the same reason `reconcile` freezes them at
    a close: from this moment the row carries a `finished_at`, and everything
    that reads a run prefers the stored summary once there is one. Without the
    snapshot a halted run answered "no step data recorded for this run" for
    ever, while its results sat under its own step keys the whole time.
    """
    run = get_run(conn, run_id)
    if run is None:
        raise KeyError(run_id)
    if run["status"] != OPEN:
        return run
    if is_adopted(conn, int(run["id"])):
        # It would reopen on the next file anyway (`reconcile`), so a stop
        # here would be a suggestion — and the brake that holds a data state
        # back on purpose is the pipeline's pause.
        raise ValueError("the data state in use keeps itself up to date — "
                         "pause the pipeline to hold it")
    pipeline = as_pipeline(conn, run)
    conn.execute("UPDATE pipeline_runs SET status = ?, finished_at = ?,"
                 " summary = ? WHERE id = ?",
                 (STOPPED, _now(),
                  _snapshot_counts(conn, pipeline) if pipeline else None,
                  int(run_id)))
    conn.commit()
    _log.info("run stopped: %s", run_id)
    return get_run(conn, run_id)


def delete(conn, run_id: int) -> None:
    """Forget a run.

    Refused for the adopted one: deleting the state the tool retrieves against
    would answer every research out of a fallback nobody chose. Adopt another
    first — that is one click and it says what happened.

    The results are not deleted here. They are step-keyed, other runs may share
    them, and what nothing references any more is the cleanup's business —
    which this tells about (`note_retired`) so the day of grace starts now.
    """
    from mpa_corpus import graph as pipelines
    run = get_run(conn, run_id)
    if run is None:
        raise KeyError(run_id)
    if is_adopted(conn, int(run["id"])):
        raise ValueError("the data state in use cannot be deleted — "
                         "adopt another one first")
    conn.execute("DELETE FROM pipeline_runs WHERE id = ?", (int(run_id),))
    conn.commit()
    pipelines.note_retired(conn)
    _log.info("run deleted: %s", run_id)


def counts_now(conn, pipeline: dict) -> dict:
    """Per-node done/total at this moment.

    Frozen into `pipeline_runs.summary` when a run closes, and read live for
    one that has not: a run only got a summary at the moment it finished, so
    the version that is actually computing — the one an operator watches —
    was the one row in the list that could not be opened. The numbers are the
    same numbers; the difference is only whether they still move.
    """
    from mpa_corpus import nodes as node_types
    from mpa_corpus import work
    graph_nodes = []
    for node in pipeline["nodes"]:
        try:
            nt = node_types.get(node["kind"])
        except KeyError:
            continue
        if nt.completion == node_types.C_NONE:
            continue
        try:
            p = work.progress(conn, pipeline, node)
        except Exception:      # noqa: BLE001 -- a snapshot must never block a close
            continue
        # No node id for a label: it is a key, not a name, and the page names
        # an unlabelled step by its kind (`lib/stepTitles`).
        graph_nodes.append({"node_id": node["node_id"],
                            "label": node.get("label") or None,
                            "kind": node["kind"],
                            "done": p["done"], "total": p["total"]})
    return {"captured_at": _now(), "nodes": graph_nodes}


def _snapshot_counts(conn, pipeline: dict) -> str:
    """The same, as the JSON a closing run stores."""
    return json.dumps(counts_now(conn, pipeline), ensure_ascii=False)


def ensure_summary(conn, run: dict) -> dict | None:
    """The stored numbers of a run that has ENDED — counted and frozen now if
    nobody froze them at the time.

    A summary belongs to a close, and the two closes that exist write one. What
    this repairs is the third case: `stop` did not write one until 2026-09-07,
    so every run halted before that answers "no step data recorded" although
    its results have never gone anywhere — a run holds its own step keys
    (`pinned_keys`), which is precisely what the cleanup is forbidden to touch.

    Counted ONCE and written back, rather than read live on every poll: the
    run has ended, so the numbers cannot move again, and a five-second listing
    must not re-tally every closed run in the instance.
    """
    stored = run.get("summary")
    if stored or not run.get("finished_at"):
        return stored
    pipeline = as_pipeline(conn, run)
    if pipeline is None:
        return None         # no graph to count over — nothing to repair
    snapshot = counts_now(conn, pipeline)
    conn.execute("UPDATE pipeline_runs SET summary = ? WHERE id = ?",
                 (json.dumps(snapshot, ensure_ascii=False), int(run["id"])))
    conn.commit()
    _log.info("summary backfilled for run %s", run["id"])
    return snapshot


def reconcile(conn, pipeline: dict, run: dict, pending_total: int,
              adopted: bool = False) -> str | None:
    """Align one run's row with what its graph still owes.

    Two moves, and only two. A running run with nothing pending closes as
    `done`. The ADOPTED run, closed or stopped, with work pending again — a
    file arrived — reopens itself: that is what adopting a state buys, and it is the only
    automatism left in here. A pause does not close a run: a paused pipeline
    still has its work.

    Returns which move it made ("closed", "reopened") or None. The scheduler
    asks: a run reopened in this tick has work nobody has looked at yet, and
    the idle wait after it was fifteen seconds of a new file sitting there
    (2026-10-06).
    """
    status = run["status"]
    if status == OPEN and pending_total == 0:
        conn.execute(
            "UPDATE pipeline_runs SET status = ?, finished_at = ?, summary = ?"
            " WHERE id = ?",
            (DONE, _now(), _snapshot_counts(conn, pipeline), int(run["id"])))
        conn.commit()
        _log.info("run closed: %s (pipeline %s)", run["id"], pipeline["name"])
        return "closed"
    # STOPPED as well: the adopted run cannot be stopped (`stop`), so a stopped
    # one was stopped before it was adopted, and the data state in use is not
    # left behind the corpus by an instruction given to some other version.
    if status in (DONE, STOPPED) and adopted and pending_total > 0:
        # The summary goes with the close it belongs to. It is the count AT
        # THE END, and a run that is computing again has no end — leaving it
        # standing means every reader is shown the moment before the work
        # rather than the work. On a fresh instance that moment is all zeros:
        # the first tick finds nothing pending because nothing has been
        # ingested yet, the run closes on an empty corpus, and the files
        # arriving a minute later reopen it under that snapshot.
        conn.execute("UPDATE pipeline_runs SET status = ?, finished_at = NULL,"
                     " summary = NULL WHERE id = ?", (OPEN, int(run["id"])))
        conn.commit()
        _log.info("run reopened: %s (%d pending, adopted state)",
                  run["id"], pending_total)
        return "reopened"
    return None


def schedulable(conn) -> list[dict]:
    """The runs the worker looks at this tick: everything computing, plus the
    adopted one whatever its status.

    The adopted one is in the list even when it is `done` or `stopped`, and
    that is not a
    wasted counting pass — it is how a file that arrived after the run finished
    is noticed at all. Reopening it is `reconcile`'s call, not this one's.
    """
    rows = conn.execute(
        f"SELECT {_FIELDS} FROM pipeline_runs WHERE status = ? ORDER BY id",
        (OPEN,)).fetchall()
    out = [_decode(row) for row in rows]
    # Every domain's adopted run (`mpa_corpus.domains`).
    for adopted in sorted(adopted_ids(conn)):
        if any(int(r["id"]) == adopted for r in out):
            continue
        run = get_run(conn, adopted)
        if run is not None and run["status"] in (DONE, STOPPED):
            out.append(run)
    return [r for r in out if isinstance(r.get("graph"), dict)]


def activate(conn, run_id: int) -> dict:
    """Adopt a run as THE data state the tool works with.

    Deliberate by construction: a finishing run changes nothing here, because
    whether a new state is better than the one in use is what a comparison run
    answers, not what a timestamp does.

    The primary pipeline follows the adopted run. It has to: which step's
    statements about a file are LIVE is decided by the primary pipeline
    (`store.attributes` → `file_field_values`), so leaving it elsewhere would
    filter a research by one state's facts while retrieving another state's
    parts."""
    from mpa_corpus import domains
    from mpa_corpus import settings as app_settings
    run = get_run(conn, run_id)
    if run is None:
        raise KeyError(run_id)
    if not is_selectable(run):
        raise ValueError("only a pinned run can be adopted")
    # In the domain of its pipeline: a domain adopts among its own runs.
    domain = domains.of_pipeline(conn, run["pipeline_id"])
    app_settings.set_setting(domains.setting_key("active_run_id", domain),
                             str(int(run["id"])), conn)
    app_settings.set_setting(domains.setting_key("active_pipeline_id", domain),
                             str(int(run["pipeline_id"])), conn)
    _log.info("data state adopted: run %s (pipeline %s, domain %s)",
              run["id"], run["pipeline_id"], domain)
    return run


def pinned_keys(conn) -> set[str]:
    """Every step key a run still points at — what the cleanup must keep even
    after no pipeline references it any more.

    A run's own GRAPH, and every node of it rather than the handful the pin
    names: a run that can be resumed has to find the intermediates its
    downstream steps read, and sweeping those would leave a resumable run that
    recomputes its whole corpus. The pin holds a subset of the very same keys,
    taken over this very graph, so there is nothing beside it to walk.
    """
    keys: set[str] = set()
    for row in conn.execute("SELECT graph FROM pipeline_runs"):
        try:
            graph = json.loads(row["graph"] or "null")
        except ValueError:
            continue
        if isinstance(graph, dict):
            keys.update(str(n.get("step_key")) for n in (graph.get("nodes") or ())
                        if n.get("step_key"))
    return keys
