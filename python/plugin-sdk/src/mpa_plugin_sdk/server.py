"""Serving a plugin: the two endpoints, and the door check on both.

`dispatch` is the framework-free core — a request dict in, a response dict out
— so a plugin can be mounted in whatever a third party already runs.
`asgi_app` is the convenience for the common case, and it takes ANY NUMBER of
plugins: one service, several plugins, each under its own path. That is what
lets a third party ship five plugins in one deployment. Our own plugins each
ship as their own service, which is a deployment choice and not a limit here.

The secret is checked on every call. It is the same secret the host presents,
and checking it is the plugin's half of the bargain: without it, anything that
can reach the address can make the plugin fetch corpus content with the
plugin's own credential.
"""
# No `from __future__ import annotations` here, deliberately. FastAPI resolves
# a route's annotations against the MODULE globals, and the framework is
# imported inside `asgi_app` so the SDK's core stays framework-free. With
# postponed annotations `request: Request` would be a string FastAPI cannot
# resolve, and it would quietly treat the request as a query parameter — which
# it does, with a 422 and a message about a missing field called "request".
import asyncio
import hmac
import json
import os
import threading
from typing import Callable

from mpa_plugin_sdk import ui_assets
from mpa_plugin_sdk.plugin import HostUnreachable, Plugin

#: What `POST /run` answers with: one JSON object per line, the last of which
#: is the answer.
#:
#: **Why a slice reports itself.** The host used to give a whole slice one
#: timeout — sixty-four pages of OCR in five minutes or the call was taken as
#: "plugin unreachable", the slice thrown away and the step backed off. That
#: number cannot be right: it is a budget for work whose size the host does not
#: know, set by an operator who does not know it either, and the only safe
#: value for it is one so large that a genuinely hung plugin holds a scheduler
#: slot for the whole of it.
#:
#: So the host stopped budgeting the work and started budgeting the SILENCE.
#: The plugin says what it is doing while it does it — see `Step.progress` —
#: and every line resets the host's patience. A slice may then take an hour if
#: the work takes an hour, and a plugin that has genuinely stopped is noticed
#: in a couple of minutes rather than held for the length of the largest job
#: anybody might one day submit.
#:
#: **Why a result travels on its own line.** A host that asks for it
#: (`stream_results` in the request) gets each item's result line the moment
#: the item is done, `{"result": …}`, and the answer then holds only the rest.
#: Giving up on a slice then costs only the items not yet done: one deck that
#: kept the plugin silent past the budget used to take thirty-one finished
#: results down with it, and bring them back in the next slice for ever.
#:
#: A plugin that streams nothing is not broken by this: the host reads a plain
#: `application/json` answer exactly as it always did, with the whole call
#: under the same budget. That is the contract for a third party who mounts
#: `dispatch` in their own framework, and it stays the fallback here.
NDJSON = "application/x-ndjson"

#: Where the host serves content back to plugins, and what this plugin
#: presents when it asks. Both come from the deployment: a plugin composes no
#: URL of its own and invents no credential.
HOST = os.environ.get("MPA_HOST", "")
SECRET = os.environ.get("MPA_PLUGIN_SECRET", "")


class Unauthorized(PermissionError):
    """The caller did not present the shared secret."""


def check_secret(presented: str | None, expected: str | None = None) -> None:
    """Constant-time comparison, and a refusal when one is configured.

    No secret configured means no check — a local development run should not
    need one. A secret configured and not presented is refused: an address that
    can be reached by anything can make this plugin fetch corpus content with
    its own credential."""
    expected = SECRET if expected is None else expected
    if not expected:
        return
    if not presented or not hmac.compare_digest(presented, expected):
        raise Unauthorized("missing or wrong plugin secret")


