"""A demand: compute ONE named thing, now, and nothing else.

An **aspect** says what a FILE is analysed for. It is standing configuration, it
is granted by a person or a YAML, and granting one widens the backlog across the
whole corpus (`mpa_corpus.aspects`). A **demand** is the other half of dynamic
analysis and is deliberately not the same mechanism:

| | aspect | demand |
|---|---|---|
| holds for | a file | a THING (an item, or a file) |
| lives | as configuration | for the length of one question |
| asked by | a person, a YAML, project creation | an agent, or a button |
| effect | backlog, a finished run reopens | exactly the chain to that thing |
| recomputes below | yes | **never** |
| widens | yes, over the holdings | **never** |

The agent's real question is never "analyse this report for its figures". It is
"give me the figures of this report", "the graphics on this page", "a textual
version of this one figure". That is a thing, not a configuration, and answering
it by granting an aspect would put the whole corpus branch of that file into the
backlog to answer a question about one page.

## There is no second execution path

This module resolves and orders; it does not compute. The executors already have
exactly the shape a demand needs — `runner.run(conn, pipeline, node, item_ids)`
takes an EXPLICIT id list, because that is what the scheduler hands it out of
`work.next_items`. A demand hands it a different list. Same executors, same
tables, same `step_key`s, so:

* a demanded result is, for the standing pipeline, **finished work** — not a
  second copy beside it, and the progress bar it belongs to fills up by it;
* the second demand for the same figures is not a computation, it is a
  `SELECT` — which is the whole answer to "what if it is asked over and over".
  Nothing is de-duplicated, and the holdings fill in over time exactly where
  somebody actually asks.

What is kept, since 2026-09-28, is THAT it was asked: beside the rows and not
in them (`item_demands`, see "What a request leaves behind" below), so a
comparison can take the holdings with and without what was requested.

## What "never widens" means, precisely

The floor is the step's own NATURAL UNIT. A step that works over the file
(finding the graphics in a document) is run for the file — that is not widening,
that is its unit, and it is therefore computed exactly once. A step that works
over an item is run for that item. A demand never splits a step below its unit
and never carries it above it: no other page of the file, no backlog of the
step, and **no invalidation downstream**. The rule that a grant recomputes
everything below it belongs to the grant and not to this.

The one price, and it has to be known: a demand puts results into a file whose
aspect is not granted. Those items exist and sit OUTSIDE the step's scope
(`work.scope_sql` stays gated on purpose), so the progress display does not
count them and a file can read "0 of 0 figures" with three of them there.
Nothing is thereby wrong — no counter goes over 100 % — and the file view reads
`items.parent_id`, so it shows them anyway.

## A demand goes first

Somebody is waiting on a demand; nobody waits on the backlog. So while one is
served the background gives way (`scheduler.giving_way`: no slice starts, a
running one takes no further item), and every model call of the demand goes
out marked as one (`serving`, `serves_step`) — the host sends it at a better
priority than a pipeline's batch and past the batch lanes (2026-10-14).
"""
from __future__ import annotations

import contextvars
import logging
import threading
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator

from mpa_corpus import content
from mpa_corpus import nodes as node_types
from mpa_corpus import work

_log = logging.getLogger("mpa_corpus.demand")

#: What can be asked for. Two questions, because they are the two the agent
#: has: does the thing EXIST (the crops of this page), and is there a TEXT of
#: it (a reading of this figure). Everything else it needs is a `SELECT`.
WANT_ITEMS = "items"
WANT_TEXT = "text"
WANTS = (WANT_ITEMS, WANT_TEXT)


#: The three things somebody can ask to have computed, as WORDS rather than as
#: content type ids. Both callers speak this — the agent's tool and the button —
#: so the vocabulary is resolved in one place against what the file says it is
#: divided into and what the graph's makers produce.
WHAT_FIGURES = "figures"
WHAT_FIGURE_TEXTS = "figure_texts"
WHAT_PAGE_TEXTS = "page_texts"
WHATS = (WHAT_FIGURES, WHAT_FIGURE_TEXTS, WHAT_PAGE_TEXTS)


#: Set for the length of `serve`: the calls of this context are a demand's.
#: Read by the host's model ports, which otherwise send every step as batch.
#: Crosses into `parallel.compute`'s pool, which copies the context.
_serving = contextvars.ContextVar("demand_serving", default=False)

