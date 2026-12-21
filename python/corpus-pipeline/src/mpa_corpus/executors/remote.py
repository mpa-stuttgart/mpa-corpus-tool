"""Running a step that lives in another process.

A node kind that came from a manifest has no executor here — its code is in the
plugin. This module is the one that stands in for all of them: it packs the
slice, hands it to the transport, and validates what comes back BEFORE a single
row is written.

The validation is the point. A plugin is a third party — trusted enough to be
in the deployment, not trusted enough to write whatever it likes into the
corpus. So:

  * an outcome must be a port the node DECLARED. An unknown one would route
    items into a branch the graph does not draw, and they would vanish,
  * produced items get the node's declared `output_type`, from the manifest,
    not from the response. A plugin cannot write into another type's rows by
    saying so,
  * a locator is checked against the shape its content type declared. The host
    still does not PARSE it — it checks that the keys are the ones the type
    said it would use, which is what keeps a viewer from being handed an
    address it cannot read.

Bytes are never in the payload. The request carries ids and addresses; a plugin
that needs the file asks the host for it. One door, one audit point, and the
confidential corpus does not travel in a JSON body by accident.
"""
from __future__ import annotations

import json
import logging
import time
from contextlib import closing
from typing import Callable

from mpa_corpus import attributes, content, fields, items
from mpa_corpus import nodes as node_types
from mpa_corpus import plugins as contract
from mpa_corpus import projection, renditions, runtime, statements, usage
from mpa_corpus.parallel import compute, workers_for
from mpa_corpus.spelling import spell

_log = logging.getLogger(__name__)


class PluginUnreachable(RuntimeError):
    """The plugin could not be asked. A scheduler-level condition, not an item
    failure: nothing is wrong with the item, and charging it an attempt would
    eventually mark a perfectly good page as permanently failed.

    `settled` is how many items of the slice were written all the same, from
    the results the plugin delivered before it was given up on
    (`contract.SliceCut`)."""

    def __init__(self, message: str, settled: int = 0) -> None:
        super().__init__(message)
        self.settled = settled


class PluginProtocolError(ValueError):
    """The plugin answered something the host will not write."""


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def is_remote(kind: str) -> bool:
    return contract.KIND_SEP in kind


def plugin_of(kind: str) -> str:
    return kind.split(contract.KIND_SEP, 1)[0]


def declared_kind(kind: str) -> str:
    """What the plugin called it, without the host's prefix — a plugin should
    not have to recognise a name it did not choose."""
    return kind.split(contract.KIND_SEP, 1)[1]


