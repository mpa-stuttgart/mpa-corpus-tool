"""What more than one module of the pipeline routes needs: the router they
all register on, the admission to the machine, the scope of a pipeline's
files, and the readers of results and failures that several views share."""
from __future__ import annotations

import logging
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException, Request

from backend.data import access, connect, counts
from backend.i18n import normalize, t
from mpa_corpus import attributes, content, domains, projection, work
from mpa_corpus import graph as pipelines
from mpa_corpus import nodes as node_types


_log = logging.getLogger("backend.api")

#: The one router every module of this package registers on. `backend.api`
#: mounts it as before, so every URL, and the order they match in, stays.
router = APIRouter()


def require_machine(*args, **kwargs):
    """`backend.api.deps.require_machine`, looked up on the package at call
    time: the routes live in several modules, and one stand-in on the package
    (a test's) has to admit to all of them."""
    from backend.api.routes import pipelines as package
    return package.require_machine(*args, **kwargs)


#: The query value that opens the DEFAULT pipeline from the admin section,
#: whichever group the asker reads in (2026-10-25).
SCOPE_DEFAULT = "default"


def _domain(conn, scope: str | None = None) -> int | None:
    """The domain whose pipelines a management page lists: the OWN domain of
    the group the asker reads in — empty while that group inherits the default
    pipeline, which its admins do not edit — or the default domain when the
    page asks for it (`scope=default`, the admin section's "Standard-Pipeline";
    `require_machine` has already said the asker may)."""
    if scope == SCOPE_DEFAULT:
        return None
    return access.current_own_domain(conn)


def _require_scope(request: Request, lang: str, scope: str | None) -> None:
    """`require_machine`, and for `scope=default` the right to the standard
    pipeline: the global admin's alone — it belongs to the installation, not
    to a group (2026-11-13)."""
    user = require_machine(request, lang)
    if scope == SCOPE_DEFAULT and not (user or {}).get("isAdmin"):
        raise HTTPException(403, t("err.admin.required", lang))


def _inherits(conn, domain: int | None) -> bool:
    """Whether the listed domain is a group that has no pipeline of its own
    and analyses with the default one."""
    return domain is not None and not _domain_pipelines(conn, domain)


def _domain_pipelines(conn, domain: int | None) -> list[dict]:
    return [p for p in pipelines.list_pipelines(conn) if p.get("domain") == domain]


def _in_scope(pipeline: dict, file_expr: str) -> tuple[str, list]:
    """` AND …` keeping `file_expr` to the files the pipeline's domain
    analyses. A step shared by two groups' pipelines (one fingerprint, one
    step key) holds rows about both groups' files; each pipeline's pages show
    its own."""
    held = domains.scope(domains.of_graph(pipeline)).analysed
    if held is None:
        return "", []
    subquery, params = held
    return (f" AND {file_expr} IN (SELECT sf.id FROM files sf"
            f" WHERE sf.project_id IN ({subquery}))", list(params))


def _target_in_scope(pipeline: dict, alias: str = "") -> tuple[str, list]:
    """`_in_scope` for a `step_results` row: an item's file, or the file
    itself — kept on the row (`mpa_corpus.result_files`). Looked up per row
    until 2026-12-18, a correlated subquery into `items` that made the edge
    counts of an open editor 70 % of the database's time."""
    a = f"{alias}." if alias else ""
    return _in_scope(pipeline, f"{a}file_id")


