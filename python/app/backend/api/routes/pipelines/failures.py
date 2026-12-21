"""Failed items: a step's errors, the documents in trouble, and the retry."""
from __future__ import annotations

import json
import re
from collections import defaultdict

from fastapi import HTTPException, Request

from backend.api.models import StepRetryRequest
from backend.data import counts
from mpa_corpus import content, work

from ._common import (
    _failure_counts,
    _in_scope,
    _log,
    _machine_pipeline,
    _place,
    _target_in_scope,
    router,
)
from .runs import _expire_runs


# --- Failed items: seeing them is not enough ---------------------------------
#
# An item that used up its attempt budget carries a final `error` row, and
# work.pending_sql deliberately stops offering it — otherwise the scheduler
# would retry a poison item forever. That is the right default and the wrong
# dead end: the usual cause is not a bad item at all but a model that was down
# for ten minutes, and the counter then sits at "64 Fehler" with no way back
# except a hand-written DELETE on the index.
#
# So the failed items are readable (with the document, the page and the crop
# they belong to, and the message that killed them) and can be put back into the
# queue. Putting back = deleting the error row, which is exactly what makes the
# item pending again — the same one mechanism the whole pipeline derives its
# work from. The attempt budget starts over with it, because the row that
# counted the attempts is the row that goes.
#
# Reading is for every signed-in user, retrying is steering and stays admin.

_ERROR_SAMPLE = 2000        # rows read for the error picture
_ERROR_ITEMS = 60           # items returned with their document handle
_RETRY_MAX_IDS = 500        # ids accepted in one named retry
# The two outcomes that mean "this went wrong". Everything else in
# step_results is a BRANCH the item legitimately left through (schwierig,
# has_graphics, …) and must never be touched by a retry — deleting one would
# silently undo a classification.
_FAILURE_OUTCOMES = ("error", "attempt")


def _still_open(conn, pipeline: dict, node: dict, ids: list[int]) -> set[int]:
    """Of these items, the ones the step has yet to finish."""
    built = work.pending_sql(pipeline, node)
    if built is None or not ids:
        return set()
    sql, params = built
    ph = ",".join("?" for _ in ids)
    return {r[0] for r in conn.execute(
        f"SELECT open_items.id FROM ({sql}) open_items"
        f" WHERE open_items.id IN ({ph})", (*params, *ids))}


def _node_of(pipeline: dict, node_id: str) -> dict:
    node = next((n for n in pipeline["nodes"] if n["node_id"] == node_id), None)
    if node is None:
        raise HTTPException(404, f"unknown step: {node_id}")
    return node


def _error_group(message: str) -> str:
    """Key that puts the same failure in one bucket. Digits collapse to `#`, so
    the item ids and byte counts a message carries do not split one outage into
    sixty singletons."""
    return re.sub(r"\d+", "#", message)[:160]


def _error_rows(conn, step_key: str, limit: int,
                outcomes: tuple[str, ...] = ("error",),
                pipeline: dict | None = None) -> list[dict]:
    """The failure rows of a step, newest first.

    `error` is final — the budget is spent and the item is out of the queue.
    `attempt` is the same failure one stage earlier: the item stumbled, still
    has attempts left and IS still pending. Both are worth showing; only the
    first one needs a person."""
    ph = ",".join("?" for _ in outcomes)
    scoped, scoped_params = _target_in_scope(pipeline) if pipeline else ("", [])
    rows = conn.execute(
        f"SELECT target_kind, target_id, outcome, detail, created_at FROM"
        f" step_results WHERE step_key = ? AND outcome IN ({ph}){scoped}"
        f" ORDER BY created_at DESC LIMIT ?",
        (step_key, *outcomes, *scoped_params, limit)).fetchall()
    out = []
    for r in rows:
        try:
            detail = json.loads(r["detail"] or "{}")
        except (ValueError, TypeError):
            detail = {}
        message = str(detail.get("error") or "").strip()
        out.append({"target_kind": r["target_kind"], "target_id": r["target_id"],
                    "outcome": r["outcome"],
                    "attempts": int(detail.get("attempts") or 0),
                    "error": message, "group": _error_group(message),
                    "at": r["created_at"]})
    return out