def _item_payload(conn, nt, item_id: int) -> dict:
    """What a plugin is told about one item: enough to work, never the bytes.

    `content_url` is relative and goes through the HOST. A plugin that needs
    the file fetches it from there with its own credential, which is what lets
    the host see and refuse a request for something the plugin has no business
    reading."""
    store = content.storage(nt.input_type)
    if store.table == "items":
        row = conn.execute(
            "SELECT id, file_id, file_version, type, ordinal, locator, meta_json"
            " FROM items WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            return {"id": item_id, "type": nt.input_type}
        return {
            "id": int(row["id"]),
            "type": row["type"],
            "file_id": int(row["file_id"]),
            "file_version": int(row["file_version"]),
            "ordinal": int(row["ordinal"]),
            "locator": json.loads(row["locator"]) if row["locator"] else {},
            "meta": json.loads(row["meta_json"]) if row["meta_json"] else {},
            "content_url": f"/api/content/{row['file_id']}"
                           f"?version={row['file_version']}",
        }
    # `mpa/file` — the one type left with a table of its own, because a file IS
    # its row. The file is also what a plugin can actually fetch, so that is
    # what it is told about — with the media type it is recorded under, which
    # is the claimant's own word (`file_type(media_type=)`): a plugin that
    # claims two kinds of file and divides them differently (Markdown at its
    # headings, plain text at its paragraphs) is told which one it was handed
    # rather than guessing it from the bytes.
    row = conn.execute("SELECT id, content_type FROM files WHERE id = ?",
                       (item_id,)).fetchone()
    file_id = int(row["id"]) if row else item_id
    locator: dict = {}
    version = version_of(conn, file_id)
    return {"id": int(item_id), "type": nt.input_type, "file_id": file_id,
            "file_version": version, "locator": locator,
            "media_type": str(row["content_type"] or "") if row else "",
            "content_url": f"/api/content/{file_id}?version={version}"}


def build_request(conn, ctx, item_ids: list[int]) -> dict:
    nt = ctx.type
    return {
        "contract": contract.CONTRACT,
        "kind": declared_kind(nt.kind),
        "step_key": ctx.key,
        "params": ctx.params,
        "input_type": nt.input_type,
        "output_type": nt.output_type or nt.input_type,
        "items": [_item_payload(conn, nt, i) for i in item_ids],
    }


def _check_locator(type_id: str, locator: dict, where: str) -> None:
    """The locator check, borrowed from the door items are made through — the
    same rule whether the item is being created or merely described."""
    try:
        items.check_locator(type_id, locator, where)
    except items.ItemError as exc:
        raise PluginProtocolError(str(exc)) from None


def _checked_outcome(ctx, result: dict) -> str:
    """The outcome port the result names, refused unless the node draws it."""
    nt = ctx.type
    ports = node_types.outputs_of(nt.kind, ctx.node.get("params") or {})
    outcome = str(result.get("outcome") or "out")
    if outcome not in ports:
        raise PluginProtocolError(
            f"{nt.kind}: outcome {outcome!r} is not a declared port "
            f"({sorted(ports)}) — items would leave through a branch the graph "
            f"does not draw")
    return outcome


def _checked_rendition(nt, made_rendition):
    """The returned rendition, refused unless the step declares one and it
    names a blob; None stays None."""
    if made_rendition is not None:
        if not isinstance(made_rendition, dict):
            raise PluginProtocolError(f"{nt.kind}: `rendition` is not an object")
        if not node_types.writes_rendition(nt):
            raise PluginProtocolError(
                f"{nt.kind}: returned a rendition and does not declare one — a"
                f" step that publishes has to say so, or the canvas cannot show"
                f" it and nothing downstream can be warned about it")
        if not str(made_rendition.get("blob_ref") or ""):
            raise PluginProtocolError(
                f"{nt.kind}: a rendition names no blob — hand the bytes to the"
                f" host first (`step.put_rendition`) and return the key it gave")
    return made_rendition


def _make_items(conn, ctx, item_id: int, file_id: int, version: int,
                produced: str, made: list) -> None:
    """Make the returned items through the one door, under their parent."""
    nt = ctx.type
    # The parent is the topology's answer, not the plugin's: an item made
    # from a FILE hangs off the file, one made from an item hangs off that
    # item. A producer that could name its own parent could hang its items
    # off another file's.
    #
    # A type whose items are not in `items` cannot be a parent here at
    # all: `items.parent_id` points into `items`, so storing an id from
    # another space would look like a valid row and be a reference into
    # nothing. Refused rather than silently flattened to NULL, which would
    # also make every part of a file share one replace scope and have them
    # delete each other's items. There is one such type left (`mpa/file`),
    # and it is the case above.
    parent = None
    if nt.input_type != content.FILE:
        if content.storage(nt.input_type).table != "items":
            raise PluginProtocolError(
                f"{nt.kind}: produces items from {nt.input_type}, whose"
                f" items are not in `items` — there is no id space for the"
                f" parent link")
        parent = item_id
    try:
        items.make(conn, type_id=produced, file_id=file_id,
                   file_version=version, step_key=ctx.key, entries=made,
                   parent_id=parent, where=f"{nt.kind} item {item_id}",
                   publish_step=ctx.publisher(produced))
    except items.ItemError as exc:
        raise PluginProtocolError(str(exc)) from None


def _put_reading(conn, ctx, item_id: int, file_id: int, version: int,
                 text: str, locator: dict) -> None:
    """Record the returned text as this step's reading of the item."""
    nt = ctx.type
    # A READING of this part, under this step — a candidate and not the
    # published text. Two branches may read the same page (its own text
    # layer, an OCR pass, a vision model) and exactly one of them is
    # projected; which one is `store.item`'s to decide, and it decides
    # it for a contributed type exactly as for a built-in one. The plugin's
    # words come in here, so here they get the one spelling.
    text = spell(text)
    statements.put_reading(conn, nt.input_type, item_id, ctx.key, text)
    projection.put_item_text(conn, nt.input_type, item_id, file_id, text,
                             ordinal=_position_of(conn, nt, item_id),
                             locator=locator,
                             file_version=version,
                             step_key=ctx.publisher(nt.input_type),
                             source_step=ctx.key)


def _put_rendition(conn, ctx, file_id: int, version: int,
                   made_rendition: dict) -> None:
    """Record the returned rendition of the file."""
    # Only the ACTIVE pipeline publishes — the same rule the built-in OCR
    # step keeps, and the reason a second pipeline can be built and run
    # over a live corpus without moving anything a reader is served.
    renditions.put(
        conn, file_id=file_id, file_version=version,
        kind=str(made_rendition["kind"]), step_key=ctx.key,
        media_type=str(made_rendition.get("media_type")
                       or "application/octet-stream"),
        blob_ref=str(made_rendition["blob_ref"]),
        live=ctx.pipeline_is_active(file_id),
        detail=str(made_rendition.get("detail") or "") or None)


def apply_result(conn, ctx, item_id: int, result: dict) -> str:
    """Write one item's result, after checking the host is willing to.

    Returns the outcome port. Raises `PluginProtocolError` before writing
    anything if the response is not something the host will store."""
    nt = ctx.type
    outcome = _checked_outcome(ctx, result)
    produced = nt.output_type or nt.input_type
    made = result.get("items") or []
    if made and produced == nt.input_type:
        raise PluginProtocolError(
            f"{nt.kind}: returned {len(made)} items but declares no output_type"
            f" — a step that makes things has to say what it makes")
    made_rendition = _checked_rendition(nt, result.get("rendition"))

    text = result.get("text")
    if text is not None:
        _check_locator(nt.input_type, result.get("locator") or {},
                       f"{nt.kind} item {item_id}")

    stated = _stated_attributes(nt, result.get("attributes"), item_id,
                                ctx.pipeline)

    # Nothing above wrote; from here on it is all or nothing per item.
    file_id = _file_of(conn, nt, item_id)
    version = version_of(conn, file_id)
    if made:
        _make_items(conn, ctx, item_id, file_id, version, produced, made)
    if text is not None:
        _put_reading(conn, ctx, item_id, file_id, version, text,
                     result.get("locator") or {})
    if made_rendition is not None:
        _put_rendition(conn, ctx, file_id, version, made_rendition)
    if stated is not None:
        # The complete statement of this step about this file, replacing what
        # it said before — `attributes.put`'s own rule, and the reason a plugin
        # returns the whole set rather than the changes: a rule that stopped
        # matching has to be able to take a value away.
        attributes.put(conn, ctx.key, file_id, stated)
    if made or text is not None:
        published = ctx.publisher(produced if made else nt.input_type)
        projection.rebuild_file_text(conn, file_id, version, published)
    ctx.record(ctx.target_kind, item_id, outcome, result.get("detail"),
               ms=_measure(result.get("ms")),
               cpu_ms=_cpu_of(ctx, result.get("cpu_ms")))
    return outcome


#: What `_recalled_rendition` answers when the twin's rendition cannot be
#: told from its rows.
_UNTOLD = object()


def recall(ctx, item_id: int, twin_id: int, twin_file: int) -> str | None:
    """Write the answer this step gave `twin_id`, the item at the same address
    in a copy of the file (`mpa_corpus.copies`), as its answer for `item_id`.

    Rebuilt from the twin's rows into the result line the plugin sent and
    written through `apply_result`, so a recalled answer is checked and
    stored exactly like one that just came back. None where the rows do not
    tell the answer whole, or the corpus refuses it: the item is computed."""
    result = _recalled(ctx, item_id, twin_id, twin_file)
    if result is None:
        return None
    try:
        outcome = apply_result(ctx.conn, ctx, item_id, result)
    except PluginProtocolError as exc:
        ctx.conn.rollback()
        _log.info("item %s at step %s not recalled from file %s: %s",
                  item_id, ctx.key[:8], twin_file, exc)
        return None
    ctx.conn.commit()
    return outcome


def _recalled(ctx, item_id: int, twin_id: int, twin_file: int) -> dict | None:
    """The twin's answer as a result line for `item_id`, or None."""
    from mpa_corpus import copies

    conn, nt = ctx.conn, ctx.type
    row = conn.execute(
        "SELECT outcome, detail FROM step_results WHERE step_key = ?"
        " AND target_kind = ? AND target_id = ?",
        (ctx.key, ctx.target_kind, twin_id)).fetchone()
    if row is None or row["outcome"] in copies.NOT_AN_ANSWER:
        return None
    detail = _decoded(row["detail"])
    result: dict = {"outcome": row["outcome"],
                    "detail": {**(detail if isinstance(detail, dict) else {}),
                               copies.COPY_OF: int(twin_file)}}
    produced = nt.output_type or nt.input_type
    if produced != nt.input_type:
        made = _recalled_items(ctx, twin_id, twin_file, produced)
        if made is None:
            return None
        if made:
            result["items"] = made
    reading = statements.reading_of(conn, nt.input_type, twin_id, ctx.key)
    if reading is not None:
        result["text"] = reading
        result["locator"] = _own_locator(conn, nt, item_id)
    if nt.writes_attributes:
        stated = _recalled_attributes(ctx, twin_file)
        if stated is None:
            return None
        result["attributes"] = stated
    rendition = _recalled_rendition(ctx, item_id, twin_file)
    if rendition is _UNTOLD:
        return None
    if rendition is not None:
        result["rendition"] = rendition
    return result


def _decoded(raw):
    if not raw:
        return None
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None


def _own_locator(conn, nt, item_id: int) -> dict:
    if nt.input_type == content.FILE:
        return {}
    row = conn.execute("SELECT locator FROM items WHERE id = ?",
                       (item_id,)).fetchone()
    return (_decoded(row["locator"]) or {}) if row else {}


def _recalled_items(ctx, twin_id: int, twin_file: int,
                    produced: str) -> list[dict] | None:
    """The items the step made for the twin, as the entries it returned;
    None where that cannot be told from the rows."""
    conn = ctx.conn
    if ctx.type.input_type == content.FILE:
        rows = conn.execute(
            "SELECT i.id, i.ordinal, i.locator, i.meta_json, i.blob_ref,"
            " i.step_key FROM items i JOIN files f ON f.id = i.file_id"
            " WHERE i.file_id = ? AND i.file_version = f.content_version"
            " AND i.type = ? AND i.parent_id IS NULL ORDER BY i.ordinal, i.id",
            (twin_file, produced)).fetchall()
        if not content.is_part(produced):
            rows = [r for r in rows if r["step_key"] == ctx.key]
        elif not rows:
            # Divided, by the twin's answer, into nothing that is still there:
            # the parts went without the answer (`retention.hollow_divisions`),
            # and recalling it would make the copy hollow too.
            return None
        elif not _made_or_read(conn, produced, rows, ctx.key):
            # A division is the file's, whoever made it (`items._standing`);
            # one this step neither made nor read is not its answer.
            return None
    else:
        rows = conn.execute(
            "SELECT i.id, i.ordinal, i.locator, i.meta_json, i.blob_ref,"
            " i.step_key FROM items i JOIN files f ON f.id = i.file_id"
            " WHERE i.parent_id = ? AND i.type = ? AND i.step_key = ?"
            " AND i.file_version = f.content_version ORDER BY i.ordinal, i.id",
            (twin_id, produced, ctx.key)).fetchall()
    if any(r["blob_ref"] for r in rows):
        return None             # bytes of its own: the item is computed
    return [_recalled_entry(conn, produced, r, ctx.key) for r in rows]


def _made_or_read(conn, produced: str, rows, step_key: str) -> bool:
    if any(r["step_key"] == step_key for r in rows):
        return True
    return any(statements.reading_of(conn, produced, int(r["id"]), step_key)
               is not None for r in rows)


def _recalled_entry(conn, produced: str, row, step_key: str) -> dict:
    """One made item as the entry it came in as: a part's text is the
    step's reading of it, another item's the text its maker projected."""
    entry: dict = {"ordinal": int(row["ordinal"] or 0),
                   "locator": _decoded(row["locator"]) or {}}
    meta = _decoded(row["meta_json"])
    if meta:
        entry["meta"] = meta
    projected = conn.execute(
        "SELECT text, label, source_step FROM item_text WHERE item_type = ?"
        " AND item_id = ?", (produced, int(row["id"]))).fetchall()
    label = next((p["label"] for p in projected if p["label"]), None)
    if label:
        entry["label"] = label
    if content.is_part(produced):
        text = statements.reading_of(conn, produced, int(row["id"]), step_key)
    else:
        text = next((p["text"] for p in projected
                     if p["source_step"] == step_key and p["text"]), None)
    if text:
        entry["text"] = text
    return entry


def _recalled_attributes(ctx, twin_file: int) -> dict[str, list[str]] | None:
    """What the step stated about the twin's file, under the bare names it
    stated them by; None for a step over parts (its statement is a file's,
    one item at a time) or a key outside its namespace."""
    if ctx.type.input_type != content.FILE:
        return None
    prefix = plugin_of(ctx.kind) + "/"
    stated: dict[str, list[str]] = {}
    for row in ctx.conn.execute(
            "SELECT key, value FROM file_attributes WHERE file_id = ?"
            " AND step_key = ? ORDER BY key, ordinal", (twin_file, ctx.key)):
        if not str(row["key"]).startswith(prefix):
            return None
        stated.setdefault(row["key"][len(prefix):], []).append(row["value"])
    return stated


def _recalled_rendition(ctx, item_id: int, twin_file: int):
    """The twin's rendition, its bytes copied under the key the door would
    give this file (`api_put_rendition`) — never shared, because a file's
    blobs go with its generation. None for none, `_UNTOLD` where the rows
    do not say it whole."""
    rows = ctx.conn.execute(
        "SELECT r.kind, r.media_type, r.blob_ref, r.detail"
        " FROM file_renditions r JOIN files f ON f.id = r.file_id"
        " WHERE r.file_id = ? AND r.file_version = f.content_version"
        " AND r.step_key = ?", (twin_file, ctx.key)).fetchall()
    if not rows:
        return None
    if len(rows) > 1 or ctx.type.input_type != content.FILE:
        return _UNTOLD
    [row] = rows
    key = (f"_rendition/{plugin_of(ctx.kind)}/{row['kind']}/{item_id}"
           f".{version_of(ctx.conn, item_id)}")
    try:
        _copy_blob(runtime.current().blobs, row["blob_ref"], key)
    except Exception as exc:                                  # noqa: BLE001
        _log.info("rendition of file %s not copied: %s", twin_file, exc)
        return _UNTOLD
    return {"kind": row["kind"], "media_type": row["media_type"],
            "blob_ref": key, "detail": row["detail"]}


def _copy_blob(blobs, source: str, target: str) -> None:
    """One blob's bytes under a second key, streamed through a spool."""
    import tempfile

    put_file = getattr(blobs, "put_file", None)
    if put_file is None:
        blobs.put(target, blobs.read(source))
        return
    with tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024) as spool:
        for block in blobs.stream(source):
            spool.write(block)
        spool.seek(0)
        put_file(target, spool)


