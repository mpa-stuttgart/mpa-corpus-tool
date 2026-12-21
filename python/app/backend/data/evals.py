"""Comparison lab — catalogs, runs, items, verdicts.

A run answers every question of a catalog with every configuration (answering
model x data state) as a FULL agent run, overnight and unattended; humans and a
local judge model then say which configuration answered best. This module is
the persistence: the worker (backend.services.eval_worker) derives its work
from the item states here, the routes (backend.api.routes.evals) read and
write through it, nothing else touches the tables.

Item execution order is configuration-major on purpose: all questions of one
configuration before the next, so the GPU loads each model once per night
instead of once per question.

Aggregation happens in Python over plain SELECTs — the volumes are hundreds of
rows, and one code path serves both database backends.
"""
from __future__ import annotations

import json
import random
import time

OPEN_STATUSES = ("running", "paused")
ITEM_FINAL = ("done", "error")
REVIEW_VERDICTS = ("pick", "tie", "none")

# Attempts an item gets before its error is final (transient 500s of a waking
# model deserve one retry; a poison question must not eat the night).
MAX_ATTEMPTS = 2


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _loads(text: str | None):
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


# --- Catalogs -------------------------------------------------------------

def create_catalog(conn, name: str, filename: str | None,
                   questions: list[dict], user: dict | None) -> dict:
    cur = conn.execute(
        "INSERT INTO eval_catalogs (name, filename, created_by, creator,"
        " created_at) VALUES (?,?,?,?,?)",
        (name, filename, (user or {}).get("id"), (user or {}).get("username"),
         _now()))
    catalog_id = cur.lastrowid
    for pos, q in enumerate(questions, start=1):
        conn.execute(
            "INSERT INTO eval_questions (catalog_id, position, question,"
            " ground_truth, notes) VALUES (?,?,?,?,?)",
            (catalog_id, pos, q["question"], q.get("ground_truth"),
             json.dumps(q["notes"], ensure_ascii=False)
             if q.get("notes") else None))
    conn.commit()
    return get_catalog(conn, catalog_id)


def list_catalogs(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT id, name, filename, creator, created_at"
        " FROM eval_catalogs ORDER BY id DESC").fetchall()
    out = []
    for row in rows:
        cat = dict(row)
        counts = conn.execute(
            "SELECT COUNT(*) AS n,"
            " SUM(CASE WHEN ground_truth IS NOT NULL THEN 1 ELSE 0 END) AS gt"
            " FROM eval_questions WHERE catalog_id = ?",
            (cat["id"],)).fetchone()
        cat["question_count"] = counts["n"] or 0
        cat["gt_count"] = counts["gt"] or 0
        cat["run_count"] = conn.execute(
            "SELECT COUNT(*) AS n FROM eval_runs WHERE catalog_id = ?",
            (cat["id"],)).fetchone()["n"]
        out.append(cat)
    return out


def get_catalog(conn, catalog_id: int) -> dict | None:
    row = conn.execute(
        "SELECT id, name, filename, creator, created_at FROM eval_catalogs"
        " WHERE id = ?", (int(catalog_id),)).fetchone()
    if row is None:
        return None
    cat = dict(row)
    cat["questions"] = [
        {"id": q["id"], "position": q["position"], "question": q["question"],
         "ground_truth": q["ground_truth"]}
        for q in conn.execute(
            "SELECT id, position, question, ground_truth FROM eval_questions"
            " WHERE catalog_id = ? ORDER BY position", (cat["id"],))]
    cat["question_count"] = len(cat["questions"])
    cat["gt_count"] = sum(1 for q in cat["questions"] if q["ground_truth"])
    return cat


def delete_catalog(conn, catalog_id: int) -> bool:
    """Remove a catalog and its questions. Refused (False) while any run
    references it — runs are the record, the catalog is their source."""
    used = conn.execute(
        "SELECT COUNT(*) AS n FROM eval_runs WHERE catalog_id = ?",
        (int(catalog_id),)).fetchone()["n"]
    if used:
        return False
    conn.execute("DELETE FROM eval_questions WHERE catalog_id = ?",
                 (int(catalog_id),))
    conn.execute("DELETE FROM eval_catalogs WHERE id = ?", (int(catalog_id),))
    conn.commit()
    return True