def _mark_blocked_upstream(nodes: list[dict], edges: list[dict]) -> None:
    """Say which nodes are empty because something ABOVE them failed.

    A final `error` never routed its item anywhere (`work._arrival_clause`), so
    a step whose only feeder failed on every item has nothing arrive — and
    reports `0 done, 0 pending, 0 errors`, which is exactly what a step with
    genuinely nothing to do reports. On the run this was found in, one broken
    step at the top left thirteen nodes looking like that and nothing anywhere
    said why; the projection, the embedding, the figure descriptions and the
    metadata extraction were all dark at once.

    Cheap on purpose: no query. Everything needed is already assembled — who
    failed, who is empty, and which edges connect them — so this is a walk over
    what the route has in hand rather than a second pass over the database.
    """
    by_id = {n["node_id"]: n for n in nodes}
    feeders: dict[str, list[str]] = {}
    for e in edges:
        feeders.setdefault(e["to_node"], []).append(e["from_node"])

    def arrival(node_id: str, seen: frozenset) -> tuple[bool, str]:
        """`(anything got through, nearest failure above)`.

        Both halves are needed, and the first outranks the second. Several
        inbound edges are OR-ed (`work._branch_filters`), so a step fed by one
        branch that failed and one that worked is not blocked at all — it is a
        step with a bad branch, and its own counters say the rest. Reporting a
        failure there would send a person to a step that is doing its job.
        """
        delivered, culprit = False, ""
        for up in feeders.get(node_id, ()):
            if up in seen:
                continue          # a cycle: a draft the canvas has not vetted
            above = by_id.get(up)
            if above is None:
                continue
            if above.get("trackable") and above.get("done"):
                delivered = True
                continue
            if above.get("errors"):
                culprit = culprit or up
                continue
            # Neither delivered nor failed: a pass-through, or another step
            # standing on the same failure further up. Keep walking, and blame
            # the failure itself rather than this idle neighbour — the
            # neighbour is not what anybody has to fix.
            up_delivered, up_culprit = arrival(up, seen | {up})
            if up_delivered:
                delivered = True
            elif up_culprit:
                culprit = culprit or up_culprit
        return delivered, culprit

    for node in nodes:
        if not node.get("trackable"):
            continue
        if node.get("done") or node.get("pending") or node.get("errors"):
            continue
        delivered, culprit = arrival(node["node_id"],
                                     frozenset({node["node_id"]}))
        if culprit and not delivered:
            node["blocked_by"] = culprit


def _failure_counts(conn, pipeline: dict, node: dict,
                    until: float | None = None) -> dict[str, int]:
    """How many items of this step are finally failed, and how many are still
    in the queue carrying failed attempts.

    An `attempt` row is only news while the item is still OPEN. It stays behind
    when the item later succeeds, and counting those leftovers reports finished
    work as trouble — a six-minute outage of the model left twelve of them and
    the page claimed twelve items were retrying for the next eleven hours. So
    the attempts are intersected with what is actually still pending, using the
    same derivation the scheduler draws its work from. The extra query only
    runs when there are attempt rows at all, which for most steps is never.

    With `until` that query goes through the counter, as every count a drawn
    graph shows does; not counted yet reads as nothing retrying."""
    key = node["step_key"]
    out = {"error": 0, "attempt": 0}
    scoped, scoped_params = _target_in_scope(pipeline)
    for row in conn.execute(
            "SELECT outcome, COUNT(*) AS n FROM step_results WHERE step_key = ?"
            f" AND outcome IN ('error', 'attempt'){scoped} GROUP BY outcome",
            (key, *scoped_params)):
        out[row["outcome"]] = row["n"]
    if out["attempt"]:
        built = work.pending_sql(pipeline, node)
        if built is None:
            out["attempt"] = 0
        else:
            sql, params = built
            statement = (f"SELECT COUNT(*) FROM step_results WHERE step_key = ?"
                         f" AND outcome = 'attempt' AND target_id IN ({sql})")
            if until is None:
                out["attempt"] = conn.execute(statement,
                                              (key, *params)).fetchone()[0]
            else:
                out["attempt"] = counts.count(conn, statement, (key, *params),
                                              until) or 0
    return out


