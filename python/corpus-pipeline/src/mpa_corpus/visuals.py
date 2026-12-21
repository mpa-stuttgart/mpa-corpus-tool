"""Items that have a picture — the seam the vision steps work through.

Before this module the analysis of an image was written against a JOIN:

    SELECT ... FROM figures f JOIN pages p ON p.id = f.page_id
                             JOIN files d ON d.id = p.doc_id

Everything the describing, reviewing, cross-checking and embedding steps knew
about their item came out of that one query — the bytes (`f.image_key`), the
grounding (`p.id` -> the page text), the kind word for the prompt (`f.kind`),
where the statement goes (`figure_descriptions.figure_id`). Which was fine as
long as every picture in the corpus was a rectangle on a page of a PDF.

A photograph that arrives as its own file is a picture and is not that. Under
the JOIN it was not refused and not queued: it was never selected, and a step
that never selects an item reports no backlog, logs nothing and looks finished.
That is the failure this module exists to make impossible — the vision steps
now ask a TYPE what it has, and a type that has a picture gets analysed whether
the engine has ever heard of it or not.

Four questions, and every one of them is answered by the content type rather
than by a table name:

  * **where the bytes are** — `ContentType.visual`, one of `VISUAL_WAYS`. A
    crop is a blob the host can re-render from the PDF; a picture item's bytes
    are its own blob; a photograph's are the file's; a format the host cannot
    decode is drawn by the plugin that declared it.
  * **what to call it** — `figure`/`table`/`image`. It reaches the model in its
    prompt ("Beschreibe diese {kind_label}"), so it is content, not code.
  * **what grounds it** — a crop is grounded in the page it was cut from; a
    file-level picture is grounded in what is known ABOUT the file. See
    `context_for`, which is deliberately narrow about the second case.
  * **where the statement goes** — `ContentType.derived`, which since
    2026-08-24 is one answer for every type: `item_statements` /
    `item_vectors` / `item_visual_vectors`, keyed by (item_type, item_id).
    `mpa/figure` kept three narrow tables of its own until then, and the cost
    was not the tables — it was that every reader had to know which kind of
    picture it was holding before it could ask a question about it.

Nothing here talks to a model. The executors do that; this module hands them a
`Visual` and takes their answer back.
"""
from __future__ import annotations

import json
import struct
import time
from dataclasses import dataclass, field

from mpa_corpus import content, statements

#: What a prompt calls a picture whose type said nothing more specific. The
#: two the figure detection produces — `figure` and `table` — are the words
#: `figures.kind` has always held, and the describe prompt renders both; a
#: plugin's item that is simply a picture is an `image`.
KIND_IMAGE = "image"

#: What `_media_params` sends a drawing plugin as the longest edge it wants.
#: A vision model sees a few hundred pixels; a 40-megapixel photograph costs
#: minutes of transfer to be resampled away on our side. Not a node parameter
#: because it is not output-affecting in any sense the plugin honours — a
#: plugin is free to ignore it, and one that does is not wrong, only slower.
MEDIA_MAX_PX = 2048