def _measure(stated) -> int | None:
    """A plugin's measurement of an item (`ms`, `cpu_ms` on its result line),
    or None when it sent none or none that is a count of milliseconds. Never
    a protocol error: a measurement is not the result."""
    if isinstance(stated, bool) or not isinstance(stated, (int, float)):
        return None
    return int(stated) if stated >= 0 else None


def _cpu_of(ctx, stated) -> int | None:
    """What the item cost in CPU: what the plugin reported, plus what the core
    spent on it since the previous row (receiving, checking, writing). None
    when the plugin reported nothing — the larger part is unknown then, and a
    number that is mostly missing would be read as small. The core's part
    then goes to the slice as a whole (`usage.leftover`), as what no row
    took."""
    core = ctx.cpu.take()
    reported = _measure(stated)
    if reported is None:
        usage.leftover(core, whole=False)
        return None
    return reported + (core or 0)


def _charge_tokens(ctx, item_id: int, result: dict) -> None:
    """The model tokens an item's result line says it spent (`tokens`), for
    the slice to hand to the host with the item's file — the host books them
    for that file's group. A measurement, not the result: a line that says
    nothing, or something else, costs nothing and fails nothing."""
    stated = result.get("tokens")
    found = usage.current()
    if not isinstance(stated, list) or not stated or found is None:
        return
    try:
        file_id = _file_of(ctx.conn, ctx.type, item_id) or None
        for entry in stated:
            if not isinstance(entry, dict):
                continue
            prompt = _measure(entry.get("prompt_tokens")) or 0
            completion = _measure(entry.get("completion_tokens")) or 0
            if prompt or completion:
                found.add_for_file(
                    file_id, str(entry.get("model") or ""),
                    str(entry.get("service") or ""), prompt, completion,
                    _measure(entry.get("calls")) or 1,
                    estimated=entry.get("estimated") is True)
    except Exception as exc:                                  # noqa: BLE001
        _log.debug("tokens of item %s not charged: %s", item_id, exc)


