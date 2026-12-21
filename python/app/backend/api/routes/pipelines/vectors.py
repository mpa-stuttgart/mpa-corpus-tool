"""One stored vector, openable: its numbers, its input, its neighbours."""
from __future__ import annotations

from fastapi import HTTPException, Request

from backend.data import connect
from backend.i18n import normalize
from mpa_corpus import content, work
from mpa_corpus import nodes as node_types

from ._common import (
    _pipeline_or_404,
    _place,
    require_machine,
    router,
)
from .failures import _node_of
from .results import (
    _VECTOR_NEIGHBORS,
    _VECTOR_PREVIEW_DIMS,
    _meta_of,
    _preview,
    _typed_where,
)
from .runs import _target_or_404


@router.get("/api/pipelines/{pipeline_id}/steps/{node_id}/vector")
def api_step_vector(pipeline_id: int, node_id: str, item_id: int,
                    request: Request, full: int = 0, run: int | None = None,
                    lang: str | None = None) -> dict:
    """ONE stored vector, openable: dimensions, norm, component preview (all
    of them with ?full=1), the exact text that was embedded, and the nearest
    neighbours within the same vector set — the check that an embedding
    landed where it should."""
    require_machine(request, normalize(lang), pipeline_id=pipeline_id, run_id=run)
    import numpy as np

    conn = connect()
    try:
        pipeline = _pipeline_or_404(conn, pipeline_id, run)
        node = _node_of(pipeline, node_id)
        item_type = work.item_type(pipeline, node)
        _target_or_404(conn, pipeline, content.target_kind(item_type), item_id,
                       normalize(lang))
        is_evidence, source_node, item_type, visual = _vector_step(
            pipeline, node, node_id, item_type)
        matrix_kind = "item_visual" if visual else "item"
        row = _stored_vector(conn, node, item_type, visual, item_id)
        vec = np.frombuffer(row["vector"], dtype=np.float32)
        values = vec if full else vec[:_VECTOR_PREVIEW_DIMS]

        from mpa_corpus import runner
        ctx = runner.Ctx(conn, pipeline, node)
        text = _embedded_input(conn, ctx, item_type, int(item_id), visual,
                               is_evidence)
        neighbors = _vector_neighbors(conn, ctx, node, source_node,
                                      matrix_kind, item_type, vec,
                                      int(item_id), is_evidence)
        return {
            "target_id": int(item_id), "model": row["model"],
            "dim": int(row["dim"]), "at": row["embedded_at"],
            "norm": round(float(np.linalg.norm(vec)), 6),
            "min": round(float(vec.min()), 6),
            "max": round(float(vec.max()), 6),
            "mean": round(float(vec.mean()), 8),
            "values": [round(float(v), 6) for v in values],
            "values_shown": int(len(values)),
            "embedded_text": text,
            "neighbors": neighbors}
    finally:
        conn.close()


def _vector_step(pipeline: dict, node: dict, node_id: str,
                 item_type: str) -> tuple[bool, dict | None, str, bool]:
    """(is_evidence, source node, the type the vectors carry, visual) of an
    embedding step; 400 for a step that embeds nothing."""
    is_evidence = node["kind"] == "embed.evidence"
    # Off the DECLARATION and not off the completion predicate. They were
    # the same answer while every embedding step completed into a vector
    # table; the projection embeds too since 2026-08-28 and completes into
    # its own projection, so the predicate says no about a node that has
    # the vectors. `writes_of` also answers no for a `store.item` whose
    # vector half is switched off, which is the honest 400.
    writes = node_types.writes_of(node["kind"], node["params"])
    is_item = any(w.what in (node_types.W_VECTORS,
                             node_types.W_VISUAL_VECTORS) for w in writes)
    if not is_evidence and not is_item:
        raise HTTPException(400, f"not an embedding step: {node_id}")
    # BY TYPE where there is one — see `graph.vector_channels`, which had
    # the same walk loose. `is_evidence` is the one caller that cannot name
    # it: its own type is `mpa/file` and the type it embeds is whatever the
    # maker above it declares.
    source_node = work.item_source_node(
        pipeline, node_id, None if is_evidence else item_type)
    if is_evidence:
        # The step works over a FILE and embeds what was made inside it,
        # so its own type is `mpa/file` and the type its vectors carry is
        # the one the maker above it declares. Same resolution the vector
        # channels use, and the vectors are in the same table now — this
        # branch used to name `evidence_vectors` and a matrix kind of its
        # own.
        item_type = (node_types.get(source_node["kind"]).output_type
                     if source_node else content.EVIDENCE)
    # One matrix name for every type there is. It used to be a name for the
    # pages, two for the built-in crops, one for the evidence units and
    # NOTHING for anything else — so this view showed a plugin's vector and
    # refused to say what it was near, because there was no set named after
    # it to be near within.
    #
    # Which of the two vector families is the step's own declaration, and
    # asking it that way is what lets the projection be an embedding step:
    # `_derived_table` reads the COMPLETION, and this node's completion is
    # its projection's.
    visual = any(w.what == node_types.W_VISUAL_VECTORS for w in writes)
    return is_evidence, source_node, item_type, visual


