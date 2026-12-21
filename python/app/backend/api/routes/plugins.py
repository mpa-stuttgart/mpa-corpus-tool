"""Routes: what a plugin contributes to the BROWSER.

Everything a plugin's interface needs travels through this host, and that is
the point rather than a detour:

  * **One origin.** `GET /api/plugins/{id}/ui.js` is fetched by the host from
    the plugin and served from the host's own origin. The browser never talks
    to a plugin, so there is no CORS to configure, no third-party origin in the
    page, no plugin address in a network tab, and — decisively — a third
    party's module is exactly as (un)privileged as a first-party one.
  * **One credential.** The plugin's shared secret stays server-side. The
    browser could not fetch the module directly even if it wanted to.
  * **One cache.** The module is cached here against the manifest's digest, so
    a plugin that is restarting does not take its viewer with it, and a plugin
    that was rebuilt (new digest) invalidates without anybody clearing
    anything.

`GET /api/plugins` is the inventory the loader reads: which plugins have a
module, which `ui_sdk` each speaks, what file types they present and with what
icon. Icons are sanitised at manifest time (`mpa_corpus.svg`), not here —
what is stored is what goes in the page.

Open, like the rest of the read surface: a UI module is code the deployment
already ships, not corpus content, and the tool works without an account.
"""
from __future__ import annotations

import logging
import os


from fastapi import APIRouter, Header, HTTPException, Request, Response

from mpa_corpus import content, plugins as contract, prompt_fit
from mpa_corpus import nodes as node_types
from mpa_corpus import runtime as corpus_runtime

from backend.api.deps import require_admin
from backend.data import connect
from backend.i18n import normalize, t
from backend.services.corpus import content as content_service
from backend.services.corpus import plugins as plugin_host

router = APIRouter()
_log = logging.getLogger("backend.api")

#: What the host has already fetched, keyed by (plugin id, manifest digest,
#: path). Bounded by what a plugin's BUILD contains, not by traffic: its
#: module, maybe a stylesheet, and the files that module brings with it — a
#: worker, a decoder, a font. Entries above `_CACHE_MAX` are fetched every time
#: rather than held, because a plugin shipping a hundred megabytes of assets is
#: not a reason for this process to grow by a hundred megabytes.
_CACHE: dict[tuple[str, str, str], bytes] = {}
#: Per file. Generous — a WASM decoder is a megabyte or two and caching it is
#: exactly the point — and small enough that a plugin cannot fill the host with
#: one asset.
_CACHE_MAX = 8 << 20

#: Media types of what a plugin may serve here. Fixed by the route rather than
#: taken from the plugin's response: a module served as `text/html` would not
#: execute, and one served as something the browser sniffs is a plugin
#: deciding how the host's page treats its bytes.
_MEDIA = {"module": "text/javascript; charset=utf-8",
          "styles": "text/css; charset=utf-8"}


def drop_cache(plugin_id: str | None = None) -> None:
    """Forget what was fetched — for a reload, and for tests."""
    for key in [k for k in _CACHE if plugin_id in (None, k[0])]:
        _CACHE.pop(key, None)


def _live() -> bool:
    """Development: answer a UI request from disk, every time.

    A plugin's browser module is a BUILD PRODUCT, and in development it is
    rebuilt in a watch loop under an unchanged manifest — same digest, same
    ETag. Both the cache above and the browser's revalidation would then keep
    handing back the bundle from before the edit, and the loop this feature
    exists for ("save, refresh, look") would quietly not work at all. The cache
    is for a plugin that RESTARTS, which is a deployment's problem, not a
    watcher's.

    `uv run dev` sets it (`backend/cli.py`); `serve` and the image do not.
    """
    return os.environ.get("MPA_PLUGIN_UI_NOCACHE", "") not in ("", "0", "false", "False")