#: `step_results.target_kind` -> content type id, for the kinds that have a
#: word older than the type system. Everything else stores its type id, so the
#: reverse lookup is the identity — which is why this is two entries and not a
#: table that grows with every plugin. It was three: a crop stored the word
#: `figure`, and stopped when its rows joined `items`, where the two names have
#: to be one.
_KIND_TO_TYPE = {"document": content.FILE}


def _handles(conn, rows: list[dict]) -> dict[tuple[str, int], dict]:
    """Where each failed item lives: report file, page number, and — for
    anything with a picture — its own id and type, so the panel can show it.
    An error you cannot locate in the corpus is a number, not a finding.

    Anything with a PICTURE is loaded through `visuals`, whatever type it is:
    that is where "which file, which page, what is it called" is answered from
    a type's own declaration, so a crop, a page and a plugin's photograph come
    back the same shape. A crop had a branch of its own here, joining `figures`
    to `pages` to `files`, and an unrecognised kind used to fall through to
    "the id IS a file id" — true for `mpa/file` and for nothing a plugin makes,
    so a failed picture showed up under whichever report happened to have that
    number.
    """
    from mpa_corpus import visuals

    by_kind: dict[str, list[int]] = defaultdict(list)
    for r in rows:
        by_kind[r["target_kind"]].append(int(r["target_id"]))
    out: dict[tuple[str, int], dict] = {}
    for kind, ids in by_kind.items():
        if not ids:
            continue
        item_type = _KIND_TO_TYPE.get(kind, kind)
        if content.is_visual(item_type):
            # Its own id in `figure_id`, because that is the field the panel
            # lays a thumbnail slot out on, and its page number only where the
            # locator carries one. A page is in here since it became an item:
            # it is drawable, so a transcription that failed is shown beside
            # the page it failed on.
            for v in visuals.load_for(conn, item_type, ids):
                out[(kind, v.id)] = {
                    "figure_id": v.id, "place": v.place,
                    "doc_id": v.file_id, "filename": v.filename,
                    "item_type": item_type}
            continue
        ph = ",".join("?" for _ in ids)
        params: list = list(ids)
        if kind == "document" or item_type == content.FILE:
            # The tree's name where there is no import name: a file a plugin
            # or an agent placed has only a `name`, and a row without one was
            # a row with nothing to open.
            sql = (f"""SELECT d.id AS tid, NULL AS figure_id,
                              d.id AS doc_id,
                              COALESCE(NULLIF(d.filename, ''), d.name)
                                  AS filename
                       FROM files d WHERE d.id IN ({ph})""")
        else:
            # A plugin's item. It gets a `figure_id` only when its type has a
            # picture — the field is what the panel lays a thumbnail slot out
            # on, and offering one for a type that draws nothing is a broken
            # image where a row should be.
            sql = (f"""SELECT i.id AS tid, NULL AS figure_id,
                              i.locator AS locator, d.id AS doc_id,
                              COALESCE(NULLIF(d.filename, ''), d.name)
                                  AS filename
                       FROM items i JOIN files d ON d.id = i.file_id
                       WHERE i.id IN ({ph}) AND i.type = ?""")
            params.append(item_type)
        for row in conn.execute(sql, params):
            out[(kind, int(row["tid"]))] = {
                "figure_id": row["figure_id"],
                "place": _place(row, item_type),
                "doc_id": row["doc_id"], "filename": row["filename"],
                # Which type it is — one door for the picture of any item,
                # `/api/items/{type}/{id}/media`.
                "item_type": item_type}
    _with_projects(conn, out.values())
    return out


def _with_projects(conn, rows) -> None:
    """Give every row that names a file (`doc_id`) the project it sits in, in
    place — what a host needs to open the file where files are opened, its
    project's tree. One query, whatever the rows came from. None for a chat
    upload: that is nobody's project to open."""
    rows = [r for r in rows if r.get("doc_id") is not None]
    ids = sorted({int(r["doc_id"]) for r in rows})
    if not ids:
        return
    ph = ",".join("?" for _ in ids)
    where = {int(f["id"]): f for f in conn.execute(
        f"SELECT d.id, d.project_id, COALESCE(NULLIF(d.filename, ''), d.name)"
        f" AS name, (SELECT p.private FROM projects p WHERE p.id = d.project_id)"
        f" AS private FROM files d WHERE d.id IN ({ph})", ids)}
    for r in rows:
        f = where.get(int(r["doc_id"]))
        r["project_id"] = (None if f is None or f["private"]
                           else f["project_id"])
        if f is not None and not r.get("filename"):
            r["filename"] = f["name"]


