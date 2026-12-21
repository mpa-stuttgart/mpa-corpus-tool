"""Runs: the operational view — every pipeline's runs with the numbers on
their cards, the status strip and one run's view."""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from backend.data import connect, counts
from backend.i18n import normalize, t
from mpa_corpus import content, result_files, work
from mpa_corpus import graph as pipelines
from mpa_corpus import nodes as node_types

from ._common import (
    _domain,
    _domain_pipelines,
    _failure_counts,
    _in_scope,
    _inherits,
    _log,
    _mark_blocked_upstream,
    _require_scope,
    _review_pending_total,
    require_machine,
    router,
)
from .editing import (
    _artefact_of,
    _edge_counts,
)


# --- Runs: the operational view -----------------------------------------------
#
# Read side for EVERY signed-in user (the editor above stays admin-only): which
# pipeline is computing what, how fast, how much is left. One counting pass per
# _RUNS_TTL for the whole process, however many viewers poll. Rates come from
# successive snapshots of the done-counters — no completion table needs a
# timestamp column for this, and a re-keyed step (done falls back to zero)
# simply restarts its history.
#
# The payload carries the drawable graph (positions, ports, edges), because the
# runs page renders the same canvas as the editor — but only display-ready
# fields, never raw params: prompts are admin material.
#
# It also carries the BATCHING (analysis_worker.batching()): the scheduler's
# current ranking with a reason per step, the slice in flight with its progress,
# and the slots of the last hour. Without it the page shows numbers moving and
# leaves the mechanism — one step gets the slot, drains up to batch_size items,
# ranking redone — invisible. Batch sizes and attempt budgets are operating
# parameters, not prompts: they may be read by every signed-in user.

_RUNS_TTL = 3.0

#: How far back the slot strip is served — as far as the scheduler remembers
#: (`SLOT_HISTORY_S`; the last quarter hour slice by slice, the rest folded into
#: spans per step). The number says how far a viewer may zoom OUT, and the strip
#: cannot show an hour it was never sent.
#:
#: Named once because it is asked twice: the list payload and one run's view
#: draw the same strip, and they disagreed. The view asked with the default —
#: one hour — so picking any run other than the one the page opens on silently
#: shortened the strip to a twelfth of its reach, left the axis (which still
#: came from the list) claiming twelve, and took the "all" button away with it,
#: because that button appears only once a bar reaches past the hour.
SLOT_WINDOW_S = 12 * 3600.0         # = scheduler.SLOT_HISTORY_S, asserted
#: How many buckets the strip divides its window into unless it says: about a
#: pixel each of a wide strip. Slices closer than a bucket are one bar on
#: screen anyway, and a twelve-hour history at a thousand slices an hour was
#: five thousand bars sent with every poll and drawn as many components.
SLOT_BUCKETS = 800
_RATE_WINDOW = 600.0            # rate over the last 10 minutes
_runs_lock = threading.Lock()


def _expire_runs() -> None:
    """Drop the cached runs payload and every count, so the next poll sees
    what an action just changed."""
    with _runs_lock:
        _runs_cache.clear()
        counts.expire()
#: Per domain (`mpa_corpus.domains`): a group sees its own pipelines.
_runs_cache: dict[tuple[int | None, int | None], tuple[float, dict]] = {}


def _target_or_404(conn, pipeline: dict, target_kind: str, target_id: int,
                   lang: str) -> None:
    """Refuse one item or file outside the files the pipeline's domain
    analyses, as unknown. Not a stored row, so its file is derived the way
    the database derives it for one (`result_files.FILE_OF`)."""
    clause, params = _in_scope(pipeline, result_files.FILE_OF.format(row="t"))
    if not clause:
        return
    if conn.execute(f"SELECT 1 FROM (SELECT ? AS target_kind, ? AS target_id) t"
                    f" WHERE 1 = 1{clause}",
                    (target_kind, int(target_id), *params)).fetchone() is None:
        raise HTTPException(404, t("err.doc.not_found", lang))


def _file_in_scope(conn, pipeline: dict, file_id: int | None) -> bool:
    if file_id is None:
        return True
    clause, params = _in_scope(pipeline, "?")
    if not clause:
        return True
    return conn.execute(f"SELECT 1 WHERE 1 = 1{clause}",
                        (int(file_id), *params)).fetchone() is not None
_rate_history: dict[tuple[str, str], deque] = defaultdict(deque)