# --- Runs -----------------------------------------------------------------

def create_run(conn, catalog_id: int, name: str, configs: list[dict],
               judge_model: str | None, options: dict | None,
               user: dict | None) -> dict:
    """Create the run, its configuration axis and one pending item per
    question x configuration. The run starts immediately (status running) —
    the worker picks it up on its next pass."""
    now = _now()
    cur = conn.execute(
        "INSERT INTO eval_runs (catalog_id, name, status, judge_model,"
        " judge_state, options, created_by, creator, created_at, started_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (int(catalog_id), name, "running", judge_model,
         "pending" if judge_model else "off",
         json.dumps(options or {}, ensure_ascii=False),
         (user or {}).get("id"), (user or {}).get("username"), now, now))
    run_id = cur.lastrowid
    config_ids = []
    for pos, cfg in enumerate(configs, start=1):
        cur = conn.execute(
            "INSERT INTO eval_run_configs (run_id, position, label, model,"
            " config_id, config_name, think, provider, effort)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (run_id, pos, cfg["label"], cfg["model"], cfg.get("config_id"),
             cfg.get("config_name"), 1 if cfg.get("think", True) else 0,
             cfg.get("provider"), cfg.get("effort")))
        config_ids.append(cur.lastrowid)
    question_ids = [r["id"] for r in conn.execute(
        "SELECT id FROM eval_questions WHERE catalog_id = ? ORDER BY position",
        (int(catalog_id),))]
    for rc_id in config_ids:
        for q_id in question_ids:
            conn.execute(
                "INSERT INTO eval_items (run_id, question_id, run_config_id,"
                " status) VALUES (?,?,?, 'pending')", (run_id, q_id, rc_id))
    conn.commit()
    return get_run(conn, run_id)


def _config_rows(conn, run_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, position, label, model, config_id, config_name, think,"
        " provider, effort"
        " FROM eval_run_configs WHERE run_id = ? ORDER BY position",
        (int(run_id),))]


def _item_counts(conn, run_id: int) -> dict:
    counts = {"pending": 0, "running": 0, "done": 0, "error": 0, "total": 0}
    for row in conn.execute(
            "SELECT status, COUNT(*) AS n FROM eval_items WHERE run_id = ?"
            " GROUP BY status", (int(run_id),)):
        counts[row["status"]] = row["n"]
        counts["total"] += row["n"]
    return counts


def _run_dict(conn, row) -> dict:
    run = dict(row)
    run["options"] = _loads(run.get("options")) or {}
    counts = _item_counts(conn, run["id"])
    run["items"] = counts
    per_config = []
    for cfg in _config_rows(conn, run["id"]):
        c = {"pending": 0, "running": 0, "done": 0, "error": 0}
        for r in conn.execute(
                "SELECT status, COUNT(*) AS n, AVG(duration_s) AS avg_s"
                " FROM eval_items WHERE run_config_id = ? GROUP BY status",
                (cfg["id"],)):
            c[r["status"]] = r["n"]
            if r["status"] == "done":
                cfg["avg_duration_s"] = r["avg_s"]
        cfg["counts"] = c
        per_config.append(cfg)
    run["configs"] = per_config
    # Measured pace over the finished items — the morning-after question is
    # "how much longer", and a guess labelled as a guess beats a blank.
    done_rows = conn.execute(
        "SELECT AVG(duration_s) AS avg_s FROM eval_items"
        " WHERE run_id = ? AND status = 'done' AND duration_s IS NOT NULL",
        (run["id"],)).fetchone()
    avg = done_rows["avg_s"] if done_rows else None
    run["avg_item_s"] = avg
    open_items = counts["pending"] + counts["running"]
    run["remaining_s"] = (avg * open_items) if (avg and open_items) else None
    return run


