"""One item's way through the pipeline, and one real example of a step."""
from __future__ import annotations

import json

from fastapi import HTTPException, Request

from backend.data import connect
from backend.i18n import normalize
from mpa_corpus import content, projection, work
from mpa_corpus import graph as pipelines
from mpa_corpus import nodes as node_types

from ._common import (
    _in_scope,
    _log,
    _pipeline_or_404,
    _place,
    _result_rows_sql,
    require_machine,
    router,
)
from .failures import (
    _node_of,
    _with_projects,
)
from .results import (
    _general_rows,
    _published_state,
    _result_output,
    _step_input,
    _typed_where,
)
from .runs import _target_or_404


@router.get("/api/pipelines/{pipeline_id}/items/{target_kind:path}/{target_id}/trace")
def api_item_trace(pipeline_id: int, target_kind: str, target_id: int,
                   request: Request, run: int | None = None,
                   lang: str | None = None) -> dict:
    """One item's way through the pipeline: for every step that concerns it,
    the stored result IN FULL plus the input the step read. A crop's trace
    includes its page's text steps and its document's metadata, so the whole
    derivation chain reads in one place. Admins additionally see the rendered
    prompt per model step — prompts are admin material, like the editor that
    sets them.

    `target_kind` is `:path` because it CONTAINS a slash: a discriminator is a
    content type's own word, and every type but the file has a namespace in it
    (`mpa/page`, `pdf/figure`, `pdf/block`). Without it the route matched only
    `document` and answered 404 for every item in the corpus — the trace
    dialog, dead for pages and crops, in the one view built for asking why a
    step did what it did. Same declaration as `/api/items/{type}/{id}/media`,
    which had the slash from its first day and therefore never broke."""
    require_machine(request, normalize(lang), pipeline_id=pipeline_id, run_id=run)
    with_prompt = True
    # `target_kind` is what `step_results` stores, so the set of legal values is
    # the set of registered content types — three built-ins whose words predate
    # the type system, plus whatever a plugin contributed. Spelled as a list
    # here, a plugin's picture would have no trace at all.
    traceable = {t["target_kind"]: t["id"] for t in content.json()}
    if target_kind not in traceable:
        raise HTTPException(400, f"unknown item kind: {target_kind}")
    item_kind = traceable[target_kind]
    conn = connect()
    try:
        pipeline = _pipeline_or_404(conn, pipeline_id, run)
        _target_or_404(conn, pipeline, target_kind, target_id, normalize(lang))
        family = _trace_family(conn, item_kind, int(target_id))
        fig, picture, doc = family["fig"], family["picture"], family["doc"]
        ids_by_unit = {node_types.PAGE: family["page"], node_types.FILE: doc}
        if picture is not None or family["located"]:
            ids_by_unit[item_kind] = int(target_id)
        steps = _trace_steps(conn, pipeline, ids_by_unit, item_kind,
                             int(target_id), with_prompt)
        at_file = {"doc_id": doc, "filename": family["filename"]}
        _with_projects(conn, [at_file])
        return {
            "pipeline_id": pipeline["id"],
            "target_kind": target_kind, "target_id": int(target_id),
            "doc_id": doc, "filename": at_file["filename"],
            "place": family["place"],
            "project_id": at_file.get("project_id"),
            "item_type": item_kind,
            # What the corpus HOLDS about this item, before how it got there.
            # The steps below answer "how", which is the longer question and
            # was the only one this view answered — so a person checking a
            # result read six step outputs to find out what the corpus
            # actually says.
            "published": _published_state(conn, pipeline, item_kind,
                                          int(target_id)),
            "figure": ({"figure_id": fig["id"], "figure_kind": fig["kind"],
                        "caption": fig["caption"], "ref_no": fig["ref_no"]}
                       if fig is not None else
                       ({"figure_id": picture.id, "item_type": picture.type,
                         "figure_kind": picture.kind,
                         "caption": picture.caption,
                         "ref_no": picture.ref_no}
                        if picture is not None else None)),
            "steps": steps}
    finally:
        conn.close()


