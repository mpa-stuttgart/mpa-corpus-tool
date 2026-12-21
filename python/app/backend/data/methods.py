"""The analysis methods side by side — what each run holds, and how it differs.

A comparison of answers only means something if the states behind them are
what they claim to be. Two questions come before any ranking:

  * Is a run really through? `done == total` is not the same thing: an item
    that exhausted its attempts carries a final `error` row and counts as
    settled (`work.pending_sql`), so a run closes `done` with pages that have
    no vector at all. A closed run also stops seeing the corpus grow — only
    the adopted one reopens for new files — so "done" at the close says
    nothing about the reports that arrived after it. Both are read here from
    the rows: items in scope, still open, finally failed, and the vectors
    actually stored under the step.
  * What is it made of? Which step reads the text a vector is made from, which
    model embeds it, how much text a vector sees, which vector channels exist,
    how retrieval ranks. Derived from the run's OWN graph (`runs.as_pipeline`)
    and never from the head, which may have moved on since.

And one question about the catalog evaluation, which picks a PIPELINE and
retrieves against its head (`configs.resolve_data_state`, step 2): whether that
head is the graph of a run at all, and how much stands under its keys. A
ranking over a head that was edited after its run measures a half-empty index,
and nothing on the ranking would say so.

Read-only. One row per run, because the run is the unit every picker in this
tool offers; the pipeline row supplies the name the method is known by.
"""
from __future__ import annotations

import logging
import threading
import time

from mpa_corpus import content
from mpa_corpus import graph as pipelines
from mpa_corpus import nodes as node_types
from mpa_corpus import runs
from mpa_corpus import work

_log = logging.getLogger("backend.methods")

#: Embedding kinds -> the table their vectors land in. `embed.evidence` counts
#: its progress per document (`doc_evidence_vectors` is its completion marker)
#: while its vectors land per evidence unit in `item_vectors`; what is shown is
#: both, each under its own unit.
VECTOR_TABLES = {"store.item": "item_vectors",
                 "embed.evidence": "item_vectors",
                 "embed.visual": "item_visual_vectors"}

#: How long a computed overview is served again. Counting every run's scope is
#: a pass over the corpus per step; the numbers of a closed run cannot move and
#: an open one is watched on the runs page, not here.
CACHE_S = 60.0

#: How long a request waits for a count it had to start. A corpus of thirteen
#: thousand pages and a dozen runs is minutes of counting, and a request that
#: sat silent for minutes is one every proxy on the way may give up on — so the
#: count runs in a thread of its own, and a request waits only this long before
#: it answers with what there is and `computing: true`. The page asks again.
WAIT_S = 20.0

_state: dict = {"at": 0.0, "payload": None, "thread": None, "error": ""}
_lock = threading.Lock()


# --- Small readers ---------------------------------------------------------------

def _kind(kind: str):
    """The registered node type, or None for a kind this build does not know
    (a plugin that is down, renamed or refused) — one unknown card must not
    take the whole comparison down."""
    try:
        return node_types.get(kind)
    except KeyError:
        return None


def _params(node: dict) -> dict:
    """Effective parameters, or the stored ones for an unknown kind."""
    try:
        return node_types.effective_params(node["kind"], node.get("params") or {})
    except KeyError:
        return dict(node.get("params") or {})


def _model(node: dict) -> str:
    """The model this node spends, "" for none. An unknown kind still names the
    model it was configured with — the card shows it, so should this."""
    if _kind(node["kind"]) is None:
        return str((node.get("params") or {}).get("model") or "")
    return node_types.spends_model(node["kind"], node.get("params")) or ""


def _label(node: dict) -> str:
    return node.get("label") or node["node_id"]


def _count_errors(conn, step_key: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM step_results WHERE step_key = ?"
        " AND outcome = 'error'", (step_key,)).fetchone()
    return int(row["n"] or 0) if row else 0


