"""Step results: what a step produced, item by item, and what it read."""
from __future__ import annotations

import json
import re

from fastapi import Request

from mpa_corpus import attributes, content, domains, exclusions, statements, work
from mpa_corpus import nodes as node_types

from ._common import (
    _PROJECTED,
    _derived_table,
    _in_scope,
    _machine_pipeline,
    _place,
    _result_rows_sql,
    _statement_row,
    router,
)
from .failures import _node_of
from .items import (
    _CHANNEL_EXCLUSION,
    _step_owners,
)


# --- Step results: every result traceable to its real data -------------------
#
# The counters say HOW MANY items a step has finished; these endpoints say
# WHAT it actually did to them — the stored text, statement, outcome or
# vector, per item, with the report page and crop it belongs to, and (in the
# per-item trace) the INPUT the step read: the page text version, the context
# slice, the upstream statement, the exact string an embedding hashed. That is
# the difference between trusting a number and being able to check one.
#
# Reading is for every signed-in user, like the error lists. Sizes bounded.

_RESULT_ITEMS = 30          # rows per results page
_RESULT_PREVIEW = 280       # preview characters per stored text
_VECTOR_PREVIEW_DIMS = 64   # vector components without ?full=1
_VECTOR_NEIGHBORS = 8       # nearest neighbours shown for one vector


def _meta_of(raw) -> dict:
    """An item's `meta_json`, or an empty dict. What a producer knows about one
    of its items beside the text — for an evidence unit its kind and the
    separately stored context, which used to be columns of a table of its own."""
    try:
        value = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _preview(text: str | None, limit: int = _RESULT_PREVIEW) -> str | None:
    if text is None:
        return None
    flat = re.sub(r"\s+", " ", str(text)).strip()
    return flat[:limit] + ("…" if len(flat) > limit else "")


def _typed_where(item_type: str, alias: str = "r") -> tuple[str, list]:
    """The clause a general derived table needs: `item_statements` holds every
    type's rows, so a row only counts when its `item_type` matches. Kept as a
    helper rather than inlined because six queries need it and the day a type
    declares a table of its own it is the one place that has to know."""
    return f" AND {alias}.item_type = ?", [item_type]


def _general_rows(table: str, item_type: str, nt) -> bool:
    """Whether rows in `table` carry the item TYPE beside the id.

    True of every table that holds all types at once — the three derived
    channels and the projection — and false of `step_results`, which is keyed
    by the target KIND instead. Without the clause a crop and a page with the
    same id are one row, which is exactly what the composite key exists to
    stop.
    """
    if table == "step_results":
        return False
    return table == _PROJECTED[0] or _derived_table(item_type, nt) is not None


def _result_handle_sql(item_type: str, id_col: str) -> tuple[str, str]:
    """(joins, selected columns) putting a result row next to its report.

    Two shapes, chosen by where the item hangs: a whole file, which IS one,
    and everything in `items` — a page, a crop, every item a plugin produces —
    which carries its `file_id` itself. The second is what makes a standalone
    picture appear in this list at all; before it, the fallback assumed the id
    WAS a file id, which is true for `mpa/file` and for nothing a plugin makes.
    A crop and a page each had a shape of their own here, for as long as they
    had tables of their own."""
    if item_type == node_types.FILE:
        return (" JOIN files d ON d.id = r.{id_col}".format(id_col=id_col),
                "NULL AS figure_id, d.filename, d.id AS doc_id")
    # The LOCATOR travels whole, and `_place` renders it through the type
    # that owns it. No SQL here parses JSON — two dialects would have to
    # agree on how — and no reader picks a field out of somebody else's
    # address by a name it happens to know.
    return ((" JOIN items i ON i.id = r.{id_col}"
             " JOIN files d ON d.id = i.file_id").format(id_col=id_col),
            "i.id AS figure_id, i.locator AS locator,"
            " COALESCE(NULLIF(d.filename, ''), d.name) AS filename,"
            " d.id AS doc_id")


def _result_output(conn, pipeline: dict, node: dict, nt, target_id: int,
                   full: bool = False, item_type: str | None = None
                   ) -> dict | None:
    """The stored result of one item at one step, shaped per completion kind.
    `full` returns whole texts instead of previews — the item trace uses it.

    `item_type` is the node instance's resolved content type. The completions
    that are declared rather than named — the statements, the two vector
    channels, a part's text versions — have no table of their own, so without
    it those branches would read the wrong one and report a finished step as
    having produced nothing."""
    item_type = item_type or (work.facet_fallback(nt.input_type)
                              if nt.input_type in node_types.FACETS
                              else nt.input_type)
    if node_types.writes_text(nt) or nt.completion == node_types.C_STATEMENT:
        return _text_output(conn, pipeline, node, nt, target_id, full,
                            item_type)
    if node_types.writes_rendition(nt):
        return _rendition_output(conn, pipeline, node, nt, target_id, full,
                            item_type)
    if nt.writes_attributes:
        return _attributes_output(conn, pipeline, node, nt, target_id, full,
                            item_type)
    if nt.completion in (node_types.C_VECTORS, node_types.C_VISUAL_VECTORS):
        return _vector_output(conn, pipeline, node, nt, target_id, full,
                            item_type)
    if node_types.writes_semantics(nt):
        return _semantics_output(conn, pipeline, node, nt, target_id, full,
                            item_type)
    if nt.completion == node_types.C_DOC_GRAPH:
        return _docgraph_output(conn, pipeline, node, nt, target_id, full,
                            item_type)
    if nt.completion == node_types.C_DOC_EVIDENCE:
        return _evidence_output(conn, pipeline, node, nt, target_id, full,
                            item_type)
    if nt.completion == node_types.C_PROJECTION:
        return _projection_output(conn, pipeline, node, nt, target_id, full,
                            item_type)
    if nt.completion == node_types.C_GENERIC:
        return _generic_output(conn, pipeline, node, nt, target_id, full,
                            item_type)
    return None