def _presentation(manifest) -> dict:
    """One plugin as the browser needs it. The module and stylesheet are named
    by their address ON THIS HOST, so nothing in the frontend has to know that
    a plugin has an address of its own."""
    entry: dict = {
        "id": manifest.id,
        "name": dict(manifest.name) or {"de": manifest.id, "en-US": manifest.id},
        "version": manifest.version,
        "file_types": [dict(ft) for ft in manifest.file_types],
        # Namespaced id and the label template, so the browser can name a
        # citation into one of these without asking the plugin's module —
        # which a plugin that contributes no module does not have.
        "content_types": [{"id": f"{manifest.id}/{c.get('id')}",
                           "label": dict(c.get("label") or {})}
                          for c in manifest.content_types if c.get("id")],
    }
    if manifest.media:
        entry["media"] = [dict(m) for m in manifest.media]
    if manifest.ui:
        entry["ui"] = {
            "module": f"/api/plugins/{manifest.id}/ui.js",
            "ui_sdk": manifest.ui["ui_sdk"],
        }
        if manifest.ui.get("styles"):
            entry["ui"]["styles"] = f"/api/plugins/{manifest.id}/ui.css"
    return entry


@router.get("/api/plugins")
def api_plugins() -> dict:
    """The enabled plugins, as far as the interface is concerned.

    Only enabled ones: a plugin the host refused is not a plugin whose module
    should be loaded, and one that has never been reached has no manifest to
    read a module out of. The refusal and its reason are admin state
    (`plugins.reason`), not something to act on in every browser."""
    manifests = contract.enabled()
    return {
        "ui_sdk": contract.UI_SDK,
        "plugins": [_presentation(manifests[pid]) for pid in sorted(manifests)],
    }


@router.get("/api/plugins/status")
def api_plugins_status(request: Request) -> dict:
    """Every plugin the deployment names, and how it actually is — for an admin.

    Three questions, and they used to have one answer between them:

      * **Is it there** — `state`/`reason`, which the host has always known and
        kept to itself in the `plugins` table.
      * **Can it do what it says** — the capability report. A service that is
        up, answers every call and is missing the binary half its nodes need
        was only ever visible as steps failing one item at a time, which reads
        like broken input rather than a broken deployment.
      * **Nobody asked** — a plugin with no report is not a plugin that is
        fine. It stays a third state here, because a restart that has not
        polled yet must not look like a clean bill of health.
    """
    require_admin(request)
    plugin_host.refresh_readiness()
    manifests = contract.enabled()
    rows = plugin_host.cached(connect())
    out = []
    for plugin_id in sorted(set(rows) | set(manifests)):
        row = rows.get(plugin_id) or {}
        report = contract.readiness_of(plugin_id)
        manifest = manifests.get(plugin_id)
        out.append({
            "id": plugin_id,
            "version": row.get("version") or (manifest.version if manifest else ""),
            "state": row.get("state") or ("enabled" if manifest else "unknown"),
            "reason": row.get("reason"),
            "checked_at": row.get("checked_at"),
            "reachable": plugin_host.transport().available(plugin_id),
            # None means "not asked", which is not False.
            "ready": report["ready"] if report else None,
            "capabilities": report["capabilities"] if report else [],
            "asked_at": report["asked_at"] if report else None,
        })
    return {"plugins": out, "degraded": contract.degraded()}


def _bytes_of(plugin_id: str, which: str, path: str) -> bytes:
    """The module, fetched from the plugin that serves it.

    Every plugin has an address — the first-party PDF one included — so there
    is one way this is done and no branch to get wrong. What makes the round
    trip affordable is the cache above: it happens once per plugin per manifest
    digest, not once per page load."""
    return b"".join(plugin_host.transport().get_bytes(plugin_id, path))


def _fetch(plugin_id: str, which: str, lang: str | None,
           if_none_match: str | None) -> Response:
    manifest = contract.enabled().get(plugin_id)
    if manifest is None or not manifest.ui:
        raise HTTPException(404, t("err.plugin.no_ui", normalize(lang),
                                   plugin=plugin_id))
    path = manifest.ui.get(which)
    if not path:
        raise HTTPException(404, t("err.plugin.no_ui", normalize(lang),
                                   plugin=plugin_id))

    live = _live()
    tag = f'"{contract.digest(manifest.raw)}"'
    if if_none_match and if_none_match.strip() == tag and not live:
        return Response(status_code=304, headers={"ETag": tag})

    key = (plugin_id, tag, path)
    body = None if live else _CACHE.get(key)
    if body is None:
        try:
            body = _bytes_of(plugin_id, which, path)
        except Exception as exc:      # noqa: BLE001 -- any transport failure
            # 503 and not 404: the module exists and this host cannot reach it
            # right now. The loader says which plugin's interface is missing,
            # which is the difference between a degraded page and a confusing
            # one.
            _log.warning("plugin %s: %s not fetched — %s", plugin_id, path, exc)
            raise HTTPException(
                503, t("err.plugin.unreachable", normalize(lang),
                       plugin=plugin_id)) from None
        if not live:
            _CACHE[key] = body

    return Response(content=body, media_type=_MEDIA[which],
                    headers={"ETag": tag, "Cache-Control": "no-cache"})