def dispatch(plugins: list[Plugin], plugin_id: str, path: str,
             payload: dict | None = None, host: str = "",
             secret: str = "",
             report: Callable[[dict], None] | None = None,
             deliver: Callable[[dict], None] | None = None) -> dict:
    """One call, without a web framework anywhere in sight.

    A request dict in, a response dict out, so a plugin can be mounted in
    whatever a third party already runs — their own FastAPI, a Flask route, a
    queue consumer. `asgi_app` below is one caller of this, not the only shape
    a plugin may be served in."""
    plugin = next((p for p in plugins if p.id == plugin_id), None)
    if plugin is None:
        raise LookupError(f"no plugin {plugin_id!r} in this service")
    if path in ("", "/"):
        return plugin.manifest()
    if path.strip("/") == "run":
        return plugin.run(payload or {}, host=host, secret=secret,
                          report=report, deliver=deliver)
    if path.strip("/") == "ready":
        return plugin.ready()
    if path.strip("/") == "media":
        # Answers with bytes, not JSON — see `Plugin.render`. Returned as the
        # `Media` object so a caller that is not the HTTP server below keeps
        # the media type without a second channel.
        return plugin.render(payload or {}, host=host, secret=secret)
    if path.strip("/") == "rendition":
        return plugin.make_rendition(payload or {}, host=host, secret=secret)
    raise LookupError(f"{plugin_id}: no endpoint {path!r}")