def _node_rate(scope: str, node_id: str, done: int,
               now: float) -> float | None:
    """Items per minute from the snapshot history; None while it cannot know.

    `scope` names the graph the counter belongs to — `run:7` or, for a pipeline
    that has never been started, `draft:2`. Two runs of one pipeline share
    their node ids and not their step keys, so a history kept per pipeline
    would have two counters overwriting each other and a rate that means
    neither."""
    hist = _rate_history[(scope, node_id)]
    if hist and done < hist[-1][1]:
        hist.clear()            # step re-keyed, the old counter is meaningless
    hist.append((now, done))
    cutoff = now - _RATE_WINDOW
    while hist and hist[0][0] < cutoff:
        hist.popleft()
    (t0, d0), (t1, d1) = hist[0], hist[-1]
    if t1 - t0 < 1.0 or d1 <= d0:
        return None
    return round((d1 - d0) / (t1 - t0) * 60.0, 1)


def _draw_run(conn, pipeline: dict, run: dict | None, is_live: bool,
              now: float, batch: dict, until: float | None = None) -> dict:
    """One graph with the operating numbers on it — the run's own graph, or the
    draft when the pipeline has never been started.

    Which graph this is matters more than it looks: a historic run's cards
    carry ITS step keys, so the done/total on them is what that version
    computed and not what the draft would compute. Reading the draft's numbers
    under a historic run's name is the mistake this whole change is about.

    The counts come off the counter (`backend.data.counts`). A node it has not
    counted by `until` carries `null` for done/total/pending and `counting`,
    and the card draws without its bar until the next poll."""
    if until is None:
        until = counts.deadline()
    sched = batch["schedule"]["nodes"]
    run_id = int(run["id"]) if run else None
    # Every slice this run has in flight, by node. With more than one planner
    # slot (`MPA_SCHEDULER_WORKERS`) that is more than one: drawing only the
    # first hid every long model slice behind the cheap step that happened to
    # be registered before it, until it finished. And a node may have several
    # (`MPA_SCHEDULER_STEP_SLICES`): keyed by node alone, they collapsed into
    # one, and the payload said one slice per step whatever was running.
    in_flight: dict[str, list[dict]] = {}
    for s in batch["slices"]:
        if s.get("run_id") == run_id:
            in_flight.setdefault(s["node_id"], []).append(s)
    order = pipelines.topo_order([n["node_id"] for n in pipeline["nodes"]],
                                 pipeline["edges"])
    by_id = {n["node_id"]: n for n in pipeline["nodes"]}
    nodes = []
    for node_id in order:
        node = by_id[node_id]
        try:
            nt = node_types.get(node["kind"])
        except KeyError:
            continue        # a kind whose plugin is gone; the schedule says so
        numbers = _node_numbers(conn, pipeline, node, nt, is_live, now, until,
                                run_id)
        nodes.append(_node_card(conn, pipeline, node, nt, until, numbers,
                                sched.get(f"{run_id}:{node_id}")))
        # Progress inside the running slice: how many of its own items are no
        # longer owed (`work.open_among`, a count over a batch, not over the
        # corpus). A step that commits per item fills up; one that commits at
        # the end stays at zero and then jumps — which is the truth about it,
        # not a display glitch. The ids stay on this side.
        if node_id in in_flight:
            in_flight[node_id] = [_slice_progress(conn, pipeline, node, s,
                                                  is_live)
                                  for s in in_flight[node_id]]
    _mark_blocked_upstream(nodes, pipeline["edges"])
    return {"run_id": run_id,
            "nodes": nodes,
            "edges": [{"from_node": e["from_node"],
                       "from_port": e["from_port"],
                       "to_node": e["to_node"],
                       "to_port": e["to_port"],
                       "waypoints": e.get("waypoints") or [],
                       "precedence": int(e.get("precedence") or 0)}
                      for e in pipeline["edges"]],
            "edge_counts": _edge_counts(conn, pipeline, until),
            "slices": sorted((s for running in in_flight.values()
                              for s in running), key=lambda s: s["seq"])}