def _trace_family(conn, item_kind: str, target_id: int) -> dict:
    """The traced item's family — its picture, part and file — with the file
    name and place it reads under; 404 for an unknown item."""
    if content.is_visual(item_kind) and not content.is_part(item_kind):
        return _picture_family(conn, item_kind, target_id)
    if content.is_part(item_kind):
        located = content.locate(conn, item_kind, target_id)
        if located is None:
            raise HTTPException(404, f"unknown part: {target_id}")
        return _located_family(conn, item_kind, located, page=target_id)
    if item_kind == node_types.FILE:
        row = conn.execute(
            "SELECT id, filename FROM files WHERE id = ?",
            (target_id,)).fetchone()
        if row is None:
            raise HTTPException(404, f"unknown document: {target_id}")
        return {"fig": None, "picture": None, "page": None,
                "doc": row["id"], "filename": row["filename"], "place": "",
                "located": False}
    # An item in the general table with nothing to look at — a sheet, a
    # slide, a layout block. Its family is its file: `content.locate`
    # reads it through the type's own declared storage, so a type
    # nobody has written yet answers here too.
    located = content.locate(conn, item_kind, target_id)
    if located is None:
        raise HTTPException(404,
                            f"unknown {item_kind}: {target_id}")
    return {**_located_family(conn, item_kind, located, page=None),
            "located": True}


def _picture_family(conn, item_kind: str, target_id: int) -> dict:
    from mpa_corpus import visuals
    found = visuals.load_for(conn, item_kind, [target_id])
    if not found:
        raise HTTPException(404, f"unknown item: {target_id}")
    picture = found[0]
    # Its family, out of the type's own declaration: the file it
    # belongs to, and the PART it hangs off where it hangs off one. A
    # crop had a query of its own here (`figures JOIN pages JOIN
    # files`), which is what made "the trace of a picture" mean "the
    # trace of a crop".
    fig = {"id": picture.id, "kind": picture.kind,
           "caption": picture.caption, "ref_no": picture.ref_no,
           "place": picture.place, "doc_id": picture.file_id,
           "filename": picture.filename}
    return {"fig": fig, "picture": picture,
            "page": (picture.parent_id
                     if content.is_part(picture.parent_type) else None),
            "doc": picture.file_id, "filename": fig["filename"],
            "place": fig["place"], "located": False}


def _located_family(conn, item_kind: str, located: dict,
                    page: int | None) -> dict:
    doc = located["file_id"]
    row = conn.execute(
        "SELECT COALESCE(NULLIF(filename, ''), name) AS filename"
        " FROM files WHERE id = ?", (doc,)).fetchone()
    return {"fig": None, "picture": None, "page": page, "doc": doc,
            "filename": row["filename"] if row else None,
            "place": content.render_locator(item_kind, located.get("locator")),
            "located": False}


def _trace_steps(conn, pipeline: dict, ids_by_unit: dict, item_kind: str,
                 target_id: int, with_prompt: bool) -> list[dict]:
    """Every step that concerns the item's family, in graph order."""
    order = pipelines.topo_order([n["node_id"] for n in pipeline["nodes"]],
                                 pipeline["edges"])
    by_id = {n["node_id"]: n for n in pipeline["nodes"]}
    steps = []
    for node_id in order:
        node = by_id[node_id]
        try:
            nt = node_types.get(node["kind"])
        except KeyError:
            # A kind nobody registered — a plugin that is disabled or gone,
            # or a graph saved before a kind was renamed. It used to raise
            # out of this whole loop and answer 500, so the trace of every
            # item of that graph was gone at exactly the moment somebody
            # went looking for why a step had stopped working. A stale step
            # is left out; the rest of the item's story reads. Same
            # treatment the scheduler gives it, and for the same reason.
            _log.warning("trace: skipping unknown kind %s", node["kind"])
            continue
        if nt.completion in (node_types.C_NONE, node_types.C_PROJECTION):
            continue
        node_unit = work.item_type(pipeline, node)
        item = ids_by_unit.get(node_unit)
        if item is None:
            continue
        if node_unit == item_kind and _made_elsewhere(
                conn, pipeline, node_id, node_unit, target_id):
            continue
        steps.append(_trace_step(conn, pipeline, node, nt, node_unit,
                                 int(item), with_prompt))
    return steps