def _text_output(conn, pipeline: dict, node: dict, nt, target_id: int, full: bool,
                 item_type: str) -> dict | None:
    """A reading shows as a text, anything else said about the item as a statement."""
    key = node["step_key"]
    cut = (lambda s: s) if full else _preview
    # One read, and the SHAPE comes off the row's role. A reading shows as
    # a text with a character count (and its blocks, where the step wrote
    # some); a description, a verdict or a human decision shows as a
    # statement with its role and its verdict beside it.
    #
    # It was two branches over two tables, and once those became one they
    # became two branches over the same row racing to answer first — a
    # review declares a candidate text now, and a layout step completes
    # into the statement table. The role is the fact both were reaching
    # for.
    #
    # WHICH table is the type's own business (`content.DerivedStorage`),
    # and it carries the type beside the id because page 7 and sheet 7 are
    # different things. `writes_text` beside the completion: a contributed
    # reading has the GENERAL completion, so a step whose whole output is a
    # transcription showed as having produced nothing.
    # The list view cuts to _RESULT_PREVIEW anyway — shipping a whole page
    # transcription per row just to throw it away moved kilobytes per line.
    # `char_count` still measures the full column, so the shown length is
    # honest either way.
    text_col = ("text" if full else
                f"SUBSTR(text, 1, {_RESULT_PREVIEW + 120}) AS text")
    row = _statement_row(conn, item_type, target_id, key,
                         f"role, {text_col}, verdict, detail,"
                         " LENGTH(COALESCE(text, '')) AS char_count,"
                         " created_at")
    if row is None:
        return None
    if row["role"] != statements.ROLE_READ:
        try:
            detail = json.loads(row["detail"] or "{}")
        except (ValueError, TypeError):
            detail = {}
        return {"kind": "statement", "role": row["role"],
                "text": cut(row["text"]), "verdict": row["verdict"],
                "comparison": cut(detail.get("comparison")),
                "at": row["created_at"]}
    out = {"kind": "text", "text": cut(row["text"]),
           "char_count": row["char_count"], "at": row["created_at"]}
    if node_types.writes_blocks(nt):
        # A block is an ITEM since 2026-08-25 — a child of the part, not
        # indexable — so this reads `items` and not a table of its own. The
        # rectangle and the block kind come out of the LOCATOR, the
        # producer's verbatim text out of `item_text.label`.
        from mpa_corpus.runner import Ctx, _blocks_of_page

        blocks = _blocks_of_page(Ctx(conn, pipeline, node), target_id,
                                 work.layout_steps(pipeline,
                                                   node["node_id"])
                                 or [(key, nt.output_type)])
        out["blocks"] = len(blocks)
        if full:
            out["block_list"] = [
                {"block_id": b["id"], "block_kind": b["kind"],
                 "source": b["source"], "bbox": list(b["bbox"]),
                 "text": _preview(b["text"], 160)}
                for b in blocks]
    return out


def _rendition_output(conn, pipeline: dict, node: dict, nt, target_id: int, full: bool,
                 item_type: str) -> dict | None:
    """The whole file said again: the newest rendition this step made."""
    key = node["step_key"]
    # The whole file said again. Read off the DECLARATION and out of the
    # general table, which is what makes this the answer for a plugin's
    # preview as much as for an OCR'd scan. It was `doc_ocr` and a branch
    # keyed to one completion — a narrow table for the one step the engine
    # shipped that made one, and nothing a plugin produced could reach it.
    row = conn.execute(
        "SELECT kind, blob_ref, media_type, live, detail, created_at"
        " FROM file_renditions WHERE file_id = ? AND step_key = ?"
        " ORDER BY created_at DESC", (target_id, key)).fetchone()
    if row is None:
        return None
    return {"kind": "rendition", "rendition": row["kind"],
            "blob_key": row["blob_ref"], "media_type": row["media_type"],
            # Whether a READER is served this one, which is the question a
            # person looking at the step actually has.
            "live": bool(row["live"]), "note": row["detail"],
            "at": row["created_at"]}