def _node_numbers(conn, pipeline: dict, node: dict, nt, is_live: bool,
                  now: float, until: float, run_id: int | None) -> dict:
    """The operating numbers of one card: progress, failures, rate."""
    # Pass-through nodes (source, merge) never pend, but the canvas needs
    # them — without them the edges dangle.
    if nt.completion == node_types.C_NONE:
        return {"prog": {"total": 0, "done": 0, "pending": 0},
                "counting": False, "count_error": None, "errors": 0,
                "retrying": 0, "rate": None, "eta_s": None}
    count_error = None
    try:
        prog = counts.progress(conn, pipeline, node, is_live, until)
    except Exception as exc:   # noqa: BLE001 -- a broken draft must still render
        # Said, not drawn as 0/0 and not as "still counting": on 8040
        # a count that failed read exactly like one that was slow, and
        # that cost hours.
        count_error = str(exc)[:300] or exc.__class__.__name__
        prog = None
    fails = _failure_counts(conn, pipeline, node, until)
    out = {"count_error": count_error, "errors": fails["error"],
           "retrying": fails["attempt"]}
    if prog is None:
        return {**out, "counting": True,
                "prog": {"total": None, "done": None, "pending": None},
                "rate": None, "eta_s": None}
    scope = f"run:{run_id}" if run_id else f"draft:{pipeline['id']}"
    rate = _node_rate(scope, node["node_id"], prog["done"], now)
    eta_s = (int(prog["pending"] / rate * 60)
             if rate and prog["pending"] else None)
    return {**out, "counting": False, "prog": prog, "rate": rate,
            "eta_s": eta_s}


def _node_card(conn, pipeline: dict, node: dict, nt, until: float,
               numbers: dict, sched: dict | None) -> dict:
    """One card of the run canvas: what the node is, and its numbers."""
    # What this NODE spends, not what its kind can: a `store.item` with
    # its vector half off names no model, and the card must not offer one
    # — the brake reads the same answer (`nodes.spends_model`).
    model = node_types.spends_model(node["kind"], node["params"])
    return {"node_id": node["node_id"],
            "label": node.get("label") or None,
            "kind": node["kind"],
            "pos_x": node["pos_x"], "pos_y": node["pos_y"],
            "input_type": nt.input_type,
            "output_type": nt.output_type or nt.input_type,
            # The RESOLVED type, beside the declared one: a facet
            # names a question and the topology answers it, and a
            # card that printed `*described` named nothing a person
            # can look for.
            "item_type": _artefact_of(pipeline, node),
            "makes": nt.output_type or "",
            # The in-ports by NAME, not a boolean. A projection
            # has two and the run canvas has to route an edge to the
            # one it lands on, or both of its inbound connections
            # end at the same anchor.
            "inputs": list(nt.inputs),
            "reads_source": nt.reads_source,
            "ports": node_types.outputs_of(node["kind"],
                                           node["params"]),
            "model": model,
            "trackable": nt.completion != node_types.C_NONE,
            # Whose answer a person may revise. Declared rather than
            # spelled in the browser: the panel used to test the kind
            # against `human.review`, which is how the second review
            # kind (`human.attributes`) arrived with a queue nothing
            # offered a way into.
            "revisable": nt.revisable,
            # Decided by the machine, nobody has looked. Not the
            # step's `pending`: since 2026-08-28 a review step
            # settles every item it is given, so its backlog is
            # ordinary work and its QUEUE is what it left behind.
            "reviews_pending": _reviews_pending_of(
                conn, pipeline, node, nt, until),
            **numbers["prog"], "counting": numbers["counting"],
            "count_error": numbers["count_error"],
            "errors": numbers["errors"], "retrying": numbers["retrying"],
            "rate_per_min": numbers["rate"], "eta_s": numbers["eta_s"],
            # Why this step has the slot, or why it has not.
            "sched": sched}


def _slice_progress(conn, pipeline: dict, node: dict, slice_: dict,
                    is_live: bool) -> dict:
    """A running slice with how many of its own items are done."""
    slice_ = dict(slice_)
    item_ids = slice_.pop("item_ids", None) or []
    try:
        still = work.open_among(conn, pipeline, node, item_ids,
                                active=is_live)
    except Exception:   # noqa: BLE001 -- a figure for the display
        still = len(item_ids)
    return {**slice_, "done": max(
        0, min(int(slice_["size"]), len(item_ids) - still))}


def _owed(conn, run: dict, adopted_id: int | None,
          until: float) -> int | None:
    """What this run's version still has to compute, for the runs the question
    arises for — None where it does not.

    It arises because the resume button hangs on it. A closed version that owes
    nothing would reopen, be counted once and close again: a button whose whole
    effect is a new finish timestamp. A run that is computing is not asked (it
    shows the stop button), and neither is one with no graph to resume.
    Not counted yet is None too: the row shows the generic resume hint until
    the counter has every node of the graph.
    """
    from mpa_corpus import runs as runs_data
    if run["status"] == runs_data.OPEN:
        return None
    pipeline = runs_data.as_pipeline(conn, run)
    if pipeline is None:
        return None
    # `active` decides who writes the live projection, so it is part of what a
    # step still owes — the same flag the scheduler's ledger counts under.
    is_live = adopted_id is not None and int(run["id"]) == adopted_id
    try:
        return counts.pending_total(conn, pipeline, is_live, until)
    except Exception:      # noqa: BLE001 -- the page renders either way
        _log.warning("owed count failed for run %s", run.get("id"),
                     exc_info=True)
        return None


