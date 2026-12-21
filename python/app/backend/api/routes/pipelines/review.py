"""Human review: the queue a person works, and the decisions they make."""
from __future__ import annotations

import json
import time
from collections import defaultdict

from fastapi import HTTPException, Request

from backend.api.models import ReviewDecisionRequest
from backend.data import connect
from backend.i18n import normalize
from mpa_corpus import content, work
from mpa_corpus import nodes as node_types

from ._common import (
    _drop_results,
    _log,
    _machine_pipeline,
    _pipeline_or_404,
    _review_open_sql,
    _review_pending_total,
    _statement_sql,
    _target_in_scope,
    require_machine,
    router,
)
from .failures import (
    _node_of,
    _still_open,
)
from .runs import (
    _expire_runs,
    _target_or_404,
)


# --- Human review: the queue a person works -----------------------------------
#
# A `human.review` node is the one step the worker never runs — its open work is
# derived like everyone else's (arrived through an edge, no result row yet) and
# then simply waits for a person. These two endpoints are that person's surface:
# see what is queued (the crop, every stored statement about it, the verdict
# that put it here), then decide.
#
# A decision is an ordinary step result: the outcome row is what routes the item
# out of the step (accepted/corrected/rejected are the node's ports), and the
# endorsed text is stored as this step's own statement in figure_descriptions
# (role `human`) — one more assertion about the same figure, next to interpret,
# review and crosscheck. Reopening deletes both rows, which by the same
# derivation makes the item pending again — the retry mechanism, reused.
#
# Reading is for every signed-in user, deciding is steering and stays admin.

_REVIEW_ITEMS = 40          # queue items resolved per fetch
_REVIEW_DECISIONS = ("accepted", "corrected", "rejected")
# Display order of the statements: the pipeline's own narrative arc.
_REVIEW_ROLE_ORDER = {"structure": 0, "interpret": 1, "review": 2,
                      "crosscheck": 3, "human": 4}


def _review_node(pipeline: dict, node_id: str) -> dict:
    """The node a review request is about — any kind whose answer a person may
    revise, not one spelled here."""
    node = _node_of(pipeline, node_id)
    try:
        revisable = node_types.get(node["kind"]).revisable
    except KeyError:
        revisable = False
    if not revisable:
        raise HTTPException(400, f"not a human review step: {node_id}")
    return node


def _statement_nodes(pipeline: dict) -> dict[str, dict]:
    """step_key -> node for every step that stores a statement about a picture
    — the description-producing steps plus the human step itself (its row is
    the decided text)."""
    out = {}
    for n in pipeline["nodes"]:
        nt = node_types.get(n["kind"])
        if nt.completion == node_types.C_STATEMENT or nt.revisable:
            out[n["step_key"]] = n
    return out


def _review_statements(conn, pipeline: dict, item_type: str,
                       item_ids: list[int]) -> dict[int, list[dict]]:
    """Every stored statement about these items, from THIS pipeline's steps.
    The crosscheck's comparison reasoning travels along — it is the sentence
    that put the item into the queue.

    The table is the item type's, and a type is free to declare one of its
    own: spelling it at this call site is what would make the queue come back
    empty for a kind of picture nobody had written down."""
    steps = _statement_nodes(pipeline)
    if not steps or not item_ids:
        return {}
    table, id_col = content.derived(item_type).statements
    ph_steps = ",".join("?" for _ in steps)
    ph_ids = ",".join("?" for _ in item_ids)
    typed = " AND item_type = ?"
    params = [*steps.keys(), *item_ids, item_type]
    out: dict[int, list[dict]] = defaultdict(list)
    for r in conn.execute(
            f"""SELECT {id_col} AS figure_id, step_key, role, text, verdict,
                       detail, created_at
                FROM {table}
                WHERE step_key IN ({ph_steps}) AND {id_col} IN ({ph_ids})
                      {typed}""", params):
        node = steps[r["step_key"]]
        try:
            detail = json.loads(r["detail"] or "{}")
        except (ValueError, TypeError):
            detail = {}
        out[r["figure_id"]].append({
            "node_id": node["node_id"],
            "label": node.get("label") or None,
            "kind": node["kind"],
            "role": r["role"],
            "text": r["text"],
            "verdict": r["verdict"],
            "comparison": detail.get("comparison") or None,
            "at": r["created_at"],
        })
    for statements in out.values():
        statements.sort(key=lambda s: _REVIEW_ROLE_ORDER.get(s["role"], 9))
    return out