#: Step keys a demand is computing right now, counted. For the one door a
#: context variable cannot pass: a plugin's step calls the host's model back
#: over HTTP, and says only which step it is (`step_key`).
_serving_steps: Counter = Counter()
_serving_lock = threading.Lock()


def serving() -> bool:
    """Are the calls of this context a demand's?"""
    return _serving.get()


def serves_step(step_key: str | None) -> bool:
    """Is a demand computing this step right now?"""
    if not step_key:
        return False
    with _serving_lock:
        return _serving_steps[step_key] > 0


@contextmanager
def _serving_step(step_key: str) -> Iterator[None]:
    with _serving_lock:
        _serving_steps[step_key] += 1
    try:
        yield
    finally:
        with _serving_lock:
            _serving_steps[step_key] -= 1
            if _serving_steps[step_key] <= 0:
                del _serving_steps[step_key]


class Refused(RuntimeError):
    """A demand that will not be served, with a reason a caller can show.

    A refusal and not a silence: a demand spends GPU, so every way of not doing
    it has to be sayable. The agent puts the reason in the answer rather than
    waiting on something that is never going to happen (`models_paused` is the
    case that matters — the GPU has been handed to the chat the demand is
    coming from).
    """

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class Anchor:
    """The thing a demand is about: an item, or a whole file.

    `content.FILE` as the type is the file itself, which is how the type system
    already spells it everywhere else (`work.item_type`, `_from`).
    """

    type: str
    id: int

    @property
    def is_file(self) -> bool:
        return self.type == content.FILE


# --- What produces what -------------------------------------------------------

def producers(pipeline: dict, want: str, kind: str) -> list[dict]:
    """The nodes that would answer "`want` of `kind`", in graph order.

    A LIST and not one node, and that is what makes branch routing a non-problem
    here. Two branches may both cut pictures out of their own kind of part; the
    demand takes all the candidates and lets `work.pending_sql` decide, because
    the branch filters in it already answer "does this step cover that item" —
    the node on the wrong branch simply yields no ids. Resolving the ambiguity
    here would mean re-deciding, worse, something the derivation gets right.
    """
    if want not in WANTS:
        raise Refused("unknown_want", want)
    out = []
    for node in pipeline.get("nodes") or []:
        try:
            nt = node_types.get(node["kind"])
        except KeyError:
            continue            # a kind whose plugin is gone produces nothing
        if want == WANT_ITEMS:
            # The declaration a step already carries: what it MAKES. The same
            # question `graph._picture_maker` asks when it draws the seed.
            if nt.output_type == kind:
                out.append(node)
            continue
        # A text of `kind` is what the publisher of `kind` puts in the corpus.
        # Not the describing step: its reading is a candidate among several and
        # which one counts is the projection's call (`work.statement_steps`).
        # Demanding the publisher therefore demands the whole reading chain and
        # asks for the answer of record rather than for one opinion.
        if nt.completion != node_types.C_PROJECTION:
            continue
        try:
            if work.item_type(pipeline, node) == kind:
                out.append(node)
        except Exception:       # noqa: BLE001 — an unresolvable node answers nothing
            continue
    if not out:
        raise Refused("nothing_produces_it", f"{want}:{kind}")
    return out


def targets_for(pipeline: dict, what: str,
                part_type: str) -> list[tuple[str, str]]:
    """The three words, resolved to (want, content type) for THIS kind of file.

    Off the graph and off the file's own declaration, never off a name: the part
    type is what the file says it is divided into (`files.part_type`), and the
    picture types are what the graph's makers produce (`graph.picture_sources`,
    the same answer `find_figures` browses with). A corpus whose pictures come
    from a plugin nobody here has heard of is therefore covered.

    A LIST, because a report may hold two kinds of picture — a crop and a
    photograph — and "the figures of this report" means both.
    """
    from mpa_corpus import graph as pipelines

    if what not in WHATS:
        raise Refused("unknown_want", what)
    part = part_type or content.PAGE
    if what == WHAT_PAGE_TEXTS:
        return [(WANT_TEXT, part)]
    want = WANT_ITEMS if what == WHAT_FIGURES else WANT_TEXT
    out: list[tuple[str, str]] = []
    for source in pipelines.picture_sources(pipeline):
        type_id = source["item_type"]
        if (want, type_id) in out:
            continue
        parent = content.get(type_id).parent if content.known(type_id) else ""
        if parent in (part, content.FILE):
            out.append((want, type_id))
    if not out:
        raise Refused("nothing_produces_it", what)
    return out