@router.get("/api/plugins/{plugin_id}/ui.js")
def api_plugin_module(plugin_id: str, lang: str | None = None,
                      if_none_match: str | None = Header(None)) -> Response:
    return _fetch(plugin_id, "module", lang, if_none_match)


@router.get("/api/plugins/{plugin_id}/ui.css")
def api_plugin_styles(plugin_id: str, lang: str | None = None,
                      if_none_match: str | None = Header(None)) -> Response:
    return _fetch(plugin_id, "styles", lang, if_none_match)


@router.get("/api/plugins/{plugin_id}/ui/{path:path}")
def api_plugin_ui_asset(plugin_id: str, path: str, lang: str | None = None,
                        if_none_match: str | None = Header(None)) -> Response:
    """A file the browser module brings with it — a worker, a decoder, a font.

    Served NEXT TO the module (`…/ui.js` and `…/ui/worker.js`), which is the
    whole trick: a bundle addressing its own worker relative to
    `import.meta.url` resolves correctly without knowing where it is mounted or
    under which id this deployment registered the plugin. The alternative —
    handing the module a base URL to prefix — is a rule every plugin author has
    to remember and one that fails silently when they do not.

    Cached and tagged exactly like the module, against the manifest digest: the
    assets are part of the same build, and a digest that moved means both are
    stale together.
    """
    lang_n = normalize(lang)
    manifest = contract.enabled().get(plugin_id)
    if manifest is None or not manifest.ui or not manifest.ui.get("assets"):
        raise HTTPException(404, t("err.plugin.no_ui", lang_n, plugin=plugin_id))

    # The kind is decided HERE and not by the plugin's response, for the reason
    # `_MEDIA` above is fixed: these bytes are served from the host's origin,
    # and letting a plugin name their type is letting it decide how the host's
    # page treats them.
    media = contract.ui_asset_media(path)
    if media is None or ".." in path.split("/"):
        raise HTTPException(404, t("err.plugin.no_ui", lang_n, plugin=plugin_id))

    tag = f'"{contract.digest(manifest.raw)}"'
    live = _live()
    if if_none_match and if_none_match.strip() == tag and not live:
        return Response(status_code=304, headers={"ETag": tag})

    remote = "/ui/" + path.lstrip("/")
    key = (plugin_id, tag, remote)
    body = None if live else _CACHE.get(key)
    if body is None:
        try:
            body = b"".join(plugin_host.transport().get_bytes(plugin_id, remote))
        except Exception as exc:      # noqa: BLE001 -- any transport failure
            # A file the plugin does not have is a 404 and not a 503. The
            # difference is what somebody reads in the console when a viewer
            # comes up blank: "this build is missing a file" and "this plugin
            # is down" are two different mornings.
            refused = getattr(exc, "code", None)
            if refused in (403, 404):
                raise HTTPException(
                    404, t("err.plugin.no_ui", lang_n, plugin=plugin_id)) from None
            _log.warning("plugin %s: %s not fetched — %s", plugin_id, remote, exc)
            raise HTTPException(
                503, t("err.plugin.unreachable", lang_n,
                       plugin=plugin_id)) from None
        if not live and len(body) <= _CACHE_MAX:
            _CACHE[key] = body

    return Response(content=body, media_type=media,
                    headers={"ETag": tag, "Cache-Control": "no-cache"})


# --- spending a model ---------------------------------------------------------

#: Cap on what one call may carry. A page at 150 dpi is ~300 KB of PNG and
#: base64 makes it a third bigger; ten of those is already more than any model
#: here reads in one go. Named rather than left open because this is the one
#: place in the contract where bytes travel in a request body, and an open door
#: is one a mistake walks through — a handler looping over a hundred crops into
#: one call would otherwise take the host's memory with it.
MODEL_PAYLOAD_LIMIT = 32 * 1024 * 1024