@dataclass(frozen=True)
class Visual:
    """One item that has a picture, in the terms the analysis needs.

    Everything a vision executor may look at is here. That is the constraint,
    not an accident: an executor that reaches back into `figures` for one more
    column is an executor that stops working on the next type, and it will do
    so silently, because a type with no such column simply produces no rows.
    """
    type: str                       # content type id
    id: int
    file_id: int
    filename: str
    #: What the prompt calls it — `figure`, `table`, `image`.
    kind: str = KIND_IMAGE
    caption: str = ""
    ref_no: str | None = None
    #: Exact cell text where something extracted it (a table). Never a model's.
    content_md: str | None = None
    locator: dict = field(default_factory=dict)
    ordinal: int = 0
    #: What this hangs off — the type and the id, in that type's own storage.
    #: For a crop it is the page it was cut out of, which is what grounds the
    #: description; for a picture that IS a file there is no parent item and
    #: both are empty.
    #:
    #: It used to be `page_id`, and the narrowing cost something real: the
    #: grounding read the parent's text through the type of the ITEM, so a
    #: crop's context was looked up under `mpa/figure` and found either nothing
    #: or, worse, the row of an unrelated item that happened to share the
    #: number.
    parent_type: str = ""
    parent_id: int | None = None
    #: Where this sits, in words, as the type that owns it renders it — "S. 7"
    #: for a page of a report, "Blatt 3" for a sheet, "" for a picture that is
    #: a whole file.
    #:
    #: It was `page_no: int | None`, read out of the locator by a field name
    #: the core knew (2026-08-25). Two things were wrong with that and only the
    #: second was obvious. The core does not own the shape of an address — a
    #: type declares its locator and its label template, and every other reader
    #: goes through `content.render_locator`. And a number is not displayable
    #: on its own: every consumer had to put the word "page" in front of it,
    #: which is the one word that is not true for a spreadsheet.
    place: str = ""
    #: How the host gets the bytes, and from where. Read by `png()` alone.
    way: str = content.VISUAL_NONE
    blob_ref: str = ""
    source_ref: str = ""
    file_version: int = 1

    @property
    def kind_label(self) -> str:
        return kind_label(self.kind)


def kind_label(kind: str) -> str:
    """The German word the prompts are written around. Content, not code — the
    model reads it, and `CLAUDE.md` keeps prompt text German.

    A free function as well as a property because the word is needed in two
    places: in a prompt, where there is a `Visual`, and in the answer the
    figure tool composes, where there is a row. Two spellings of the same
    two-way map is how a picture comes to be called a Tabelle in the prompt and
    an Abbildung in the citation beside it."""
    return {"table": "Tabelle", "figure": "Abbildung"}.get(kind, "Abbildung")


# --- Loading ------------------------------------------------------------------

def load(ctx, item_ids: list[int]) -> list[Visual]:
    """The visuals of one slice, in the order the ids came in.

    Dispatches on the node's RESOLVED item type — the one the graph gives this
    node instance, not the one its kind was declared with (see
    `work.item_type`). A kind that reads pictures has no single input type any
    more; the topology decides, and two instances of `vision.describe` in one
    pipeline can be working on different types at the same time.
    """
    return load_for(ctx.conn, ctx.item_type, item_ids)


def load_for(conn, type_id: str, item_ids: list[int]) -> list[Visual]:
    """`load` without a step around it — for the admin surface, which shows a
    queued picture to a person and has a connection and a type but no Ctx."""
    if not item_ids:
        return []
    if not content.is_visual(type_id):
        # Not an error the executor can act on: the graph should have refused
        # the edge. Empty means the slice does nothing rather than the
        # scheduler retrying a step that can never succeed.
        return []
    return _load_items(conn, type_id, item_ids)


def in_file(conn, type_id: str, file_id: int, step_key: str = "",
            limit: int = 50) -> list[Visual]:
    """The pictures of ONE file, of one type, in reading order.

    For browsing rather than for a slice: "show me the graphics from report X"
    has no keyword to search on, so it is a listing and not a retrieval. It
    asks the type where its items are (`content.ItemStorage`) exactly as
    `load_for` does, which is the whole reason a plugin's pictures can be
    listed at all — the one that existed before this asked `figures`, and a
    corpus whose pictures come from a plugin answered "none".

    `step_key` scopes to ONE producer. Two branches of a graph that both make
    pictures of the same type make two disjoint sets, and a listing that mixed
    them would offer a person the other branch's answer.
    """
    if not content.is_visual(type_id):
        return []
    sql, params = _in_file_sql("i.id", file_id, type_id, step_key)
    sql += " ORDER BY i.ordinal, i.id LIMIT ?"
    params.append(int(limit))
    ids = [int(r[0]) for r in conn.execute(sql, params)]
    return load_for(conn, type_id, ids)


def count_in_file(conn, type_id: str, file_id: int, step_key: str = "") -> int:
    """How many pictures `in_file` would list without its limit — so a capped
    listing can say that it is one."""
    if not content.is_visual(type_id):
        return 0
    sql, params = _in_file_sql("COUNT(*)", file_id, type_id, step_key)
    return int(conn.execute(sql, params).fetchone()[0])