def part_at(conn, file_id: int, file_version: int, part_type: str,
            page: int) -> Anchor | None:
    """The part a person means by "page N", as an anchor — or None.

    Asked by NUMBER because that is how a person asks, and matched the way the
    read tool matches it: the ADDRESS first (`content.numbered` reads which of
    the type's fields is a number a person would say), the position second. Off
    `items` and not off the projection, because the whole point of a demand is
    that the text is not published yet — a resolution that needed it published
    could never answer the case it exists for.
    """
    rows = conn.execute(
        "SELECT id, ordinal, locator FROM items WHERE file_id = ?"
        " AND file_version = ? AND type = ? ORDER BY ordinal",
        (int(file_id), int(file_version), part_type)).fetchall()
    from mpa_corpus import projection
    for row in rows:
        if content.numbered(part_type,
                            projection.decode_locator(row["locator"]),
                            int(page)):
            return Anchor(part_type, int(row["id"]))
    for row in rows:
        if int(row["ordinal"]) + 1 == int(page):
            return Anchor(part_type, int(row["id"]))
    return None


def chain(pipeline: dict, targets: list[dict]) -> list[dict]:
    """The targets and everything upstream of them, in an order that runs.

    Upstream and never downstream: a demand for the crops of a page does not
    describe them, does not embed them and does not republish the file. What
    "no widening" means at the level of the graph is exactly this closure.

    Ordered by the same reverse walk `aspects.gates` uses, and cycle-tolerant
    for the same reason — a draft graph may hold one, and refusing to answer at
    all would be worse than answering in an order one edge of which is wrong.
    """
    by_id = {n["node_id"]: n for n in pipeline.get("nodes") or []}
    edges = pipeline.get("edges") or []
    incoming: dict[str, list[str]] = {}
    for edge in edges:
        incoming.setdefault(edge["to_node"], []).append(edge["from_node"])

    wanted: list[str] = []
    seen: set[str] = set()

    def visit(node_id: str) -> None:
        if node_id in seen or node_id not in by_id:
            return
        seen.add(node_id)
        for up in incoming.get(node_id, []):
            visit(up)
        wanted.append(node_id)      # after its inputs: that is the run order

    for node in targets:
        visit(node["node_id"])
    return [by_id[n] for n in wanted]


# --- Which items, for this anchor ---------------------------------------------

def file_of(conn, anchor: Anchor) -> int:
    """The file the anchor belongs to — the coarsest address a demand ever uses.

    Every step in the chain is narrowed to this at least, which is what keeps a
    demand off the rest of the corpus even where the anchor's own type cannot
    address a step (a document-level step under an item anchor).
    """
    if anchor.is_file:
        return int(anchor.id)
    row = conn.execute("SELECT file_id FROM items WHERE type = ? AND id = ?",
                       (anchor.type, int(anchor.id))).fetchone()
    if row is None:
        raise Refused("no_such_thing", f"{anchor.type}:{anchor.id}")
    return int(row["file_id"])


def lineage_ids(conn, anchor: Anchor, unit: str) -> list[int] | None:
    """Which items of `unit` this anchor addresses, None for "the whole file".

    Three answers, and the third is why this is computed per step at RUN time
    rather than once up front:

    * the anchor's own type — the anchor, and nothing beside it;
    * a type ABOVE it — the one ancestor it hangs off (the page a figure is on),
      walked through `items.parent_id`;
    * a type BELOW it — its descendants, which **do not exist yet** when the
      demand is planned. That is the ordinary case: demanding the crops of a
      page runs a step over the page, and the step over the crops comes after.
      Asked again after each step, the same walk finds them.

    None where the unit is the file: the step's natural unit is the file and it
    is run for the file, once. Not a widening — see the module docstring.
    """
    if unit == content.FILE:
        return None
    if anchor.is_file:
        return None             # the file narrowing already says everything
    if unit == anchor.type:
        return [int(anchor.id)]
    up = _ancestor(conn, anchor, unit)
    if up is not None:
        return [up]
    return _descendants(conn, anchor, unit)