def _review_figures(conn, item_type: str,
                    item_ids: list[int]) -> dict[int, dict]:
    """Where each queued picture lives.

    `item_type` travels to the browser because it decides where the picture
    comes from: a crop from `/api/figure`, anything else from
    `/api/items/{type}/{id}/media`, drawn by the plugin that owns it. The key
    stays `figure_id` — it is the item's id and the field the review surface
    has always sent back."""
    from mpa_corpus import visuals
    return {
        item.id: {"figure_id": item.id, "item_type": item.type,
                  "figure_kind": item.kind, "caption": item.caption,
                  "ref_no": item.ref_no, "place": item.place,
                  "doc_id": item.file_id, "filename": item.filename}
        for item in visuals.load_for(conn, item_type, item_ids)
    }


def _review_files(conn, file_ids: list[int]) -> dict[int, dict]:
    """Which report each queued decision is about.

    The same keys the picture half sends, so one browser component can draw
    either: `figure_id` is the subject's id (here the file's), and there is no
    crop to fetch, so no `item_type` and no place."""
    from backend.data.search import shared as search_shared

    if not file_ids:
        return {}
    ph = ",".join("?" for _ in file_ids)
    return {
        int(r["id"]): {"figure_id": int(r["id"]), "item_type": content.FILE,
                       "figure_kind": "file", "caption": None, "ref_no": None,
                       "place": None, "doc_id": int(r["id"]),
                       "filename": r["filename"]}
        for r in conn.execute(
            f"SELECT d.id, {search_shared.NAME_SQL} AS filename FROM files d"
            f" WHERE d.id IN ({ph})", file_ids)}


def _review_facts(conn, pipeline: dict, node: dict,
                  file_ids: list[int]) -> dict[int, list[dict]]:
    """What is known about each queued report, and who says so.

    One entry per DECLARED field rather than per stated one, because a
    correction may fill a fact nothing has said yet — a field with no value is
    exactly the case a person is there to settle.

    `live` is what the projection would publish if this step stayed silent
    (`attributes.read` over the steps above it), which is the machine's answer
    and the thing being reviewed. `said` is the same values broken out per
    step, because "the register says one thing and the model another" is the
    whole reason somebody is looking.
    """
    from mpa_corpus import attributes as attribute_store
    from mpa_corpus import fields as declarations

    if not file_ids:
        return {}
    steps = work.attribute_steps(pipeline, node["node_id"])
    catalog = declarations.catalog(pipeline)
    by_step = {n.get("step_key"): n for n in pipeline["nodes"]}
    per_file: dict[int, dict[str, dict[str, list[str]]]] = {
        int(f): defaultdict(dict) for f in file_ids}
    if steps:
        ph_steps = ",".join("?" for _ in steps)
        ph_files = ",".join("?" for _ in file_ids)
        for r in conn.execute(
                f"""SELECT file_id, step_key, key, value FROM file_attributes
                    WHERE step_key IN ({ph_steps}) AND file_id IN ({ph_files})
                    ORDER BY ordinal""", (*steps, *file_ids)):
            said = per_file.setdefault(int(r["file_id"]), defaultdict(dict))
            said[r["key"]].setdefault(r["step_key"], []).append(r["value"])

    out: dict[int, list[dict]] = {}
    for file_id in file_ids:
        live = attribute_store.read(conn, int(file_id), steps) if steps else {}
        said = per_file.get(int(file_id)) or {}
        facts = []
        for f in catalog.values():
            sources = []
            for step_key, values in (said.get(f.id) or {}).items():
                source = by_step.get(step_key) or {}
                sources.append({"node_id": source.get("node_id") or "",
                                "label": source.get("label") or None,
                                "kind": source.get("kind") or "",
                                "values": values})
            facts.append({
                "field": f.id,
                "name": dict(f.name),
                "type": f.type,
                "vocabulary": f.vocabulary,
                "live": live.get(f.id) or [],
                "said": sources,
            })
        out[int(file_id)] = facts
    return out