@router.get("/api/pipelines/{pipeline_id}/steps/{node_id}/errors")
def api_step_errors(pipeline_id: int, node_id: str, request: Request,
                    run: int | None = None, lang: str | None = None) -> dict:
    """The items this step gave up on: grouped by what went wrong, and listed
    with the report page (and figure crop) each one belongs to."""
    with _machine_pipeline(request, lang, pipeline_id, run) as (conn, pipeline):
        node = _node_of(pipeline, node_id)
        counts = _failure_counts(conn, pipeline, node)
        rows = _error_rows(conn, node["step_key"], _ERROR_SAMPLE,
                           _FAILURE_OUTCOMES, pipeline)
        failed = [r for r in rows if r["outcome"] == "error"]
        # Same rule as the counter: a stumble the item has since walked off is
        # history, not a queue.
        open_ids = _still_open(conn, pipeline, node,
                               [r["target_id"] for r in rows
                                if r["outcome"] == "attempt"])
        retrying = [r for r in rows
                    if r["outcome"] == "attempt" and r["target_id"] in open_ids]
        groups: dict[str, dict] = {}
        for r in failed:
            g = groups.setdefault(r["group"],
                                  {"group": r["group"], "message": r["error"],
                                   "count": 0})
            g["count"] += 1
        items = failed[:_ERROR_ITEMS]
        open_again = retrying[:_ERROR_ITEMS]
        handles = _handles(conn, items + open_again)

        def located(rows_):
            return [{**r, **handles.get((r["target_kind"], r["target_id"]), {})}
                    for r in rows_]

        return {
            "node_id": node_id,
            "label": node.get("label") or None,
            "kind": node["kind"],
            "total": counts["error"],
            "retrying_total": counts["attempt"],
            # The picture is drawn from a sample when a step failed thousands of
            # times; saying so beats a number that quietly means something else.
            "sampled": len(rows) < counts["error"] + counts["attempt"],
            "groups": sorted(groups.values(), key=lambda g: -g["count"]),
            "items": located(items),
            # Still in the queue with attempts left: the same trouble one stage
            # earlier, and the only warning there is before it turns final.
            "retrying": located(open_again),
        }


# --- The same trouble, seen from the document ---------------------------------
#
# Per step the question is "what is failing here". The other question — the one
# a person asks about the corpus rather than about the machine — is "which
# reports are giving trouble at all". It is the same rows read the other way
# round: group the failures by the document their item belongs to, across every
# step of the pipeline.
#
# The item ids travel with it, so putting a whole report back into the queue
# needs no second delete path: the page calls the step retry above with exactly
# these ids.

_PROBLEM_ROWS = 2000        # failure rows read for the overview
_PROBLEM_DOCS = 50          # documents reported
_PROBLEM_IDS = 200          # ids kept per document and step