def _live_summary(conn, run: dict, until: float) -> dict | None:
    """Per-node done/total for a run that has not finished, None for one that
    has nothing to count.

    A run got its summary at the moment it closed, so the version actually
    computing — the one an operator watches — was the single row in the list
    that could not be opened. Same numbers, read now instead of read back;
    the only difference is that they still move.

    Off the run's OWN graph (0059), not the draft's: a row that opened to the
    draft's node names under an older run's heading would be the exact lie
    `?run=` exists to prevent."""
    from mpa_corpus import runs as runs_data
    if conn is None:
        return None
    try:
        pipeline = runs_data.as_pipeline(conn, run)
        if pipeline is None:
            return None
        # Live or not, as the scheduler counts it: the backlog answers a
        # publishing step only for the flag it was asked under.
        adopted = runs_data.used_id(conn, pipeline.get("domain"))
        return counts.counts_now(conn, pipeline, until,
                                 active=adopted is not None
                                 and int(run["id"]) == int(adopted))
    except Exception:                       # noqa: BLE001
        # One unreadable run costs its own panel, not the whole list.
        _log.debug("live summary: run %s unreadable", run.get("id"),
                   exc_info=True)
        return None


def _ended_summary(conn, run: dict) -> dict | None:
    """The stored numbers of a finished run, backfilled where a close forgot to
    write them. See `runs.ensure_summary` — the results are still there, only
    the snapshot over them was missing."""
    from mpa_corpus import runs as runs_data
    if conn is None:
        return run.get("summary")
    try:
        return runs_data.ensure_summary(conn, run)
    except Exception:                       # noqa: BLE001
        # One unreadable run costs its own numbers, not the whole list.
        _log.debug("summary backfill: run %s unreadable", run.get("id"),
                   exc_info=True)
        return run.get("summary")


def _run_row(run: dict, current_id: int | None, owed: int | None,
             conn=None, until: float | None = None) -> dict:
    """One run as the page lists it. `selectable` is what makes a row more than
    history: that run can be adopted as the data state. The pin itself stays
    inside — which step keys a state consists of is nothing the page has to
    know. `current` says it is the version the draft would start, `owed` how
    much resuming it would find to do."""
    from mpa_corpus import runs as runs_data
    return {**{k: run.get(k) for k in ("id", "number", "status", "started_at",
                                       "finished_at")},
            # A stored summary belongs to a run that has ENDED — it is the
            # count at the close. While one is open the numbers move, so they
            # are read now, and a row left over from an earlier close is not
            # preferred to them. Both halves matter: `reconcile` clears it on
            # reopen, and this reads live whatever is in the column. A closed
            # run that has none gets one counted and written back ONCE
            # (`ensure_summary`) — the numbers of an ended run cannot move, so
            # that is a repair rather than the live tally this deliberately
            # does not do for runs nobody is watching.
            # The numbers of a run that is still computing are read when
            # its row is opened (`/runs/{id}/summary`), not on every poll:
            # counting every open run's every step was paid for rows nobody
            # had unfolded (2026-12-18).
            "summary": (_ended_summary(conn, run) if run.get("finished_at")
                        else None),
            "graph_key": run.get("graph_key"),
            "current": current_id is not None and int(run["id"]) == current_id,
            "owed": owed,
            "selectable": runs_data.is_selectable(run)}


def _default_run(runs_list: list[dict], current_id: int | None,
                 adopted_id: int | None) -> dict | None:
    """Which run a pipeline opens on: the version of the draft, else the
    adopted state, else the newest there is. Nothing means the pipeline has
    never been started, and then the DRAFT is drawn — with the button that
    starts it, because a graph with no numbers on it and no explanation is the
    silence this replaced."""
    for run in runs_list:
        if current_id is not None and int(run["id"]) == current_id:
            return run
    for run in runs_list:
        if adopted_id is not None and int(run["id"]) == adopted_id:
            return run
    return runs_list[0] if runs_list else None