def list_runs(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT r.*, c.name AS catalog_name FROM eval_runs r"
        " JOIN eval_catalogs c ON c.id = r.catalog_id"
        " ORDER BY r.id DESC").fetchall()
    return [_run_dict(conn, row) for row in rows]


def get_run(conn, run_id: int) -> dict | None:
    row = conn.execute(
        "SELECT r.*, c.name AS catalog_name FROM eval_runs r"
        " JOIN eval_catalogs c ON c.id = r.catalog_id WHERE r.id = ?",
        (int(run_id),)).fetchone()
    return _run_dict(conn, row) if row else None


def set_run_status(conn, run_id: int, status: str,
                   error: str | None = None) -> None:
    finished = _now() if status in ("done", "cancelled", "error") else None
    conn.execute(
        "UPDATE eval_runs SET status = ?, error = ?,"
        " finished_at = COALESCE(?, finished_at) WHERE id = ?",
        (status, error, finished, int(run_id)))
    conn.commit()


def set_judge_state(conn, run_id: int, state: str, error: str | None = None,
                    model: str | None = None) -> None:
    if model is not None:
        conn.execute("UPDATE eval_runs SET judge_model = ? WHERE id = ?",
                     (model, int(run_id)))
    conn.execute(
        "UPDATE eval_runs SET judge_state = ?, judge_error = ? WHERE id = ?",
        (state, error, int(run_id)))
    conn.commit()


def delete_run(conn, run_id: int) -> None:
    for table in ("eval_reviews", "eval_judgments", "eval_items",
                  "eval_run_configs"):
        conn.execute(f"DELETE FROM {table} WHERE run_id = ?", (int(run_id),))
    conn.execute("DELETE FROM eval_runs WHERE id = ?", (int(run_id),))
    conn.commit()


# --- Worker side ----------------------------------------------------------

def pick_work(conn) -> dict | None:
    """The run the worker should serve now: the oldest one that still has
    items to answer, or — items all settled — a judge pass to run. Paused and
    cancelled runs are not work."""
    rows = conn.execute(
        "SELECT * FROM eval_runs WHERE status = 'running'"
        " OR judge_state IN ('pending', 'running') ORDER BY id").fetchall()
    for row in rows:
        run = dict(row)
        if run["status"] != "running":
            # Only the judge is owed (re-judge of a finished run; a cancelled
            # one may still be judged over the answers it produced).
            if run["judge_state"] in ("pending", "running") \
                    and run["status"] in ("done", "cancelled"):
                run["options"] = _loads(run.get("options")) or {}
                return run
            continue
        run["options"] = _loads(run.get("options")) or {}
        return run
    return None


def claim_item(conn, run_id: int) -> dict | None:
    """Mark and return the next pending item, configuration-major. None when
    nothing is pending (the caller then closes items or runs the judge)."""
    row = conn.execute(
        "SELECT i.id FROM eval_items i"
        " JOIN eval_run_configs c ON c.id = i.run_config_id"
        " JOIN eval_questions q ON q.id = i.question_id"
        " WHERE i.run_id = ? AND i.status = 'pending'"
        " ORDER BY c.position, q.position LIMIT 1", (int(run_id),)).fetchone()
    if row is None:
        return None
    conn.execute(
        "UPDATE eval_items SET status = 'running', attempts = attempts + 1,"
        " started_at = ?, error = NULL WHERE id = ?", (_now(), row["id"]))
    conn.commit()
    return get_item(conn, row["id"])


def get_item(conn, item_id: int) -> dict | None:
    row = conn.execute(
        "SELECT i.*, q.question, q.ground_truth,"
        "       c.model, c.config_id, c.config_name, c.label, c.think,"
        "       c.provider, c.effort"
        " FROM eval_items i"
        " JOIN eval_questions q ON q.id = i.question_id"
        " JOIN eval_run_configs c ON c.id = i.run_config_id"
        " WHERE i.id = ?", (int(item_id),)).fetchone()
    return dict(row) if row is not None else None