def _model_step(body: dict, asker: str, lang: str):
    """The node behind a model-door request, or the refusal that ends it.

    Both doors ask the same three questions in the same order, so they ask them
    here: which step is this, does it belong to the caller, and did it declare
    that it spends a model.

    `kind` arrives as the plugin's OWN name for the step, because that is what
    the host dispatched it under (`executors.remote.declared_kind`). The host
    owns the namespace, so the host puts it back on — through the same function
    that put it on when the manifest was enabled, never a second spelling of
    the same rule. A caller that names a fully-qualified foreign kind is not
    helped by this: it keeps the prefix it sent and `owner_of_kind` refuses it.
    """
    declared = str(body.get("kind") or "")
    kind = contract.node_kind_id(asker, declared)
    try:
        nt = node_types.get(kind)
    except KeyError:
        raise HTTPException(404, t("err.plugin.not_yours", lang,
                                   kind=declared)) from None
    # Compares what the DEPLOYMENT decided when it enabled the manifest, not
    # what the caller claims about itself.
    if contract.owner_of_kind(kind) != asker:
        raise HTTPException(403, t("err.plugin.not_yours", lang, kind=declared))
    if not nt.model_param:
        raise HTTPException(400, t("err.plugin.no_model", lang, kind=declared))
    return kind, nt


@router.post("/api/plugins/model/chat")
def api_plugin_chat(body: dict, request: Request, lang: str | None = None,
                    x_plugin_secret: str | None = Header(None),
                    x_mpa_accounted: str | None = Header(None)) -> dict:
    """One model call, spent by a plugin, through the host.

    A plugin runs in its own process and could hold an endpoint of its own.
    Three things stop working if it does, and none of them is a matter of
    taste:

      * The deployment has ONE brake that holds every step spending a model, so
        the GPU can be handed to the chat. It can only hold calls it can see.
      * "No page image leaves the house" is a promise the HOST makes about a
        confidential corpus. A plugin dialling out is exactly what that
        forbids, and a manifest cannot be trusted to keep the promise instead —
        that is what makes it a promise rather than a convention.
      * An endpoint the operator configures once per plugin is an endpoint that
        gets configured wrong once.

    So the door is here, and the plugin is identified the way it is everywhere
    else: by holding the secret this deployment gave it, never by naming itself
    in a header.

    **Declared or refused.** The node has to carry `model_param`. That is the
    same declare-then-do rule as `text`, `attributes` and `renditions`, and
    here it has teeth: the scheduler reads that declaration BEFORE dispatching
    the step, so a step that spends a model without saying so is one the brake
    silently does not apply to. Refusing here is what keeps the declaration
    from being decorative.

    No user is ever behind this: it is not a user-facing door and it does not
    accept a session. A request without a known plugin secret is a 403 and not
    a login prompt.
    """
    lang = normalize(lang)
    del request
    asker = plugin_host.plugin_for_secret(x_plugin_secret)
    if asker is None:
        raise HTTPException(403, t("err.auth.required", lang))

    kind, _nt = _model_step(body, asker, lang)
    _brake_or_503(kind, lang)

    images = [str(i) for i in (body.get("images") or ())]
    if sum(len(i) for i in images) > MODEL_PAYLOAD_LIMIT:
        raise HTTPException(413, t("err.plugin.model_payload", lang))

    # Awake BEFORE the call, not patiently DURING it. Only the OpenAI-compat
    # route retries the orchestrator's 502/503 (`_post_json_geduldig`); the
    # native Ollama route — which is what a default vision model takes — posts
    # once and fails. On a deployment that scales to zero, the first call of a
    # slice would then time out while the pod was still starting, the step
    # would report an error against its ITEM, and the next slice would do the
    # same thing again. That reads as a model that cannot read the page and is
    # a deployment that is not awake yet — the exact confusion `readiness` and
    # `requires` were built to end.
    # A model TAG, should a plugin pass one on verbatim, is spent as the model
    # it points at (`mpa_corpus.model_tags`).
    from mpa_corpus import model_tags
    if model_tags.is_tag(body.get("model")):
        body = {**body, "model": model_tags.resolve(body["model"])}
    _wake_or_503(body.get("model"), lang)

    # `temperature` is honoured when the plugin sent one and left to the host
    # otherwise. It used to be read as `float(... or 0.0)`, which turned both
    # "absent" and "null" into greedy decoding — the setting that makes this
    # model family repeat itself endlessly, on the one door a third party's
    # steps go through. What a plugin declares instead is the SHAPE of the
    # answer it wants; which sampler is safe for that shape on this model is
    # the host's business, and this is the host.
    temperature = body.get("temperature")
    from mpa_corpus import usage as slice_usage

    from backend.data.usage import record

    # A call made for an item says so (`X-Mpa-Accounted: item`): its tokens
    # travel back with the answer (`usage`) and on to the item's result line,
    # which the replica running the slice books for the item's own group,
    # exactly. Any other call is booked here, by the slice of its step found
    # by its step key (`mpa_corpus.usage`), as before.
    by_item = (isinstance(x_mpa_accounted, str)
               and x_mpa_accounted.strip().lower() == "item")
    with slice_usage.attached(slice_usage.for_step(body.get("step_key"))), \
            record.heard(book=not by_item) as calls:
        try:
            answer = _door_chat(body, images, temperature, lang)
        except Exception:
            # No answer will carry them: booked here after all.
            calls.book_now()
            raise
    return {**answer, "usage": calls.usage()}