def _pipeline_or_404(conn, pipeline_id: int, run_id: int | None = None) -> dict:
    """The graph a request is about: a RUN's, when it names one, else the draft.

    `run_id` is what makes the step surfaces work on a version that is not the
    draft — the panel of a historic run has to read that run's step keys, or it
    would show the draft's numbers under the old run's name. It is checked
    against the pipeline in the path rather than trusted: a run id from a stale
    tab must not reach across into another pipeline's graph.

    `get_pipeline` answers an unknown id with the PRIMARY pipeline, which is
    right for a stale editor session and wrong here: a retry must never land on
    a pipeline nobody asked for."""
    pipeline = pipelines.get_pipeline(conn, pipeline_id)
    if int(pipeline["id"]) != int(pipeline_id):
        raise HTTPException(404, f"unknown pipeline: {pipeline_id}")
    if run_id in (None, 0):
        return pipeline
    from mpa_corpus import runs as runs_data
    run = runs_data.get_run(conn, run_id)
    if run is None or int(run["pipeline_id"]) != int(pipeline_id):
        raise HTTPException(404, f"unknown run: {run_id}")
    drawn = runs_data.as_pipeline(conn, run)
    if drawn is None:
        raise HTTPException(404, f"run {run_id} carries no graph")
    return drawn


@contextmanager
def _machine_pipeline(request: Request, lang: str | None, pipeline_id: int,
                      run: int | None):
    """Admit the asker to the machine of one pipeline (at run `run`), then
    yield an open connection and that pipeline; the connection is closed
    whatever happens."""
    require_machine(request, normalize(lang), pipeline_id=pipeline_id, run_id=run)
    conn = connect()
    try:
        yield conn, _pipeline_or_404(conn, pipeline_id, run)
    finally:
        conn.close()


def _review_open_sql(pipeline: dict, node: dict,
                     key: str) -> tuple[str, list] | None:
    """The queue a person works through: everything the step DECIDED BY ITSELF
    and nobody has looked at, plus whatever it has not reached yet.

    The step used to park an item with an outcome of `pending` and wait, so
    "open" meant "no answer at all"; it answers every item now and the queue is
    the answers still marked `auto`. Both halves belong in it: an item the
    worker has not got to is just as much unreviewed as one it has, and a queue
    that only counted the second would empty itself every time the worker fell
    behind."""
    built = work.pending_sql(pipeline, node)
    if built is None:
        return None
    sql, params = built
    kind = content.target_kind(work.item_type(pipeline, node))
    scoped, scoped_params = _target_in_scope(pipeline)
    return (f"SELECT id FROM ({sql}) open_items UNION "
            f"SELECT target_id FROM step_results WHERE step_key = ?"
            f" AND target_kind = ? AND detail LIKE ?{scoped}",
            [*params, key, kind, node_types.AUTO_DECISION_LIKE,
             *scoped_params])


def _review_pending_total(conn, pipeline: dict, node: dict, key: str,
                          until: float | None = None) -> int:
    """Decided and unseen. With `until`, off the counter — for the badges a
    poll draws; the review panel and its decisions read it live."""
    built = _review_open_sql(pipeline, node, key)
    if built is None:
        return 0
    sql, params = built
    statement = f"SELECT COUNT(*) FROM ({sql}) queue"
    if until is None:
        return conn.execute(statement, params).fetchone()[0]
    return counts.count(conn, statement, params, until) or 0


def _statement_sql(item_type: str) -> tuple[str, str]:
    """(table, id column) for a type's statements.

    A decision is stored the same way a model's is, in the table the item's
    type declared. Spelling one at a call site is what would make the review of
    a plugin's pictures write rows nothing reads."""
    return content.derived(item_type).statements


#: Completion predicate -> the channel of `content.DerivedStorage` a visual
#: step writes into. The table is the ITEM TYPE's, never the predicate's.
_VISUAL_CHANNELS = {
    node_types.C_STATEMENT: "statements",
    node_types.C_VECTORS: "vectors",
    node_types.C_VISUAL_VECTORS: "visual_vectors",
}