def _attributes_output(conn, pipeline: dict, node: dict, nt, target_id: int, full: bool,
                 item_type: str) -> dict | None:
    """What a step said about a file, as fields with their values."""
    key = node["step_key"]
    cut = (lambda s: s) if full else _preview
    # What a step SAID about a file. Read off the declaration and out of
    # the general table, so `attr.regex`, `attr.lookup`, `llm.extract` and
    # a plugin's extraction all show the same way — as a list of fields
    # with the values this step stated.
    #
    # It was a branch keyed to `doc_meta`, naming four of its columns and
    # then reading `doc_tags` for the rest. That table was one built-in
    # step's own (gone), so the two rule-based
    # attribute steps showed nothing but an outcome and a plugin's
    # extraction could not appear here at all.
    stated = attributes.read(conn, target_id, [key])
    row = conn.execute(
        "SELECT outcome, detail, ms, created_at FROM step_results"
        " WHERE step_key = ? AND target_kind = ? AND target_id = ?",
        (key, content.target_kind(item_type), target_id)).fetchone()
    if row is None and not stated:
        return None
    note = _meta_of(row["detail"] if row else None)
    out = {"kind": "attributes",
           "fields": [{"field": f, "values": [cut(v) for v in values]}
                      for f, values in sorted(stated.items())],
           "outcome": row["outcome"] if row else None,
           "ms": row["ms"] if row else None,
           "source_parts": note.get("parts") or None,
           "at": row["created_at"] if row else None}
    if full and note.get("raw") is not None:
        # The model's answer as it came back, for the item trace. A string
        # on rows carried across from `doc_meta` (the old `raw_json`
        # column) and an object on everything written since — rendered,
        # not re-parsed, because this is a diagnostic and not a fact.
        out["raw_json"] = (note["raw"] if isinstance(note["raw"], str)
                           else json.dumps(note["raw"], ensure_ascii=False,
                                           indent=2))
    return out


def _vector_output(conn, pipeline: dict, node: dict, nt, target_id: int, full: bool,
                 item_type: str) -> dict | None:
    """One stored vector of the item."""
    key = node["step_key"]
    table, id_col = _derived_table(item_type, nt)
    typed, typed_params = _typed_where(item_type, "v")
    row = conn.execute(
        f"SELECT v.dim, v.model, v.embedded_at FROM {table} v"
        f" WHERE v.{id_col} = ? AND v.step_key = ?{typed}",
        (target_id, key, *typed_params)).fetchone()
    if row is None:
        return None
    return {"kind": "vector", "dim": row["dim"], "model": row["model"],
            "at": row["embedded_at"]}


def _semantics_output(conn, pipeline: dict, node: dict, nt, target_id: int, full: bool,
                 item_type: str) -> dict | None:
    """How the blocks of a part relate, as the link step said."""
    key = node["step_key"]
    # What the link step said about a part: how its blocks relate. It was
    # `page_semantics`, a table whose whole shape was (item, step, detail)
    # — which is a STATEMENT, and it lives in the one table every other
    # thing a step says about an item already went to.
    row = _statement_row(conn, item_type, target_id, key,
                         "detail, created_at")
    if row is None:
        return None
    try:
        detail = json.loads(row["detail"] or "{}")
    except (ValueError, TypeError):
        detail = {}
    out = {"kind": "semantics", "at": row["created_at"],
           "blocks": detail.get("blocks"),
           "headings": len(detail.get("headings") or []),
           "links": len(detail.get("links") or []),
           "units": len(detail.get("units") or []),
           "continues_prev": bool(detail.get("continues_prev")),
           "continues_next": bool(detail.get("continues_next"))}
    if full:
        out["detail"] = detail
    return out


def _docgraph_output(conn, pipeline: dict, node: dict, nt, target_id: int, full: bool,
                 item_type: str) -> dict | None:
    """The document graph a step assembled."""
    key = node["step_key"]
    row = conn.execute(
        "SELECT sections, units, links, created_at FROM doc_graphs"
        " WHERE doc_id = ? AND step_key = ?", (target_id, key)).fetchone()
    if row is None:
        return None
    out = {"kind": "docgraph", "sections": row["sections"],
           "units": row["units"], "links": row["links"],
           "at": row["created_at"]}
    if full:
        # Out of `items`, like everything else a step makes. The unit's
        # own words are its LABEL (`item_text.label`) — what the assembly
        # knew, a caption or a section path — and where it sits is where
        # its parent sits, so the place is rendered by the type that owns
        # the parent rather than printed out of a `page_from` column.
        out["unit_list"] = [
            {"evidence_id": r["id"],
             "unit_kind": _meta_of(r["meta_json"]).get("kind"),
             "title": r["label"] or None,
             "place": _place(r, r["parent_type"] or ""),
             "text": _preview(r["text"] or "", 200)}
            for r in conn.execute(
                """SELECT i.id, i.meta_json, p.type AS parent_type,
                          p.locator AS locator,
                          COALESCE(it.label, '') AS label,
                          COALESCE(it.text, '') AS text
                   FROM items i
                   LEFT JOIN items p ON p.id = i.parent_id
                   LEFT JOIN item_text it
                     ON it.item_type = i.type AND it.item_id = i.id
                        AND it.step_key = ?
                   WHERE i.file_id = ? AND i.type = ? AND i.step_key = ?
                   ORDER BY i.id LIMIT 40""",
                (work.projection_step(pipeline, content.EVIDENCE),
                 target_id, content.EVIDENCE, key))]
    return out