def _ancestor(conn, anchor: Anchor, unit: str) -> int | None:
    seen: set[int] = set()
    current = int(anchor.id)
    while True:
        row = conn.execute("SELECT parent_id FROM items WHERE id = ?",
                           (current,)).fetchone()
        if row is None or row["parent_id"] is None:
            return None
        parent = int(row["parent_id"])
        if parent in seen:
            return None         # a cycle in the tree: stop rather than spin
        seen.add(parent)
        got = conn.execute("SELECT type FROM items WHERE id = ?",
                           (parent,)).fetchone()
        if got is None:
            return None
        if got["type"] == unit:
            return parent
        current = parent


def _descendants(conn, anchor: Anchor, unit: str) -> list[int]:
    """Ids of `unit` under the anchor — breadth-first over `parent_id`.

    In Python and not a recursive CTE, because the depth is two or three
    (file → page → figure → block) and the breadth is a page's worth of crops.
    A CTE would be the same walk written twice, once per dialect.
    """
    out: list[int] = []
    frontier = [int(anchor.id)]
    seen = set(frontier)
    while frontier:
        marks = ",".join("?" for _ in frontier)
        rows = conn.execute(
            f"SELECT id, type FROM items WHERE parent_id IN ({marks})",
            tuple(frontier)).fetchall()
        nxt = []
        for row in rows:
            item_id = int(row["id"])
            if item_id in seen:
                continue
            seen.add(item_id)
            if row["type"] == unit:
                out.append(item_id)
            else:
                nxt.append(item_id)
        frontier = nxt
    return sorted(out)


def open_items(conn, pipeline: dict, node: dict, anchor: Anchor,
               file_id: int, active: bool = False) -> list[int]:
    """What this step still owes FOR THIS ANCHOR — the demand's slice.

    `work.pending_items(ungated=True)` and then the lineage, in that order and
    both of them: the derivation says what is missing (completion, generation,
    branch, exclusions — all of it unchanged), `ungated` drops the one clause
    that would answer "this corpus is not analysed for that", and the lineage
    says which of the file's items the anchor actually names.
    """
    ids = work.pending_items(conn, pipeline, node, active=active,
                             file_id=file_id, ungated=True)
    if not ids:
        return []
    try:
        unit = work.item_type(pipeline, node)
    except Exception:           # noqa: BLE001 — an unresolvable node owes nothing
        return []
    allowed = lineage_ids(conn, anchor, unit)
    if allowed is None:
        return ids
    keep = set(allowed)
    return [i for i in ids if i in keep]


# --- Planning ------------------------------------------------------------------

def plan(conn, pipeline: dict, want: str, kind: str, anchor: Anchor,
         active: bool = False) -> dict:
    """What serving this demand would run, as far as it can be known now.

    `items` is None for a step whose items do not exist yet, and that is an
    honest answer rather than a missing one: how many crops describing a page
    will cost is not knowable before the page has been cut. The caller says
    "12 pages to read, then whatever that finds" and does not invent a number.
    """
    targets = producers(pipeline, want, kind)
    file_id = file_of(conn, anchor)
    steps = []
    for node in chain(pipeline, targets):
        try:
            nt = node_types.get(node["kind"])
        except KeyError:
            # A kind whose plugin is gone. Not a refusal: the chain may still
            # be servable without it (the scheduler treats such a node the same
            # way, as a reason per node rather than a dead graph).
            continue
        if nt.completion == node_types.C_NONE:
            continue            # a source, a pass-through: it owes nothing
        model = node_types.spends_model(node["kind"], node["params"])
        known = open_items(conn, pipeline, node, anchor, file_id, active=active)
        steps.append({"node": node, "node_id": node["node_id"],
                      "kind": node["kind"], "model": model,
                      "items": known, "count": len(known), "final": True})
    # `final` says whether the count can still GROW, and it is false for every
    # step below one that still owes work: that step is going to create the
    # items this one works on. So a non-final count is a floor ("at least this
    # many"), never a guess — nobody has to invent how many crops cutting a
    # page will find.
    owing = False
    for step in steps:
        if owing:
            step["final"] = False
        if step["count"]:
            owing = True
    return {"want": want, "kind": kind, "anchor": anchor, "file_id": file_id,
            "steps": steps,
            "targets": [n["node_id"] for n in targets]}