def _derived_table(item_type: str, nt) -> tuple[str, str] | None:
    """(table, id column) this step writes for this type, or None when it
    writes a table of its own.

    One DECLARATION answers it and it is not a table name: what a step leaves
    about an item comes from `content.DerivedStorage`, keyed off the completion
    — or, for a step whose completion is the general one, off the fact that it
    offers a candidate text (`nodes.writes_text`). Both land in the same place
    now; they were two declarations while a reading lived somewhere a
    description did not.

    The second branch used to read `completion == C_PAGE_TEXT`, one of the
    twelve narrow completions only a built-in can have. It stopped answering
    on 2026-08-24, when the step that reads a page as a picture became a
    plugin's: a contributed step has the GENERAL completion, so the run view
    knew a transcription had happened and could not show what it said."""
    channel = _VISUAL_CHANNELS.get(nt.completion)
    if channel is not None:
        return getattr(content.derived(item_type), channel)
    if node_types.writes_text(nt):
        return content.derived(item_type).statements
    return None


#: (table, id column) a PROJECTION step writes an item into — what the corpus
#: says the item contains, under the step that published it.
#:
#: Not a channel of `content.DerivedStorage` and deliberately not: a channel is
#: one of several things a step may SAY about an item, and every one of them is
#: a candidate. This is the single answer the corpus stands behind, which is
#: why it is one row per (item, step) and why search and citations read it.
_PROJECTED = ("item_text", "item_id")


def _result_rows_sql(node: dict, nt,
                     item_type: str | None = None) -> tuple[str, str] | None:
    """(table, id column) whose rows ARE this step's results."""
    from mpa_corpus import graph as pipelines_data
    if item_type:
        derived = _derived_table(item_type, nt)
        if derived is not None:
            return derived
    entry = pipelines_data._COMPLETION_TABLES.get(nt.completion)
    if entry is not None:
        table, id_col, _unit = entry
        return table, id_col
    if nt.completion == node_types.C_GENERIC:
        return "step_results", "target_id"
    if nt.completion == node_types.C_PROJECTION:
        # A projection's results are the values of record it wrote, and there
        # is one table per kind of record: what the corpus says an ITEM
        # contains, and what it says a FILE's fields are. Answered here since
        # 2026-08-28 — until then every projection in every graph returned an
        # empty list while its card counted a hundred done, because a
        # projection has neither a completion table nor a derived channel. The
        # example panel could show one (it has read `item_text` all along),
        # which is what made the emptiness read as an answer rather than as a
        # missing branch.
        if node["kind"] == "store.attributes":
            return "file_field_values", "file_id"
        return _PROJECTED
    return None


def _place(row, item_type: str, lang: str | None = None) -> str:
    """Where a result row's item sits, in words, from the type that owns it.

    It was `_locator_page`, returning an int read out of `locator["page_no"]` —
    the host reaching into somebody else's address for a field name it happened
    to know. Every consumer then had to put the word "page" in front of it,
    which is wrong for a sheet and absent for an item whose address has no such
    thing. `content.render_locator` is the one renderer, the same one the
    browser mirrors (`plugins.labelFor`), so a place is spelled the same in the
    run view, in the sources list and in a citation.

    "" where the owner has said nothing — a type without a label template, or a
    locator missing a field it names. An empty place is not a gap to fill in:
    it is an item whose address is not something to show a person."""
    keys = row.keys() if hasattr(row, "keys") else ()
    if "locator" not in keys:
        return ""
    return content.render_locator(
        item_type, projection.decode_locator(row["locator"]), lang)