def _vectors(conn, table: str, step_key: str) -> dict:
    row = conn.execute(
        f"SELECT COUNT(*) AS n, MAX(model) AS model, MAX(dim) AS dim"   # noqa: S608
        f" FROM {table} WHERE step_key = ?", (step_key,)).fetchone()
    if row is None:
        return {"vectors": 0, "vector_model": "", "dim": 0}
    return {"vectors": int(row["n"] or 0), "vector_model": row["model"] or "",
            "dim": int(row["dim"] or 0)}


def _texts(conn, step_key: str, min_chars: int, max_chars: int) -> dict:
    """What a projection published: how many texts, how many too short to be
    worth a vector, how many longer than the vector sees."""
    row = conn.execute(
        "SELECT COUNT(*) AS n,"
        " SUM(CASE WHEN char_count < ? THEN 1 ELSE 0 END) AS short,"
        " SUM(CASE WHEN char_count > ? THEN 1 ELSE 0 END) AS clipped,"
        " AVG(char_count) AS mean"
        " FROM item_text WHERE step_key = ?",
        (max(min_chars, 1), max_chars, step_key)).fetchone()
    if row is None:
        return {"texts": 0, "short": 0, "clipped": 0, "mean_chars": 0}
    return {"texts": int(row["n"] or 0), "short": int(row["short"] or 0),
            "clipped": int(row["clipped"] or 0),
            "mean_chars": int(round(float(row["mean"] or 0)))}


def _readings(conn, step_key: str, item_type: str = "") -> int:
    """Rows a step has stated, of the type a projection publishes. By type
    since 2026-09-28: `text.chunk` states a reading per passage AND records
    the part text it cut under the same key, and the count beside "Passagen"
    is the passages."""
    sql = "SELECT COUNT(*) AS n FROM item_statements WHERE step_key = ?"
    params: list = [step_key]
    if item_type:
        sql += " AND item_type = ?"
        params.append(item_type)
    row = conn.execute(sql, params).fetchone()
    return int(row["n"] or 0) if row else 0


def _progress(conn, pipeline: dict, node: dict, active: bool) -> dict | None:
    """done/total/pending read now, None when the step cannot be counted."""
    if _kind(node["kind"]) is None:
        return None
    try:
        return work.progress(conn, pipeline, node, active=active)
    except Exception:      # noqa: BLE001 -- one step costs its own numbers
        _log.debug("progress failed for %s", node.get("node_id"), exc_info=True)
        _rollback(conn)
        return None


def _unit_of(pipeline: dict, node: dict) -> str:
    """The content type one item of this step's work is."""
    try:
        return work.item_type(pipeline, node)
    except Exception:      # noqa: BLE001
        return ""


# --- One run --------------------------------------------------------------------

def _sources(conn, pipeline: dict, node: dict) -> list[dict]:
    """The steps that offer this projection its text, nearest first — the
    precedence it publishes and embeds by (`work.statement_steps`)."""
    try:
        keys = work.statement_steps(pipeline, node["node_id"])
    except Exception:      # noqa: BLE001
        return []
    by_key = {n.get("step_key"): n for n in pipeline["nodes"]}
    unit = _unit_of(pipeline, node)
    out = []
    for key in keys:
        src = by_key.get(key)
        if src is None:
            continue
        out.append({"node_id": src["node_id"], "kind": src["kind"],
                    "label": _label(src), "model": _model(src),
                    "readings": _readings(conn, key, unit)})
    return out


def _channel_types(pipeline: dict) -> dict[str, str]:
    """Embedding step key -> the content type its vectors are of."""
    out: dict[str, str] = {}
    try:
        channels = pipelines.vector_channels(pipeline)
    except Exception:      # noqa: BLE001
        return out
    for ch in channels:
        for slot in ("vector_step", "visual_step"):
            if ch.get(slot):
                out[ch[slot]] = ch["item_type"]
    return out