def _evidence_output(conn, pipeline: dict, node: dict, nt, target_id: int, full: bool,
                 item_type: str) -> dict | None:
    """The set of unit vectors a step stored for a document."""
    key = node["step_key"]
    row = conn.execute(
        "SELECT created_at FROM doc_evidence_vectors"
        " WHERE doc_id = ? AND step_key = ?", (target_id, key)).fetchone()
    if row is None:
        return None
    count = conn.execute(
        "SELECT COUNT(*) FROM item_vectors v"
        " JOIN items i ON i.id = v.item_id AND i.type = v.item_type"
        " WHERE i.file_id = ? AND v.item_type = ? AND v.step_key = ?",
        (target_id, content.EVIDENCE, key)).fetchone()[0]
    # Not "vector": the row stands for a SET of unit vectors, and the
    # vector viewer must not open a document id as an evidence id.
    return {"kind": "vector_set", "count": int(count),
            "at": row["created_at"]}


def _projection_output(conn, pipeline: dict, node: dict, nt, target_id: int, full: bool,
                 item_type: str) -> dict | None:
    """What a projection settled on for the item."""
    key = node["step_key"]
    cut = (lambda s: s) if full else _preview
    if node["kind"] == "store.attributes":
        # The values this projection SETTLED ON, not what a step said.
        # `attributes.read` answers the second, and deciding between
        # several answers to it is this step's whole job — showing its
        # input as its output would say a projection had made no choice.
        stated = attributes.projected(conn, target_id, key)
        if not stated:
            return None
        return {"kind": "attributes",
                "fields": [{"field": f, "values": [cut(v) for v in values]}
                           for f, values in sorted(stated.items())]}
    row = conn.execute(
        "SELECT text, char_count, updated_at FROM item_text"
        " WHERE item_type = ? AND item_id = ? AND step_key = ?",
        (item_type, target_id, key)).fetchone()
    if row is None:
        return None
    return {"kind": "text", "text": cut(row["text"]),
            "char_count": row["char_count"], "at": row["updated_at"]}


def _generic_output(conn, pipeline: dict, node: dict, nt, target_id: int, full: bool,
                 item_type: str) -> dict | None:
    """A generic step's outcome row, with what it made under the item."""
    key = node["step_key"]
    row = conn.execute(
        "SELECT outcome, detail, ms, created_at FROM step_results"
        " WHERE step_key = ? AND target_id = ?", (key, target_id)).fetchone()
    if row is None:
        return None
    try:
        detail = json.loads(row["detail"] or "{}")
    except (ValueError, TypeError):
        detail = {}
    out = {"kind": "outcome", "outcome": row["outcome"],
            "detail": detail if full else
            {k: _preview(str(v), 120) for k, v in detail.items()},
            "ms": row["ms"], "at": row["created_at"]}
    made = _items_made(conn, nt, key, target_id, full)
    if made is not None:
        out.update(made)
    return out


def _items_made(conn, nt, key: str, parent_id: int, full: bool) -> dict | None:
    """What a step PRODUCED under one item — how many, and what they are.

    Only for a step that says it makes items of a type (`output_type`), and
    only for a type whose items are in `items`; a step that says nothing gets
    nothing added. The crop detection had a branch of its own for this, keyed
    on a completion predicate named after its marker table (`page_figures`),
    and it could answer for exactly one kind of producer.
    """
    produced = nt.output_type
    if not produced or not content.known(produced):
        return None
    store = content.storage(produced)
    if store.table != "items":
        return None
    count = conn.execute(
        "SELECT COUNT(*) FROM items WHERE parent_id = ? AND step_key = ?"
        " AND type = ?", (parent_id, key, produced)).fetchone()[0]
    out: dict = {"figures": int(count)}
    if full:
        # The items themselves, not just their number: the crops are what a
        # person needs to judge the geometry thresholds by.
        from mpa_corpus import visuals
        ids = [int(r["id"]) for r in conn.execute(
            "SELECT id FROM items WHERE parent_id = ? AND step_key = ?"
            " AND type = ? ORDER BY ordinal, id LIMIT 12",
            (parent_id, key, produced))]
        out["detected"] = [
            {"figure_id": v.id, "item_type": v.type, "figure_kind": v.kind,
             "caption": v.caption, "ref_no": v.ref_no}
            for v in visuals.load_for(conn, produced, ids)]
    return out


@router.get("/api/pipelines/{pipeline_id}/steps/{node_id}/results")
def api_step_results(pipeline_id: int, node_id: str, request: Request,
                     q: str | None = None, offset: int = 0,
                     run: int | None = None,
                     lang: str | None = None) -> dict:
    """What this step has actually produced, item by item — newest first, with
    the report page (and crop) each result belongs to and a preview of the
    stored output. `q` narrows to a report-name substring."""
    with _machine_pipeline(request, lang, pipeline_id, run) as (conn, pipeline):
        node = _node_of(pipeline, node_id)
        nt = node_types.get(node["kind"])
        item_type = work.item_type(pipeline, node)
        rows_at = _result_rows_sql(node, nt, item_type)
        if rows_at is None:
            return {"node_id": node_id, "kind": node["kind"], "total": 0,
                    "items": [], "offset": 0}
        table, id_col = rows_at
        joins, handle = _result_handle_sql(item_type, id_col)
        where, params = _results_where(pipeline, node, nt, item_type, table, q)
        # DISTINCT, because one result is one ITEM and not every table is
        # keyed that way: the attribute projection writes a row per FIELD, so
        # counting rows would report a file with six fields as six results and
        # list it six times. Everywhere else the id already is the key and the
        # word costs nothing; the joined columns hang off it either way.
        total = conn.execute(
            f"SELECT COUNT(DISTINCT r.{id_col}) FROM {table} r{joins}"
            f" WHERE {where}", params).fetchone()[0]
        offset = max(0, int(offset))
        rows = conn.execute(
            f"SELECT DISTINCT r.{id_col} AS target_id, {handle} FROM {table}"
            f" r{joins} WHERE {where} ORDER BY r.{id_col} DESC"
            " LIMIT ? OFFSET ?",
            (*params, _RESULT_ITEMS, offset)).fetchall()
        items = []
        for r in rows:
            items.append({
                "target_id": r["target_id"], "figure_id": r["figure_id"],
                "item_type": item_type,
                "place": _place(r, item_type), "filename": r["filename"],
                "doc_id": r["doc_id"],
                "output": _result_output(conn, pipeline, node, nt,
                                         int(r["target_id"]),
                                         item_type=item_type)})
        return {"node_id": node_id, "label": node.get("label") or None,
                "kind": node["kind"], "input_type": item_type, "total": total,
                "offset": offset, "limit": _RESULT_ITEMS, "items": items}


