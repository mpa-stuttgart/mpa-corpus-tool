"""The overnight worker of the comparison lab.

One daemon thread (lifespan-started like analysis_worker,
gated by MPA_EVAL_WORKER): it finds the open run, claims the next pending
item configuration-major, answers it with the SAME engine a live chat uses —
`agentgraph.run_turn_events` with the item's model, data state, filters and
thinking — and stores the full result (answer, source registry, step
protocol, timings). When every item is settled it runs the judge pass.

Unattended does not mean stripped: the toolset is the live one. What differs
is who answers the pauses —

  * a clarifying question gets the standing instruction that nobody is there
    (one continuation), then "answer now" forces the final answer;
  * an item over its time budget is ended the way the live button ends a
    turn: the stream is closed and a finalize continuation collects the
    answer from what the thread already gathered.

NOTHING leaves the house (decision 2026-08-17 for the lab, 2026-10-14 for
the whole tool): a column naming a cloud CANDIDATE fails its items with a
clear message instead of transmitting — a refusal where the transmission
would be, not where the row is written.

Every completed item is committed on its own — a restart overnight costs at
most the item in flight, which the startup pass puts back to pending.
"""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid

from backend.data import connect, evals
from backend.i18n import normalize, t
from backend.services import eval_judge
from backend.services.llm import request_class

_log = logging.getLogger("backend.services.eval_worker")

POLL_S = float(os.environ.get("MPA_EVAL_POLL_S", "3"))
DEFAULT_ITEM_BUDGET_S = int(os.environ.get("MPA_EVAL_ITEM_BUDGET_S", "900"))
# Budget of the forced final answer after an overrun — the finalize round is
# one LLM call without tools, minutes are plenty.
FINALIZE_BUDGET_S = int(os.environ.get("MPA_EVAL_FINALIZE_BUDGET_S", "300"))
# Continuations a single item gets for followup instructions and declines
# before the worker stops arguing with the model.
MAX_HOPS = 4
# Hard ceiling on continuations of one item, against a pathological loop.
MAX_CONTINUATIONS = 24

_stop = threading.Event()
_thread: threading.Thread | None = None


class _BudgetExceeded(Exception):
    pass


class _WorkerStopping(Exception):
    pass


def _trim_result(row: dict) -> dict:
    out = {k: row.get(k) for k in ("no", "file", "page", "matches")
           if row.get(k) is not None}
    snippet = row.get("snippet")
    if snippet:
        out["snippet"] = str(snippet)[:240]
    return out


class _Collector:
    """Reduce the live phase events into the stored step protocol — the
    review shows HOW an answer came to be (tools, counts, durations,
    subagents), in the same vocabulary as the live tree."""

    def __init__(self):
        self.steps: list[dict] = []
        self.rounds = 0
        self.llm_s = 0.0
        self.cold_start = False
        self.compacted = 0
        self.waves = 0

    def feed(self, ev: dict) -> None:
        if ev.get("type") != "phase":
            return
        node, status = ev.get("node"), ev.get("status")
        if node == "model" and status == "active":
            self.cold_start = True
        elif node == "llm" and status == "done":
            self.rounds += 1
            self.llm_s += ev.get("duration_s") or 0.0
        elif node == "compact" and status == "done":
            self.compacted += ev.get("count") or 0
        elif node == "tool":
            self._feed_tool(ev, status)
        elif node == "swarm" and status == "done":
            self.waves += 1
        elif node == "subagent":
            self._feed_subagent(ev, status)

    def _feed_tool(self, ev: dict, status) -> None:
        if status == "active":
            self.steps.append({"tool": ev.get("tool") or "",
                               "args": ev.get("args") or "",
                               "raw_args": ev.get("raw_args"),
                               "round": ev.get("round")})
            return
        step = self._open_tool(ev.get("tool"))
        if step is None:
            step = {"tool": ev.get("tool") or "",
                    "args": ev.get("args") or "",
                    "round": ev.get("round")}
            self.steps.append(step)
        step["count"] = ev.get("count")
        step["duration_s"] = ev.get("duration_s")
        results = ev.get("results") or []
        if results:
            step["results"] = [_trim_result(r) for r in results[:8]]

    def _feed_subagent(self, ev: dict, status) -> None:
        if status in ("progress", "hint"):
            return          # live rows of a running worker, not its end
        host = next((s for s in reversed(self.steps)
                     if s.get("tool") == "delegate"), None)
        if host is None:
            return
        subs = host.setdefault("subagents", [])
        idx = ev.get("index")
        if status == "active":
            subs.append({"index": idx, "task": ev.get("task") or "",
                         "status": "active"})
            return
        entry = next((s for s in subs if s.get("index") == idx), None)
        if entry is None:
            return
        entry["status"] = (status if status in ("error", "stopped")
                           else "done")
        if ev.get("steps") is not None:
            entry["steps"] = ev.get("steps")
        if ev.get("sources") is not None:
            entry["sources"] = ev.get("sources")
        if ev.get("error"):
            entry["error"] = str(ev["error"])[:300]

    def _open_tool(self, tool: str | None) -> dict | None:
        for s in reversed(self.steps):
            if s.get("tool") == tool and "duration_s" not in s:
                return s
        return None

    def stats(self, **extra) -> dict:
        out = {"rounds": self.rounds, "llm_s": round(self.llm_s, 1)}
        if self.cold_start:
            out["cold_start"] = True
        if self.compacted:
            out["compacted"] = self.compacted
        if self.waves:
            out["waves"] = self.waves
        out.update({k: v for k, v in extra.items() if v not in (None, False, 0)})
        return out