def asgi_app(*plugins: Plugin, host: str | None = None,
             secret: str | None = None):
    """A FastAPI app serving these plugins.

    A single plugin is served at the root (`GET /`, `POST /run`) — the shape
    the host expects from one address. Several are ALSO mounted under
    `/<id>/`, so one service can carry more than one and the deployment points
    a separate address at each."""
    from fastapi import FastAPI, Header, HTTPException, Request
    from fastapi.responses import StreamingResponse
    from starlette.concurrency import run_in_threadpool

    known = list(plugins)
    if not known:
        raise ValueError("asgi_app needs at least one plugin")
    host = HOST if host is None else host
    secret = SECRET if secret is None else secret

    app = FastAPI(title=" + ".join(p.id for p in known),
                  docs_url=None, openapi_url=None)

    def _guard(presented: str | None) -> None:
        try:
            check_secret(presented, secret)
        except Unauthorized as exc:
            raise HTTPException(401, str(exc)) from exc

    def _slice(plugin_id: str, body: dict):
        """`POST /run`, answered as it is worked on — see NDJSON above.

        The work still happens in the THREADPOOL and for the reason it always
        did: a slice is minutes of CPU, and a coroutine that computes for
        minutes makes the whole process deaf. What is new is that this
        coroutine stays awake beside it and forwards the notes the slice makes,
        which is the only way a note can leave a thread that is busy.

        The status line goes out before the first note, so nothing after this
        point can be an HTTP error any more: the two that used to be — the host
        being away (503) and an unknown kind (404) — are a last line saying so.
        The kind is checked BEFORE the stream opens, because that one is
        knowable without doing any work; the other is not, and reads the same
        to the host either way (any failure of a slice is `PluginUnreachable`).
        """
        plugin = next((p for p in known if p.id == plugin_id), None)
        if plugin is None:
            raise HTTPException(404, f"no plugin {plugin_id!r} in this service")
        kind = str(body.get("kind") or "")
        if not plugin.handles(kind):
            raise HTTPException(404, f"{plugin.id}: no handler for kind {kind!r}")

        def line(message: dict) -> bytes:
            return (json.dumps(message) + "\n").encode("utf-8")

        async def answering():
            loop = asyncio.get_running_loop()
            notes: asyncio.Queue = asyncio.Queue()

            def report(note: dict) -> None:
                # Called from the worker thread, and from the four the SDK
                # spawns to report a wait. `call_soon_threadsafe` is the whole
                # of the thread safety here, and it is also what orders the
                # notes ahead of the result: the future that carries the work
                # back is resolved through the same queue of callbacks.
                loop.call_soon_threadsafe(notes.put_nowait, {"progress": note})

            def deliver(result: dict) -> None:
                # An item's result, the moment it is done — the same queue,
                # so it is ordered with the notes and ahead of the answer.
                loop.call_soon_threadsafe(notes.put_nowait, {"result": result})

            # Set when this generator ends before the work does — the host
            # hung up — so a wait in the slice stops waiting for an asker who
            # has left, and an item not yet started is not (`Step.gone`).
            gone = threading.Event()
            work = asyncio.ensure_future(run_in_threadpool(
                plugin.run, body, host=host, secret=secret, report=report,
                deliver=deliver if body.get("stream_results") else None,
                gone=gone))
            # If the HOST hangs up mid-slice the generator below is cancelled
            # and nobody is left to read what the slice ends up raising. The
            # thread cannot be taken back — it runs to the end regardless — so
            # the exception is collected here rather than logged by asyncio as
            # "never retrieved", which is a traceback about a slice the host
            # already stopped caring about.
            work.add_done_callback(
                lambda f: None if f.cancelled() else f.exception())
            try:
                while True:
                    pending = asyncio.ensure_future(notes.get())
                    done, _ = await asyncio.wait(
                        {pending, work}, return_when=asyncio.FIRST_COMPLETED)
                    if pending in done:
                        yield line(pending.result())
                        continue
                    pending.cancel()
                    break
            finally:
                if not work.done():
                    gone.set()
            while not notes.empty():
                yield line(notes.get_nowait())
            try:
                yield line(work.result())
            except HostUnreachable as exc:
                yield line({"error": f"503 {exc}"})
            except Exception as exc:      # noqa: BLE001
                # Whatever a handler threw that the slice could not settle
                # against an item. Said in the body rather than left to the
                # server's own log, for the reason every other door here says
                # it: the party that asked is the only one who can act on it.
                yield line({"error": f"500 {type(exc).__name__}: {exc}"})

        return StreamingResponse(answering(), media_type=NDJSON)

    # --- Is this process alive and listening? --------------------------------
    #
    # Declared BEFORE `/{plugin_id}/`, which would otherwise read `healthz` as
    # a plugin id, and it answers what an orchestrator's probe is actually
    # asking: is the process up, is the event loop turning, would a request get
    # a reply. Not what this plugin can DO — that is `/ready`, which may go and
    # look at a mount and is behind the secret because the answer names the
    # deployment.
    #
    # Three properties, and the deployed pdf-plugin needed all three
    # (2026-09-08: 5425 Unhealthy events over three days, every traceback dying
    # in the probe's own read):
    #
    # * **Unauthenticated**, so a kubelet `httpGet` can do it. A probe that
    #   needs `X-Plugin-Secret` cannot be an httpGet, which is why that
    #   deployment ran an `exec` — a fresh CPython interpreter every fifteen
    #   seconds inside the cgroup of the pod it is judging, competing with the
    #   OCR threads whose slowness it then reports. It gives nothing away: a
    #   plugin id and a version are in the image name already.
    # * **`async`**, so it is answered ON the event loop. A `def` route is run
    #   in the anyio threadpool — the same forty slots `POST /run` occupies for
    #   minutes at a time — so under load the probe queues behind the work it
    #   is meant to be watching, and the pod leaves its Service exactly while
    #   it is busiest.
    # * **Empty**, so it cannot be slow for a reason of its own.
    @app.get("/healthz")
    async def healthz() -> dict:
        return {"ok": True, "plugins": [p.id for p in known]}

    @app.get("/{plugin_id}/")
    async def manifest_of(plugin_id: str,
                          x_plugin_secret: str | None = Header(None)) -> dict:
        _guard(x_plugin_secret)
        try:
            return dispatch(known, plugin_id, "/")
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/{plugin_id}/ready")
    def ready_of(plugin_id: str,
                 x_plugin_secret: str | None = Header(None)) -> dict:
        _guard(x_plugin_secret)
        try:
            return dispatch(known, plugin_id, "ready")
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/{plugin_id}/run")
    async def run_of(plugin_id: str, request: Request,
                     x_plugin_secret: str | None = Header(None)):
        _guard(x_plugin_secret)
        return _slice(plugin_id, await request.json())

    def _content_routes(prefix: str, plugin: Plugin) -> None:
        """PUT / GET / HEAD / DELETE for one plugin's bytes.

        HEAD before GET matters: it is how the host notices a file changed
        without downloading the corpus to find out."""
        from fastapi import Response
        from fastapi.responses import StreamingResponse

        @app.put(prefix + "/content/{ref:path}")
        async def put_content(ref: str, request: Request,
                              x_plugin_secret: str | None = Header(None)):
            _guard(x_plugin_secret)
            if plugin.store is None:
                raise HTTPException(404, f"{plugin.id} holds no bytes")
            data = await request.body()
            # Off the loop as well: a store writes to a disk, and on the far
            # side of a `dir` plugin that disk is somebody's network share.
            await run_in_threadpool(plugin.store.write, ref, data)
            return Response(status_code=204)

        @app.get(prefix + "/content/{ref:path}")
        def get_content(ref: str, x_plugin_secret: str | None = Header(None)):
            _guard(x_plugin_secret)
            if plugin.store is None or plugin.store.head(ref) is None:
                raise HTTPException(404, f"no content at {ref!r}")
            return StreamingResponse(plugin.store.read(ref),
                                     media_type="application/octet-stream")

        @app.head(prefix + "/content/{ref:path}")
        def head_content(ref: str, x_plugin_secret: str | None = Header(None)):
            _guard(x_plugin_secret)
            info = plugin.store.head(ref) if plugin.store else None
            if info is None:
                raise HTTPException(404, f"no content at {ref!r}")
            headers = {"Content-Length": str(info.get("size") or 0)}
            if info.get("revision"):
                headers["X-Content-Revision"] = str(info["revision"])
            return Response(status_code=200, headers=headers)

        @app.delete(prefix + "/content/{ref:path}")
        def delete_content(ref: str, x_plugin_secret: str | None = Header(None)):
            _guard(x_plugin_secret)
            if plugin.store is not None:
                plugin.store.delete(ref)
            return Response(status_code=204)

        @app.post(prefix + "/placement")
        async def placement(request: Request,
                            x_plugin_secret: str | None = Header(None)) -> dict:
            _guard(x_plugin_secret)
            body = await request.json()
            return {"priority": plugin.placement_for(
                str(body.get("content_type") or ""), body.get("size"),
                str(body.get("name") or ""))}

    def _media_route(prefix: str, plugin: Plugin) -> None:
        """`POST /media` — a JSON address in, bytes out.

        Deliberately not JSON out with the bytes inside it: a page raster is
        300 kB and base64 would make it 400 kB of string in two processes'
        memory, for a picture. The request stays JSON because what goes IN is
        an address — a locator and a content URL — and never content."""
        from fastapi import Response

        @app.post(prefix + "/media")
        async def media(request: Request,
                        x_plugin_secret: str | None = Header(None)) -> Response:
            _guard(x_plugin_secret)
            body = await request.json()
            try:
                # Threadpool, exactly as at `/run` and for the same reason: a
                # rendering rasterises a page, and seconds of CPU on the event
                # loop are seconds in which `GET /` and `/ready` do not answer.
                # This is the route the READER calls, item by item, so it is
                # the one a person waits on while the probe is failing.
                made = await run_in_threadpool(plugin.render, body,
                                               host=host, secret=secret)
            except HostUnreachable as exc:
                # Before the LookupError arm it subclasses, as at `/run`: the
                # host being away is not "this plugin draws no such thing".
                raise HTTPException(503, str(exc)) from exc
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
            except Exception as exc:      # noqa: BLE001
                # A renderer fails for reasons of its own — a rectangle a
                # rasteriser will not take, a font it cannot load — and those
                # arrive here as whatever library raised them. Unhandled, the
                # server answers "Internal Server Error" and keeps the sentence
                # in THIS process's log, where the only party that asked cannot
                # read it: the host writes the status line against the item and
                # retries it every pass, for ever. So it is said in the body.
                raise HTTPException(500, f"{type(exc).__name__}: {exc}") from exc
            return Response(content=made.data, media_type=made.media_type,
                            headers={"Cache-Control":
                                     f"private, max-age={made.max_age}"})

    def _rendition_route(prefix: str, plugin: Plugin) -> None:
        """`POST /rendition` — a whole file in another form, for a viewer.

        `/media`'s shape, with one more answer: a file that cannot be made into
        the form is 422 (`HelperRefused`), so the host can tell the person that
        THIS file will not convert from a plugin that makes no such thing
        (404) or a helper that is away (503)."""
        from fastapi import Response

        from mpa_plugin_sdk.helpers import HelperRefused

        @app.post(prefix + "/rendition")
        async def rendition(request: Request,
                            x_plugin_secret: str | None = Header(None)) -> Response:
            _guard(x_plugin_secret)
            body = await request.json()
            try:
                # Threadpool, as at `/media`: a conversion is seconds of work.
                made = await run_in_threadpool(plugin.make_rendition, body,
                                               host=host, secret=secret)
            except HostUnreachable as exc:
                raise HTTPException(503, str(exc)) from exc
            except HelperRefused as exc:
                # Before the LookupError arm it subclasses: refused is about
                # the file, not about what this plugin makes.
                raise HTTPException(422, str(exc)) from exc
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
            except Exception as exc:      # noqa: BLE001
                raise HTTPException(500, f"{type(exc).__name__}: {exc}") from exc
            return Response(content=made.data, media_type=made.media_type)

    def _ui_routes(prefix: str, plugin: Plugin) -> None:
        """`/ui.js` and `/ui.css` — the browser module, straight off disk.

        Not guarded by the secret in the way the run routes are: the HOST
        fetches these with its credential and re-serves them under its own
        origin, so this is the same door every other plugin call comes through.
        Read at request time rather than cached here, because the host caches
        them anyway (against the manifest digest) and a plugin restarting with
        a new bundle should not have to be restarted twice."""
        from fastapi import Response

        files = plugin.ui_files
        media = {"module": "text/javascript; charset=utf-8",
                 "styles": "text/css; charset=utf-8"}

        def serve(which: str, presented: str | None) -> Response:
            _guard(presented)
            path = files.get(which)
            if path is None:
                raise HTTPException(404, f"{plugin.id} serves no {which}")
            return Response(content=path.read_bytes(), media_type=media[which])

        if "module" in files:
            @app.get(prefix + "/ui.js")
            def ui_module(x_plugin_secret: str | None = Header(None)) -> Response:
                return serve("module", x_plugin_secret)

        if "styles" in files:
            @app.get(prefix + "/ui.css")
            def ui_styles(x_plugin_secret: str | None = Header(None)) -> Response:
                return serve("styles", x_plugin_secret)

        assets = plugin.ui_assets
        if assets is not None:
            @app.get(prefix + "/ui/{path:path}")
            def ui_asset(path: str,
                         x_plugin_secret: str | None = Header(None)) -> Response:
                """A file beside the module — a worker, a decoder, a font.

                Read off disk per request like the module above, and for the
                same reason: the host caches against the manifest digest, and a
                plugin that restarted with a new bundle should not have to be
                restarted twice."""
                _guard(x_plugin_secret)
                try:
                    found = ui_assets.resolve(assets, path)
                except ui_assets.AssetError as exc:
                    status = 404 if exc.code == "missing" else 403
                    raise HTTPException(
                        status, f"{plugin.id}: {path} — {exc.code}") from None
                return Response(content=found.read_bytes(),
                                media_type=ui_assets.media_type(found.name))

    for holder in known:
        if holder.store is not None or holder.placement_for("", None, "") is not None:
            _content_routes(f"/{holder.id}", holder)
        if holder.ui_files or holder.ui_assets:
            _ui_routes(f"/{holder.id}", holder)

    def _root_routes(only: Plugin) -> None:
        """The one plugin of a single-plugin service, served at the root too:
        the shape the host expects from one address."""
        if only.store is not None:
            _content_routes("", only)
        if only.ui_files or only.ui_assets:
            _ui_routes("", only)

        @app.get("/")
        async def manifest(x_plugin_secret: str | None = Header(None)) -> dict:
            # `async`, like `/healthz`: the manifest is assembled from lists
            # this process is holding already, and a route declared `def` is
            # run in the threadpool `POST /run` fills for minutes. The host
            # asks for this one on every reconcile, and the deployed instance
            # read the resulting queue as "plugin unreachable".
            _guard(x_plugin_secret)
            return only.manifest()

        @app.post("/run")
        async def run(request: Request,
                      x_plugin_secret: str | None = Header(None)):
            # The route every single-plugin deployment actually calls.
            _guard(x_plugin_secret)
            return _slice(only.id, await request.json())

        @app.get("/ready")
        def ready(x_plugin_secret: str | None = Header(None)) -> dict:
            _guard(x_plugin_secret)
            return only.ready()

    if len(known) == 1:
        _root_routes(known[0])

    for holder in known:
        if holder.renders:
            _media_route(f"/{holder.id}", holder)
    if len(known) == 1 and known[0].renders:
        _media_route("", known[0])
    for holder in known:
        if holder.makes:
            _rendition_route(f"/{holder.id}", holder)
    if len(known) == 1 and known[0].makes:
        _rendition_route("", known[0])

    return app