def _door_chat(body: dict, images: list[str], temperature, lang: str) -> dict:
    """The model door's call and its answer; a refused answer is an answer
    (`ok: false`), a port that answered nothing a 502."""
    # Local, like every other use of this module in this file: the routes have
    # to import on a bare install that has no model transport configured.
    from backend.services import llm
    try:
        # A plugin's step is batch, like every step: behind the live chat in
        # the engine's queue and inside the batch lane of its service — unless
        # a demand is computing this step right now, and then somebody is
        # waiting on it. The call comes back over HTTP and carries no context,
        # so it is known by its `step_key`. A background slice of the same
        # step is held while a demand runs (`scheduler.giving_way`), so what
        # rides along at the better class is at most a call already in flight.
        # The port sets the same class; saying it here as well keeps the
        # door's promise whichever port a deployment wires in.
        from mpa_corpus import demand

        klass = ("demand" if demand.serves_step(body.get("step_key"))
                 else "batch")
        with llm.request_class(klass):
            result = corpus_runtime.chat().chat(
                str(body.get("prompt") or ""), images=images or None,
                model=str(body.get("model") or "") or None,
                num_ctx=int(body.get("num_ctx") or 16384),
                num_predict=int(body.get("num_predict") or 2000),
                temperature=None if temperature is None else float(temperature),
                structured=bool(body.get("structured")))
    except llm.RepeatedAnswer as exc:
        # A refused answer, not a refused request. These three are the host
        # noticing that what came back is not worth storing — a decoder in a
        # repetition loop, a prompt the window silently cut, a form that
        # stopped mid-object — and every one of them is something the PLUGIN's
        # step has to report against its item. So they travel the way the
        # contract already carries a failed call: `ok: false` with a sentence,
        # not a 500 the SDK would render as a stack trace.
        return {"ok": False, "text": "",
                "error": t("err.model.repeated", lang, loop=exc.loop,
                           attempts=exc.attempts)}
    except prompt_fit.PromptTooLong as exc:
        return {"ok": False, "text": "",
                "error": t("err.model.prompt_too_long", lang,
                           needed=exc.needed, budget=exc.budget)}
    except llm.TruncatedAnswer as exc:
        return {"ok": False, "text": "",
                "error": t("err.model.truncated", lang,
                           num_predict=exc.num_predict)}
    # A port that ANSWERED has succeeded. `ports.Chat` reports a failed call by
    # raising, and the deployment's own implementation returns an `LLMResult`,
    # which carries text, model and timing and no `ok` at all — so defaulting
    # the missing field to False marked every successful call a failure. The
    # SDK hands that straight to a handler as `Answer(ok=False)`, and
    # `pdf:transcribe` turns it into `error: null` on every page it reads.
    #
    # False stays reachable for a port that does carry the field and says so.
    if result is None:
        raise HTTPException(502, t("err.plugin.model_failed", lang))
    return {"ok": bool(getattr(result, "ok", True)),
            "text": getattr(result, "text", "") or "",
            "error": getattr(result, "error", None),
            "duration_s": getattr(result, "duration_s", None)}


