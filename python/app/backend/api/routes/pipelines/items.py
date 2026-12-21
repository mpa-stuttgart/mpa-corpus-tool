"""What a pipeline made of ONE file: its division, an item's text, and the
switch that takes one answer out of the corpus."""
from __future__ import annotations

import json

from fastapi import HTTPException, Request

from backend.api.deps import readable_or_404
from backend.api.models import ItemExclusionRequest
from backend.data import connect
from backend.i18n import normalize, t
from backend.services.corpus import uploads
from mpa_corpus import content, exclusions, projection
from mpa_corpus import graph as pipelines

from ._common import (
    _log,
    require_machine,
    router,
)


# --- What a pipeline made of ONE file ----------------------------------------
#
# The corpus side of the same question the run view asks per step: not "what
# did this step produce" but "what is there, for this report". A file is
# divided into parts and the parts carry items of their own — crops, layout
# blocks, evidence units — and what the corpus HOLDS about each of them is a
# text and, where something embedded it, a vector.
#
# It was a flat list of crops (`FileFigures`), which is one type of one item of
# one branch: everything a plugin contributes was invisible in it, and so was
# every level except that one.

#: How much of an item's text travels in the tree. The full text is one more
#: request away (the item trace), and a hierarchy of 400 pages that shipped
#: every transcription would be megabytes to draw a list of headings.
_ITEM_PREVIEW = 400


#: A vector chip says which of an item's two vector sets it is ("text" beside
#: "visual"); an exclusion says which of an item's THREE answers is switched
#: off, and the published reading is one of them. So the chip's "text" is the
#: exclusion's "vector", and the collision is only in the word.
_CHANNEL_EXCLUSION = {"text": exclusions.VECTOR, "visual": exclusions.VISUAL}


def _step_owners(conn) -> dict[str, dict]:
    """Which node wrote a step key — from the drafts AND from every run's graph.

    Read off `pipeline_nodes` alone until now, and that table is the DRAFT
    head. A run has carried its own graph since 0059, so a vector made by a
    version somebody started and has since edited belonged to no node this
    could find: it came back with no name, no pipeline and no way to open its
    neighbours, which is a row of the division saying "there is a vector here
    and I cannot tell you anything about it".

    The draft wins where both know a key — that is the live spelling of the
    label — and among runs the newest does.
    """
    owners: dict[str, dict] = {}
    for row in conn.execute(
            "SELECT id, pipeline_id, graph FROM pipeline_runs ORDER BY id"):
        graph = row["graph"]
        if isinstance(graph, str):
            try:
                graph = json.loads(graph)
            except ValueError:
                continue
        for node in (graph or {}).get("nodes") or []:
            key = node.get("step_key")
            if not key:
                continue
            owners[key] = {"pipeline_id": int(row["pipeline_id"]),
                           "node_id": node["node_id"],
                           "label": node.get("label") or node["node_id"],
                           "run_id": int(row["id"])}
    for row in conn.execute(
            "SELECT step_key, pipeline_id, node_id, label"
            " FROM pipeline_nodes WHERE step_key IS NOT NULL"):
        owners[row["step_key"]] = {"pipeline_id": int(row["pipeline_id"]),
                                   "node_id": row["node_id"],
                                   "label": row["label"] or row["node_id"],
                                   "run_id": None}
    return owners


def _vector_rows(conn, file_id: int, version: int, owners: dict,
                 switched_off: dict) -> dict[tuple, dict[tuple, dict]]:
    """Every vector over this file's items, by (type, id) and then by
    (channel, step).

    Presence and provenance, never the numbers: "there is one, of this text, by
    this step, with this model" is what a person reading a report wants to
    know. The components themselves are a debugging view and live where
    debugging lives (`/steps/{node}/vector`).

    `switched_off` says which of them an operator has taken out of retrieval
    (`mpa_corpus.exclusions`).
    """
    out: dict[tuple, dict[tuple, dict]] = {}
    for table, channel in (("item_vectors", "text"),
                           ("item_visual_vectors", "visual")):
        for r in conn.execute(
                f"""SELECT v.item_type, v.item_id, v.step_key, v.model, v.dim
                    FROM {table} v JOIN items i
                      ON i.type = v.item_type AND i.id = v.item_id
                    WHERE i.file_id = ? AND i.file_version = ?""",
                (file_id, version)):
            owner = owners.get(r["step_key"])
            off = switched_off.get(
                (r["item_type"], int(r["item_id"]), r["step_key"]), ())
            out.setdefault((r["item_type"], int(r["item_id"])), {})[
                (channel, r["step_key"])] = {
                    "channel": channel, "step_key": r["step_key"],
                    "excluded": _CHANNEL_EXCLUSION[channel] in off,
                    "model": r["model"], "dim": int(r["dim"] or 0),
                    "pipeline_id": owner["pipeline_id"] if owner else None,
                    "node_id": owner["node_id"] if owner else None,
                    "run_id": owner["run_id"] if owner else None,
                    "step_label": owner["label"] if owner else ""}
    return out