def _made_elsewhere(conn, pipeline: dict, node_id: str, node_unit: str,
                    target_id: int) -> bool:
    """A derived item must belong to THIS pipeline's producing step — a
    crop from another detection, a picture from another extraction,
    never met these nodes. The column is the type's, not `figures`'."""
    step_column = content.storage(node_unit).step_column
    if not step_column:
        return False
    source_key = work.item_source_key(pipeline, node_id, node_unit)
    store = content.storage(node_unit)
    own = conn.execute(
        f"SELECT {step_column} AS k FROM {store.table}"
        f" WHERE {store.id_column} = ?",
        (target_id,)).fetchone()
    return bool(source_key and own and own["k"] != source_key)


def _trace_step(conn, pipeline: dict, node: dict, nt, node_unit: str,
                item: int, with_prompt: bool) -> dict:
    """One step of a trace: its full result, its state and what it read."""
    output = _result_output(conn, pipeline, node, nt, item,
                            full=True, item_type=node_unit)
    failure = conn.execute(
        "SELECT outcome, detail, created_at FROM step_results WHERE"
        " step_key = ? AND target_kind = ? AND target_id = ?"
        " AND outcome IN ('attempt', 'error')",
        (node["step_key"], content.target_kind(node_unit),
         item)).fetchone()
    status = "done" if output is not None else "open"
    error = None
    if failure is not None and output is None:
        status = "error" if failure["outcome"] == "error" else "retrying"
        try:
            error = json.loads(failure["detail"] or "{}").get("error")
        except (ValueError, TypeError):
            error = None
    return {
        "node_id": node["node_id"], "label": node.get("label") or None,
        "kind": node["kind"], "input_type": node_unit,
        "target_id": item, "status": status, "error": error,
        "output": output,
        "input": _step_input(conn, pipeline, node, nt, item,
                             with_prompt=with_prompt)
        if output is not None or status != "open" else None}


def _example_handle_sql(item_type: str) -> tuple[str, str]:
    """(joins, selected handle columns) that resolve a result row to the report
    page or picture it belongs to — the identity a person needs to check it."""
    if item_type == node_types.FILE:
        return (" JOIN files d ON d.id = r.{id_col}",
                ("NULL AS figure_id, NULL AS caption,"
                 " d.filename, d.id AS doc_id"))
    # An item in the general table: it carries its own file, and its caption
    # is a `meta_json` field rather than a column, so the handle keeps the
    # shape and leaves the caption to the item view.
    return ((" JOIN items i ON i.id = r.{id_col}"
             " JOIN files d ON d.id = i.file_id"),
            ("i.id AS figure_id, i.meta_json AS meta_json,"
             " i.locator AS locator,"
             " COALESCE(NULLIF(d.filename, ''), d.name) AS filename,"
             " d.id AS doc_id"))


def _example_item(row, item_type: str) -> dict:
    """One example result, as the card shows it. `item_type` is the node's
    resolved type and is what renders the place: a row does not carry its own
    type, and the address is only readable by whoever declared it."""
    return {"target_id": int(row["target_id"]),
            "figure_id": row["figure_id"], "caption": _row_caption(row),
            "place": _place(row, item_type), "filename": row["filename"],
            "doc_id": row["doc_id"], "parts": None, "part_type": None}


def _row_caption(row) -> str | None:
    """What the maker called this item, where a narrow table has it in a column
    and `items` has it in `meta_json`."""
    keys = row.keys() if hasattr(row, "keys") else ()
    if "caption" in keys:
        return row["caption"]
    if "meta_json" not in keys:
        return None
    caption = projection.decode_locator(row["meta_json"]).get("caption")
    return caption or None