def _problem_rows(conn, keys: list[str], pipeline: dict | None = None
                  ) -> list[dict]:
    """Every failure of these steps with the document its item sits in.

    Two joins, because an item reaches its document by one of two routes: a
    document IS one, and everything in `items` carries its `file_id` itself.
    The second is the one that keeps a failed picture from being invisible here
    — the overview is what a person opens when they ask "which reports are
    giving trouble", and a kind that is silently absent answers "none of them".
    There were four routes while the crops and the pages had tables of their
    own; each of those was a join that knew a type by name."""
    if not keys:
        return []
    ph = ",".join("?" for _ in keys)
    scoped, scoped_params = _in_scope(pipeline, "d.id") if pipeline else ("", [])
    joins = {
        "document": (f"""SELECT sr.step_key, sr.outcome, sr.target_id,
                                sr.created_at, d.id AS doc_id,
                                COALESCE(NULLIF(d.filename, ''), d.name)
                                    AS filename
                         FROM step_results sr
                         JOIN files d ON d.id = sr.target_id
                         WHERE sr.step_key IN ({ph})
                           AND sr.target_kind = 'document'
                           AND sr.outcome IN ('error', 'attempt'){scoped}"""),
        # An item in the general table. `sr.target_kind = i.type` is what makes
        # this one join stand for every plugin type there will ever be — the
        # discriminator a plugin's rows carry IS its type id.
        "": (f"""SELECT sr.step_key, sr.outcome, sr.target_id, sr.target_kind,
                        sr.created_at, d.id AS doc_id,
                        COALESCE(NULLIF(d.filename, ''), d.name) AS filename
                 FROM step_results sr
                 JOIN items i ON i.id = sr.target_id AND i.type = sr.target_kind
                 JOIN files d ON d.id = i.file_id
                 WHERE sr.step_key IN ({ph})
                   AND sr.outcome IN ('error', 'attempt'){scoped}
                   -- An item of a version the file has moved past is history:
                   -- its failure is nothing anybody can retry or fix now.
                   AND i.file_version = d.content_version"""),
    }
    out = []
    for kind, sql in joins.items():
        for r in conn.execute(f"{sql} ORDER BY sr.created_at DESC LIMIT ?",
                              (*keys, *scoped_params, _PROBLEM_ROWS)):
            out.append({"step_key": r["step_key"], "outcome": r["outcome"],
                        "target_id": r["target_id"], "at": r["created_at"],
                        "doc_id": r["doc_id"], "filename": r["filename"],
                        "target_kind": kind or r["target_kind"]})
    return out


def _problem_steps(conn, pipeline: dict, run_id: int | None, rows: list[dict],
                   by_key: dict) -> list[dict]:
    """Per step with trouble: its failures beside what it finished. 33 errors
    under four steps read on 8040 as "all the splitting is failing" — the same
    steps had finished 12 809 items; well under one percent. `done` is None
    while it has not been counted (`counts.progress`)."""
    from mpa_corpus import runs as runs_data
    adopted = runs_data.used_id(conn, pipeline.get("domain"))
    is_live = run_id is not None and adopted is not None \
        and int(run_id) == int(adopted)
    until = counts.deadline()
    out: dict[str, dict] = {}
    for r in rows:
        node = by_key[r["step_key"]]
        step = out.get(node["node_id"])
        if step is None:
            try:
                prog = counts.progress(conn, pipeline, node, is_live, until)
            except Exception:   # noqa: BLE001 -- the panel renders without it
                prog = None
            step = out[node["node_id"]] = {
                "node_id": node["node_id"], "label": node.get("label") or None,
                "kind": node["kind"], "errors": 0, "retrying": 0,
                "done": None if prog is None else prog["done"],
                "last_at": ""}
        step["errors" if r["outcome"] == "error" else "retrying"] += 1
        step["last_at"] = max(step["last_at"], r["at"] or "")
    return sorted(out.values(), key=lambda s: (-s["errors"], -s["retrying"]))