def _item_readings(conn, file_id: int, version: int, live_steps: list[str],
                   owners: dict, switched_off: dict,
                   vectors: dict) -> dict[tuple, list[dict]]:
    """What each piece of this file SAYS, one entry per publishing step.

    Every reading and not only the live one, which is the asymmetry this view
    had: the text was scoped to the data state's projection and the vectors
    were scoped to nothing at all, so a figure came back showing one text and
    two vectors with no way to ask whose the second one was. Two pipelines
    publishing two readings of the same item is the normal case since
    2026-08-26; a retired key inside its grace day is another; both are answers
    to a question this list can now be asked.

    A reading OWNS the vector made under the same key. Since 2026-08-28 one
    step publishes the text and embeds it — they share a step key and it is a
    lookup — so they are one thing here and one switch. A vector whose key
    published no reading stands on its own: a picture's visual embedding is of
    the picture and not of any text, and a key nothing published any more is
    the leftover this view exists to make legible.
    """
    live = set(live_steps)
    out: dict[tuple, list[dict]] = {}
    for r in conn.execute(
            """SELECT item_type, item_id, step_key, text, label, char_count,
                      indexed
                 FROM item_text WHERE file_id = ? AND file_version = ?""",
            (file_id, version)):
        key = (r["item_type"], int(r["item_id"]))
        step = r["step_key"] or ""
        owner = owners.get(step)
        off = switched_off.get((*key, step), ())
        text = r["text"] or ""
        vector = vectors.get(key, {}).pop(("text", step), None)
        out.setdefault(key, []).append({
            "step_key": step,
            "step_label": owner["label"] if owner else "",
            "pipeline_id": owner["pipeline_id"] if owner else None,
            "node_id": owner["node_id"] if owner else None,
            "run_id": owner["run_id"] if owner else None,
            # Whether THIS is the reading the corpus answers with. The others
            # are real, addressable and read by nobody, and a list that did not
            # say which was which would be worse than the one that showed only
            # one.
            "live": step in live,
            "preview": text[:_ITEM_PREVIEW],
            "truncated": len(text) > _ITEM_PREVIEW,
            "chars": int(r["char_count"] or 0),
            "label": r["label"] or "",
            "indexed": bool(r["indexed"]),
            "excluded": exclusions.TEXT in off,
            "vector": vector,
        })
    for readings in out.values():
        readings.sort(key=lambda x: (not x["live"], x["step_label"],
                                     x["step_key"]))
    return out


def _published_steps(conn, run_id: int | None) -> list[str]:
    """Whose projection this view reads — the data state's, exactly as a search
    resolves it. Without a run: the live corpus."""
    from mpa_corpus import runs as runs_data
    if run_id is not None:
        run = runs_data.get_run(conn, int(run_id))
        pinned = ((run or {}).get("config") or {}).get("text_steps")
        if pinned:
            return list(pinned)
    return pipelines.active_projection_steps(conn)