def _stated_attributes(nt, stated, item_id: int,
                       pipeline: dict | None = None,
                       ) -> dict[str, list[str]] | None:
    """What a plugin says about a file, namespaced and checked, or None.

    Two refusals, and they are the same two the rest of this module makes about
    items and types. A step that did not DECLARE that it states facts may not
    state them — `work.attribute_steps` decides whose word beats whose from the
    node type, before the step has run, so an undeclared writer would produce
    rows that are read by nothing and invalidated by nothing. And a key must be
    a field this plugin declared: the host prefixes the namespace, exactly as
    it does for a kind and a content type, so a plugin cannot write into
    `doc_type` and thereby into the search ladder.
    """
    if stated is None:
        return None
    if not isinstance(stated, dict):
        raise PluginProtocolError(f"{nt.kind}: `attributes` is not an object")
    if not nt.writes_attributes:
        raise PluginProtocolError(
            f"{nt.kind}: stated attributes and does not declare that it does —"
            f" which step's word beats which is read off the node type before"
            f" anything runs, so these rows would be written and never read")
    plugin_id = plugin_of(nt.kind)
    out: dict[str, list[str]] = {}
    for key, value in stated.items():
        bare = str(key).strip()
        if not bare or "/" in bare:
            raise PluginProtocolError(
                f"{nt.kind}: attribute key {key!r} — a plugin states its OWN"
                f" facts under a bare name, and the host prefixes the namespace")
        field_id = f"{plugin_id}/{bare}"
        if field_id not in fields.catalog(pipeline):
            raise PluginProtocolError(
                f"{nt.kind}: item {item_id} states {field_id!r}, which this"
                f" manifest does not declare as a field — a fact nothing"
                f" declared has no name, no type and nowhere to be shown")
        out[field_id] = ([str(v) for v in value] if isinstance(value, (list, tuple))
                         else [] if value is None else [str(value)])
    return out