def _runs_payload(conn, now: float, domain: int | None = None,
                  focus: int | None = None) -> dict:
    """Every pipeline of the domain, the one on screen drawn.

    `focus` names the pipeline the page shows, else the primary one is drawn.
    The others are a row of the picker (`_picker_row`): drawing every graph of
    a group with its counters on every poll was paid for pictures nobody was
    looking at (2026-12-18)."""
    from mpa_corpus import runs as runs_data
    from mpa_corpus import scheduler as analysis_worker
    # The schedule and the slices in flight. The slots that have run are not
    # in the poll: the strip asks for them at its own width
    # (`/runs/{id}/slots`).
    batch = analysis_worker.batching(window_s=0)
    active = pipelines.active_pipeline(conn, domain)
    adopted_id = runs_data.used_id(conn, domain)
    plist = [active] + [p for p in _domain_pipelines(conn, domain)
                        if p["id"] != active["id"]]
    drawn_id = (focus if any(p["id"] == focus for p in plist)
                else active["id"])
    # One wait for the whole page, not one per pipeline: what the counter has
    # not reached by then is drawn as counting and arrives with the next poll.
    until = counts.deadline()
    out = [(_drawn_row(conn, p, adopted_id, now, batch, until)
            if p["id"] == drawn_id else _picker_row(p))
           | {"active": p["id"] == active["id"]}
           for p in plist]
    adopted = runs_data.used(conn, domain)
    # The content types travel with the payload for the same reason model and
    # ports do: the runs page is signed-in, not admin, so it cannot reach the
    # node-types route — and a node's type has to arrive named, not as an id
    # the page would need a translation for.
    return {"pipelines": out,
            "models_paused": batch["schedule"]["models_paused"],
            "window_s": SLOT_WINDOW_S,
            "content_types": content.json(),
            "used_run_id": adopted["id"] if adopted else None,
            "inherits": _inherits(conn, domain)}


def _picker_row(p: dict) -> dict:
    """A pipeline that is not on screen: what the picker shows of it."""
    return {"id": p["id"], "name": p["name"], "paused": bool(p.get("paused")),
            "drawn": False, "node_count": len(p["nodes"]),
            "draft_key": None, "current_run_id": None, "runs": [],
            "run_id": None, "nodes": [], "edges": [], "edge_counts": {},
            "slices": []}


def _drawn_row(conn, p: dict, adopted_id: int | None, now: float,
               batch: dict, until: float) -> dict:
    """The pipeline on screen: its runs, and the graph it opens on with the
    operating numbers on it."""
    from mpa_corpus import runs as runs_data
    runs_list = runs_data.list_runs(conn, p["id"])
    current = runs_data.current(conn, p["id"])
    current_id = int(current["id"]) if current else None
    countable = {int(r["id"]) for r in runs_list[:2] if r.get("finished_at")}
    if adopted_id is not None:
        countable.add(adopted_id)
    shown = _default_run(runs_list, current_id, adopted_id)
    drawn = runs_data.as_pipeline(conn, shown) if shown else None
    is_live = (shown is not None and adopted_id is not None
               and int(shown["id"]) == adopted_id)
    view = _draw_run(conn, drawn or p, shown if drawn else None, is_live,
                     now, batch, until)
    return {"id": p["id"], "name": p["name"],
            "paused": bool(p.get("paused")),
            "drawn": True, "node_count": len(p["nodes"]),
            # The draft's fingerprint. `current_run_id` is null when the draft
            # has not been started — which is a state with a button on it, not
            # an absence.
            "draft_key": runs_data.graph_key(p["nodes"], p["edges"]),
            "current_run_id": current_id,
            # `owed` hangs on the resume button and costs one COUNT per node.
            # Counting it for EVERY historical run made this payload
            # O(runs × nodes); resume matters for the newest closed versions
            # and the adopted one, so only those are counted — the rest show
            # the generic resume hint (None).
            "runs": [_run_row(r, current_id,
                              (_owed(conn, r, adopted_id, until)
                               if int(r["id"]) in countable else None),
                              conn, until)
                     for r in runs_list],
            **view}