@router.get("/api/files/{file_id}/hierarchy")
def api_file_hierarchy(file_id: int, request: Request, run: int | None = None,
                       lang: str | None = None) -> dict:
    """How this file was divided, and what the corpus holds about each piece.

    Beside `/api/files/{id}/items`, not instead of it: that one is the VIEWER's
    flat list of the parts it has to draw, and it answers in the shape a viewer
    reads. This is the whole division — the parts, whatever hangs under them,
    the published text of each and the vectors over it — and a viewer would
    have to skip nine tenths of it.

    The hierarchy as it actually stands in `items` — parts under the file,
    whatever hangs under them — with the published text of each and the
    vectors that exist over it. One query per level and none per item: a
    report of 400 pages with a crop on every third is 500 rows, and a request
    apiece would be a page that takes a minute to draw.

    Scoped to the file's CURRENT generation. Two generations coexist while the
    newer one is derived, and a browser showing both would offer the same page
    twice with no way to tell which is which.
    """
    require_machine(request, normalize(lang), run_id=run)
    conn = connect()
    try:
        doc = conn.execute(
            "SELECT id, name, filename, content_type, content_version, parts,"
            " part_type FROM files WHERE id = ?", (file_id,)).fetchone()
        if doc is None:
            raise HTTPException(404, f"no such file: {file_id}")
        # A group's admin opens the files of the group they read in.
        readable_or_404(conn, file_id, request, normalize(lang))
        version = int(doc["content_version"] or 1)
        steps = _published_steps(conn, run)
        rows = conn.execute(
            """SELECT i.id, i.type, i.parent_id, i.ordinal, i.locator,
                      i.step_key, i.blob_ref
                 FROM items i
                WHERE i.file_id = ? AND i.file_version = ?
                ORDER BY i.parent_id, i.ordinal, i.id""",
            (file_id, version)).fetchall()
        switched_off = exclusions.of_file(conn, file_id, version)
        owners = _step_owners(conn)
        vectors = _vector_rows(conn, file_id, version, owners, switched_off)
        readings = _item_readings(conn, file_id, version, steps, owners,
                                  switched_off, vectors)

        nodes = {int(r["id"]): _hierarchy_node(r, readings, vectors, lang)
                 for r in rows}
        roots: list[dict] = []
        for node in nodes.values():
            parent = nodes.get(node["parent_id"]) if node["parent_id"] else None
            (parent["children"] if parent else roots).append(node)
        return {"file_id": int(doc["id"]),
                "name": doc["filename"] or doc["name"] or "",
                "media_type": doc["content_type"] or "",
                "version": version,
                "parts": int(doc["parts"] or 0),
                "part_type": doc["part_type"] or "",
                "items": roots}
    finally:
        conn.close()


def _hierarchy_node(r, readings: dict, vectors: dict,
                    lang: str | None) -> dict:
    """One piece of a file's division, with what the corpus holds about it."""
    locator = projection.decode_locator(r["locator"])
    mine = readings.get((r["type"], int(r["id"])), [])
    # What its MAKER already knew — a caption, a sheet name. The same
    # across readings by construction, so the live one answers and any
    # other does when there is no live one.
    label = next((x["label"] for x in mine if x["label"]), "")
    return {
        "id": int(r["id"]), "type": r["type"],
        "parent_id": r["parent_id"] and int(r["parent_id"]),
        "ordinal": int(r["ordinal"] or 0),
        "locator": locator,
        # In words, by the type that owns the address — the host does
        # not parse a locator, it asks whoever declared its shape.
        "place": content.render_locator(r["type"], locator,
                                        normalize(lang)),
        "label": label,
        # Everything this piece says, one entry per publishing step,
        # each carrying the vector made under the same key and the
        # address a switch needs — an exclusion belongs to one answer,
        # so the other pipeline's reading of the same item is untouched
        # by it.
        "readings": mine,
        "made_by": r["step_key"] or "",
        "has_blob": bool(r["blob_ref"]),
        # What is left after the readings have taken theirs: a
        # picture's visual embedding, and any key that published
        # nothing.
        "vectors": sorted(
            vectors.get((r["type"], int(r["id"])), {}).values(),
            key=lambda v: (v["channel"], v["step_label"],
                           v["step_key"])),
        "children": [],
    }