def finish_item(conn, item_id: int, *, answer: str, sources, steps, stats,
                duration_s: float, thread_id: str | None) -> None:
    conn.execute(
        "UPDATE eval_items SET status = 'done', finished_at = ?,"
        " duration_s = ?, answer = ?, sources = ?, steps = ?, stats = ?,"
        " thread_id = ?, error = NULL WHERE id = ?",
        (_now(), float(duration_s), answer,
         json.dumps(sources or [], ensure_ascii=False),
         json.dumps(steps or [], ensure_ascii=False),
         json.dumps(stats or {}, ensure_ascii=False),
         thread_id, int(item_id)))
    conn.commit()


def fail_item(conn, item_id: int, error: str,
              max_attempts: int = MAX_ATTEMPTS) -> bool:
    """Record a failure; back to pending while attempts remain, final `error`
    after that. Returns True when the failure is final."""
    row = conn.execute("SELECT attempts FROM eval_items WHERE id = ?",
                       (int(item_id),)).fetchone()
    if row is None:
        return True
    final = row["attempts"] >= max_attempts
    conn.execute(
        "UPDATE eval_items SET status = ?, finished_at = ?, error = ?"
        " WHERE id = ?",
        ("error" if final else "pending", _now() if final else None,
         error[:2000], int(item_id)))
    conn.commit()
    return final


def release_stale_items(conn) -> int:
    """Items left `running` by a process that died mid-answer go back to
    pending on worker start — their attempt already counted."""
    cur = conn.execute(
        "UPDATE eval_items SET status = 'pending' WHERE status = 'running'")
    conn.commit()
    return cur.rowcount or 0


def items_open(conn, run_id: int) -> int:
    return conn.execute(
        "SELECT COUNT(*) AS n FROM eval_items WHERE run_id = ?"
        " AND status IN ('pending', 'running')", (int(run_id),)).fetchone()["n"]


# --- Judge side -----------------------------------------------------------

def judge_targets(conn, run_id: int) -> list[dict]:
    """Per question: the finished items the judge can look at, with answers
    and the ground truth. Questions with fewer than one finished answer are
    skipped by the caller; error items are simply absent."""
    questions = {}
    for row in conn.execute(
            "SELECT i.id AS item_id, i.answer, i.sources, i.question_id,"
            "       q.question, q.ground_truth, q.position"
            " FROM eval_items i JOIN eval_questions q ON q.id = i.question_id"
            " WHERE i.run_id = ? AND i.status = 'done'"
            " ORDER BY q.position, i.id", (int(run_id),)):
        q = questions.setdefault(row["question_id"], {
            "question_id": row["question_id"], "position": row["position"],
            "question": row["question"], "ground_truth": row["ground_truth"],
            "items": []})
        q["items"].append({
            "item_id": row["item_id"], "answer": row["answer"] or "",
            "source_count": len(_loads(row["sources"]) or [])})
    return sorted(questions.values(), key=lambda q: q["position"])


def replace_judgments(conn, run_id: int, rows: list[dict],
                      judge_model: str) -> None:
    """A judge pass replaces the previous automatic verdicts of the run —
    human reviews are never touched."""
    conn.execute("DELETE FROM eval_judgments WHERE run_id = ?", (int(run_id),))
    now = _now()
    for r in rows:
        conn.execute(
            "INSERT INTO eval_judgments (run_id, question_id, item_id, kind,"
            " judge_model, verdict, score, rationale, detail, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (int(run_id), int(r["question_id"]), r.get("item_id"), r["kind"],
             judge_model, r.get("verdict"), r.get("score"),
             r.get("rationale"),
             json.dumps(r["detail"], ensure_ascii=False)
             if r.get("detail") is not None else None, now))
    conn.commit()


# --- Review side ----------------------------------------------------------

def blind_order(run_id: int, question_id: int, item_ids: list[int]) -> list[int]:
    """The shuffled display order of a question's answers — deterministic per
    (run, question), so the letters stay put across visits and reviewers. The
    blinding is an anti-bias aid for an honest reviewer, not a secret."""
    order = sorted(item_ids)
    random.Random(run_id * 100003 + question_id).shuffle(order)
    return order