def _brake_or_503(kind: str, lang: str) -> None:
    """Refuse while the operator's brake is on — for both doors.

    `models_paused` is the one brake that belongs to no pipeline: hold every
    step that spends a model, so the GPU goes to the live chat. The scheduler
    applies it before it DISPATCHES a step (`nt.model_param and models_paused`),
    and for a step that runs for a second that is the whole of it.

    It is not the whole of it for a slice. An operator pulls the brake because
    they want the GPU NOW, and a slice of forty pages dispatched a minute
    earlier goes on spending one call per page until it ends. The chat door
    sees every one of those calls and until now waved them through — the same
    door whose own docstring says the brake "can only hold calls it can see".

    And for traffic that never reaches the model, this is the only place the
    host sees anything at all: `pdf:blocks_vlm` in its `full` engine posts to a
    CPU detector that calls the recogniser itself, so the wake is the host's
    single point of contact with that spending. Refusing it holds the step at
    slice granularity — exactly what the built-in predecessor did, which woke
    once per slice and would not have woken while paused.

    Same shape as a service that will not come up: 503, an environment
    condition that belongs to the STEP and never to the item it was holding.
    A page is not unreadable because an operator wanted the GPU back.
    """
    from backend.data import app_settings

    if app_settings.get_settings().get("models_paused") == "1":
        raise HTTPException(503, t("err.plugin.models_paused", lang,
                                   kind=kind))


def _wake_or_503(model, lang: str) -> None:
    """Wake the service that serves `model`, or answer 503 saying why.

    A refusal (no VRAM) and an exhausted cold-start budget are environment
    problems, not item problems, and 503 is what says so: the plugin gets an
    `Answer(ok=False)` it can propagate as a step failure rather than a page
    it could not read.
    """
    from backend.services import llm

    try:
        llm.ensure_awake(str(model or "") or None, lang)
    except Exception as exc:                                    # noqa: BLE001
        raise HTTPException(503, t("err.plugin.model_asleep", lang,
                                   error=exc)) from exc


@router.post("/api/plugins/model/wake")
def api_plugin_wake(body: dict, request: Request, lang: str | None = None,
                    x_plugin_secret: str | None = Header(None)) -> dict:
    """Wake the service that serves a model, without spending a call.

    The model door covers a plugin that sends its own prompt. It does not
    cover a plugin whose work reaches a model INDIRECTLY: `pdf:blocks_vlm` in
    its `full` engine posts a page to the paddle parser, a plain CPU detector,
    and the parser calls the recogniser itself. No request of the plugin's ever
    touches the model, so there is nothing for the host to be patient with —
    what comes back is the parser relaying the recogniser's failure, one item
    at a time.

    The built-in step that used to do this work woke the service once per slice
    (`wait_service_ready`), and that call left with the step when the layout
    family moved into the plugin. A plugin cannot replace it: which services
    exist, which one serves a model name and how one is started is the
    deployment's knowledge, and a plugin that held it would be a plugin with a
    second address — precisely what the model door exists to prevent. So the
    host does it on request.

    Same rules as the door beside it: the secret identifies the plugin, the
    kind must belong to it, and the node must carry `model_param`. A step that
    may not spend a model may not wake one either — waking is what spending
    costs before it starts, and letting an undeclared step do it would put GPU
    time outside the operator's brake by another route.

    Idempotent and cheap on repetition, so calling it once per slice and once
    per item cost the same (`llm.AWAKE_TTL_S`).
    """
    lang = normalize(lang)
    del request
    asker = plugin_host.plugin_for_secret(x_plugin_secret)
    if asker is None:
        raise HTTPException(403, t("err.auth.required", lang))

    kind, _nt = _model_step(body, asker, lang)
    _brake_or_503(kind, lang)

    _wake_or_503(body.get("model"), lang)
    return {"ok": True}


# --- a rendering of one item --------------------------------------------------