def version_of(conn, file_id: int) -> int:
    """Which generation of a file is current — the HOST's fact.

    A plugin may say anything it likes about `file_version` and is not believed:
    the generation an item belongs to is decided by whose bytes were read, and
    only the host knows that. Trusting the plugin's number would put a freshly
    derived item in the generation the retention sweep is about to delete
    (`mpa_corpus.retention`), and the item would vanish an hour after it was
    made, with nothing anywhere reporting an error."""
    row = conn.execute("SELECT content_version FROM files WHERE id = ?",
                       (file_id,)).fetchone()
    return int(row["content_version"]) if row else 1


def _file_of(conn, nt, item_id: int) -> int:
    if nt.input_type == content.FILE:
        return int(item_id)
    row = conn.execute("SELECT file_id FROM items WHERE id = ?",
                       (item_id,)).fetchone()
    return int(row["file_id"]) if row else 0


def _position_of(conn, nt, item_id: int) -> int:
    """Where this item sits among its siblings — the HOST's number for it.

    Promise 2 of `items.make`: the ordinal is a position, 0..n-1, assigned when
    the item was made, and a producer's own numbers are only ever a sort key
    for that. A step that READS an existing item is not making it and has no
    say in where it sits.

    It had one anyway: the projection took `result["ordinal"]`, which the
    contract never asks a reader for and which no plugin sends, so every
    reading published by a plugin landed at position 0. Live proof on the first
    Postgres deployment (2026-08-25): the 64 pages `pdf:transcribe` had read
    all sat at ordinal 0 in `item_text`, while the pages nobody had read yet
    kept the positions the divider gave them. That is the order
    `rebuild_file_text` assembles a file in, the tie-break every search order
    falls back on, and how `shared` decides which hit OPENS a document."""
    if nt.input_type == content.FILE:
        return 0        # a file has no position among siblings
    row = conn.execute("SELECT ordinal FROM items WHERE id = ?",
                       (item_id,)).fetchone()
    return int(row["ordinal"] or 0) if row else 0


