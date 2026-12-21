"""Route: /api/content/{file_id} — the one way to a byte.

Everything that needs a file's content comes here: the browser, a plugin doing
analysis, a plugin delegating to another plugin. The host streams it from
whichever storage provider holds it, which is what makes this the single place
where access to the confidential corpus is decided, logged and cached — and why
a plugin is never handed bytes in a run payload.

Two askers, one endpoint. A plugin presents the shared secret the deployment
gave it, and the host knows WHICH plugin is asking — the thing that lets a hop
no `requires` entry allows be refused, once stage 3's delegation exists. A
browser presents nothing and is answered: signing in buys a person their own
chats, not the right to read the corpus, and a reader who has not signed in is
still a reader. What may be served is still decided here — the generation, the
rendition, the range — which is what makes this the single place, whoever asks.

Ranged reads are part of the contract, not an optimisation: a page-level
executor must be able to ask for its own slice of a 1.5 GB report rather than
pulling the whole thing. The built-in provider streams and skips rather than
reading the file into memory to cut a piece off it.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
import urllib.parse

import anyio
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from backend.data import connect, get_blobs
from backend.i18n import normalize, t
from backend.services.corpus import content as content_service
from backend.services.corpus import plugins as plugin_host
from backend.services.corpus.channel import ChannelError

router = APIRouter()
_log = logging.getLogger(__name__)

_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
#: A rendition kind is a bare word a plugin chooses. Constrained because
#: it becomes part of a storage key: a kind with a slash in it would put
#: bytes wherever the plugin liked inside the store.
_KIND = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
CHUNK = 1 << 20
#: How many chunk reads of served files may wait on their store at once
#: (`MPA_CONTENT_TRANSFERS`). A pool of their own: a transfer read from a
#: store or a directory agent waits on bytes, not on the CPU or the database,
#: and in Starlette's one pool of 40 it was what every slice of the fleet
#: queued for while the plugins sat at 3 millicores (2026-12-18).
TRANSFERS = int(os.environ.get("MPA_CONTENT_TRANSFERS") or 256)
_transfers: anyio.CapacityLimiter | None = None
_END = object()

#: Media types a browser RUNS when it is pointed straight at them: a document
#: with scripts in it, on this origin, with the reader's session. Not a list of
#: formats the host knows — what it does with one is nothing but this header.
#: Every other byte is inert by itself (a PDF, a PNG, a workbook), and an
#: upload of any of these is not unusual: an SVG is a drawing, and since
#: 2026-10-12 one a signed-in person can put into the chat.
_ACTIVE_MEDIA = frozenset({
    "image/svg+xml", "text/html", "application/xhtml+xml",
    "text/xml", "application/xml",
})
#: What such a document may do when opened directly: draw itself, with its own
#: inline styles and inline images, and nothing else — no script, no request,
#: no form, and an opaque origin (`sandbox`), so even a script the policy
#: missed holds no session. An `<img>` of the same URL is unaffected, which is
#: how every viewer shows one.
_ACTIVE_POLICY = ("default-src 'none'; img-src data:; style-src 'unsafe-inline';"
                  " font-src data:; sandbox")


def _disposition(name: str, attachment: bool = False) -> str:
    """`Content-Disposition` for a name that is very likely German.

    HTTP header values are latin-1, and every second report here is called
    something like `Reibrührschweißen`. A raw UTF-8 name in the header does not
    merely look wrong — the response cannot be encoded at all, and the request
    dies with a UnicodeDecodeError somewhere in the server. RFC 5987 is the
    spelling that carries it: an ASCII-safe fallback for anything old, and the
    real name percent-encoded beside it."""
    safe = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\' else "_"
                   for ch in name) or "download"
    quoted = urllib.parse.quote(name, safe="")
    kind = "attachment" if attachment else "inline"
    return f"{kind}; filename=\"{safe}\"; filename*=UTF-8''{quoted}"


def _refusal(exc, lang: str) -> tuple[int, str]:
    """A `ContentError` as HTTP. 409 for a stale generation and not 404: the
    file is there, and what is gone is the bytes that were asked for by name —
    which is what makes a pinned request fail loudly instead of quietly being
    answered with something else."""
    if exc.code == "unknown":
        return 404, t("err.file.unknown", lang)
    if exc.code == "not_stored":
        return 404, t("err.content.not_stored", lang)
    return 409, t("err.content.version", lang, **exc.detail)


def _slice(stream, start: int, length: int | None):
    """Yield `length` bytes from `start` without holding the file in memory.

    The source is closed when the range is done or the response is abandoned,
    not whenever it is collected: behind it may be an agent sending the rest of
    the file down a socket that every other answer of that agent shares."""
    skipped = 0
    sent = 0
    try:
        for chunk in stream:
            if skipped + len(chunk) <= start:
                skipped += len(chunk)
                continue
            piece = chunk[max(0, start - skipped):]
            skipped += len(chunk)
            if length is not None and sent + len(piece) > length:
                piece = piece[:length - sent]
            if piece:
                yield piece
                sent += len(piece)
            if length is not None and sent >= length:
                return
    finally:
        close = getattr(stream, "close", None)
        if callable(close):
            close()


def _transfer_limiter() -> anyio.CapacityLimiter:
    global _transfers
    if _transfers is None:
        _transfers = anyio.CapacityLimiter(TRANSFERS)
    return _transfers


def _next(body):
    return next(body, _END)


async def _transferred(body):
    """A served body, read chunk by chunk on the transfer pool.

    Starlette reads a plain iterator in its default pool, one hop per chunk,
    beside every synchronous route of the API: a thousand plugin fetches and
    a person opening a project page queued for the same forty threads. And a
    body is closed here when the response is abandoned, not whenever it is
    collected (`_slice`)."""
    limiter = _transfer_limiter()
    chunks = iter(body)
    try:
        while True:
            chunk = await anyio.to_thread.run_sync(_next, chunks,
                                                   limiter=limiter)
            if chunk is _END:
                return
            yield chunk
    finally:
        close = getattr(body, "close", None) or getattr(chunks, "close", None)
        if callable(close):
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(close, limiter=limiter)


#: How much of an uploaded rendition is held in memory before it goes to disk.
_SPOOL_IN_MEMORY = 64 * 1024 * 1024


@router.put("/api/content/{file_id}/rendition/{kind}")
async def api_put_rendition(file_id: int, kind: str, request: Request,
                            lang: str | None = None,
                            x_plugin_secret: str | None = Header(None)) -> dict:
    """A plugin hands the host a derived form of a whole file, and gets a key.

    The door OUT, and the only one. Bytes never travel in a run payload — in
    either direction — so a plugin that has made a searchable variant of a scan
    or a PDF preview of a spreadsheet needs somewhere to put it, and "somewhere"
    has to be the host: it is the host's blob store, the host's retention sweep
    and the host's decision what a confidential corpus may contain.

    Deliberately NOT the recording of the rendition. This stores bytes and
    answers with the key; the step's own result names that key, and the rendition
    is written when the result is applied — step-keyed, in the same transaction
    as everything else the step said. A plugin whose step then fails leaves an
    orphan blob and no row, which the sweep collects; the reverse, a row
    pointing at bytes that were never accepted, would be a reader's 404.

    Only a plugin may call it. A signed-in user has no business writing into
    the corpus through a door meant for derivation.
    """
    lang = normalize(lang)
    asker = plugin_host.plugin_for_secret(x_plugin_secret)
    if asker is None:
        raise HTTPException(403, t("err.content.plugin_only", lang))
    if not _KIND.match(kind):
        raise HTTPException(400, t("err.content.rendition_kind", lang))

    conn = connect()
    try:
        found = content_service.resolve(conn, file_id, None)
    except content_service.ContentError as exc:
        raise HTTPException(*_refusal(exc, lang)) from None
    finally:
        conn.close()

    # Spooled, not read whole: a searchable copy of a 2 GB scan is a 2 GB
    # body, and the store takes it as a stream (`BlobStore.put_file`).
    with tempfile.SpooledTemporaryFile(max_size=_SPOOL_IN_MEMORY) as body:
        size = 0
        async for block in request.stream():
            body.write(block)
            size += len(block)
        if not size:
            raise HTTPException(400, t("err.import.empty_body", lang))
        body.seek(0)
        # Keyed by the ASKER and the kind, so two plugins deriving the same
        # thing from the same file do not overwrite each other, and so a key
        # can be read back to who made it.
        key = f"_rendition/{asker}/{kind}/{file_id}.{found.version}"
        await run_in_threadpool(get_blobs().put_file, key, body)
    return {"blob_ref": key, "bytes": size,
            "media_type": request.headers.get("content-type")
            or "application/octet-stream"}


def _content_headers(found, rendition: str, download: bool) -> dict:
    """The response headers of one served file, before any range."""
    # `download=1` is the same bytes with a different intention: `attachment`
    # is what makes the browser save rather than render, and it belongs on the
    # request because it is the CALLER who knows which of the two it wants —
    # the same PDF is a viewer's document and a person's download.
    headers = {"Accept-Ranges": "bytes",
               "Content-Disposition": _disposition(found.name, download),
               # The recorded type is the answer; a browser that guessed
               # another one from the bytes would undo the policy below.
               "X-Content-Type-Options": "nosniff"}
    if (found.media or "").split(";")[0].strip().lower() in _ACTIVE_MEDIA:
        headers["Content-Security-Policy"] = _ACTIVE_POLICY
    # Names the bytes, not the address: a plugin keeps a large file on disk
    # across slices (`Step.fetch_path`) and must not hand out the bytes of an
    # earlier installation that numbered its files the same way.
    named = "\x00".join(str(v) for v in (found.ref, found.size, found.version,
                                          found.revision, found.rendition))
    headers["ETag"] = '"' + hashlib.blake2b(named.encode(),
                                            digest_size=12).hexdigest() + '"'
    if rendition:
        # WHICH form these bytes are, and the answer is honest when it is not
        # the one asked for. A viewer that believes it has the searchable copy
        # of a scan offers a search that finds nothing, and the person reads
        # that as an empty corpus rather than as one unread file.
        headers["X-Content-Rendition"] = found.rendition or "original"
    return headers


def _apply_range(range_header: str | None, size, headers: dict,
                 lang: str) -> tuple[int, int | None, int]:
    """(start, length, status) of the asked range; sets the length headers."""
    start, length, status = 0, None, 200
    match = _RANGE.match(range_header or "")
    if match and size:
        first, last = match.group(1), match.group(2)
        start = int(first) if first else 0
        end = int(last) if last else size - 1
        if start >= size or end < start:
            raise HTTPException(416, t("err.content.range", lang))
        end = min(end, size - 1)
        length = end - start + 1
        status = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        headers["Content-Length"] = str(length)
    elif size:
        headers["Content-Length"] = str(size)
    return start, length, status


@router.get("/api/content/{file_id}")
async def api_content(file_id: int, request: Request,
                      version: int | None = None, download: int = 0,
                      rendition: str = "", make: int = 0,
                      lang: str | None = None,
                      range: str | None = Header(None)):     # noqa: A002
    """Asynchronous, and every blocking piece on a thread: the lookup and
    the opening of the store in the API's pool (`MPA_API_THREADS`), the
    transfer in the transfer pool (`_transferred`). As a sync route with a
    plain body, every chunk of every transfer hopped through the API's one
    pool of 40 beside every other route, and at 99 slices that pool was the
    ceiling of the whole installation (2026-12-18)."""
    lang = normalize(lang)
    if rendition and not _KIND.match(rendition):
        raise HTTPException(400, t("err.content.rendition_kind", lang))
    return await run_in_threadpool(_serve, file_id, request, version,
                                   download, rendition, make, lang, range)


def _serve(file_id: int, request: Request, version: int | None,
           download: int, rendition: str, make: int, lang: str,
           range_header: str | None) -> Response:
    from backend.api.deps import readable_or_404

    conn = connect()
    try:
        # What may be served, and by whom, is decided in ONE place
        # (services/corpus/content.py). This is the only door to a byte —
        # browser, first-party plugin and third party all pass here — because
        # two copies of "is this the generation you asked for" is the pair that
        # drifts until one says yes where the other says no.
        # A file put into a chat is its person's (`uploads.readable`).
        readable_or_404(conn, file_id, request, lang)
        found = content_service.resolve(conn, file_id, version, rendition)
    except content_service.ContentError as exc:
        raise HTTPException(*_refusal(exc, lang)) from None
    finally:
        conn.close()
    if make and rendition and not found.rendition:
        made = _made_now(found, rendition, bool(download), lang)
        if made is not None:
            return made
    provider, ref, media = found.provider, found.ref, found.media
    headers = _content_headers(found, rendition, bool(download))
    start, length, status = _apply_range(range_header, found.size, headers,
                                         lang)

    # A range is asked of the store AS a range where it can take one: read
    # past from byte 0, every page turn of a large report moved the whole
    # object, and a viewer asking for dozens of ranges at once took the store
    # down with it (2026-09-26). A provider that cannot seek still gets the
    # old way, which is correct, only expensive.
    ranged = getattr(provider, "stream_range", None)
    try:
        body = ranged(ref, start, length, CHUNK) \
            if length is not None and callable(ranged) else None
        if body is None:
            body = _slice(provider.stream(ref, CHUNK), start, length)
    except ChannelError as exc:
        # The holder of the file is a directory agent that is not connected
        # right now. The file is still in the corpus — not reachable is not
        # gone — so this is a 503 the reader can retry, not a 500 and not a
        # 404. Only a refusal raised before the first byte lands here; one
        # that breaks a stream mid-way ends the stream.
        _log.info("file %s: holder not reachable — %s", file_id, exc)
        raise HTTPException(
            503, t("err.content.holder_unreachable", lang),
            headers={"Retry-After": "30"}) from None
    return StreamingResponse(_transferred(body), status_code=status,
                             headers=headers,
                             media_type=media or "application/octet-stream")


def _made_now(found, kind: str, download: bool, lang: str) -> Response | None:
    """A rendition no step has made yet, made now for a viewer (ui_sdk 2.4).

    By the plugin that claims the file and says it makes this form of it
    (`presentation.renditions`, `contract.maker_of`) — a Word 97–2003 file the
    browser cannot draw, converted for the reader instead of waiting for the
    analysis to reach it. None where nobody makes it, or the plugin says it
    cannot here: then the file is served, and `X-Content-Rendition` says so.

    Nothing is recorded. A rendition is recorded by the step that says it
    makes it, in its run; what the plugin made stays in its memory
    (`Step.derived`), where that step finds it instead of converting again."""
    from pathlib import PurePosixPath

    from mpa_corpus import plugins as contract

    maker = contract.maker_of(kind, found.media, PurePosixPath(found.name).suffix)
    if maker is None:
        return None
    plugin_id, entry = maker
    item = {"id": found.file_id, "type": "mpa/file", "file_id": found.file_id,
            "file_version": found.version, "locator": {},
            # The address a step of this file is given, so what this makes is
            # what that step finds in the plugin's memory.
            "content_url": f"/api/content/{found.file_id}?version={found.version}"}
    try:
        _, body = plugin_host.transport().invoke_bytes(
            plugin_id, "/rendition", {"kind": kind, "item": item},
            timeout=plugin_host.INVOKE_TIMEOUT)
    except Exception as exc:      # noqa: BLE001
        status = getattr(exc, "status", None)
        if status == 404:
            return None
        if status == 422:
            raise HTTPException(422, t("err.content.not_made", lang)) from None
        _log.warning("plugin %s: rendition %s of file %s not made — %s",
                     plugin_id, kind, found.file_id, exc)
        raise HTTPException(
            503, t("err.plugin.unreachable", lang, plugin=plugin_id)) from None
    return Response(content=body, media_type=entry["media_type"], headers={
        "Content-Disposition": _disposition(found.name, download),
        "X-Content-Type-Options": "nosniff",
        "X-Content-Rendition": kind,
        "Cache-Control": "private, no-store",
    })