@router.get("/api/pipelines/{pipeline_id}/steps/{node_id}/example")
def api_step_example(pipeline_id: int, node_id: str, request: Request,
                     offset: int = 0, run: int | None = None,
                     lang: str | None = None) -> dict:
    """ONE real stored result of this step, with the input the step read — the
    example behind a card in the editor: not what the step WOULD do, but what
    it did to a real report page or crop. That is what lets a person judge a
    prompt or a threshold before touching it. `offset` cycles through the
    stored results (newest first) and wraps, so "another example" never runs
    dry. Projections answer with the projected value, the source node with a
    real document; pure topology (merge) has honestly nothing to show. Admins
    additionally see the rendered prompt per model step."""
    require_machine(request, normalize(lang), pipeline_id=pipeline_id, run_id=run)
    with_prompt = True
    conn = connect()
    try:
        pipeline = _pipeline_or_404(conn, pipeline_id, run)
        node = _node_of(pipeline, node_id)
        nt = node_types.get(node["kind"])
        item_type = work.item_type(pipeline, node)
        base = {"node_id": node_id, "kind": node["kind"],
                "input_type": item_type,
                "supported": True, "total": 0, "offset": 0,
                "item": None, "step": None}

        # Pure topology: nothing is computed, nothing is stored.
        if nt.completion == node_types.C_NONE:
            if node["kind"] != "source.documents":
                base["supported"] = False
                return base
            return _source_example(conn, pipeline, item_type, base, offset)
        # Projections: the value of record they wrote, not a result table.
        # Only over an ITEM — a file's fields are a set and not one value, so
        # there is no single answer to show as "the example"; the results list
        # shows them per file instead.
        if nt.completion == node_types.C_PROJECTION:
            if node["kind"] != "store.item":
                base["supported"] = False
                return base
            return _projection_example(conn, pipeline, node, item_type, base,
                                       offset)
        return _result_example(conn, pipeline, node, nt, item_type, base,
                               offset, with_prompt)
    finally:
        conn.close()


def _pick(conn, base: dict, offset: int, count_sql: str, row_sql: str,
          params: tuple = ()) -> object:
    """Total + the row at the wrapped offset, newest first."""
    total = conn.execute(count_sql, params).fetchone()[0]
    base["total"] = int(total)
    if not total:
        return None
    base["offset"] = max(0, int(offset)) % int(total)
    return conn.execute(row_sql, (*params, base["offset"])).fetchone()


def _source_example(conn, pipeline: dict, item_type: str, base: dict,
                    offset: int) -> dict:
    """The source node's example: a real document."""
    scoped, scoped_params = _in_scope(pipeline, "files.id")
    row = _pick(conn, base, offset,
                f"SELECT COUNT(*) FROM files WHERE 1 = 1{scoped}",
                "SELECT id AS target_id, NULL AS figure_id,"
                " NULL AS caption, filename,"
                " id AS doc_id, parts, part_type FROM files"
                f" WHERE 1 = 1{scoped} ORDER BY id DESC LIMIT 1 OFFSET ?",
                tuple(scoped_params))
    if row is not None:
        base["item"] = {**_example_item(row, item_type), "parts": row["parts"],
                        "part_type": row["part_type"]}
    return base