def _note(kind: str) -> Callable[[dict], None]:
    """Where a slice's notes about itself go on this side.

    The log, and only the log. They are not a state to be written down: a note
    is true for a second and is about a call that is still open, so a row
    carrying one would be a row that is wrong for as long as it exists — the
    same reason a connected agent is not a row (`services/corpus/channel.py`).
    What they are FOR is the operator looking at a step that has been running
    for twenty minutes, who now gets a line a minute saying which page it is on
    instead of choosing between "it is working" and "it has hung".
    """
    def note(what: dict) -> None:
        done, total = what.get("done"), what.get("total")
        where = f" {done}/{total}" if total else ""
        _log.info("%s: %s%s", kind, what.get("note") or "working", where)
    return note


def run(ctx, item_ids: list[int]) -> dict[int, str]:
    """One slice of a plugin step.

    A transport failure raises `PluginUnreachable`, which the scheduler treats
    as its own condition rather than charging the items an attempt — nothing is
    wrong with the items, and charging them would eventually mark perfectly
    good pages as permanently failed because a service was restarting.

    `timeout_s` on the node is how long the plugin may be SILENT, not how long
    the slice may take: a plugin says what it is doing while it does it and
    every note resets the wait. A step that takes an hour on a large scan and
    four minutes on a small one needs no number here at all — which is just as
    well, because the person setting one would be guessing at the size of a
    report they have not seen.

    One exception to "nothing is wrong with the items": a process that ends
    under a slice (`SliceCut.died`). Its unfinished items are suspects, a
    suspect goes to the plugin in a request of its own, and one under which
    the process ends twice while it is alone is settled as an error
    (`_SliceGuard.died`). Without that, a file that reliably kills the plugin
    came back in every slice, for ever, and the step never finished. A slice
    that talks but does not move for `MPA_PLUGIN_STALL` is cut too, and laid
    at the items it was computing (`_laid_at`).
    """
    transport = runtime.plugins()
    plugin_id = plugin_of(ctx.kind)
    if transport is None or not transport.available(plugin_id):
        raise PluginUnreachable(
            f"plugin {plugin_id!r} is not reachable from this deployment")

    timeout = ctx.params.get("timeout_s")
    out: dict[int, str] = {}
    guard = _guard(ctx)
    # The whole slice in ONE request, with the step's width beside it for the
    # plugin to run its items at (`parallel`). It used to be one request per
    # item whenever the width was above one, and a plugin builds its `Step`
    # per request: every page of a report fetched the whole report again, and
    # sixteen pages at a time were sixteen copies of it in the plugin's memory.
    # In one request the plugin fetches a file once and lets it go after its
    # last page (`mpa_plugin_sdk.Step.fetch`).
    workers = workers_for(ctx.kind)
    # A suspect is asked about alone, after the rest: if the process ends
    # under it, there is no doubt left about which item it was.
    suspects = guard.suspects(list(item_ids))
    crowd = [i for i in item_ids if i not in suspects]
    requests = ([crowd] if crowd else []) + [[i] for i in item_ids if i in suspects]

    def prepare():
        for group in requests:
            request = build_request(ctx.conn, ctx, group)
            request["parallel"] = workers
            # Each item's result the moment it is done, so a slice given up
            # on loses only the items not yet done (`contract.SliceCut`).
            request["stream_results"] = True
            yield group, request

    def invoke(source):
        return transport.invoke(plugin_id, "/run", source[1],
                                timeout=int(timeout) if timeout else None,
                                on_progress=_note(ctx.kind))

    with closing(compute(prepare(), invoke, 1)) as responses:
        for response in responses:
            if response.error:
                # What the plugin finished before it was given up on is
                # written; the rest of the slice goes back uncharged.
                delivered = _by_item(getattr(response.error, "results", None)
                                     or [])
                if delivered:
                    _apply(ctx, guard, delivered, out, response.source[0])
                    ctx.conn.commit()
                failed = _laid_at(guard, response.source[0], delivered,
                                  response.error)
                raise PluginUnreachable(
                    f"plugin {plugin_id!r}: {response.error}",
                    settled=len(out) + len(failed)) from response.error
            _apply(ctx, guard,
                   _by_item(response.value.get("results") or []), out,
                   response.source[0], missing=True)
            ctx.conn.commit()
    return out