def plan_what(conn, pipeline: dict, what: str, part_type: str, anchor: Anchor,
              active: bool = False) -> list[dict]:
    """`plan` for each (want, kind) the word resolves to. Usually one."""
    return [plan(conn, pipeline, want, kind, anchor, active=active)
            for want, kind in targets_for(pipeline, what, part_type)]


def cost_of(plans: list[dict], loaded: set[str] | None = None) -> dict:
    """The price of several plans as one answer — what a caller shows and asks
    about. Two kinds of picture are still one question to the person."""
    total = {"items": 0, "unknown": False, "models": [], "cold": [],
             "steps": 0}
    for one in plans:
        priced = cost(one, loaded=loaded)
        total["items"] += priced["items"]
        total["steps"] += priced["steps"]
        total["unknown"] = total["unknown"] or priced["unknown"]
        for model in priced["models"]:
            if model not in total["models"]:
                total["models"].append(model)
        for model in priced["cold"]:
            if model not in total["cold"]:
                total["cold"].append(model)
    return total


def cost(plan_: dict, loaded: set[str] | None = None) -> dict:
    """What serving it would spend: items now, and which models it needs cold.

    The cold list is the whole reason this is asked before serving. A resident
    model answers a demand in seconds and needs nobody's permission; a cold one
    costs up to the whole cold-start budget (300 s on this cluster), and paying
    that silently inside a chat turn is the thing a person would not have
    chosen. So it is asked (`ask_user`) with the number in the sentence.
    """
    warm = loaded or set()
    models, cold = [], []
    items, unknown = 0, False
    for step in plan_["steps"]:
        items += step["count"]
        if not step["final"]:
            unknown = True
        model = step.get("model")
        # Only a step that will actually run counts its model. A step with
        # nothing open and a final count loads nothing, and naming its model
        # here would make a demand for an already-transcribed page ask
        # permission to warm a model it is never going to touch — the surest
        # way to teach a person to say yes without reading.
        if not model or (step["final"] and not step["count"]):
            continue
        if model not in models:
            models.append(model)
            if model not in warm:
                cold.append(model)
    return {"items": items, "unknown": unknown, "models": models,
            "cold": cold, "steps": len(plan_["steps"])}


def adopted_run(conn, wanted_run_id: int | None = None,
                domain: int | None = None) -> dict:
    """The run a demand may be served in, or a refusal naming why not.

    The ADOPTED run and only it. A demand is asked from a chat, the chat
    retrieves against `settings.dataStateRunId`, and a result computed into any
    other run is a result that turn will never see. `runs.reconcile` reopens the
    adopted run when work appears — that is the mechanism a demand rides — and
    it deliberately reopens nothing else, because a pinned run is a version of
    the holdings and adding to it afterwards would make "a run is a version"
    untrue (`docs/develop/pipeline-engine.md`).

    So a research pointed at another saved state is told, rather than quietly
    served somewhere it cannot read: "that data state is closed."

    The adopted run of the asker's domain (`mpa_corpus.domains`): a research
    there reads that one.
    """
    from mpa_corpus import runs as run_ledger

    adopted = run_ledger.used_id(conn, domain)
    if adopted is None:
        raise Refused("no_adopted_state")
    if wanted_run_id is not None and int(wanted_run_id) != int(adopted):
        raise Refused("state_is_closed", str(wanted_run_id))
    run = run_ledger.get_run(conn, adopted)
    if run is None:
        raise Refused("no_adopted_state")
    return run


# --- What a request leaves behind ---------------------------------------------
#
# A demand writes the ordinary rows under the ordinary keys, and that stays: a
# second copy beside the run's would be computed a second time the day the run
# reaches it. What it did NOT keep, until 2026-09-28, was that it had asked —
# and a comparison of "the holdings with and without what agents requested"
# cannot be run over rows that do not say. So the request is kept BESIDE the
# rows: one row per request (`demands`), one per (item, step) it ran or made
# (`item_demands`), the shape `item_exclusions` has, read by the same kind of
# clause.