@router.get("/api/items/{item_type:path}/{item_id}/media")
def api_item_media(item_type: str, item_id: int, request: Request,
                   lang: str | None = None) -> Response:
    """A picture of one item — the one door, whoever draws it.

    A page raster and a figure crop are FUNCTIONS of the file's bytes and the
    item's locator, so nothing needs to be stored: the host addresses the item,
    somebody draws it, and the answer is cacheable because the address carries
    the file's generation — bytes that changed address differently.

    WHO draws it is the type's own declaration (`ContentType.visual`), which is
    the same question `visuals.png` answers for an analysis step, answered here
    for a browser. A crop the host cut is re-cut from the report; a plugin's
    picture is asked of the plugin. There used to be a second route for the
    first case, `/api/figure/{id}`, and it was a door named after one type: it
    read `figures JOIN pages JOIN files` and could serve nothing else, so a
    picture that was not a crop had to be addressed differently by every caller
    that wanted to show one.

    For whoever may read the file it is drawn from, like its bytes: a picture
    of a page is the page (`deps.item_readable_or_404`, the asker's projects).

    Where a plugin does the drawing it is chosen by the item's TYPE, which the
    host namespaced when it enabled the manifest. Not by anything in the
    request: a caller naming its own renderer would be a caller choosing which
    plugin gets shown the corpus. Asked of the contract and not by splitting
    the id, because a type the engine keeps the rows of and no longer produces
    (`mpa/page`) belongs to whoever claims the kind of file it divides —
    splitting would answer `mpa`, a plugin that does not exist, for every page
    of every report.
    """
    lang = normalize(lang)
    from backend.api.deps import item_readable_or_404

    # A picture of a file put into a chat is its person's (`uploads.readable`).
    guard = connect()
    try:
        item_readable_or_404(guard, item_type, item_id, request, lang)
    finally:
        guard.close()
    way = content.visual(item_type)
    if not way:
        raise HTTPException(404, t("err.item.no_media", lang, type=item_type))
    if way != content.VISUAL_DRAWN:
        return _host_drawing(item_type, item_id, lang)

    plugin_id = contract.owner_of_type(item_type)
    manifest = contract.enabled().get(plugin_id)
    drawable = {m["content_type"] for m in (manifest.media if manifest else ())}
    if item_type not in drawable:
        # Declared or nothing. A plugin that can draw says so in its manifest,
        # so this refusal happens before a round trip and reads as "no view of
        # this kind exists" rather than as a plugin that failed.
        raise HTTPException(404, t("err.item.no_media", lang, type=item_type))

    conn = connect()
    try:
        # Through the type's own declared storage. This read `FROM items`,
        # which is right for everything a plugin contributes and empty for a
        # page of a report — most of this corpus.
        item = content.locate(conn, item_type, item_id)
        if item is None:
            raise HTTPException(404, t("err.item.unknown", lang))
        # The ITEM's generation, not the file's current one. An item made from
        # bytes that have since been replaced must not be drawn from whatever
        # is there now: page 7 of the new revision is a different page 7, and
        # answering with it under the old item's id is the quiet kind of wrong.
        version = item["file_version"]
        item["content_url"] = (f"/api/content/{item['file_id']}"
                               f"?version={version}")
        # And the refusal happens HERE, not as a plugin that failed. The
        # plugin would ask for those bytes, be refused by the content door and
        # come back as unreachable — a 503 says "try again later" about a
        # generation that is never coming back. Since a page is a versioned
        # item (2026-08-24) this is the ordinary case and not a rare one: an
        # older generation stands until its successor is projected.
        try:
            content_service.resolve(conn, int(item["file_id"]), version)
        except content_service.ContentError:
            raise HTTPException(404, t("err.item.unknown", lang)) from None
    finally:
        conn.close()

    payload = {"content_type": item_type, "item": item,
               "params": dict(request.query_params)}
    try:
        media_type, body = plugin_host.transport().invoke_bytes(
            plugin_id, "/media", payload,
            timeout=plugin_host.DRAWING_TIMEOUT)
    except Exception as exc:      # noqa: BLE001
        _log.warning("plugin %s: %s/%s not drawn — %s",
                     plugin_id, item_type, item_id, exc)
        raise HTTPException(
            503, t("err.plugin.unreachable", lang, plugin=plugin_id)) from None

    return Response(content=body, media_type=media_type,
                    headers={"Cache-Control": "private, max-age=86400"})


def _host_drawing(item_type: str, item_id: int, lang: str) -> Response:
    """The picture of an item the HOST can produce — a crop out of a report,
    an item's own blob, a file that IS a picture.

    Every branch either returns bytes or raises, exactly as `visuals.png`
    does: an empty image would be indistinguishable from a real one, and the
    crop of a report that has since been deleted must read as gone.
    """
    from mpa_corpus import visuals

    conn = connect()
    try:
        found = visuals.load_for(conn, item_type, [item_id])
    finally:
        conn.close()
    if not found:
        raise HTTPException(404, t("err.item.unknown", lang))
    try:
        body = visuals.png(found[0])
    except Exception:      # noqa: BLE001 -- a missing blob is a known state
        _log.warning("no picture for %s/%s", item_type, item_id)
        raise HTTPException(503, t("err.figures.unavailable", lang)) from None
    return Response(content=body, media_type="image/png",
                    headers={"Cache-Control": "private, max-age=86400"})