def _review_correction(conn, pipeline: dict, key: str, file_id: int,
                       values: dict | None) -> dict[str, list[str]]:
    """A person's attribute correction, validated against the declaration.

    A fact nothing declares is refused rather than dropped: unlike a model's
    invented key, this one was typed on a form the declaration drew, so a
    field arriving that the catalogue does not know means the two have come
    apart and saying so is more use than storing a row nobody can name.

    Each value goes through the same `clean_value` a step's own answer does —
    a `date` that is not one is refused here rather than stored for the
    projection to fail to put on a number line.
    """
    from mpa_corpus import attributes as attribute_store
    from mpa_corpus import fields as declarations

    catalog = declarations.catalog(pipeline)
    cleaned: dict[str, list[str]] = {}
    for field_id, raw in (values or {}).items():
        f = catalog.get(str(field_id))
        if f is None:
            raise HTTPException(400, f"nothing declares {field_id!r}")
        items = raw if isinstance(raw, (list, tuple)) else [raw]
        kept = []
        for value in items:
            ok = declarations.clean_value(f, None if value is None else str(value))
            if ok is None and str(value or "").strip():
                raise HTTPException(
                    400, f"{field_id}: {value!r} is not a {f.type}")
            if ok and ok not in kept:
                kept.append(ok)
            if not f.multi and not f.enumerated:
                break
        if kept:
            cleaned[f.id] = kept
    attribute_store.put(conn, key, int(file_id), cleaned)
    return cleaned


@router.get("/api/pipelines/{pipeline_id}/steps/{node_id}/review")
def api_step_review(pipeline_id: int, node_id: str, request: Request,
                    run: int | None = None, lang: str | None = None) -> dict:
    """The human-review queue of one step: the open items with everything a
    person needs to decide (crop handle, page, every stored statement, the
    comparison verdict), and the decisions already made."""
    with _machine_pipeline(request, lang, pipeline_id, run) as (conn, pipeline):
        node = _review_node(pipeline, node_id)
        key = node["step_key"]
        item_type = work.item_type(pipeline, node)
        target_kind = content.target_kind(item_type)

        pending_total = _review_pending_total(conn, pipeline, node, key)
        open_ids = _review_open_ids(conn, pipeline, node, key)
        decided_rows, counts = _review_decided(conn, pipeline, key,
                                               target_kind)
        all_ids = open_ids + [int(r["target_id"]) for r in decided_rows]
        # Two subjects, and which one is the node's own declaration: a file
        # review shows the facts about a report, an item review the statements
        # about a picture. The envelope is the same either way, so one browser
        # component draws the frame and only the middle differs.
        reviewing_files = item_type == content.FILE
        subjects = _review_subjects(conn, pipeline, node, item_type, all_ids)
        decided = [row for r in decided_rows
                   if (row := _review_item(subjects, int(r["target_id"]),
                                           _decision_of(r))) is not None]
        open_items = [row for fid in open_ids
                      if (row := _review_item(subjects, fid, None)) is not None]
        return {
            "node_id": node_id,
            "label": node.get("label") or None,
            "kind": node["kind"],
            "subject": content.FILE if reviewing_files else item_type,
            "pending_total": pending_total,
            "decided_total": sum(counts.values()),
            "counts": counts,
            "sampled": pending_total > len(open_items),
            "open": open_items,
            "decided": decided,
        }


def _review_open_ids(conn, pipeline: dict, node: dict, key: str) -> list[int]:
    """The first open items of a review queue."""
    built = _review_open_sql(pipeline, node, key)
    if built is None:
        return []
    sql, params = built
    return [r[0] for r in conn.execute(
        f"{sql} ORDER BY id LIMIT ?", (*params, _REVIEW_ITEMS))]