def _projection_example(conn, pipeline: dict, node: dict, item_type: str,
                        base: dict, offset: int) -> dict:
    """A projection's example: the value of record it wrote."""
    # The projected value, out of `item_text` whatever kind of item it
    # is. It was two branches, one per projection node, and they read
    # the same table with the same WHERE — a page's projection and a
    # crop's were never two questions, only two nodes.
    # Under THIS node's key: every pipeline projects now, so an
    # example read without one would show a neighbouring graph's
    # answer as this step's output. The unclaimed key rides along for
    # the same reason every read scopes that way — a row no step has
    # taken belongs to whoever asks.
    where = ("it.item_type = ? AND it.step_key IN (?, '')"
             " AND it.text != ''")
    params: tuple = (item_type, node["step_key"])
    scoped, scoped_params = _in_scope(pipeline, "it.file_id")
    where += scoped
    params = (*params, *scoped_params)
    row = _pick(
        conn, base, offset,
        f"SELECT COUNT(*) FROM item_text it WHERE {where}",
        "SELECT it.item_id AS target_id, it.item_id AS figure_id,"
        " NULL AS caption, it.locator AS locator,"
        " COALESCE(NULLIF(d.filename, ''), d.name) AS filename,"
        " d.id AS doc_id, it.text, it.char_count"
        " FROM item_text it JOIN files d ON d.id = it.file_id"
        f" WHERE {where} ORDER BY it.item_id DESC LIMIT 1 OFFSET ?",
        params)
    output = row and {"kind": "text", "text": row["text"],
                      "char_count": row["char_count"]}
    if row is not None:
        base["item"] = _example_item(row, item_type)
        base["step"] = {
            "node_id": node["node_id"], "label": node.get("label") or None,
            "kind": node["kind"], "input_type": item_type,
            "target_id": int(row["target_id"]), "status": "done",
            "error": None, "output": output, "input": None}
    return base


def _example_where(pipeline: dict, node: dict, nt, item_type: str,
                   table: str) -> tuple[str, tuple]:
    """The WHERE over a counting step's result rows, scoped to the
    pipeline's files."""
    where = "r.step_key = ?"
    params: tuple = (node["step_key"],)
    if table == "step_results":
        where += (" AND r.target_kind = ?"
                  " AND r.outcome NOT IN ('attempt', 'error')")
        params = (*params, content.target_kind(item_type))
    elif _general_rows(table, item_type, nt):
        typed, typed_params = _typed_where(item_type, "r")
        where += typed
        params = (*params, *typed_params)
    scoped, scoped_params = _in_scope(pipeline, "d.id")
    return where + scoped, (*params, *scoped_params)


def _example_order(nt, id_col: str) -> str:
    """Instructive examples first, newest first among them."""
    order = f"r.{id_col} DESC"
    if nt.output_type and content.known(nt.output_type) \
            and content.storage(nt.output_type).table == "items":
        # A producing step: parents that actually YIELDED something first —
        # a page where nothing was found is an honest result, but not the
        # instructive example.
        order = (f"EXISTS(SELECT 1 FROM items ix WHERE ix.parent_id"
                 f" = r.{id_col} AND ix.step_key = r.step_key) DESC, "
                 + order)
    if node_types.writes_text(nt):
        # Text steps: pages with substantial text first — "[Leere Seite]"
        # is an honest result, but not the instructive example.
        order = "(LENGTH(COALESCE(r.text, '')) >= 200) DESC, " + order
    return order


def _result_example(conn, pipeline: dict, node: dict, nt, item_type: str,
                    base: dict, offset: int, with_prompt: bool) -> dict:
    """Every counting step: the same rows the results list reads."""
    rows_at = _result_rows_sql(node, nt, item_type)
    if rows_at is None:
        base["supported"] = False
        return base
    table, id_col = rows_at
    joins, handle = _example_handle_sql(item_type)
    joins = joins.format(id_col=id_col)
    where, params = _example_where(pipeline, node, nt, item_type, table)
    order = _example_order(nt, id_col)
    row = _pick(
        conn, base, offset,
        f"SELECT COUNT(*) FROM {table} r{joins} WHERE {where}",
        f"SELECT r.{id_col} AS target_id, {handle} FROM {table} r{joins}"
        f" WHERE {where} ORDER BY {order} LIMIT 1 OFFSET ?",
        params)
    if row is not None:
        target_id = int(row["target_id"])
        base["item"] = _example_item(row, item_type)
        base["step"] = {
            "node_id": node["node_id"], "label": node.get("label") or None,
            "kind": node["kind"], "input_type": item_type,
            "target_id": target_id, "status": "done", "error": None,
            "output": _result_output(conn, pipeline, node, nt, target_id,
                                     full=True, item_type=item_type),
            "input": _step_input(conn, pipeline, node, nt, target_id,
                                 with_prompt=with_prompt)}
    return base