def _laid_at(guard, item_ids, delivered: dict, error) -> list[int]:
    """The items a cut slice is laid at, and of those the ones now settled
    as an error (`_SliceGuard.died`).

    A process that died: every item not delivered. A slice that stalled
    (`SliceCut.stalled`): only the undelivered items it was computing when it
    was cut — one that was waiting behind them is not at fault and goes back
    uncharged, like everything after a silence."""
    alone = len(item_ids) == 1
    open_ = [i for i in item_ids if int(i) not in delivered]
    if getattr(error, "died", False):
        return guard.died(open_, error, alone=alone)
    if getattr(error, "stalled", False):
        busy = set(getattr(error, "computing", ()) or ())
        blamed = [i for i in open_ if int(i) in busy]
        if blamed:
            return guard.died(blamed, error, alone=alone,
                              cause="the slice stalled")
    return []


def _by_item(results: list) -> dict[int, dict]:
    return {int(r["item_id"]): r for r in results
            if isinstance(r, dict) and "item_id" in r}


def _apply(ctx, guard, results: dict[int, dict], out: dict[int, str],
           item_ids, missing: bool = False) -> None:
    """Write the results of `item_ids` into `out`; with `missing`, an item
    the plugin returned nothing for is noted against."""
    for item_id in item_ids:
        result = results.get(int(item_id))
        if result is None:
            if missing:
                guard.note(item_id, PluginProtocolError(
                    f"{ctx.kind}: the plugin returned no result for this item"))
            continue
        # Spent whether or not the line is written below.
        _charge_tokens(ctx, item_id, result)
        try:
            out[item_id] = apply_result(ctx.conn, ctx, item_id, result)
            guard.ok(item_id)
        except PluginProtocolError as exc:
            ctx.conn.rollback()
            _log.warning("item %s at step %s: %s", item_id, ctx.key[:8], exc)
            guard.charge(item_id, exc)


def _guard(ctx):
    from mpa_corpus.runner import _SliceGuard
    return _SliceGuard(ctx)