def _review_decided(conn, pipeline: dict, key: str,
                    target_kind: str) -> tuple[list, dict]:
    """The newest decisions of a review step, and how many of each."""
    scoped, scoped_params = _target_in_scope(pipeline)
    decided_rows = conn.execute(
        "SELECT target_id, outcome, detail, created_at FROM step_results"
        " WHERE step_key = ? AND target_kind = ?"
        f" AND outcome IN ({','.join('?' for _ in _REVIEW_DECISIONS)})"
        f"{scoped} ORDER BY created_at DESC, target_id DESC LIMIT ?",
        (key, target_kind, *_REVIEW_DECISIONS, *scoped_params,
         _REVIEW_ITEMS)).fetchall()
    counts = {o: 0 for o in _REVIEW_DECISIONS}
    for r in conn.execute(
            "SELECT outcome, COUNT(*) AS n FROM step_results WHERE"
            " step_key = ? AND target_kind = ?"
            f" AND outcome IN ({','.join('?' for _ in _REVIEW_DECISIONS)})"
            f"{scoped} GROUP BY outcome",
            (key, target_kind, *_REVIEW_DECISIONS, *scoped_params)):
        counts[r["outcome"]] = r["n"]
    return decided_rows, counts


def _review_subjects(conn, pipeline: dict, node: dict, item_type: str,
                     ids: list[int]) -> tuple[dict, dict, dict]:
    """(handles, statements, facts) of the reviewed items, by id."""
    if item_type == content.FILE:
        return (_review_files(conn, ids), {},
                _review_facts(conn, pipeline, node, ids))
    return (_review_figures(conn, item_type, ids),
            _review_statements(conn, pipeline, item_type, ids), {})


def _review_item(subjects: tuple[dict, dict, dict], figure_id: int,
                 decision: dict | None) -> dict | None:
    figures, statements_of, facts = subjects
    base = figures.get(figure_id)
    if base is None:
        return None       # figure left the index since
    return {**base, "statements": statements_of.get(figure_id, []),
            "facts": facts.get(figure_id, []),
            "decision": decision}


def _decision_of(r) -> dict:
    """A decision row as the queue shows it."""
    try:
        detail = json.loads(r["detail"] or "{}")
    except (ValueError, TypeError):
        detail = {}
    return {"outcome": r["outcome"],
            "decided_by": detail.get("decided_by"),
            # Adopted wholesale, not considered — the rework pass
            # needs to tell the two apart.
            "bulk": bool(detail.get("bulk")),
            "at": r["created_at"]}


def _best_statement_text(statements: list[dict]) -> str | None:
    """The most refined statement about a figure — what a wholesale adoption
    endorses: the quality analysis where it ran, the first interpretation
    otherwise, any statement with text as a last resort. The same preference
    the correction editor prefills with (js/app/src/lib/runs.ts, reviewPrefill)."""
    for role in ("review", "interpret", "crosscheck", "structure"):
        for s in statements:
            if s["role"] == role and (s["text"] or "").strip():
                return s["text"]
    for s in statements:
        if (s["text"] or "").strip():
            return s["text"]
    return None


_BULK_CHUNK = 400          # ids per statement lookup (SQLite parameter limit)


def _save_statement(conn, item_type: str, item_id: int, key: str, role: str,
                    text: str | None, verdict: str | None, detail: str | None,
                    now: str) -> None:
    table, id_col = _statement_sql(item_type)
    conn.execute(
        f"""INSERT OR REPLACE INTO {table} (item_type, {id_col}, step_key,
                role, text, verdict, detail, created_at)
            VALUES (?,?,?,?,?,?,?,?)""",
        (item_type, item_id, key, role, text, verdict, detail, now))


def _delete_statement(conn, item_type: str, item_id: int, key: str) -> None:
    table, id_col = _statement_sql(item_type)
    conn.execute(
        f"DELETE FROM {table} WHERE step_key = ? AND {id_col} = ?"
        f" AND item_type = ?", (key, item_id, item_type))