@router.get("/api/pipelines/runs")
def api_runs(request: Request, lang: str | None = None,
             scope: str | None = None, pipeline: int | None = None) -> dict:
    """The runs page: every pipeline with its run history and, per node of the
    run it opens on, live done/total/pending plus rate, remaining time and its
    place in the scheduler's ranking; per run the slice in flight and the slots
    of the last hour. Open — watching the machine work is not an admin
    privilege, and steering it (every route under /api/admin) still is."""
    _require_scope(request, normalize(lang), scope)
    conn = connect()
    try:
        domain = _domain(conn, scope)
    finally:
        conn.close()
    key = (domain, pipeline)
    with _runs_lock:
        ts, cached = _runs_cache.get(key, (0.0, None))
        now = time.monotonic()
        if cached is not None and now - ts < _RUNS_TTL:
            return cached
        conn = connect()
        try:
            payload = _runs_payload(conn, now, domain, pipeline)
        finally:
            conn.close()
        _runs_cache[key] = (now, payload)
        for old, (when, _) in list(_runs_cache.items()):
            if now - when > 60:
                _runs_cache.pop(old, None)
        return payload


def _open_reviews(conn, domain: int | None = None) -> list[dict]:
    """Every review step with something waiting in it, across every run of
    every pipeline.

    Read off `NodeType.revisable` and not off a kind's name — the same fix its
    sibling `_reviews_pending_of` already had. A name check here meant the
    second review kind (`human.attributes`, 2026-08-31) filled a queue nothing
    counted, and a plugin's would never have been counted at all.

    Over the RUNS and not over the drafts since 0059: a queue belongs to the
    version that filled it, and a draft nobody started has a review node whose
    step key nothing has ever reached. Reading the drafts would have shown the
    right label over a count of zero — or, worse, over the count of an older
    version that happens to share the key.

    Deduplicated by step key: two runs that share a step share its queue, and
    deciding an item in one decides it in both. The row keeps the newest run
    that holds it, because that is where the click should land.

    Not gated on a run being open: the review step is the one step no run ever
    finishes — the worker never picks it up — so its backlog outlives the run
    that produced it. Reading it from the rail's poll is what makes the queue
    visible from a page that is not the runs page.

    Guarded per node all the same. Not because a known case throws — the item
    type resolves through a fallback when nothing upstream answers — but
    because this reads whatever graphs an instance happens to have saved, from
    a poll that every page makes. One unreadable run must cost its own row, not
    everybody else's backlog."""
    from mpa_corpus import runs as runs_data
    out: dict[str, dict] = {}
    until = counts.deadline()
    for run in runs_data.list_all(conn):
        pipeline = runs_data.as_pipeline(conn, run)
        if pipeline is None or pipeline.get("domain") != domain:
            continue
        for node in pipeline["nodes"]:
            try:
                if not node_types.get(node["kind"]).revisable:
                    continue
            except KeyError:
                continue        # a kind whose plugin is gone owes no queue
            key = node.get("step_key") or ""
            if key in out:
                continue
            try:
                pending = _review_pending_total(conn, pipeline, node, key,
                                                until)
            except Exception:                       # noqa: BLE001
                _log.debug("review census: run %s/%s unreadable",
                           run["id"], node["node_id"], exc_info=True)
                continue
            if pending:
                out[key] = {"pipeline_id": int(pipeline["id"]),
                            "pipeline_name": pipeline["name"],
                            "run_id": int(run["id"]),
                            "node_id": node["node_id"],
                            "label": node.get("label") or None,
                            "pending": int(pending)}
    rows = sorted(out.values(), key=lambda r: -r["pending"])
    return rows


def _reviews_pending_of(conn, pipeline: dict, node: dict, nt,
                        until: float | None = None) -> int:
    """How many of this step's items are decided and unseen, 0 for a step
    nobody reviews.

    Read off `NodeType.revisable` and not off the kind's name, so a step a
    plugin contributes gets the same amber dot without anything central
    learning what it is called."""
    if not nt.revisable:
        return 0
    try:
        return _review_pending_total(conn, pipeline, node,
                                     node.get("step_key") or "", until)
    except Exception:                       # noqa: BLE001
        # One unreadable node costs its own number, not the whole canvas.
        _log.debug("review census: node %s unreadable", node.get("node_id"),
                   exc_info=True)
        return 0