def questions_overview(conn, run_id: int, user_id: str | None) -> list[dict]:
    rows = conn.execute(
        "SELECT q.id, q.position, q.question, q.ground_truth"
        " FROM eval_questions q JOIN eval_runs r ON r.catalog_id = q.catalog_id"
        " WHERE r.id = ? ORDER BY q.position", (int(run_id),)).fetchall()
    reviews = {r["question_id"]: dict(r) for r in conn.execute(
        "SELECT question_id, verdict, best_item_id, revealed"
        " FROM eval_reviews WHERE run_id = ? AND user_id = ?",
        (int(run_id), user_id or ""))}
    votes = {r["question_id"]: r["n"] for r in conn.execute(
        "SELECT question_id, COUNT(*) AS n FROM eval_reviews"
        " WHERE run_id = ? GROUP BY question_id", (int(run_id),))}
    out = []
    for row in rows:
        counts = {"done": 0, "error": 0, "open": 0}
        for r in conn.execute(
                "SELECT status, COUNT(*) AS n FROM eval_items"
                " WHERE run_id = ? AND question_id = ? GROUP BY status",
                (int(run_id), row["id"])):
            if r["status"] in ("done", "error"):
                counts[r["status"]] = r["n"]
            else:
                counts["open"] += r["n"]
        out.append({
            "id": row["id"], "position": row["position"],
            "question": row["question"],
            "has_ground_truth": bool(row["ground_truth"]),
            "items": counts,
            "my_review": reviews.get(row["id"]),
            "votes": votes.get(row["id"], 0)})
    return out


def _blind_items(order: list, items: dict, judgments: list[dict]
                 ) -> tuple[list[dict], dict]:
    """The answers in blind order, lettered, and the `reveal` block beside."""
    blind_items, reveal = [], {}
    for pos, item_id in enumerate(order):
        item = items[item_id]
        letter = chr(ord("A") + pos)
        blind_items.append({
            "item_id": item_id, "letter": letter, "status": item["status"],
            "answer": item["answer"], "sources": _loads(item["sources"]) or [],
            "steps": _loads(item["steps"]) or [],
            "stats": _loads(item["stats"]) or {},
            "error": item["error"]})
        reveal[str(item_id)] = {
            "label": item["label"], "model": item["model"],
            "config_id": item["config_id"], "config_name": item["config_name"],
            "provider": item["provider"],
            "effort": item["effort"],
            "duration_s": item["duration_s"], "thread_id": item["thread_id"],
            "judgments": [j for j in judgments if j["item_id"] == item_id]}
    return blind_items, reveal