def _bulk_accept_files(conn, pipeline: dict, node: dict, key: str,
                       decided_by: str | None) -> tuple[int, int, list[int]]:
    """The same wholesale pass over an ATTRIBUTE queue: every open report is
    marked as looked at, and nothing is written into the corpus.

    Nothing is skipped, unlike its sibling. There, accepting means adopting a
    stored statement and an item without one has nothing to adopt; here it
    means "what the pipeline says about this report stands", which is true
    whether or not anything has been said. Returns (decided, skipped, ids).
    """
    built = _review_open_sql(pipeline, node, key)
    if built is None:
        return 0, 0, []
    sql, params = built
    open_ids = [int(r[0]) for r in conn.execute(f"{sql} ORDER BY id", params)]
    if not open_ids:
        return 0, 0, []
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    detail = json.dumps({"decided_by": decided_by, "bulk": True},
                        ensure_ascii=False)
    target_kind = content.target_kind(content.FILE)
    conn.executemany(
        """INSERT OR REPLACE INTO step_results (step_key, target_kind,
               target_id, outcome, detail, ms, created_at)
           VALUES (?,?,?,?,?,?,?)""",
        [(key, target_kind, fid, "accepted", detail, None, now)
         for fid in open_ids])
    return len(open_ids), 0, open_ids


def _bulk_accept(conn, pipeline: dict, node: dict, key: str,
                 decided_by: str | None) -> tuple[int, int, list[int]]:
    """Adopt the most refined statement for EVERY open item, so the corpus is
    complete first and the rework happens on decided items. Each decision is an
    ordinary single decision — same rows, individually reopenable — marked
    `bulk` so a later pass can tell adopted-wholesale from considered. An item
    without any stored statement has nothing to adopt and stays open.
    Returns (decided, skipped)."""
    built = _review_open_sql(pipeline, node, key)
    if built is None:
        return 0, 0
    item_type = work.item_type(pipeline, node)
    target_kind = content.target_kind(item_type)
    sql, params = built
    open_ids = [int(r[0]) for r in conn.execute(f"{sql} ORDER BY id", params)]
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    detail = json.dumps({"decided_by": decided_by, "bulk": True},
                        ensure_ascii=False)
    result_rows, adopted = [], []
    skipped = 0
    for i in range(0, len(open_ids), _BULK_CHUNK):
        chunk = open_ids[i:i + _BULK_CHUNK]
        statements = _review_statements(conn, pipeline, item_type, chunk)
        for fid in chunk:
            text = _best_statement_text(statements.get(fid, []))
            if not text:
                skipped += 1
                continue
            result_rows.append((key, target_kind, fid, "accepted", detail,
                                None, now))
            adopted.append((fid, text))
    if result_rows:
        conn.executemany(
            """INSERT OR REPLACE INTO step_results (step_key, target_kind,
                   target_id, outcome, detail, ms, created_at)
               VALUES (?,?,?,?,?,?,?)""", result_rows)
        for fid, text in adopted:
            _save_statement(conn, item_type, fid, key, "human", text,
                            "accepted", detail, now)
    return len(result_rows), skipped, [fid for fid, _ in adopted]


def _downstream_nodes(pipeline: dict, node_id: str) -> list[dict]:
    """Every node the items of this one reach, nearest first."""
    by_id = {n["node_id"]: n for n in pipeline["nodes"]}
    seen, order, frontier = {node_id}, [], [node_id]
    while frontier:
        nxt = []
        for current in frontier:
            for e in pipeline["edges"]:
                if e["from_node"] != current or e["to_node"] in seen:
                    continue
                seen.add(e["to_node"])
                node = by_id.get(e["to_node"])
                if node is not None:
                    order.append(node)
                nxt.append(e["to_node"])
        frontier = nxt
    return order