def _in_file_sql(select: str, file_id: int, type_id: str,
                 step_key: str) -> tuple[str, list]:
    sql = (f"SELECT {select} FROM items i JOIN files d ON d.id = i.file_id"
           " WHERE i.file_id = ? AND i.type = ?"
           " AND i.file_version = d.content_version")
    params: list = [file_id, type_id]
    if step_key:
        sql += " AND i.step_key = ?"
        params.append(step_key)
    return sql, params


def _load_items(conn, type_id: str, item_ids: list[int]) -> list[Visual]:
    """One reader, for every kind of picture: `items`, plus the file it hangs
    off.

    There were two until 2026-08-24. The other read `pages` — a page is
    drawable and is not a subject (`ContentType.described`), so the visual
    embedding reached it and nothing else did — and it existed for no reason
    except that a page was in a table of its own.

    A picture item may or may not sit on a page — `parent_id` points at
    whatever produced it, and only a lookup that FINDS a page reports one. No
    page is the normal case here, not a broken row.

    `filename` falls back to the file's tree NAME. `files.filename` is the
    column the PDF ingest fills; a file that arrived through the tree
    (a mirrored share, an upload into a project) has only `name`, and an empty
    string here would take the one piece of grounding a standalone picture
    has (`context_for`) away without saying so."""
    ph = ",".join("?" for _ in item_ids)
    rows = conn.execute(
        f"""SELECT i.id, i.file_id, i.file_version, i.type, i.ordinal,
                   i.parent_id, i.locator, i.blob_ref, i.meta_json,
                   d.storage_ref,
                   COALESCE(NULLIF(d.filename, ''), d.name) AS filename
            FROM items i JOIN files d ON d.id = i.file_id
            WHERE i.id IN ({ph}) AND i.type = ?""",
        (*item_ids, type_id)).fetchall()
    way = content.visual(type_id)
    parent_type = content.get(type_id).parent or ""
    order = {int(i): n for n, i in enumerate(item_ids)}
    out = []
    for r in rows:
        meta = _json(r["meta_json"])
        locator = _json(r["locator"])
        # Where it sits, rendered by the type that declared the address. The
        # host does not read into a locator at all — it hands it back to its
        # owner, which is the same rule the viewer contract states and the same
        # one `render_locator` exists for.
        place = content.render_locator(type_id, locator)
        out.append(Visual(
            type=type_id, id=int(r["id"]), file_id=int(r["file_id"]),
            filename=r["filename"] or "",
            kind=str(meta.get("kind") or KIND_IMAGE),
            caption=str(meta.get("caption") or ""),
            ref_no=meta.get("ref_no"),
            content_md=meta.get("content_md"),
            locator=locator, ordinal=int(r["ordinal"] or 0),
            parent_type=parent_type if r["parent_id"] is not None else "",
            parent_id=int(r["parent_id"]) if r["parent_id"] is not None else None,
            place=place,
            way=way, blob_ref=r["blob_ref"] or "",
            source_ref=r["storage_ref"] or "",
            file_version=int(r["file_version"] or 1),
        ))
    return sorted(out, key=lambda v: order.get(v.id, 0))


def _json(raw) -> dict:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


# --- The bytes ----------------------------------------------------------------