def _channels(conn, pipeline: dict, active: bool) -> list[dict]:
    """Every embedding step of a graph with the numbers that say whether it
    is through."""
    types = _channel_types(pipeline)
    out = []
    for node in pipeline["nodes"]:
        kind = node["kind"]
        table = VECTOR_TABLES.get(kind)
        if table is None:
            continue
        key = node.get("step_key") or ""
        params = _params(node)
        embeds = bool(params.get("embed", True))
        progress = _progress(conn, pipeline, node, active) or {}
        entry = {
            "node_id": node["node_id"], "kind": kind, "label": _label(node),
            "step_key": key, "embed": embeds,
            "model": _model(node) or str(params.get("model") or ""),
            "item_type": types.get(key) or _unit_of(pipeline, node),
            "unit": _unit_of(pipeline, node),
            "total": progress.get("total"), "done": progress.get("done"),
            "pending": progress.get("pending"),
            "errors": _count_errors(conn, key) if key else 0,
            "max_chars": params.get("max_chars"),
            "min_chars": params.get("min_chars"),
            "sources": [], "texts": None,
        }
        entry.update(_vectors(conn, table, key) if key and embeds
                     else {"vectors": 0, "vector_model": "", "dim": 0})
        if kind == "store.item":
            entry["sources"] = _sources(conn, pipeline, node)
            if key:
                entry["texts"] = _texts(conn, key,
                                        int(params.get("min_chars") or 0),
                                        int(params.get("max_chars") or 6000))
        out.append(entry)
    return out


#: Ports a step has for its failures. They make no step a branch: a projection
#: with an `error` port routes nothing, and its failures are counted as such.
_FAILURE_PORTS = ("error", "fehler")


def _routers(conn, pipeline: dict) -> list[dict]:
    """Every branching step and how its items left it — for the text spine
    that is how many pages were read by a model and how many off the layer."""
    out = []
    for node in pipeline["nodes"]:
        nt = _kind(node["kind"])
        if nt is None:
            continue
        try:
            ports = [p for p in node_types.outputs_of(node["kind"],
                                                      node.get("params") or {})
                     if p not in _FAILURE_PORTS]
        except KeyError:
            continue
        if len(ports) <= 1 and not nt.dynamic_outputs:
            continue
        outcomes = {r["outcome"]: int(r["n"]) for r in conn.execute(
            "SELECT outcome, COUNT(*) AS n FROM step_results WHERE step_key = ?"
            " AND outcome NOT IN ('attempt', 'error', 'fehler')"
            " GROUP BY outcome",
            (node.get("step_key") or "",))}
        out.append({"node_id": node["node_id"], "kind": node["kind"],
                    "label": _label(node), "outcomes": outcomes})
    return out


def _steps(conn, pipeline: dict, active: bool) -> dict:
    """The whole graph at once: how many steps still owe work or carry final
    failures. Upstream of the vectors this is where a missing reading hides."""
    open_steps = failed_steps = pending = errors = 0
    counted = 0
    for node in pipeline["nodes"]:
        nt = _kind(node["kind"])
        if nt is None or nt.completion == node_types.C_NONE:
            continue
        p = _progress(conn, pipeline, node, active)
        if p is None:
            continue
        counted += 1
        e = _count_errors(conn, node.get("step_key") or "")
        pending += p["pending"]
        errors += e
        open_steps += 1 if p["pending"] else 0
        failed_steps += 1 if e else 0
    return {"counted": counted, "open": open_steps, "failed": failed_steps,
            "pending": pending, "errors": errors}


def _retrieval(pipeline: dict) -> dict:
    rp = pipeline.get("retrieval_params") or {}
    if not isinstance(rp, dict):
        rp = {}
    try:
        pool = int(rp.get("rerank_candidates") or 24)
    except (TypeError, ValueError):
        pool = 24
    return {"mode": pipeline.get("retrieval") or "hybrid",
            "reranker_model": _reranker(rp),
            "rerank_candidates": pool,
            "vl_reranker_model": str(rp.get("vl_reranker_model") or "").strip()}