@router.get("/api/items/{item_type:path}/{item_id}/text")
def api_item_text(item_type: str, item_id: int, request: Request,
                  step_key: str = "", lang: str | None = None) -> dict:
    """ONE reading in full — what a step published about one item.

    The division of a file carries a PREVIEW of each reading and not the text
    (`_ITEM_PREVIEW`), and that is not a display decision to undo: a 400-page
    report is five hundred pieces, several readings apiece since 2026-08-26,
    and sending every one of them whole is the page that takes a minute to
    draw. So the whole thing is fetched for the one somebody opens.

    Keyed by the publishing STEP like everything derived, and the empty key is
    a legitimate one here: it means the row no step claims. No data state reads
    such a row, but this route is not retrieval — it answers for a row the
    division has already drawn, and refusing to show what is on the screen
    would be the odd half.
    """
    user = require_machine(request, normalize(lang))
    conn = connect()
    try:
        if not uploads.item_readable(conn, item_type, item_id, user):
            raise HTTPException(404, t("err.doc.unknown", normalize(lang)))
        row = conn.execute(
            "SELECT text, label, char_count, indexed FROM item_text"
            " WHERE item_type = ? AND item_id = ? AND step_key = ?",
            (item_type, int(item_id), step_key or "")).fetchone()
        if row is None:
            raise HTTPException(
                404, f"no reading of {item_type} {item_id} under {step_key!r}")
        return {"item_type": item_type, "item_id": int(item_id),
                "step_key": step_key or "",
                "text": row["text"] or "", "label": row["label"] or "",
                "chars": int(row["char_count"] or 0),
                "indexed": bool(row["indexed"])}
    finally:
        conn.close()


@router.post("/api/admin/items/{item_type:path}/{item_id}/exclusion")
def api_item_exclusion(item_type: str, item_id: int,
                       body: ItemExclusionRequest, request: Request,
                       lang: str | None = None) -> dict:
    """Switch one channel of one item's answer off, or back on (admin).

    Everything a piece of a file contributes to an answer is derived, and
    derived badly often enough — a transcription of a smeared scan, a
    description of a picture the model misread, an embedding of either. Until
    now the only two answers to "this one is wrong" were to leave it in the
    corpus or to recompute the whole step, and neither of them says that.

    What it does NOT do is delete. The row stays and stays addressable: the
    division of its file draws it, a citation that names it opens it,
    `read_page` returns it. Excluded means "not found", not "not there".

    Per publishing STEP, which is what makes it belong to one data set: two
    pipelines publish two readings of the same item, and switching one off must
    not silence the other. It survives that step running again and it does not
    survive a recompute — a re-made answer has not been judged.

    Several channels in one request because a reading and the vector made of it
    are ONE thing to switch: they come from one step and share its key, so a
    wrong transcription has a vector of that same wrong transcription. Two
    requests would leave a half-applied state whenever the second one failed.
    A channel with no row is skipped, not refused — a step may publish without
    embedding.
    """
    user = require_machine(request, normalize(lang))
    wanted = [c.strip() for c in (body.channels or []) if c.strip()]
    unknown = [c for c in wanted if c not in exclusions.CHANNELS]
    if unknown or not wanted:
        raise HTTPException(400, f"unknown channel: {unknown or ['']}")
    step_key = (body.step_key or "").strip()
    if not step_key:
        # The empty key means no step claims the row, and no data state reads
        # such a row (`shared.scope_sql`) — a switch on it would be a button
        # that does nothing.
        raise HTTPException(400, "an unclaimed row is not retrievable")
    conn = connect()
    try:
        if not uploads.item_readable(conn, item_type, item_id, user):
            raise HTTPException(404, t("err.doc.unknown", normalize(lang)))
        # There has to be a row to switch off. Excluding one that does not
        # exist is a no-op that looks like it worked, which is the failure this
        # whole surface is against. A channel WITHOUT one is skipped rather
        # than refused: the reading and its vector are one switch, and a step
        # that published without embedding is an ordinary graph.
        present = [c for c in wanted
                   if exclusions.exists(conn, c, item_type, item_id, step_key)]
        if not present:
            raise HTTPException(
                404,
                f"no {'/'.join(wanted)} of {item_type} {item_id}"
                f" under {step_key}")
        for channel in present:
            exclusions.set_excluded(conn, item_type, item_id, step_key,
                                    channel, bool(body.excluded),
                                    by=(user or {}).get("username"))
    finally:
        conn.close()
    if any(c != exclusions.TEXT for c in present):
        # A vector set just changed without anything being embedded. The cache
        # key would notice on the next miss anyway; this makes it the next
        # request instead of the next slice.
        from backend.data import embeddings
        embeddings.forget_matrices()
    _log.info("exclusion: %s %s under %s — %s %s", item_type, item_id,
              step_key, "+".join(present), "off" if body.excluded else "on")
    return {"item_type": item_type, "item_id": item_id, "step_key": step_key,
            "channels": present, "excluded": bool(body.excluded)}