def _invalidate_below(conn, pipeline: dict, node: dict, item_type: str,
                      item_id: int) -> list[str]:
    """Throw away what was computed FROM a decision that has just changed.

    A person deciding differently is new data, and everything below the review
    read the old answer: the projection published a text that is no longer the
    text of record, the vector under it is of that text, and an extraction one
    level up read the page it sits on. None of that re-derives by itself — the
    step keys did not move, so the scheduler sees settled work and leaves it.

    The same act a recompute is, scoped to one item instead of to a step. Two
    kinds of downstream step can be scoped that way and they are the two that
    exist: one working on the SAME type (drop that item's rows) and one working
    on the whole FILE (drop that file's). Anything else is left alone and said
    so in the log — dropping rows we cannot address would be worse than a
    stale one, and a step that reads neither the item nor its file did not read
    the decision either.
    """
    if item_type == content.FILE:
        # An attribute review's subject IS the file, so there is no item row to
        # walk up from — and everything below it that works on a file is
        # addressable by exactly this id.
        file_id = int(item_id)
    else:
        row = conn.execute(
            "SELECT file_id FROM items WHERE type = ? AND id = ?",
            (item_type, int(item_id))).fetchone()
        file_id = int(row["file_id"]) if row else None
    touched: list[str] = []
    for below in _downstream_nodes(pipeline, node["node_id"]):
        try:
            nt = node_types.get(below["kind"])
        except KeyError:
            continue        # a kind whose plugin is gone owes nothing
        try:
            unit = work.item_type(pipeline, below)
        except Exception:                       # noqa: BLE001
            continue
        if unit == item_type:
            scope, params = " AND {col} = ?", (int(item_id),)
        elif unit == content.FILE and file_id is not None:
            scope, params = " AND {col} = ?", (file_id,)
        else:
            _log.info("review: %s not invalidated — it works on %s, which"
                      " this decision cannot address", below["node_id"], unit)
            continue
        if _drop_results(conn, below, nt, unit, scope, params):
            touched.append(below["node_id"])
    return touched


@router.post("/api/admin/pipelines/{pipeline_id}/steps/{node_id}/review")
def api_step_decide(pipeline_id: int, node_id: str, body: ReviewDecisionRequest,
                    request: Request, run: int | None = None,
                    lang: str | None = None) -> dict:
    """Decide one queued figure — or, with `all_open`, every open one at once.
    The outcome row routes the item out of the step (accepted/corrected/
    rejected are the node's ports); the endorsed text becomes this step's
    statement about the figure. `reopen` deletes both rows, which makes the
    item pending again — the same derivation the retry uses."""
    user = require_machine(request, normalize(lang), pipeline_id=pipeline_id, run_id=run)
    decided_by = (user or {}).get("username")
    conn = connect()
    try:
        pipeline = _pipeline_or_404(conn, pipeline_id, run)
        node = _review_node(pipeline, node_id)
        key = node["step_key"]
        decision = (body.decision or "").strip()
        if decision not in (*_REVIEW_DECISIONS, "reopen"):
            raise HTTPException(400, f"unknown decision: {decision!r}")
        if body.all_open:
            return _decide_all_open(conn, pipeline, node, decision, decided_by,
                                    pipeline_id, node_id)
        figure_id = _queued_figure(conn, pipeline, node, body, lang)
        outcome = _record_decision(conn, pipeline, node, figure_id, decision,
                                   body, decided_by)
        # A person's word is new data, and everything below this step read the
        # old one. Their keys did not move, so the scheduler sees settled work
        # unless the rows go.
        recomputing = _invalidate_below(conn, pipeline, node,
                                        work.item_type(pipeline, node),
                                        figure_id)
        conn.commit()
        _log.info("review: pipeline %s step %s — figure %d %s, %d step(s)"
                  " below it recomputing", pipeline_id, node_id, figure_id,
                  decision, len(recomputing))
        _expire_runs()  # the counters must move on the next poll
        return {"figure_id": figure_id, "outcome": outcome,
                "recomputing": recomputing,
                "pending": _review_pending_total(conn, pipeline, node, key)}
    finally:
        conn.close()