def _results_where(pipeline: dict, node: dict, nt, item_type: str,
                   table: str, q: str | None) -> tuple[str, list]:
    """The WHERE over a step's result rows: its key, its type, the
    pipeline's files and the name filter."""
    where = "r.step_key = ?"
    params: list = [node["step_key"]]
    if table == "step_results":
        where += (" AND r.target_kind = ?"
                  " AND r.outcome NOT IN ('attempt', 'error')")
        params.append(content.target_kind(item_type))
    typed, typed_params = _typed_where(item_type, "r")
    if typed and _general_rows(table, item_type, nt):
        where += typed
        params.extend(typed_params)
    scoped, scoped_params = _in_scope(pipeline, "d.id")
    where += scoped
    params.extend(scoped_params)
    if (q or "").strip():
        # Match what the row DISPLAYS: filename with the project name as
        # fallback (`_result_handle_sql`). Searching only `filename` made
        # every file that has just a `name` findable by eye but not by box.
        where += " AND COALESCE(NULLIF(d.filename, ''), d.name) LIKE ?"
        params.append(f"%{q.strip()}%")
    return where, params


def _step_input(conn, pipeline: dict, node: dict, nt,
                target_id: int, with_prompt: bool = False) -> dict | None:
    """What this step READ for one item — rebuilt with the same helpers the
    executor uses, so the shown input is the real one, not a paraphrase.
    `with_prompt` adds the rendered prompt the model was given, built with the
    same templates and format calls as the executor. Prompts are admin
    material (like the editor), so the flag follows the requester's role."""
    from mpa_corpus import runner
    from mpa_corpus.executors import remote
    ctx = runner.Ctx(conn, pipeline, node)
    kind = node["kind"]
    try:
        if remote.is_remote(kind):
            return _remote_input(conn, pipeline, node, nt, ctx, target_id,
                with_prompt)
        if kind in ("llm.extract",):
            return _extract_input(conn, pipeline, node, nt, ctx, target_id,
                with_prompt)
        if node_types.is_polymorphic(kind) and kind.startswith(("vision.", "llm.")):
            return _visual_model_input(conn, pipeline, node, nt, ctx, target_id,
                with_prompt)
        if kind == "store.item":
            return _embed_item_input(conn, pipeline, node, nt, ctx, target_id,
                with_prompt)
        # What went IN was a picture of the item. Asked of the declarations
        # rather than of a list of kinds: the step reads the source bytes
        # (`reads_source`) and the thing it works on has a picture
        # (`ContentType.visual`). The list was four kinds long and named
        # `vlm.page_transcribe`, which is a plugin's step since 2026-08-24 —
        # under a name this host does not get to know.
        if nt.reads_source and content.is_visual(ctx.item_type):
            return _source_picture_input(conn, pipeline, node, nt, ctx, target_id,
                with_prompt)
        if kind == "text.compose":
            return _compose_input(conn, pipeline, node, nt, ctx, target_id,
                with_prompt)
        if kind == "docgraph.link":
            return _link_input(conn, pipeline, node, nt, ctx, target_id,
                with_prompt)
        if kind == "docgraph.assemble":
            return _assemble_input(conn, pipeline, node, nt, ctx, target_id,
                with_prompt)
        if kind == "embed.evidence":
            return _evidence_input(conn, pipeline, node, nt, ctx, target_id,
                with_prompt)
        if kind == "embed.visual":
            return _visual_embed_input(conn, pipeline, node, nt, ctx, target_id,
                with_prompt)
    except Exception as exc:   # noqa: BLE001 -- the trace must render anyway
        return {"error": str(exc)[:300]}
    return None