def _runs_status(conn, domain: int | None = None) -> dict:
    """The rail's bits. `open`: some pipeline has an open run — the button
    shows. `computing`: the machine is actually moving work — a slice
    in flight or a runnable candidate in the published schedule, in a
    pipeline whose run is open and not paused — the dot pulses. `held`:
    everything open is braked (pipelines paused, or both master brakes on).
    Open but neither: the remaining steps merely wait (manual step, cold
    model below its minimum batch) — the pulse follows the movement on the
    canvas, not the bookkeeping of open work.

    `reviews` is the fourth, and it is deliberately NOT one of the three:
    waiting for a person is not the machine working, so it neither opens a run
    nor pulses the dot. It shows the button on its own, though — a queue that
    only appears while some other step happens to be running is a queue nobody
    finds."""
    from mpa_corpus import runs as runs_data
    from mpa_corpus import scheduler as analysis_worker
    same = "p.domain IS NULL" if domain is None else "p.domain = ?"
    rows = conn.execute(
        "SELECT p.id, p.paused FROM pipeline_runs r"
        " JOIN pipelines p ON p.id = r.pipeline_id"
        f" WHERE r.status = ? AND {same}",
        (runs_data.OPEN, *(() if domain is None else (domain,)))).fetchall()
    batch = analysis_worker.batching()
    active = {int(r["id"]) for r in rows if not r["paused"]}
    runnable = {int(e["pipeline_id"])
                for e in batch["schedule"]["nodes"].values()
                if e.get("reason") is None}
    slice_ = batch["slice"]
    moving = set(active & runnable)
    if slice_ and int(slice_["pipeline_id"]) in active:
        moving.add(int(slice_["pipeline_id"]))
    models_paused = bool(batch["schedule"]["models_paused"])
    reviews = _open_reviews(conn, domain)
    return {"open": bool(rows), "computing": bool(moving),
            "held": bool(rows) and (models_paused or not active),
            # WHICH pipelines are moving, not just whether any is. The pipeline
            # picker marks its rows from this: on an instance with more than one
            # graph, "something is running" is only half an answer, and the
            # other half was reachable nowhere without opening each in turn.
            "computing_pipelines": sorted(moving),
            "reviews": reviews,
            "reviews_pending": sum(r["pending"] for r in reviews)}


_STATUS_TTL = 10.0
_status_lock = threading.Lock()
_status_cache: dict[int | None, tuple[float, dict]] = {}


@router.get("/api/pipelines/runs/status")
def api_runs_status(request: Request, lang: str | None = None,
                    scope: str | None = None) -> dict:
    """The sidebar rail's poll from every page: it decides whether the runs
    button shows at all, whether its dot pulses, and which review queues are
    waiting for a person. Open like the full payload, but it reads only
    the run rows and one count per review step — none of the counting pass.

    Cached like the full payload: this is polled every 15 s from EVERY open
    page of every user, and the review counts behind it walk all runs."""
    _require_scope(request, normalize(lang), scope)
    conn = connect()
    try:
        domain = _domain(conn, scope)
    finally:
        conn.close()
    with _status_lock:
        ts, cached = _status_cache.get(domain, (0.0, None))
        now = time.monotonic()
        if cached is not None and now - ts < _STATUS_TTL:
            return cached
        conn = connect()
        try:
            payload = _runs_status(conn, domain)
        finally:
            conn.close()
        _status_cache[domain] = (now, payload)
        return payload


_run_view_cache: dict[int, tuple[float, dict]] = {}
# Its own lock: the listing holds `_runs_lock` while it draws, and a run
# somebody clicked must not wait behind every pipeline of the page.
_run_view_lock = threading.Lock()


@router.get("/api/pipelines/runs/view/{run_id}")
def api_run_view(run_id: int, request: Request, lang: str | None = None) -> dict:
    """One run's graph with the operating numbers on it.

    The list payload draws the run a pipeline OPENS on (the draft's version,
    else the adopted state, else the newest). Picking another one asks here,
    because the numbers on the cards are that version's — its step keys, its
    done and pending. Cached per run for the same few seconds as the list: a
    counting pass is a counting pass whoever asked for it."""
    require_machine(request, normalize(lang), run_id=run_id)
    lang = normalize(lang)
    from mpa_corpus import runs as runs_data
    from mpa_corpus import scheduler as analysis_worker
    now = time.monotonic()
    with _run_view_lock:
        cached = _run_view_cache.get(int(run_id))
        if cached is not None and now - cached[0] < _RUNS_TTL:
            return cached[1]
    conn = connect()
    try:
        run = runs_data.get_run(conn, run_id)
        if run is None:
            raise HTTPException(404, t("err.run.unknown", lang))
        pipeline = runs_data.as_pipeline(conn, run)
        if pipeline is None:
            raise HTTPException(404, f"run {run_id} carries no graph")
        adopted = runs_data.used_id(conn, pipeline.get("domain"))
        view = _draw_run(conn, pipeline, run,
                         adopted is not None and int(run["id"]) == adopted,
                         now,
                         analysis_worker.batching(window_s=0),
                         counts.deadline())
        payload = {"pipeline_id": int(run["pipeline_id"]), **view}
    finally:
        conn.close()
    with _run_view_lock:
        _run_view_cache[int(run_id)] = (now, payload)
        # A ledger that only grows would keep a graph per run somebody once
        # clicked. Trimmed against the runs that are still being asked about.
        for key, (ts, _) in list(_run_view_cache.items()):
            if now - ts > 60:
                _run_view_cache.pop(key, None)
    return payload