#: Who asked: an agent's tool, or a person's button (`DemandDialog`).
VIA_AGENT = "agent"
VIA_BUTTON = "button"


def open_request(conn, *, run_id: int | None, what: str, anchor: Anchor,
                 file_id: int, via: str, asked_by: str | None = None,
                 thread_id: str | None = None) -> int:
    """Write down that somebody asked, before anything is computed. Its id.

    Before and not after: a request is served step by step and commits per
    step, so one that fails half-way has still put rows into the corpus, and
    those are still rows somebody asked for.
    """
    cur = conn.execute(
        "INSERT INTO demands (run_id, what, file_id, anchor_type, anchor_id,"
        " via, asked_by, thread_id, items, asked_at)"
        " VALUES (?,?,?,?,?,?,?,?,0,?)",
        (run_id, what, int(file_id), anchor.type, int(anchor.id), via,
         asked_by, thread_id, _now()))
    return int(cur.lastrowid)


def note(conn, pipeline: dict, node: dict, ids: list[int],
         demand_id: int, outside: bool = False) -> bool:
    """Mark that this step ran these items because somebody asked — and the
    items it MADE doing so, which exist only because it ran. Returns whether
    any of it lay outside the file's scope.

    `in_scope` is whether the regular run would have computed it too: the
    file's scope wants this step (the gate and the pause, `work.gate_open`),
    and — `outside` — no step before it in the same request ran outside that
    scope. A step whose input a request computed for a file that did not want
    it is outside too, however cheap its own gate: under `minimal` the merge
    runs, but not over a transcription only a request made. A request that
    merely got there before the scheduler computed nothing the run would lack,
    and a comparison "without what was requested" must not take it away.
    """
    if not ids:
        return False
    unit = work.item_type(pipeline, node)
    key = node["step_key"]
    scoped = set() if outside else work.gate_open(conn, pipeline, node, unit,
                                                   ids)
    rows = [(unit, int(i), key, int(demand_id), 1 if int(i) in scoped else 0)
            for i in ids]
    marks = ",".join("?" for _ in ids)
    if unit == content.FILE:
        made = conn.execute(
            f"SELECT type, id, file_id AS anchor FROM items WHERE step_key = ?"
            f" AND file_id IN ({marks})", (key, *ids)).fetchall()
    else:
        made = conn.execute(
            f"SELECT type, id, parent_id AS anchor FROM items WHERE"
            f" step_key = ? AND parent_id IN ({marks})", (key, *ids)).fetchall()
    rows.extend((r["type"], int(r["id"]), key, int(demand_id),
                 1 if int(r["anchor"]) in scoped else 0) for r in made)
    conn.executemany(
        "INSERT OR REPLACE INTO item_demands (item_type, item_id, step_key,"
        " demand_id, in_scope) VALUES (?,?,?,?,?)", rows)
    return any(not row[4] for row in rows)


def release(conn, pipeline: dict, node: dict, ids: list[int]) -> None:
    """A regular run computed these again: the answer standing is the run's.

    Called by the scheduler after every slice, so it costs one indexed lookup
    where nothing was ever requested under this step — the common case.
    """
    key = node.get("step_key")
    if not ids or not key or conn.execute(
            "SELECT 1 FROM item_demands WHERE step_key = ? LIMIT 1",
            (key,)).fetchone() is None:
        return
    unit = work.item_type(pipeline, node)
    for start in range(0, len(ids), 500):
        chunk = [int(i) for i in ids[start:start + 500]]
        marks = ",".join("?" for _ in chunk)
        conn.execute(
            f"DELETE FROM item_demands WHERE item_type = ? AND step_key = ?"
            f" AND item_id IN ({marks})", (unit, key, *chunk))
    conn.commit()


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --- Serving -------------------------------------------------------------------