def question_detail(conn, run_id: int, question_id: int,
                    user_id: str | None) -> dict | None:
    """Everything the review screen needs for one question. The answers come
    in blind order labelled A, B, C …; configuration names, judge verdicts and
    timings ride along in a `reveal` block the UI shows only after the vote
    (or on explicit uncovering, which it reports back)."""
    q = conn.execute(
        "SELECT q.id, q.position, q.question, q.ground_truth"
        " FROM eval_questions q JOIN eval_runs r ON r.catalog_id = q.catalog_id"
        " WHERE r.id = ? AND q.id = ?",
        (int(run_id), int(question_id))).fetchone()
    if q is None:
        return None
    items = {r["id"]: dict(r) for r in conn.execute(
        "SELECT i.id, i.status, i.duration_s, i.answer, i.sources, i.steps,"
        "       i.stats, i.error, i.thread_id, c.label, c.model, c.config_id,"
        "       c.config_name, c.provider, c.effort"
        " FROM eval_items i JOIN eval_run_configs c ON c.id = i.run_config_id"
        " WHERE i.run_id = ? AND i.question_id = ?",
        (int(run_id), int(question_id)))}
    order = blind_order(int(run_id), int(question_id), list(items))
    judgments = [dict(r) for r in conn.execute(
        "SELECT item_id, kind, verdict, score, rationale, detail, judge_model"
        " FROM eval_judgments WHERE run_id = ? AND question_id = ?",
        (int(run_id), int(question_id)))]
    my_review = conn.execute(
        "SELECT verdict, best_item_id, notes, revealed, created_at"
        " FROM eval_reviews WHERE run_id = ? AND question_id = ?"
        " AND user_id = ?",
        (int(run_id), int(question_id), user_id or "")).fetchone()
    all_reviews = [dict(r) for r in conn.execute(
        "SELECT username, verdict, best_item_id, revealed, notes, created_at"
        " FROM eval_reviews WHERE run_id = ? AND question_id = ?"
        " ORDER BY created_at", (int(run_id), int(question_id)))]

    blind_items, reveal = _blind_items(order, items, judgments)
    rank_note = next((j for j in judgments
                      if j["kind"] == "rank_note"), None)
    return {
        "question_id": q["id"], "position": q["position"],
        "question": q["question"], "ground_truth": q["ground_truth"],
        "items": blind_items,
        "reveal": reveal,
        "rank_note": rank_note,
        "my_review": dict(my_review) if my_review else None,
        "reviews": all_reviews}


def save_review(conn, run_id: int, question_id: int, user: dict,
                best_item_id: int | None, verdict: str, notes: str | None,
                revealed: bool) -> None:
    existing = conn.execute(
        "SELECT id FROM eval_reviews WHERE run_id = ? AND question_id = ?"
        " AND user_id = ?",
        (int(run_id), int(question_id), user["id"])).fetchone()
    if existing:
        conn.execute(
            "UPDATE eval_reviews SET best_item_id = ?, verdict = ?, notes = ?,"
            " revealed = ?, created_at = ? WHERE id = ?",
            (best_item_id, verdict, notes, 1 if revealed else 0, _now(),
             existing["id"]))
    else:
        conn.execute(
            "INSERT INTO eval_reviews (run_id, question_id, user_id, username,"
            " best_item_id, verdict, notes, revealed, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (int(run_id), int(question_id), user["id"], user["username"],
             best_item_id, verdict, notes, 1 if revealed else 0, _now()))
    conn.commit()


# --- Results --------------------------------------------------------------

def _config_entry(cfg: dict) -> dict:
    """One configuration's leaderboard row before anything is counted."""
    return {
        "run_config_id": cfg["id"], "label": cfg["label"],
        "model": cfg["model"], "config_name": cfg["config_name"],
        "config_id": cfg["config_id"], "provider": cfg.get("provider"),
        "done": cfg["counts"]["done"], "errors": cfg["counts"]["error"],
        "avg_duration_s": cfg.get("avg_duration_s"),
        "human_picks": 0,
        "gt": {"n": 0, "avg_score": None, "richtig": 0, "teilweise": 0,
               "falsch": 0},
        "rank": {"n": 0, "avg_rank": None, "firsts": 0},
        "agreement": {"n": 0, "matched": 0}}


def _tally_judgments(conn, run_id: int, item_config: dict, per: dict):
    """Count the judge's grades into `per`; returns the scores and ranks per
    configuration and the judge's favourite item per question."""
    gt_scores: dict[int, list[float]] = {c: [] for c in per}
    ranks: dict[int, list[float]] = {c: [] for c in per}
    # Judge's favourite per question — for the human<->judge agreement count.
    judge_best: dict[int, int] = {}
    best_gt: dict[int, tuple[float, int]] = {}
    best_rank: dict[int, tuple[float, int]] = {}
    for j in conn.execute(
            "SELECT question_id, item_id, kind, verdict, score"
            " FROM eval_judgments WHERE run_id = ?", (int(run_id),)):
        cfg_id = item_config.get(j["item_id"])
        if cfg_id is None or cfg_id not in per:
            continue
        if j["kind"] == "gt" and j["score"] is not None:
            gt_scores[cfg_id].append(j["score"])
            if j["verdict"] in ("richtig", "teilweise", "falsch"):
                per[cfg_id]["gt"][j["verdict"]] += 1
            q = j["question_id"]
            if q not in best_gt or j["score"] > best_gt[q][0]:
                best_gt[q] = (j["score"], j["item_id"])
        elif j["kind"] == "rank" and j["score"] is not None:
            ranks[cfg_id].append(j["score"])
            q = j["question_id"]
            if q not in best_rank or j["score"] < best_rank[q][0]:
                best_rank[q] = (j["score"], j["item_id"])
    for q, (_, item_id) in best_gt.items():
        judge_best[q] = item_id
    for q, (_, item_id) in best_rank.items():
        judge_best.setdefault(q, item_id)
    return gt_scores, ranks, judge_best