@router.get("/api/pipelines/{pipeline_id}/documents/problems")
def api_problem_documents(pipeline_id: int, request: Request,
                          run: int | None = None, lang: str | None = None) -> dict:
    """Which reports are giving this pipeline trouble — with the steps they are
    stuck in and the items to put back."""
    with _machine_pipeline(request, lang, pipeline_id, run) as (conn, pipeline):
        by_key = {n["step_key"]: n for n in pipeline["nodes"]}
        rows = _problem_rows(conn, list(by_key), pipeline)

        # Attempts of items that have since got through are history, not
        # trouble — the same rule the per-step counter uses, applied per step
        # because "still open" is derived per step.
        open_by_key: dict[str, set] = {}
        for key, node in by_key.items():
            ids = [r["target_id"] for r in rows
                   if r["step_key"] == key and r["outcome"] == "attempt"]
            if ids:
                open_by_key[key] = _still_open(conn, pipeline, node, ids)
        rows = [r for r in rows
                if r["outcome"] == "error"
                or r["target_id"] in open_by_key.get(r["step_key"], set())]

        docs: dict[int, dict] = {}
        for r in rows:
            doc = docs.setdefault(r["doc_id"], {
                "doc_id": r["doc_id"], "filename": r["filename"],
                "errors": 0, "retrying": 0, "last_at": "", "steps": {}})
            node = by_key[r["step_key"]]
            step = doc["steps"].setdefault(node["node_id"], {
                "node_id": node["node_id"],
                "label": node.get("label") or None,
                "kind": node["kind"], "errors": 0, "retrying": 0,
                "target_ids": []})
            field = "errors" if r["outcome"] == "error" else "retrying"
            doc[field] += 1
            step[field] += 1
            if len(step["target_ids"]) < _PROBLEM_IDS:
                step["target_ids"].append(r["target_id"])
            doc["last_at"] = max(doc["last_at"], r["at"] or "")

        out = sorted(docs.values(),
                     key=lambda d: (-d["errors"], -d["retrying"],
                                    d["filename"] or ""))
        for d in out:
            d["steps"] = sorted(d["steps"].values(),
                                key=lambda s: (-s["errors"], -s["retrying"]))
        _with_projects(conn, out[:_PROBLEM_DOCS])
        return {"documents": out[:_PROBLEM_DOCS], "total": len(out),
                "sampled": len(out) > _PROBLEM_DOCS,
                "steps": _problem_steps(conn, pipeline, run, rows, by_key)}


@router.post("/api/admin/pipelines/{pipeline_id}/steps/{node_id}/retry")
def api_step_retry(pipeline_id: int, node_id: str, body: StepRetryRequest,
                   request: Request, run: int | None = None,
                   lang: str | None = None) -> dict:
    """Put failed items back into the queue: named ones, one error group, or
    everything the step gave up on. Deleting the error row IS the retry — the
    item becomes pending again and its attempt budget starts over."""
    with _machine_pipeline(request, lang, pipeline_id, run) as (conn, pipeline):
        node = _node_of(pipeline, node_id)
        key = node["step_key"]

        # Only the failure outcomes are ever deleted. A branch row is the item's
        # legitimate way out of the step, and removing one would quietly undo a
        # classification instead of retrying anything.
        outcomes = ",".join("?" for _ in _FAILURE_OUTCOMES)
        if body.everything:
            scoped, scoped_params = _target_in_scope(pipeline)
            cur = conn.execute(
                f"DELETE FROM step_results WHERE step_key = ? AND outcome IN"
                f" ({outcomes}){scoped}",
                (key, *_FAILURE_OUTCOMES, *scoped_params))
            retried = max(0, cur.rowcount or 0)
        else:
            ids = list(body.target_ids or [])
            if body.group:
                ids += [r["target_id"] for r
                        in _error_rows(conn, key, _ERROR_SAMPLE, _FAILURE_OUTCOMES,
                                       pipeline)
                        if r["group"] == body.group]
            ids = list(dict.fromkeys(int(i) for i in ids))[:_RETRY_MAX_IDS]
            # Only items of the files this pipeline analyses.
            scoped, scoped_params = _target_in_scope(pipeline)
            if scoped and ids:
                marks = ",".join("?" for _ in ids)
                ids = [int(r[0]) for r in conn.execute(
                    f"SELECT DISTINCT target_id FROM step_results WHERE"
                    f" step_key = ? AND target_id IN ({marks}){scoped}",
                    (key, *ids, *scoped_params))]
            if not ids:
                raise HTTPException(400, "nothing to retry")
            ph = ",".join("?" for _ in ids)
            cur = conn.execute(
                f"DELETE FROM step_results WHERE step_key = ? AND outcome IN"
                f" ({outcomes}) AND target_id IN ({ph})",
                (key, *_FAILURE_OUTCOMES, *ids))
            retried = max(0, cur.rowcount or 0)
        conn.commit()
        _log.info("retry: pipeline %s step %s — %d items back in the queue",
                  pipeline_id, node_id, retried)
        _expire_runs()  # the counters must move on the next poll
        return {"retried": retried,
                "pending": work.pending_count(conn, pipeline, node)}