def _consume(events, collector: _Collector, deadline: float) -> dict | None:
    """Drive one engine generator into the collector. Raises _BudgetExceeded
    past the deadline (only while no result arrived — a result in hand is
    worth the few remaining events) and _WorkerStopping on shutdown; both
    close the generator, which ends the graph run the same way an aborted
    HTTP stream does."""
    result = None
    try:
        for ev in events:
            if _stop.is_set():
                raise _WorkerStopping()
            collector.feed(ev)
            if ev.get("type") == "result":
                result = ev
            if result is None and time.time() > deadline:
                raise _BudgetExceeded()
    finally:
        close = getattr(events, "close", None)
        if close:
            close()
    return result


def _first_result(ag, item: dict, tid: str, collector: _Collector,
                  deadline: float, budget: int, filters, lang):
    """Run the question; past the budget, force the answer. Returns the result
    and whether it was forced."""
    events = ag.run_turn_events(
        item["question"], thread_id=tid, model=item["model"],
        filters=filters, think=bool(item["think"]), lang=lang,
        config_id=item["config_id"])
    try:
        return _consume(events, collector, deadline), False
    except _BudgetExceeded:
        _log.info("eval item %s over budget (%ds) — forcing the answer",
                  item["id"], budget)
        return _consume(ag.resume_turn_events(tid, "", finalize=True),
                        collector, time.time() + FINALIZE_BUDGET_S), True


def _continue_turn(ag, tid: str, result, collector: _Collector,
                   deadline: float, lang, finalized: bool):
    """Answer the thread's follow-up questions for nobody (once, then force the
    answer). Returns (result, hops, finalized)."""
    hops = 0
    continuations = 0
    while result is not None and result.get("status") != "done" \
            and continuations < MAX_CONTINUATIONS:
        continuations += 1
        status = result.get("status")
        finalize = False
        if status == "followup" and hops < 1:
            # Once: tell the thread nobody is there, let it work on.
            hops += 1
            answer = t("eval.batch_no_followup", lang)
        elif status == "followup":
            hops += 1
            answer, finalize = "", True
            finalized = True
        else:
            break
        if hops > MAX_HOPS:
            break
        events = ag.resume_turn_events(tid, answer, finalize=finalize)
        result = _consume(events, collector,
                          max(deadline, time.time() + FINALIZE_BUDGET_S))
    return result, hops, finalized


def _answer_item(conn, run: dict, item: dict) -> None:
    from backend.services import agentgraph as ag

    options = run.get("options") or {}
    lang = normalize(options.get("lang"))

    if item.get("provider"):
        # A column naming a cloud provider: nothing is transmitted — the item
        # fails finally, with the reason stored where the run detail shows it.
        # No path writes such a column any more; the refusal stays because
        # this is the last place before the bytes would leave the house.
        evals.fail_item(conn, item["id"], t("eval.cloud_disabled_item", lang),
                        max_attempts=0)
        _log.warning("eval item %s: cloud column %r refused (lab is local-only)",
                     item["id"], item.get("provider"))
        return

    budget = int(options.get("item_budget_s") or DEFAULT_ITEM_BUDGET_S)
    filters = options.get("filters") or None
    # A fresh thread per ATTEMPT, not per item: a failed try leaves its
    # checkpoint behind, and seeding into that thread would stack a second
    # system message mid-history (add_messages appends) — which the strict
    # qwen3.8 chat template refuses ("System message must be at the
    # beginning"). A retried item is a fresh research anyway, not a
    # continuation of the failed one; the item stores the thread id of the
    # attempt that succeeded.
    tid = f"eval-{run['id']}-{item['id']}-{uuid.uuid4().hex[:6]}"
    collector = _Collector()
    t0 = time.time()
    deadline = t0 + budget
    _log.info("eval item %s (%s): %.60r", item["id"], item["label"],
              item["question"])
    try:
        result, finalized = _first_result(ag, item, tid, collector, deadline,
                                          budget, filters, lang)
        result, hops, finalized = _continue_turn(
            ag, tid, result, collector, deadline, lang, finalized)

        answer_text = ((result or {}).get("answer") or "").strip()
        if (result or {}).get("status") != "done" or not answer_text:
            raise RuntimeError("no final answer "
                               f"(status {(result or {}).get('status')})")
        evals.finish_item(
            conn, item["id"], answer=answer_text,
            sources=result.get("sources") or [],
            steps=collector.steps,
            stats=collector.stats(hops=hops,
                                  finalized=finalized, budget_s=budget),
            duration_s=time.time() - t0, thread_id=tid)
        _log.info("eval item %s done in %.0fs (%d rounds)", item["id"],
                  time.time() - t0, collector.rounds)
    except _WorkerStopping:
        # Leave the item `running`; the startup pass releases it.
        raise
    except Exception as exc:   # noqa: BLE001 -- one item must not end the night
        final = evals.fail_item(conn, item["id"],
                                f"{type(exc).__name__}: {exc}")
        _log.warning("eval item %s failed (%s): %s", item["id"],
                     "final" if final else "will retry", exc)