def _remote_input(conn, pipeline: dict, node: dict, nt, ctx, target_id: int,
                 with_prompt: bool) -> dict | None:
    """What a plugin step read: the request it was sent, verbatim."""
    kind = node["kind"]
    from mpa_corpus.executors import remote
    # A step whose code is in another process. Everything below is a
    # branch per BUILT-IN kind, so every plugin step — the whole PDF
    # plugin, the image plugin, and a third party's — fell through here
    # and showed nothing at all. The one view built for asking why a
    # step did what it did was blank for exactly the steps whose code
    # this repository does not contain.
    #
    # What it reads is not a mystery, though, and it does not need a
    # branch: it reads THE REQUEST, and `remote.build_request` is the
    # one that builds it. Shown verbatim, the same rule the rest of
    # this function follows — a preview must never be a second
    # implementation.
    request = remote.build_request(conn, ctx, [target_id])
    item = (request.get("items") or [{}])[0]
    out = {"plugin": remote.plugin_of(kind),
           "payload": {"kind": request["kind"],
                       "input_type": request["input_type"],
                       "output_type": request["output_type"],
                       "item": item}}
    # The bytes never travel in the payload — the plugin fetches them
    # from `content_url` — so the picture is not IN the request and is
    # still what the step looked at. Same address the browser uses for
    # any item's picture.
    if content.is_visual(ctx.item_type):
        out["image_url"] = (f"/api/items/{ctx.item_type}"
                            f"/{target_id}/media")
    text = ctx.item_text(ctx.item_type, target_id)
    if text:
        out["context"] = text
    # Params last, and only for an admin: a plugin's parameters carry
    # its prompts, and prompts are admin material like the editor that
    # sets them.
    if with_prompt:
        params = dict(request["params"])
        # A prompt is read, not inspected, so it keeps the field that
        # renders it as text. Taken OUT of the blob rather than shown
        # twice — a step's prompt is the longest thing in there and the
        # one a person actually reads.
        prompt = params.pop("prompt", None)
        if prompt:
            out["prompt"] = prompt
        out["params"] = params
    return out


def _extract_input(conn, pipeline: dict, node: dict, nt, ctx, target_id: int,
                 with_prompt: bool) -> dict | None:
    """The pages an extraction read, and the prompt it filled."""
    from mpa_corpus import fields as declarations
    from mpa_corpus.executors import metadata
    # Every slot the executor fills, filled the same way. This block
    # rendered `{material_groups}` and `{processes}` — two placeholders
    # the prompt has not had since the fields became a declaration —
    # and called `load_vocab` without one, so the inspector's prompt
    # preview raised where the step it previews runs fine. What a
    # preview must never be is a second implementation.
    columns_by_id = declarations.columns()
    known = sorted(columns_by_id)
    columns = ", ".join(f"d.{columns_by_id[f]}" for f in known)
    doc = conn.execute(
        f"SELECT d.id, d.filename, d.parts{', ' + columns if columns else ''}"
        f" FROM files d WHERE d.id = ?", (target_id,)).fetchone()
    if doc is None:
        return None
    part_type = work.upstream_part_type(pipeline, node["node_id"])
    inputs = metadata.select_input_pages(
        conn, target_id, doc["parts"], ctx.params, ctx.statement_step(),
        part_type, ctx.publisher(part_type))
    out = {"pages": [{"place": place, "text": text}
                     for place, text in inputs]}
    if with_prompt and inputs:
        asked = declarations.asked(ctx.params.get("ask"))
        vocab = metadata.load_vocab(conn, asked,
                                    bool(ctx.params.get("show_aliases")),
                                    domains.of_graph(pipeline))
        excerpts = "\n\n".join(
            f"--- {place} ---\n{text}" for place, text in inputs)
        out["prompt"] = (ctx.params.get("prompt")
                         or metadata.PROMPT).format(
            filename=doc["filename"],
            known=metadata.known_hint(doc, known),
            fields=metadata.field_schema(asked, vocab),
            excerpts=excerpts)
    return out


def _visual_model_input(conn, pipeline: dict, node: dict, nt, ctx, target_id: int,
                 with_prompt: bool) -> dict | None:
    """What a vision or language step over a picture was given."""
    kind = node["kind"]
    from mpa_corpus import runner, visuals
    found = visuals.load_for(conn, ctx.item_type, [target_id])
    if not found:
        return None
    row = found[0]
    out: dict = {"context": runner._context_for(ctx, row)}
    # Every one of these steps hands the model the PICTURE
    # (`runner._png`) beside the text — describe, structure, review,
    # classify and crosscheck alike. The view listed the grounding and
    # left out the one input the step is named for, so a description
    # that had clearly read the wrong thing could not be checked
    # against what it was shown.
    if content.is_visual(ctx.item_type):
        out["image_url"] = (f"/api/items/{ctx.item_type}"
                            f"/{target_id}/media")
    if kind in ("llm.review", "llm.classify", "llm.crosscheck"):
        out["previous"] = runner._upstream_description(ctx, row)
    if kind == "vision.describe":
        n = ctx._find_up(lambda x: x["kind"] == "vision.structure")
        if n is not None:
            out["structure"] = visuals.statement(
                conn, row.type, row.id, n["step_key"])
    if with_prompt:
        out.update(_figure_prompt(conn, ctx, node, kind, row,
                                  target_id, out))
    return out


def _embed_item_input(conn, pipeline: dict, node: dict, nt, ctx, target_id: int,
                 with_prompt: bool) -> dict | None:
    """The text a store step embedded."""
    # The step's own helper, not a second rendering of the same idea:
    # the point of this view is to show what actually went into the
    # model. There were two branches here, one per embedding node —
    # and then a node of its own, which is what made "which text is
    # this vector of" a question with no join to answer it.
    from mpa_corpus import statements
    text = statements.embedded_text(conn, ctx.item_type, target_id,
                                    ctx.statement_steps(),
                                    ctx.publisher(ctx.item_type))
    max_chars = int(ctx.params.get("max_chars") or 6000)
    return {"embedded_text": text[:max_chars]}