def _decide_all_open(conn, pipeline: dict, node: dict, decision: str,
                     decided_by: str | None, pipeline_id: int,
                     node_id: str) -> dict:
    """Accept every open item of a review step at once."""
    key = node["step_key"]
    item_type = work.item_type(pipeline, node)
    # Wholesale is adoption only: rejecting or reopening everything
    # unseen has no workflow behind it and would be a foot-gun.
    if decision != "accepted":
        raise HTTPException(400, "all_open supports only 'accepted'")
    if item_type == content.FILE:
        decided, skipped, ids = _bulk_accept_files(
            conn, pipeline, node, key, decided_by)
    else:
        decided, skipped, ids = _bulk_accept(
            conn, pipeline, node, key, decided_by)
    for one in ids:
        _invalidate_below(conn, pipeline, node, item_type, one)
    conn.commit()
    _log.info("review: pipeline %s step %s — bulk accepted %d items"
              " (%d without a statement skipped)",
              pipeline_id, node_id, decided, skipped)
    _expire_runs()
    return {"figure_id": None, "outcome": decision,
            "decided": decided, "skipped": skipped,
            "pending": _review_pending_total(conn, pipeline, node, key)}


def _queued_figure(conn, pipeline: dict, node: dict,
                   body: ReviewDecisionRequest, lang: str | None) -> int:
    """The one item a decision names; it must be at this step."""
    if body.figure_id is None:
        raise HTTPException(400, "figure_id required without all_open")
    figure_id = int(body.figure_id)
    target_kind = content.target_kind(work.item_type(pipeline, node))
    _target_or_404(conn, pipeline, target_kind, figure_id, normalize(lang))

    # The item must actually be at this step — open, or already decided.
    # Without the check an arbitrary id would be recorded as routed
    # through a step it never reached.
    queued = figure_id in _still_open(conn, pipeline, node, [figure_id])
    if not queued and conn.execute(
            "SELECT 1 FROM step_results WHERE step_key = ? AND"
            " target_kind = ? AND target_id = ?",
            (node["step_key"], target_kind, figure_id)).fetchone() is None:
        raise HTTPException(404, f"not in this queue: {figure_id}")
    return figure_id


def _record_decision(conn, pipeline: dict, node: dict, figure_id: int,
                     decision: str, body: ReviewDecisionRequest,
                     decided_by: str | None) -> str | None:
    """Write (or, for `reopen`, delete) the outcome row and the statement of
    one decision; the outcome it leaves."""
    key = node["step_key"]
    item_type = work.item_type(pipeline, node)
    target_kind = content.target_kind(item_type)
    reviewing_files = item_type == content.FILE
    if decision == "reopen":
        conn.execute(
            "DELETE FROM step_results WHERE step_key = ? AND"
            " target_kind = ? AND target_id = ?",
            (key, target_kind, figure_id))
        if reviewing_files:
            from mpa_corpus import attributes as attribute_store
            attribute_store.drop(conn, key, figure_id)
        else:
            _delete_statement(conn, item_type, figure_id, key)
        return None
    text = (body.text or "").strip()
    if not reviewing_files and decision in ("accepted", "corrected") \
            and not text:
        raise HTTPException(400, "text required for this decision")
    if reviewing_files and decision == "corrected" and not body.values:
        raise HTTPException(400, "values required for this decision")
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    detail = json.dumps({"decided_by": decided_by}, ensure_ascii=False)
    conn.execute(
        """INSERT OR REPLACE INTO step_results (step_key, target_kind,
               target_id, outcome, detail, ms, created_at)
           VALUES (?,?,?,?,?,?,?)""",
        (key, target_kind, figure_id, decision, detail, None, now))
    if reviewing_files:
        # Only a CORRECTION states anything. Accepting a set of facts
        # means the machine's answer stands, and copying it under this
        # step would pin it — the next extraction would then be
        # outvoted by a snapshot of the extraction before it, for ever.
        # Rejecting states nothing either: it is a judgement, and the
        # projection carries on choosing as it would without this step.
        _review_correction(
            conn, pipeline, key, figure_id,
            body.values if decision == "corrected" else None)
    else:
        _save_statement(conn, item_type, figure_id, key, "human",
                        text or None, decision, detail, now)
    return decision