def _judge(conn, run: dict) -> None:
    """The judge pass — always the local model (llm.chat_raw inside
    eval_judge): a cloud judge would carry the answers under judgment, which
    quote report content, out of the house. Only the creator's guidance
    travels as an option."""
    model = run.get("judge_model")
    if not model:
        evals.set_judge_state(conn, run["id"], "off")
        return
    options = run.get("options") or {}
    lang = normalize(options.get("lang"))
    jopts = options.get("judge") or {}
    evals.set_judge_state(conn, run["id"], "running")
    _log.info("judge pass: run %s with %s", run["id"], model)
    try:
        rows = eval_judge.judge_run(conn, run["id"], model, lang,
                                    should_stop=_stop.is_set,
                                    guidance=jopts.get("guidance"))
        evals.replace_judgments(conn, run["id"], rows, model)
        evals.set_judge_state(conn, run["id"], "done")
        _log.info("judge pass done: run %s, %d verdict rows", run["id"],
                  len(rows))
    except eval_judge.JudgeStopped:
        evals.set_judge_state(conn, run["id"], "pending")
    except Exception as exc:   # noqa: BLE001 -- the run must end either way
        _log.exception("judge pass failed: run %s", run["id"])
        evals.set_judge_state(conn, run["id"], "error",
                              error=str(exc)[:500])


def _pass() -> bool:
    """One scheduling decision. True = something was worked (go again at
    once), False = idle (wait a poll interval).

    Everything a pass spends is sent as class "eval": the answering turn with
    its subagents and the judge. Nobody is waiting for it, so a person's
    research goes first in the engine's queue, and it waits for a place in the
    service's batch lane where one is configured. LangGraph hands the class on
    to the nodes it runs on its own threads; a thread the turn starts itself
    has to name it."""
    with request_class("eval"):
        return _pass_as_eval()


def _pass_as_eval() -> bool:
    conn = connect()
    try:
        run = evals.pick_work(conn)
        if run is None:
            return False
        if run["status"] == "running":
            item = evals.claim_item(conn, run["id"])
            if item is not None:
                # End the read transaction the claim's SELECTs left open before
                # the long answer: on Postgres an uncommitted read transaction
                # sits "idle in transaction" for the whole turn, and that is
                # what any CREATE INDEX CONCURRENTLY in the database waits on —
                # the checkpointer's own setup deadlocked on exactly this
                # (2026-08-17). A commit on SQLite is a harmless no-op.
                conn.commit()
                _answer_item(conn, run, item)
                return True
            if evals.items_open(conn, run["id"]) == 0:
                evals.set_run_status(conn, run["id"], "done")
                _log.info("eval run %s: all items settled", run["id"])
                return True     # the judge follows on the next pass
            return False
        # Run finished or cancelled — only the judge is owed. Same commit as
        # above: the judge holds this connection through many LLM calls.
        conn.commit()
        _judge(conn, run)
        return True
    finally:
        conn.close()


def _startup() -> None:
    conn = connect()
    try:
        released = evals.release_stale_items(conn)
        if released:
            _log.info("released %d stale running items", released)
        conn.execute("UPDATE eval_runs SET judge_state = 'pending'"
                     " WHERE judge_state = 'running'")
        conn.commit()
    finally:
        conn.close()


def _loop() -> None:
    try:
        _startup()
    except Exception:   # noqa: BLE001
        _log.exception("eval worker startup pass failed — carrying on")
    while not _stop.is_set():
        try:
            busy = _pass()
        except _WorkerStopping:
            break
        except Exception:   # noqa: BLE001 -- the loop survives everything
            _log.exception("eval worker pass failed")
            busy = False
        if not busy:
            _stop.wait(POLL_S)


def start() -> None:
    global _thread
    if os.environ.get("MPA_EVAL_WORKER", "1") == "0":
        _log.info("eval worker disabled (MPA_EVAL_WORKER=0)")
        return
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="eval-worker", daemon=True)
    _thread.start()
    _log.info("eval worker started")


def stop() -> None:
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=10)