def _reranker(rp: dict) -> str:
    """What a pipeline reranks with, the house default included
    (`configs.reranker_of`) — or, where this module runs on its own (piped
    into a pod, `tools/methods_report.py`), what the pipeline names."""
    try:
        from backend.data.configs import reranker_of
    except ImportError:
        return str(rp.get("reranker_model") or "").strip()
    return reranker_of(rp)


def _models(pipeline: dict) -> list[dict]:
    """Every model the graph spends, in graph order."""
    out = []
    for node in pipeline["nodes"]:
        model = _model(node)
        if model:
            out.append({"node_id": node["node_id"], "kind": node["kind"],
                        "label": _label(node), "model": model})
    return out


def verdict(entry: dict) -> str:
    """One word for a run: complete, running, incomplete, failures, empty or
    unknown.

    `incomplete` is the case this page exists for: a closed run whose graph
    still owes work — stopped part way, or the corpus grew after it closed.
    Asked of the WHOLE graph, the quantity a run closes on (`owed` on the runs
    page): a page nobody has read yet is not pending for the projection — it
    wants no text and has none, and a text under `min_chars` is out of the
    vector's scope — so the debt of a new report shows upstream, at the step
    that has to read it, and nowhere at the vectors.

    `failures` is the other lie of `done`: everything settled, but some of it
    settled as a final error. Upstream counts too — a page whose reading failed
    for good has no text, so it has no vector either."""
    if not entry.get("graph"):
        return "unknown"
    if entry["status"] == runs.OPEN:
        return "running"
    channels = [c for c in entry["channels"] if c["embed"]]
    steps = entry.get("steps") or {}
    if steps.get("pending") or any(c.get("pending") for c in channels):
        return "incomplete"
    if channels and not any(c["vectors"] for c in channels):
        return "empty"
    if steps.get("errors") or any(c["errors"] for c in channels):
        return "failures"
    return "complete"


def _run_entry(conn, run: dict, used_id: int | None,
               current_ids: set[int]) -> dict:
    rid = int(run["id"])
    entry = {
        "run_id": rid, "number": run.get("number"),
        "pipeline_id": int(run["pipeline_id"]),
        "pipeline": run.get("pipeline_name", ""),
        "status": run.get("status", ""),
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
        "used": used_id == rid, "current": rid in current_ids,
        "selectable": runs.is_selectable(run),
        "graph": False, "channels": [], "routers": [], "models": [],
        "steps": None, "retrieval": None, "node_count": 0, "error": "",
    }
    try:
        pipeline = runs.as_pipeline(conn, run)
        if pipeline is None:
            entry["verdict"] = verdict(entry)
            return entry
        active = used_id == rid
        entry.update({
            "graph": True,
            "node_count": len(pipeline["nodes"]),
            "channels": _channels(conn, pipeline, active),
            "routers": _routers(conn, pipeline),
            "models": _models(pipeline),
            "steps": _steps(conn, pipeline, active),
            "retrieval": _retrieval(pipeline),
        })
    except Exception as exc:      # noqa: BLE001 -- one run costs its own row
        # A run whose graph names something this build cannot read must not
        # take the whole comparison down; it says why, and counts as unknown.
        _log.warning("methods: run %s unreadable", rid, exc_info=True)
        _rollback(conn)
        entry.update(graph=False, channels=[], routers=[], models=[],
                     steps=None, retrieval=None, error=str(exc)[:300])
    entry["verdict"] = verdict(entry)
    return entry


def _rollback(conn) -> None:
    """A failed statement leaves a Postgres transaction aborted, and every
    statement after it fails too — end it before counting the next run."""
    try:
        conn.rollback()
    except Exception:      # noqa: BLE001
        pass


def _head(conn, pipeline: dict, current: dict | None) -> dict:
    """What the catalog evaluation reads for this pipeline: its head.

    When the head IS a run's graph the answer is that run. When it is not —
    the draft was edited after its last start — the head's embedding keys are
    counted directly, because those are the rows a ranking over this pipeline
    retrieves from."""
    out = {"current_run_id": int(current["id"]) if current else None,
           "current_number": current.get("number") if current else None,
           "channels": []}
    if current is not None or not pipeline.get("nodes"):
        return out
    out["channels"] = _channels(conn, pipeline, active=False)
    return out