def serve(conn, pipeline: dict, plan_: dict, active: bool = False,
          on_step=None, models_paused: bool = False,
          demand_id: int | None = None) -> dict:
    """Run the chain. Returns what it did, per step.

    The ids are asked again immediately before each step rather than taken from
    the plan, and that is the whole mechanism: the step above has just made the
    items this one works on. A plan is an ORDER, not a list of work.

    Committed per step, because a chain is several steps and a demand that
    raises in the middle must leave what it already computed in the corpus. It
    is all under the ordinary keys, so what landed is finished work and the next
    attempt — a retry, the scheduler, a second demand — starts from there.

    With `demand_id` (`open_request`) every step it runs is marked as asked for
    (`note`), a step that failed half-way included.

    The background gives way for the whole chain (`scheduler.giving_way`), and
    its calls are a demand's (`serving`), so they reach the model first.
    """
    from mpa_corpus import scheduler

    # A paused pipeline is not a refusal (2026-10-14). The pause holds the
    # BACKGROUND — the backlog nobody is waiting on — and a demand is the
    # opposite of that: one thing, for a person, now. It used to refuse here,
    # which left a chat on a paused corpus unable to look at the picture it
    # had just been handed.
    token = _serving.set(True)
    try:
        with scheduler.giving_way():
            return _serve(conn, pipeline, plan_, active, on_step,
                          models_paused, demand_id)
    finally:
        _serving.reset(token)


def _brakes(nt, node: dict, models_paused: bool) -> None:
    """The same three brakes the scheduler applies, in the same order, and
    they REFUSE here instead of holding: there is a person waiting on the
    other end of a demand, and "held, try again in 60 seconds" is not an
    answer to a question."""
    from mpa_corpus import capabilities
    from mpa_corpus.executors import remote

    if nt.requires and not capabilities.available(nt.requires):
        raise Refused("not_ready", nt.requires)
    if remote.is_remote(node["kind"]):
        from mpa_corpus import runtime
        transport = runtime.plugins()
        plugin_id = remote.plugin_of(node["kind"])
        if transport is None or not transport.available(plugin_id):
            raise Refused("plugin_unreachable", plugin_id)
    if models_paused and node_types.spends_model(node["kind"],
                                                node["params"]):
        # The GPU has been handed to the live chat — which is very likely
        # where this demand came from. Saying so is the point: waiting for a
        # brake somebody else set is not going to end.
        raise Refused("models_paused", node["node_id"])


def _accounted_run(conn, pipeline: dict, node: dict, ids: list[int]):
    """One step of a demand, accounted as a slice of its own
    (`mpa_corpus.usage`): the pipeline ran for it, and its calls were the
    demand's."""
    from mpa_corpus import runner, usage, work

    with usage.slice_of(pipeline, node, demand=True) as spent:
        failed = True
        try:
            outcomes = runner.run(conn, pipeline, node, ids)
            failed = False
            return outcomes
        finally:
            # A failed step's connection may be in an aborted transaction:
            # the report reads on one of its own then.
            usage.report(None if failed else conn, spent, list(ids),
                         work.item_type(pipeline, node), failed=failed)


def _serve(conn, pipeline: dict, plan_: dict, active: bool, on_step,
           models_paused: bool, demand_id: int | None) -> dict:
    anchor, file_id = plan_["anchor"], plan_["file_id"]
    done, spent = [], 0
    outside = False     # has a step of this request run outside the scope?
    for step in plan_["steps"]:
        node = step["node"]
        try:
            nt = node_types.get(node["kind"])
        except KeyError:
            continue
        ids = open_items(conn, pipeline, node, anchor, file_id, active=active)
        if not ids:
            done.append({"node_id": node["node_id"], "items": 0,
                         "reason": "nothing_open"})
            continue
        _brakes(nt, node, models_paused)
        try:
            with _serving_step(str(node.get("step_key") or "")):
                outcomes = _accounted_run(conn, pipeline, node, ids)
        finally:
            if demand_id is not None:
                outside = note(conn, pipeline, node, ids, demand_id,
                               outside) or outside
            conn.commit()
        spent += len(ids)
        done.append({"node_id": node["node_id"], "items": len(ids),
                     "outcomes": dict(outcomes or {})})
        if on_step is not None:
            on_step(node, ids)
    if demand_id is not None:
        conn.execute("UPDATE demands SET items = items + ? WHERE id = ?",
                     (spent, int(demand_id)))
        conn.commit()
    _log.info("demand served: %s:%s on %s:%s — %d items over %d steps",
              plan_["want"], plan_["kind"], anchor.type, anchor.id,
              spent, len(plan_["steps"]))
    return {"file_id": file_id, "items": spent, "steps": done}