def _source_picture_input(conn, pipeline: dict, node: dict, nt, ctx, target_id: int,
                 with_prompt: bool) -> dict | None:
    """The picture a step that reads the source looked at."""
    row = conn.execute(
        """SELECT i.locator,
                  COALESCE(NULLIF(d.filename, ''), d.name) AS filename
           FROM items i JOIN files d ON d.id = i.file_id
           WHERE i.id = ?""", (target_id,)).fetchone()
    if row is None:
        return None
    place = _place(row, ctx.item_type)
    # The label AND the picture. This said `report.pdf, S. 3` and
    # nothing else — a sentence about an image, in the input view of
    # the one kind of step whose ONLY input is that image. Judging a
    # transcription against a page one cannot see is guesswork.
    out = {"page_image": f"{row['filename']}{f', {place}' if place else ''}",
           "image_url": f"/api/items/{ctx.item_type}/{target_id}/media"}
    # Used verbatim — the picture is the only other input. `ctx.params`
    # already carries the node's default, so a step whose prompt was
    # never touched shows the one it actually runs with.
    if with_prompt and ctx.params.get("prompt"):
        out["prompt"] = ctx.params["prompt"]
    if "engine" in ctx.params:
        engine = str(ctx.params.get("engine") or "full")
        out["engine"] = engine
        if with_prompt and engine == "tesseract_regions":
            out["prompts"] = {t: ctx.params.get(f"prompt_{t}") or d
                              for t, d in (("text", "OCR:"),
                                           ("table",
                                            "Table Recognition:"),
                                           ("formula",
                                            "Formula Recognition:"))}
    return out


def _compose_input(conn, pipeline: dict, node: dict, nt, ctx, target_id: int,
                 with_prompt: bool) -> dict | None:
    """The versions a merge composed from."""
    steps = work.statement_steps(pipeline, node["node_id"])
    unit = work.item_type(pipeline, node)
    versions = []
    for step in steps:
        row = _statement_row(conn, unit, target_id, step)
        versions.append({"step_key": step, "present": row is not None,
                         "text": _preview(row["text"], 200)
                         if row is not None else None})
    return {"versions": versions}


def _link_input(conn, pipeline: dict, node: dict, nt, ctx, target_id: int,
                 with_prompt: bool) -> dict | None:
    """The blocks a link step was shown."""
    from mpa_corpus.executors import docgraph
    from mpa_corpus.runner import _blocks_of_page
    blocks = _blocks_of_page(ctx, target_id)
    out = {"page_image": True,
           "blocks": docgraph.render_block_list(
               blocks, int(ctx.params.get("excerpt_chars") or 240))}
    if with_prompt:
        out["prompt"] = (ctx.params.get("prompt")
                         or docgraph.DEFAULT_LINK_PROMPT).format(
            blocks=out["blocks"])
    return out


def _assemble_input(conn, pipeline: dict, node: dict, nt, ctx, target_id: int,
                 with_prompt: bool) -> dict | None:
    """How many pages and blocks an assembly read."""
    link = work.find_upstream(pipeline, node["node_id"],
                              "docgraph.link")
    part_type = (work.item_type(pipeline, link) if link
                 else content.PAGE)
    rows = conn.execute(
        """SELECT (SELECT COUNT(*) FROM items b
                   WHERE b.parent_id = i.id) AS blocks
           FROM items i JOIN files d ON d.id = i.file_id
           WHERE i.file_id = ? AND i.type = ?
             AND i.file_version = d.content_version
           ORDER BY i.ordinal""", (target_id, part_type)).fetchall()
    return {"pages": len(rows),
            "blocks": sum(r["blocks"] or 0 for r in rows)}


def _evidence_input(conn, pipeline: dict, node: dict, nt, ctx, target_id: int,
                 with_prompt: bool) -> dict | None:
    """The unit texts an evidence embedding sent."""
    from backend.data import embeddings
    assemble = work.find_upstream(pipeline, node["node_id"],
                                  "docgraph.assemble")
    if assemble is None:
        return None
    units = conn.execute(
        """SELECT i.id, i.meta_json, COALESCE(it.text, '') AS text
           FROM items i LEFT JOIN item_text it
             ON it.item_type = i.type AND it.item_id = i.id
                AND it.step_key = ?
           WHERE i.file_id = ? AND i.type = ? AND i.step_key = ?
           ORDER BY i.id LIMIT 20""",
        (work.projection_step(pipeline, content.EVIDENCE), target_id,
         content.EVIDENCE, assemble["step_key"])).fetchall()
    out_units = []
    for u in units:
        meta = _meta_of(u["meta_json"])
        out_units.append({
            "evidence_id": u["id"], "unit_kind": meta.get("kind"),
            "text": embeddings.evidence_embed_text(
                {"text": u["text"], "context": meta.get("context")},
                include_context=bool(ctx.params.get("include_context",
                                                    True)),
                max_chars=int(ctx.params.get("max_chars") or 3000))})
    return {"embedded_texts": out_units}