def _empty() -> dict:
    return {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "used_run_id": None, "active_pipeline_id": None,
            "pipelines": [], "runs": [], "content_types": content.json()}


def compute(conn) -> dict:
    """The overview, counted now."""
    empty = _empty()
    # `list_pipelines` SEEDS an instance that has none — draws the default
    # graph, starts it and adopts it. Looking at a comparison must not be what
    # creates the thing compared, so an empty instance answers empty.
    if conn.execute("SELECT 1 FROM pipelines LIMIT 1").fetchone() is None:
        return empty
    used_id = runs.used_id(conn)
    ledger = runs.list_all(conn)
    heads = []
    current_ids: set[int] = set()
    for pipeline in pipelines.list_pipelines(conn):
        current = runs.current(conn, pipeline["id"])
        if current is not None:
            current_ids.add(int(current["id"]))
            # `current` numbers per pipeline too; take it off the ledger so
            # both lists say the same number.
            current["number"] = next(
                (r.get("number") for r in ledger if int(r["id"]) == int(current["id"])),
                current.get("number"))
        heads.append({"id": pipeline["id"], "name": pipeline["name"],
                      "description": pipeline.get("description") or "",
                      "paused": bool(pipeline.get("paused")),
                      "head": _head(conn, pipeline, current)})
    entries = [_run_entry(conn, run, used_id, current_ids) for run in ledger]

    # Which runs hold the very same vectors: step keys are shared, not copied,
    # so two runs over one unchanged embedding step are one set of vectors.
    owners: dict[str, list[int]] = {}
    for entry in entries:
        for ch in entry["channels"]:
            if ch["step_key"] and ch["embed"]:
                owners.setdefault(ch["step_key"], []).append(entry["run_id"])
    for entry in entries:
        for ch in entry["channels"]:
            ch["shared_with"] = [r for r in owners.get(ch["step_key"], [])
                                 if r != entry["run_id"]]

    active = pipelines.active_pipeline_or_none(conn)
    return {**empty, "used_run_id": used_id,
            "active_pipeline_id": active["id"] if active else None,
            "pipelines": heads, "runs": entries}


def _count(connect) -> None:
    """One count, in a thread of its own; what it leaves is the next answer."""
    try:
        conn = connect()
        try:
            payload = compute(conn)
        finally:
            conn.close()
        with _lock:
            _state.update(payload=payload, at=time.monotonic(), error="")
    except Exception as exc:      # noqa: BLE001 -- the page shows it
        _log.exception("methods: the overview could not be counted")
        with _lock:
            _state["error"] = str(exc)[:300]
    finally:
        with _lock:
            _state["thread"] = None


def overview(connect, fresh: bool = False, wait_s: float = WAIT_S) -> dict:
    """The overview, with `computing` saying whether a count is under way.

    A stale or missing overview starts a count in the background — at most one
    at a time. A request waits up to `wait_s` for it when it has nothing to
    show or asked for fresh numbers; otherwise it answers at once with the last
    count. `connect` opens the count's own connection."""
    with _lock:
        payload, at, thread = _state["payload"], _state["at"], _state["thread"]
        stale = payload is None or fresh or time.monotonic() - at >= CACHE_S
        if stale and thread is None:
            thread = threading.Thread(target=_count, args=(connect,),
                                      name="methods-overview", daemon=True)
            _state.update(thread=thread, error="")
            thread.start()
    if thread is not None and (payload is None or fresh):
        thread.join(wait_s)
    with _lock:
        payload, error = _state["payload"], _state["error"]
        computing = _state["thread"] is not None
    return {**(payload or _empty()), "computing": computing, "error": error}


def reset_cache() -> None:
    """Forget the last count (tests). A count still running finishes into the
    state it finds."""
    with _lock:
        _state.update(at=0.0, payload=None, error="")