def binned_slots(slots: list[dict], bucket_s: float) -> list[dict]:
    """The strip's bars at the resolution it is drawn at: per step, the slots
    that lie within `bucket_s` of each other (or overlap, several slices of one
    step) merged into one bar. A failed slot merges only with failed ones, so
    red stays visible; failed bars come last, to be drawn on top."""
    bars: list[dict] = []
    last: dict[tuple, dict] = {}
    for slot in sorted(slots, key=lambda x: -x["started_ago_s"]):   # oldest first
        key = (slot["node_id"], bool(slot.get("error")))
        end_ago = slot["started_ago_s"] - slot["dur_s"]
        bar = last.get(key)
        if bar is not None and slot["started_ago_s"] >= bar["_end_ago"] - bucket_s:
            bar["_end_ago"] = min(bar["_end_ago"], end_ago)
            bar["items"] += slot["items"]
            bar["done"] += slot["done"]
            bar["slices"] += slot.get("slices", 1)
            continue
        bar = {"node_id": slot["node_id"], "label": slot.get("label"),
               "started_ago_s": slot["started_ago_s"], "items": slot["items"],
               "done": slot["done"], "error": bool(slot.get("error")),
               "slices": slot.get("slices", 1), "_end_ago": end_ago}
        bars.append(bar)
        last[key] = bar
    for bar in bars:
        bar["dur_s"] = round(bar["started_ago_s"] - bar.pop("_end_ago"), 2)
    return sorted(bars, key=lambda b: b["error"])


@router.get("/api/pipelines/runs/{run_id}/slots")
def api_run_slots(run_id: int, request: Request, window_s: float = SLOT_WINDOW_S,
                  buckets: int = SLOT_BUCKETS, node: str | None = None,
                  limit: int = 8, lang: str | None = None) -> dict:
    """The slots one run has had, for the strip: over `window_s` (at most the
    scheduler's memory), merged into `buckets` columns. Asked by the strip at
    its own pace, never with the poll. `span_s` is how far back the run's
    history reaches at all, which decides whether "all" is worth a button.

    With `node`, one step's own last `limit` slices instead, newest first and
    as they ran — the step panel's list of how it was batched."""
    require_machine(request, normalize(lang), run_id=run_id)
    from mpa_corpus import scheduler as analysis_worker
    window = min(max(60.0, float(window_s)), SLOT_WINDOW_S)
    columns = min(max(50, int(buckets)), 4000)
    mine = [x for x in analysis_worker.batching(window_s=SLOT_WINDOW_S)["slots"]
            if x.get("run_id") == run_id]
    if node is not None:
        own = sorted((x for x in mine if x["node_id"] == node),
                     key=lambda x: x["started_ago_s"])
        return {"run_id": run_id, "node_id": node,
                "slots": own[:min(max(1, int(limit)), 100)]}
    shown = [x for x in mine if x["started_ago_s"] - x["dur_s"] < window]
    return {"run_id": run_id, "window_s": window,
            "span_s": max((x["started_ago_s"] for x in mine), default=0.0),
            "slots": binned_slots(shown, window / columns)}


@router.get("/api/pipelines/runs/{run_id}/summary")
def api_run_summary(run_id: int, request: Request,
                    lang: str | None = None) -> dict:
    """One run's per-step done/total — counted now for a run still computing,
    the frozen count of one that has ended. Asked when its row is opened."""
    lang = normalize(lang)
    require_machine(request, lang, run_id=run_id)
    from mpa_corpus import runs as runs_data
    conn = connect()
    try:
        run = runs_data.get_run(conn, run_id)
        if run is None:
            raise HTTPException(404, t("err.run.unknown", lang))
        summary = (_ended_summary(conn, run) if run.get("finished_at")
                   else _live_summary(conn, run, counts.deadline()))
    finally:
        conn.close()
    return {"run_id": run_id, "summary": summary}