def _tally_reviews(review_rows, item_config: dict, per: dict,
                   judge_best: dict) -> dict:
    """Count the human picks into `per`; returns the human<->judge agreement."""
    agreement = {"n": 0, "matched": 0}
    for r in review_rows:
        if r["verdict"] != "pick" or not r["best_item_id"]:
            continue
        cfg_id = item_config.get(r["best_item_id"])
        if cfg_id in per:
            per[cfg_id]["human_picks"] += 1
        jb = judge_best.get(r["question_id"])
        if jb is not None:
            agreement["n"] += 1
            if jb == r["best_item_id"]:
                agreement["matched"] += 1
    return agreement


def _average_grades(per: dict, gt_scores: dict, ranks: dict) -> None:
    for cfg_id, entry in per.items():
        if gt_scores[cfg_id]:
            entry["gt"]["n"] = len(gt_scores[cfg_id])
            entry["gt"]["avg_score"] = round(
                sum(gt_scores[cfg_id]) / len(gt_scores[cfg_id]), 1)
        if ranks[cfg_id]:
            entry["rank"]["n"] = len(ranks[cfg_id])
            entry["rank"]["avg_rank"] = round(
                sum(ranks[cfg_id]) / len(ranks[cfg_id]), 2)
            entry["rank"]["firsts"] = sum(1 for s in ranks[cfg_id] if s <= 1.0)


def results(conn, run_id: int) -> dict | None:
    """The leaderboard: per configuration the human votes, the judge's grades
    and rankings, pace and errors — raw numbers side by side, no composite
    score (engineers rank by the column that matters to them)."""
    run = get_run(conn, run_id)
    if run is None:
        return None
    item_config = {r["id"]: r["run_config_id"] for r in conn.execute(
        "SELECT id, run_config_id FROM eval_items WHERE run_id = ?",
        (int(run_id),))}
    per = {cfg["id"]: _config_entry(cfg) for cfg in run["configs"]}
    gt_scores, ranks, judge_best = _tally_judgments(conn, run_id, item_config,
                                                    per)
    review_rows = conn.execute(
        "SELECT question_id, best_item_id, verdict FROM eval_reviews"
        " WHERE run_id = ?", (int(run_id),)).fetchall()
    tie_votes = sum(1 for r in review_rows if r["verdict"] == "tie")
    none_votes = sum(1 for r in review_rows if r["verdict"] == "none")
    agreement = _tally_reviews(review_rows, item_config, per, judge_best)
    _average_grades(per, gt_scores, ranks)

    question_total = conn.execute(
        "SELECT COUNT(*) AS n FROM eval_questions q"
        " JOIN eval_runs r ON r.catalog_id = q.catalog_id WHERE r.id = ?",
        (int(run_id),)).fetchone()["n"]
    reviewed = len({r["question_id"] for r in review_rows})
    return {
        "run": {k: run[k] for k in ("id", "name", "status", "judge_model",
                                    "judge_state", "catalog_name",
                                    "created_at", "finished_at")},
        "configs": [per[cfg["id"]] for cfg in run["configs"]],
        "questions": question_total,
        "reviewed_questions": reviewed,
        "tie_votes": tie_votes,
        "none_votes": none_votes,
        "agreement": agreement}