def _visual_embed_input(conn, pipeline: dict, node: dict, nt, ctx, target_id: int,
                 with_prompt: bool) -> dict | None:
    """The picture a visual embedding embedded."""
    # Whatever this node resolved to — a crop out of a page, a
    # photograph that is its own file, or a page. One address per
    # picture, so no branch per type and no second one when the next
    # type arrives, and the same one the browser builds in
    # `citations.ts::pictureUrl`.
    item_type = work.item_type(pipeline, node)
    return {"picture": True, "item_type": item_type,
            "image_url": f"/api/items/{item_type}/{target_id}/media"}


def _figure_prompt(conn, ctx, node: dict, kind: str, row, target_id: int,
                   inputs: dict) -> dict:
    """The rendered prompt of one visual model step — the exact templates and
    format calls of the executor, filled with the inputs already rebuilt above.
    Crosscheck carries its second prompt too, filled with the stored probe text
    once it exists.

    `row` is a `visuals.Visual`, so this reads the same picture the executor
    would and shows the same prompt whether the item is a PDF crop or a
    photograph a plugin contributed."""
    from mpa_corpus import runner
    kind_label = row.kind_label
    params = ctx.params
    if kind == "vision.describe":
        from mpa_corpus.executors import describe
        return {"prompt": describe.render_describe_prompt(
            params.get("prompt") or describe.DEFAULT_DESCRIBE_PROMPT,
            row.kind, inputs.get("context", ""),
            inputs.get("structure", ""))}
    if kind == "vision.structure":
        param = "prompt_table" if row.kind == "table" else "prompt_figure"
        return {"prompt": (params.get(param)
                           or runner._STRUCTURE_TASK_PROMPTS[param]).format(
            kind_label=kind_label, caption=row.caption)}
    if kind == "llm.review":
        return {"prompt": (params.get("prompt")
                           or runner._DEFAULT_REVIEW_PROMPT).format(
            previous=inputs.get("previous", ""),
            context=inputs.get("context", ""), kind_label=kind_label)}
    if kind == "llm.crosscheck":
        out = {"prompt": (params.get("prompt")
                          or runner._DEFAULT_CROSSCHECK_PROMPT).format(
            context=inputs.get("context", ""), kind_label=kind_label)}
        from mpa_corpus import visuals
        own = visuals.statement(conn, row.type, row.id, node["step_key"])
        if own:
            out["compare_prompt"] = (params.get("compare_prompt")
                                     or runner._DEFAULT_COMPARE_PROMPT).format(
                a=inputs.get("previous", ""), b=own)
        return out
    if kind == "llm.classify":
        outcomes = list(params.get("outcomes") or [])
        rendered = "\n".join(
            f"- {o['id']}: {o.get('description', '')}" for o in outcomes
            if isinstance(o, dict) and o.get("id"))
        return {"prompt": (params.get("prompt")
                           or runner._DEFAULT_CLASSIFY_PROMPT).format(
            outcomes=rendered, context=inputs.get("context", ""),
            description=inputs.get("previous", ""), kind_label=kind_label)}
    return {}


def _published_state(conn, pipeline: dict, item_type: str,
                     item_id: int) -> dict | None:
    """The text of record for one item and the vectors over it, or None where
    the item is not something the corpus publishes.

    The same answer the file hierarchy gives per piece, for the one item a
    trace is about: this view showed every step's output and never the state
    they add up to, so checking a result meant reading six of them to find out
    what the corpus says.

    Its vectors carry the address their neighbours are opened by, which is why
    the owner comes from `_step_owners` and not from a second lookup here: that
    one asked `pipeline_nodes`, the DRAFT head, so a vector made by a version
    somebody has since edited named no step and could not be opened at all.
    """
    if not content.known(item_type) or not content.is_item(item_type):
        return None
    row = conn.execute(
        "SELECT text, label, char_count, indexed FROM item_text"
        " WHERE item_type = ? AND item_id = ? AND step_key = ?",
        (item_type, item_id,
         work.projection_step(pipeline, item_type))).fetchone()
    owners = _step_owners(conn)
    vectors = []
    for table, channel in (("item_vectors", "text"),
                           ("item_visual_vectors", "visual")):
        for v in conn.execute(
                f"SELECT step_key, model, dim FROM {table}"
                f" WHERE item_type = ? AND item_id = ?", (item_type, item_id)):
            owner = owners.get(v["step_key"])
            off = exclusions.of_item(conn, item_type, item_id,
                                     v["step_key"])
            vectors.append({
                "channel": channel, "step_key": v["step_key"],
                "excluded": _CHANNEL_EXCLUSION[channel] in off,
                "model": v["model"], "dim": int(v["dim"] or 0),
                "pipeline_id": owner["pipeline_id"] if owner else None,
                "node_id": owner["node_id"] if owner else None,
                "run_id": owner["run_id"] if owner else None,
                "step_label": owner["label"] if owner else ""})
    if row is None and not vectors:
        return None
    return {"text": (row["text"] if row else "") or "",
            "label": (row["label"] if row else "") or "",
            "chars": int((row["char_count"] if row else 0) or 0),
            "indexed": bool(row["indexed"]) if row else False,
            "vectors": vectors}