def png(visual: Visual, params: dict | None = None) -> bytes:
    """The picture of one item, however its type said to get it.

    Takes no step context, because none of the four ways needs one — which is
    what lets the host serve the same picture over HTTP, through one door, on
    exactly the terms an analysis step gets it.

    `params` is what a DRAWN picture is asked for beyond the default — a
    `dpi`, the way the browser's media route passes one — and reaches the
    owning plugin's handler unchanged. A step that reads a page for its
    letters asks for more than the reading resolution a viewer pages at
    (`vision.analyze`); a blob and a file are what they are and ignore it.

    Every branch either returns bytes or raises. Nothing here returns an empty
    image for a missing one: a blank crop handed to a vision model comes back
    as a confident description of nothing, and it is indistinguishable from a
    real answer afterwards.

    There were four branches. `crop` read a stored PNG and, when its blob was
    gone, re-cut it from the report — which is the admission that the stored
    copy was never the truth. The type that used it draws itself now.

    `params` go to the plugin that draws (2026-09-28): the width a caller will
    show (`w`) and, for a page, a `region` of it as fractions — what lets an
    agent zoom into one diagram at a resolution the whole page never gets.
    Only a DRAWN picture takes them; bytes an item owns are what they are. A
    plugin is free to ignore a parameter it does not know, as with `max_px`.
    """
    from mpa_corpus.runtime import get_blobs
    blobs = get_blobs()

    if visual.way == content.VISUAL_BLOB:
        if not visual.blob_ref:
            raise LookupError(f"{visual.type}/{visual.id}: no blob_ref")
        return blobs.read(visual.blob_ref)
    if visual.way == content.VISUAL_FILE:
        if not visual.source_ref:
            raise LookupError(f"{visual.type}/{visual.id}: no storage_ref")
        return blobs.read(visual.source_ref)
    if visual.way == content.VISUAL_DRAWN:
        return _drawn(visual, params)
    raise LookupError(f"{visual.type} declares no picture")


def _drawn(visual: Visual, params: dict | None = None) -> bytes:
    """Ask the plugin that owns the type to draw it.

    The same call the browser's `/api/items/{type}/{id}/media` makes, from the
    other side of the host: one door, one audit point, and an analysis step
    that is exactly as (un)privileged as a viewer. The plugin is chosen by the
    item's TYPE and by nothing in the row — a stored value naming its own
    renderer would be stored data choosing which plugin sees the corpus.
    """
    from mpa_corpus import runtime
    transport = runtime.plugins()
    if transport is None:
        raise LookupError(f"{visual.type}: no plugin transport configured")
    from mpa_corpus import plugins as contract
    plugin_id = contract.owner_of_type(visual.type)
    media_type, body = transport.invoke_bytes(plugin_id, "/media", {
        "content_type": visual.type,
        "item": {
            "id": visual.id, "type": visual.type,
            "file_id": visual.file_id, "file_version": visual.file_version,
            "ordinal": visual.ordinal, "locator": dict(visual.locator),
            # Relative and through the HOST, like every other content address a
            # plugin is given. The generation is in it, so a drawing of bytes
            # that have since been replaced fails instead of being made from
            # whatever is there now.
            "content_url": f"/api/content/{visual.file_id}"
                           f"?version={visual.file_version}",
        },
        "params": {"max_px": MEDIA_MAX_PX, **(params or {})},
    })
    if not body:
        raise LookupError(f"{visual.type}/{visual.id}: plugin drew nothing")
    del media_type    # the model takes whatever raster it is handed
    return body


# --- What a model can be shown -----------------------------------------------

#: The longest side a picture may have against its shortest before the image
#: processor of the Qwen-VL family refuses it. Its limit, not a taste: at 201
#: the shared vLLM service answers 400 "Failed to apply Qwen3VLProcessor", at
#: 200 it takes the picture (probed on the describe service, 2026-12-10).
SLIVER_RATIO = 200

#: The word a step settles such a picture with: the key of its size in the
#: statement's detail, and the outcome of a step that has nothing else to
#: write (`embed.visual`, `work._done_clause`).
UNSEEN = "unseen"

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def png_size(data: bytes) -> tuple[int, int] | None:
    """Width and height of a PNG, read from its header, or None for anything
    that is not one.

    The header and not a decoder: the engine opens no file format
    (`test_the_engine_reads_no_format.py`), and the first chunk of every PNG
    is IHDR, at a fixed place, with the two numbers in it."""
    if (len(data) < 24 or not data.startswith(_PNG_SIGNATURE)
            or data[12:16] != b"IHDR"):
        return None
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def unseeable(data: bytes) -> str | None:
    """"WxH" when no vision model can be shown this picture, otherwise None.

    A sliver is what a picture becomes when most of it lies past the edge of
    its page: the drawing is cut to the paper and a strip of 433 × 1 pixels is
    left. Handed to the model it is refused on every attempt, the item ends as
    a final error and the run is never done. Anything that is not a PNG goes
    to the model as before: whatever it is, this cannot tell."""
    size = png_size(data)
    if size is None:
        return None
    width, height = size
    short, long = min(width, height), max(width, height)
    if short == 0 or long / short > SLIVER_RATIO:
        return f"{width}x{height}"
    return None