def _drop_results(conn, node: dict, nt, item_type: str,
                  scope_sql: str, params: tuple) -> int:
    """Delete one step's result rows, `step_results` included. Returns how many
    results went — the step's own rows where it has a table of its own, else
    the `step_results` count.

    `scope_sql` carries a `{col}` placeholder so the same restriction can be
    spelled against the result table's id column and against
    `step_results.target_id`."""
    key = node["step_key"]
    rows_at = _result_rows_sql(node, nt, item_type)
    dropped = 0
    if rows_at is not None:
        table, id_col = rows_at
        if table != "step_results":
            cur = conn.execute(
                f"DELETE FROM {table} WHERE step_key = ?"
                + scope_sql.format(col=id_col), (key, *params))
            dropped = max(0, cur.rowcount or 0)
    if nt.writes_attributes:
        # What the step SAID about the files in scope. Read off the
        # declaration, so `attr.regex`, `attr.lookup`, `llm.extract` and a
        # plugin's extraction are all cleared by the same line. It was a
        # `DELETE FROM doc_tags` guarded by one completion predicate — so a
        # recompute of either rule-based attribute step left its statements
        # standing, and there was no way for a contributed one to be reached
        # at all.
        conn.execute(
            "DELETE FROM file_attributes WHERE step_key = ?"
            + scope_sql.format(col="file_id"), (key, *params))
    # The step_results rows go in every case: branch outcomes, failures and
    # attempt counters all belong to the computation being redone.
    cur = conn.execute(
        "DELETE FROM step_results WHERE step_key = ?"
        + scope_sql.format(col="target_id"), (key, *params))
    if rows_at is None or rows_at[0] == "step_results":
        dropped = max(0, cur.rowcount or 0)
    return dropped


def _statement_row(conn, item_type: str, item_id: int, step_key: str,
                   columns: str = "text"):
    """One step's statement about one item, out of the table its type declares
    (`content.DerivedStorage`). Spelling the table at a call site is what would
    make the reader of a plugin's items report a finished step as having
    produced nothing."""
    table, id_col = content.derived(item_type).statements \
        if content.known(item_type) else content.GENERIC_DERIVED.statements
    return conn.execute(
        f"SELECT {columns} FROM {table} WHERE {id_col} = ? AND step_key = ?"
        f" AND item_type = ?", (item_id, step_key, item_type)).fetchone()


def _dry_run_detail(conn, pipeline: dict, node: dict, item_id: int) -> dict:
    """What the step produced, read back before the rollback."""
    nt = node_types.get(node["kind"])
    if nt.completion == node_types.C_STATEMENT:
        # WHICH table a statement about a picture landed in is the item type's
        # business, so it is asked, never spelled here. Spelling it is also how
        # this branch broke: it named the predicate `C_FIGURE_DESC`, which
        # stage 9 renamed to `C_STATEMENT`, and since the name was read before
        # any branch was chosen every dry run of every kind died on the
        # attribute rather than on this line.
        item_type = work.item_type(pipeline, node)
        table, id_col = _statement_sql(item_type)
        row = conn.execute(
            f"SELECT role, text, verdict, detail FROM {table}"
            f" WHERE {id_col} = ? AND step_key = ? AND item_type = ?",
            (item_id, node["step_key"], item_type)).fetchone()
        return {"result": dict(row) if row else None}
    if node_types.writes_text(nt):
        row = _statement_row(conn, work.item_type(pipeline, node), item_id,
                             node["step_key"],
                             "text, LENGTH(COALESCE(text, '')) AS char_count")
        return {"result": dict(row) if row else None}
    if nt.writes_attributes:
        # What the step said about the file, out of the general table. It read
        # four named columns of `doc_meta` — one step's own table, gone with
        # 2026-08-25 — so a dry run of `attr.regex` or of a plugin's
        # extraction reported "no result" for work it had done.
        stated = attributes.read(conn, item_id, [node["step_key"]])
        return {"result": stated or None}
    if node_types.writes_semantics(nt):
        # A statement about the part, like every other thing a step says about
        # an item. This read `page_semantics` — a table that went when blocks
        # became items — so every dry run of a link step raised in here.
        row = _statement_row(conn, work.item_type(pipeline, node), item_id,
                             node["step_key"], "detail")
        return {"result": dict(row) if row else None}
    if nt.completion == node_types.C_DOC_GRAPH:
        row = conn.execute(
            "SELECT sections, units, links FROM doc_graphs WHERE file_id = ?"
            " AND step_key = ?", (item_id, node["step_key"])).fetchone()
        return {"result": dict(row) if row else None}
    row = conn.execute(
        "SELECT outcome, detail, ms FROM step_results WHERE step_key = ?"
        " AND target_id = ?", (node["step_key"], item_id)).fetchone()
    return {"result": dict(row) if row else None}