def _stored_vector(conn, node: dict, item_type: str, visual: bool,
                   item_id: int):
    """The stored vector row of one item at one step; 404 without one."""
    derived = content.derived(item_type)
    table, id_col = derived.visual_vectors if visual else derived.vectors
    typed, typed_params = _typed_where(item_type, "v")
    row = conn.execute(
        f"SELECT v.vector, v.dim, v.model, v.embedded_at FROM {table} v"
        f" WHERE v.{id_col} = ? AND v.step_key = ?{typed}",
        (int(item_id), node["step_key"], *typed_params)).fetchone()
    if row is None:
        raise HTTPException(404, f"no vector for item {item_id}")
    return row


def _embedded_input(conn, ctx, item_type: str, item_id: int, visual: bool,
                    is_evidence: bool) -> str:
    """The exact embedded input, rebuilt the way the executor built it.
    Visual steps embed an image, not a text — the view says so instead of
    showing a text that never went in."""
    from backend.data import embeddings
    if visual:
        return ""
    if is_evidence:
        src = conn.execute(
            """SELECT i.meta_json, COALESCE(it.text, '') AS text
               FROM items i LEFT JOIN item_text it
                 ON it.item_type = i.type AND it.item_id = i.id
                    AND it.step_key = ?
               WHERE i.type = ? AND i.id = ?""",
            (ctx.publisher(item_type), item_type, item_id)).fetchone()
        return embeddings.evidence_embed_text(
            {"text": src["text"],
             "context": _meta_of(src["meta_json"]).get("context")},
            include_context=bool(ctx.params.get("include_context", True)),
            max_chars=int(ctx.params.get("max_chars") or 3000)) \
            if src else ""
    # An ITEM: what the corpus reads it as — a page's reading, a crop's
    # description plus its caption. One branch, because one node makes
    # both; it was two, chosen by `content.is_described`, back when the
    # two kinds of item were embedded by two different steps.
    from mpa_corpus import statements
    text = statements.embedded_text(conn, item_type, item_id,
                                    ctx.statement_steps(),
                                    ctx.publisher(item_type))
    return text[:int(ctx.params.get("max_chars") or 6000)]


def _vector_neighbors(conn, ctx, node: dict, source_node: dict | None,
                      matrix_kind: str, item_type: str, vec, item_id: int,
                      is_evidence: bool) -> list[dict]:
    """Nearest neighbours in the SAME step's vector set — and, for a set of
    items, within the same MAKER's items: two producers of one type are two
    disjoint sets."""
    import numpy as np

    from backend.data import embeddings
    source_step = source_node["step_key"] if source_node else None
    ids, _doc_ids, mat = embeddings._load_matrix(
        conn, matrix_kind, node["step_key"], source_step, item_type)
    neighbors: list[dict] = []
    if ids is None:
        return neighbors
    sims = mat @ vec
    for idx in np.argsort(-sims)[:_VECTOR_NEIGHBORS + 1]:
        nid = int(ids[idx])
        if nid == item_id:
            continue
        neighbors.append(_neighbor(conn, ctx, item_type, nid,
                                   float(sims[idx]), is_evidence))
        if len(neighbors) >= _VECTOR_NEIGHBORS:
            break
    return neighbors


def _neighbor(conn, ctx, item_type: str, nid: int, score: float,
              is_evidence: bool) -> dict:
    """One neighbour, with the file and place it belongs to."""
    # Out of the projection, whatever type it is: the label is
    # what the maker knew, the text what the corpus says, and the
    # address is the locator's — no page number invented for a
    # picture that is a whole file, and none for an evidence unit,
    # which had a branch of its own here spelling "S. n" out of a
    # column until it became an item (2026-08-25).
    h = conn.execute(
        """SELECT it.text, it.label, it.locator,
                  COALESCE(NULLIF(d.filename, ''), d.name)
                      AS filename,
                  d.id AS doc_id, d.project_id
           FROM item_text it JOIN files d ON d.id = it.file_id
           WHERE it.item_type = ? AND it.item_id = ?
             AND it.step_key = ?""",
        (item_type, nid, ctx.publisher(item_type))).fetchone()
    return {
        "target_id": nid,
        "figure_id": None if is_evidence else nid,
        "doc_id": h["doc_id"] if h else None,
        # Which project the neighbour's file sits in. A reader is
        # reached by file id alone, its DIVISION is reached through
        # the project page that draws the tree — and a neighbour is
        # by construction anywhere in the corpus, so the file id on
        # its own leads to a page that would have to look it up.
        "project_id": h["project_id"] if h else None,
        "filename": h["filename"] if h else None,
        "place": _place(h, item_type) if h else "",
        "score": round(score, 4),
        "preview": _preview(
            (h["label"] or h["text"]) if h else "", 160)}


def _files_scope_sql(item_type: str, id_col: str, n: int) -> str:
    """`AND <id_col> IN (…)` restricting a step's result rows to n files.

    The same two shapes as {@link _result_handle_sql}, read the other way: a
    file IS one, and everything in `items` — a page, a crop, every item a
    plugin produces — carries its `file_id`. Deriving it from the item TYPE is
    what makes this work for a kind nobody has written yet; naming tables per
    node kind is what the route this replaced did."""
    ids = ",".join("?" for _ in range(n))
    if item_type == node_types.FILE:
        return f" AND {id_col} IN ({ids})"
    return f" AND {id_col} IN (SELECT id FROM items WHERE file_id IN ({ids}))"