# --- Grounding ----------------------------------------------------------------

def context_for(ctx, visual: Visual) -> str:
    """What an interpreting model is told about the item BESIDES the picture.

    An isolated micrograph reads as "metallischer Werkstoff, geätzt" — useless
    for retrieval — while "Bild 12: Schweißnaht Probe 3, 1.4301, WEZ" makes it
    findable. So grounding is worth having, and worth being careful with.

    A crop is grounded in the PART it was cut from — a page — with its caption,
    the sentences that mention its number, and a slice of that part's text. The
    part is read through its OWN type and not through the crop's, which is what
    makes this the same sentence for a sheet of a workbook.

    A picture that is a whole file is grounded in what is known ABOUT the file
    and in nothing else — its name, and whatever the producing step stated as a
    caption. Deliberately NOT the text of the project it sits in: a photograph
    in a folder beside a report is not necessarily of that report, and a model
    handed a report's prose beneath an unrelated micrograph writes a confident,
    specific, wrong description. An empty context is a worse prompt and an
    honest one; a borrowed context is a better prompt and a fabrication.
    """
    from mpa_corpus.executors import describe
    if visual.parent_id is not None and content.is_part(visual.parent_type):
        page_text = ctx.item_text(visual.parent_type, visual.parent_id)
        spans = (describe.reference_spans(page_text, visual.ref_no)
                 if visual.ref_no else [])
        return describe.build_context(visual.caption, spans, page_text)
    parts = []
    if visual.caption:
        parts.append(visual.caption)
    if visual.filename:
        parts.append(f"Dateiname: {visual.filename}")
    return "\n".join(parts)


# --- Statements ---------------------------------------------------------------
#
# One line each: what a step says about an item lives in `mpa_corpus.statements`
# for every item, whether or not it has a picture. These four stay because the
# vision executors hold a `Visual` and not a (type, id), and threading the pair
# through thirty call sites would be the change this merge was meant to avoid.

def save_statement(ctx, visual: Visual, role: str, text: str | None,
                   verdict: str | None = None, detail: dict | None = None,
                   ms: int | None = None) -> None:
    """Store what a step has to say about one item.

    `ms` is accepted and not stored, for the same reason it always was: the
    duration of a call belongs to the run record, and the statement is what
    the step decided. The parameter stays so the call sites read the same as
    they did.
    """
    del ms
    statements.put(ctx.conn, visual.type, visual.id, ctx.key, role,
                   text=text, verdict=verdict, detail=detail)


def statement(conn, type_id: str, item_id: int, step_key: str) -> str:
    """One stored statement's text, "" when the step has said nothing."""
    return statements.text_of(conn, type_id, item_id, step_key)


def statement_pick_sql(type_id: str, steps: list[str], alias: str = "u",
                       ) -> tuple[str, str, list]:
    """(joins, wanted-text expression, params) for a row of this type."""
    return statements.pick_sql(type_id, steps, alias)


# --- Vectors ------------------------------------------------------------------

#: The two embedding channels, as `DerivedStorage` names them.
TEXT_CHANNEL = "vectors"
VISUAL_CHANNEL = "visual_vectors"


def store_vectors(ctx, type_id: str, channel: str, rows) -> None:
    """Write one batch of vectors into the table this type declared.

    `rows` is [(item_id, numpy vector)] — the shape the embedding executors
    already produced. Committed here, because a slice that embedded sixteen
    items and lost them to a later failure is a slice that will embed them
    again next time and lose them again."""
    table, id_col = getattr(content.derived(type_id), channel)
    now = _now()
    ctx.conn.executemany(
        f"""INSERT OR REPLACE INTO {table} (item_type, {id_col}, step_key,
                model, dim, vector, embedded_at) VALUES (?,?,?,?,?,?,?)""",
        [(type_id, rid, ctx.key, ctx.params["model"], len(v), v.tobytes(),
          now) for rid, v in rows])
    ctx.conn.commit()


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
