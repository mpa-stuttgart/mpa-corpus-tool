"""Routes: /api/models (model selection) and /api/health (liveness).

/api/models is the model catalog of the GPU orchestrator as seen from this tool:
the Ollama store behind the orchestrator proxy (chat, vision and embedding
models, live from /api/tags) plus the shared vLLM services registered at the
same orchestrator (MPA_OPENAI_COMPAT_MODELS: qwen38-chat-server, rag-deep,
rag-ocr, rag-text-embed, rag-text-rerank).
Every picker in the UI — the composer, the settings dialog, the pipeline
editor's node inspector — reads this one catalog. What it offers is narrowed
twice: by what a model can do (`_split`: a chat list needs `completion`), and
by the installation's offer, a list per slot kept by the global admin
(`backend.data.model_offer`, 2026-12-16) — a store shared with other tools
holds OCR, extraction and code models nobody here talks to.

Without an orchestrator (2026-12-03) the catalog is the services at an address
of their own (MPA_OPENAI_COMPAT_ENDPOINTS), each asked which models it serves;
without an Ollama (MPA_OLLAMA_BASE empty) there is no Ollama store in it.
"""
from __future__ import annotations

import os
import time

from fastapi import APIRouter, HTTPException, Request

from backend.api.deps import require_admin
from backend.api.ollama_status import (_VRAM_TOTAL_GB, _models_cache,
                                       _ollama_get, _ollama_get_patient,
                                       model_capabilities,
                                       orchestrator_services, service_ready)
from backend.data import connect, model_offer
from mpa_corpus import graph as pipelines
from backend.i18n import normalize, t
from backend.services.llm import (OLLAMA_CHAT_MODEL, OPENAI_COMPAT_MODELS,
                                  is_direct, is_external, ollama_enabled)

router = APIRouter()


# Capabilities per service slug of the orchestrator. Declared, not queried (see
# docstring below); an unknown slug gets the chat-capable default.
_COMPAT_CAPS = {
    # The chat model of the house (Qwen3.8-27B, INT4): the agent's default.
    "qwen38-chat-server": ["completion", "tools", "thinking"],
    # Qwen3.8-27B in FP8, a chat model that sees: what the editor's
    # `vision_model` pickers have to be told, or the steps that describe
    # pictures and read pages in depth offer a model list without it.
    "rag-deep": ["completion", "vision", "tools", "thinking"],
    # PaddleOCR-VL: reads a scanned page, nothing to talk to.
    "rag-ocr": ["completion", "vision"],
    # An embedding model (/v1/embeddings): listed where embedders are
    # picked, and nowhere else.
    "rag-text-embed": ["embedding"],
    # A scoring model, not a chat one: `rerank` and nothing else.
    "rag-text-rerank": ["rerank"],
}
_COMPAT_DEFAULT_CAPS = ["completion", "tools", "thinking"]


def _parse_caps(raw: str) -> dict[str, list[str]]:
    """`MPA_OPENAI_COMPAT_CAPS`: what a service can do, for services the table
    above does not name ("service=completion+vision+tools+thinking", comma
    list; `embedding` and `rerank` stand alone)."""
    out: dict[str, list[str]] = {}
    for pair in raw.split(","):
        name, _, caps = pair.partition("=")
        listed = [c.strip() for c in caps.split("+") if c.strip()]
        if name.strip() and listed:
            out[name.strip()] = listed
    return out


_COMPAT_CAPS.update(_parse_caps(os.environ.get("MPA_OPENAI_COMPAT_CAPS", "")))


def _compat_entries(lang: str, services: dict[str, dict] | None) -> list[dict]:
    """Catalog entries for the shared vLLM services (MPA_OPENAI_COMPAT_MODELS).
    Capabilities are declared, not queried — /v1/models of those servers
    reports nothing usable. An embedding model is marked the way Ollama's
    are (`embedding` without `completion`), so it lands in
    `embedding_models`.

    Load state and size come from the orchestrator's /services answer (single-model
    services: pod ready means model warm; size = the VRAM the orchestrator plans
    for the service). Independent of the Ollama state on purpose: the entries
    appear even while Ollama sleeps. A slug the orchestrator does not know is
    called out instead of silently shown cold — that is a mapping error in
    MPA_OPENAI_COMPAT_MODELS, not a sleeping pod."""
    entries = []
    for name, slug in OPENAI_COMPAT_MODELS.items():
        caps = _COMPAT_CAPS.get(slug, _COMPAT_DEFAULT_CAPS)
        svc = (services or {}).get(slug)
        entry = {
            "name": name,
            "size_gb": round((svc.get("vram_mb") or 0) / 1024) if svc else 0,
            "loaded": service_ready(services, slug),
            "capabilities": list(caps),
            "embedding": "embedding" in caps and "completion" not in caps,
            "vision": "vision" in caps,
            # Where the model runs is information, not a warning: `hint` puts
            # a warning marker on the picker, and the default model runs here.
            "note": t("models.hint.direct" if is_direct(slug)
                      else "models.hint.custom", lang, slug=slug),
        }
        hint = _compat_hint(name, slug, svc, services, lang)
        if hint:
            entry["hint"] = hint
        entries.append(entry)
    return entries


def _compat_hint(name: str, slug: str, svc: dict | None,
                 services: dict[str, dict] | None, lang: str) -> str | None:
    """What is wrong with a compat entry, if anything: a slug the orchestrator
    does not know, a direct service that does not answer, or one that serves
    the model under another name."""
    if services is None:
        return None
    if svc is None:
        return t("models.hint.unregistered", lang, slug=slug)
    if not svc.get("direct"):
        return None
    if not svc.get("ready"):
        return t("models.hint.unanswered", lang, slug=slug)
    served = svc.get("served") or []
    if served and name not in served:
        return t("models.hint.not_served", lang, slug=slug,
                 served=", ".join(served))
    return None


def _entry(m: dict, lang: str) -> dict:
    """One catalog entry: size, load state and what the model can do.

    The split by CAPABILITY (Ollama's own /api/show answer) replaced the old
    name check "embedding" in the tag: it silently let `nemotron-3-embed:1b`
    into the chat list, and it gave the settings dialog no way to offer the
    embedding models at all — they are what a model configuration needs
    (backend.data.configs)."""
    name = m["name"]
    gb = round((m.get("size") or 0) / 1e9)
    caps = model_capabilities(name, m.get("digest") or "")
    entry = {"name": name, "size_gb": gb, "loaded": False,
             "capabilities": caps,
             "embedding": "embedding" in caps and "completion" not in caps,
             "vision": "vision" in caps}
    if gb > _VRAM_TOTAL_GB - 6:
        entry["hint"] = t("models.hint.oversized", lang, size=gb,
                          vram=_VRAM_TOTAL_GB)
    return entry


def _in_use() -> set[str]:
    """Models the pipelines name. Never raises — an unreadable index costs the
    pickers their "in use" grouping, not their list."""
    try:
        conn = connect()
        try:
            return pipelines.models_in_use(conn)
        finally:
            conn.close()
    except Exception:   # noqa: BLE001 -- index locked / migrating
        return set()


def _split(ollama: list[dict], compat: list[dict] | tuple = ()) -> dict:
    """The catalogue as three lists, one per kind of picker, each by what a
    model can do: `models` the chat models (`completion`), `vision_models`
    those of them that see (`vision`), `embedding_models` the embedders. A
    model that is neither — a reranker — is in none: no picker sends a
    question to a scoring model. Narrowed further by the installation's offer
    (`backend.data.model_offer`) in `api_models`, not here.

    Every list leads with what this tool actually works with — the models a
    pipeline names (`in_use`), the ones currently in GPU memory and the chat
    default — because that is the handful anyone picks from; the rest of the
    store follows by size, as before. The flag travels with the entry so every
    picker can draw the same two groups without asking a second endpoint.

    A cloud model in the Ollama store (`llm.is_external`: served by
    ollama.com through the very same local API) is never listed: nothing
    leaves the house (2026-10-14), so no picker may offer a model that would
    carry a question out of it.

    A name both stores know is the vLLM service's: the pipeline sends a
    mapped name there (`Embedder`, `llm`), never to Ollama."""
    mapped = {e["name"] for e in compat}
    entries = [e for e in ollama if e["name"] not in mapped] + list(compat)
    entries = [e for e in entries if not is_external(e["name"])]
    used = _in_use()
    for e in entries:
        e["in_use"] = e["name"] in used

    def order(e: dict) -> tuple:
        preferred = e["in_use"] or e["loaded"] or e["name"] == OLLAMA_CHAT_MODEL
        return (0 if preferred else 1, e["size_gb"], e["name"])

    chat = sorted((e for e in entries if "completion" in e["capabilities"]
                   and not e["embedding"]), key=order)
    embed = sorted((e for e in entries if e["embedding"]), key=order)
    return {"models": chat, "vision_models": [e for e in chat if e["vision"]],
            "embedding_models": embed}


_SERVICES_TTL_S = 30.0
_services_seen: dict = {"at": 0.0, "services": None}


def _services_now() -> dict[str, dict] | None:
    """The orchestrator's services, at most `_SERVICES_TTL_S` old — an unreachable
    one too, or every autosave would wait out its timeout again."""
    now = time.time()
    if _services_seen["at"] and now - _services_seen["at"] < _SERVICES_TTL_S:
        return _services_seen["services"]
    services = orchestrator_services()
    _services_seen.update(at=now, services=services)
    return services


def model_warnings(graph_nodes: list[dict],
                   services: dict[str, dict] | None = None) -> list[dict]:
    """Every node that names a model the orchestrator cannot serve — in the shape
    of `graph.warnings`, with `severity: "error"` so the card draws it red.

    Two ways for a name to have no engine behind it:

      * `model_unregistered` — it is mapped to a service of the orchestrator
        (`MPA_OPENAI_COMPAT_MODELS`) and the orchestrator has no service by that
        slug. A mapping error, the same one the catalog calls out;
      * `model_tag_unknown` — it names a tag (`mpa_corpus.model_tags`) that
        is not defined. A defined tag is checked as the model it points at;
      * `model_unserved` — it is mapped to nothing, so the step would send it
        to Ollama, which the tool does not compute on any more (2026-10-15).
        The usual case is a step left on its kind's DEFAULT model, a name from
        before the shared vLLM services. Not said when the Ollama store, as
        the catalog last listed it, holds the name: then it does run, if not
        where the house wants it to.

    A model that is merely asleep is not a warning: the step wakes it. And
    nothing is said while the orchestrator does not answer — an unreachable
    orchestrator is a fact about this minute, not about the graph. Never
    wakes anything: the Ollama store is read from the catalog's cache only,
    and the orchestrator's list is kept for `_SERVICES_TTL_S`, because this runs
    on every autosave of the editor.
    """
    from mpa_corpus import model_tags
    from mpa_corpus import nodes as node_types
    if services is None:
        services = _services_now()
    ollama_known = ({m["name"] for m in _models_cache.get("models") or ()}
                    if services and "ollama" in services else set())
    tags = model_tags.tags()
    out: list[dict] = []
    for node in graph_nodes:
        try:
            spec = node_types.get(node["kind"])
        except KeyError:
            continue        # `validate` names an unknown kind already
        params = node_types.effective_params(node["kind"],
                                             node.get("params") or {})
        for name, param in spec.params.items():
            if param.type not in pipelines.MODEL_PARAM_TYPES:
                continue
            model = str(params.get(name) or "")
            if not model:
                continue
            if model_tags.is_tag(model):
                # A tag nobody defined is a fact about the installation, not
                # about the orchestrator's minute — said whatever it answers.
                target = tags.get(model[len(model_tags.PREFIX):])
                if target is None:
                    out.append({"node_id": node["node_id"],
                                "code": "model_tag_unknown",
                                "severity": "error",
                                "detail": {"tag": model}})
                    continue
                model = target
            if services is None:
                continue
            slug = OPENAI_COMPAT_MODELS.get(model)
            if slug is not None:
                problem = _service_problem(model, slug, services)
                if problem:
                    out.append({"node_id": node["node_id"], **problem})
                continue
            if model in ollama_known:
                continue
            out.append({"node_id": node["node_id"], "code": "model_unserved",
                        "severity": "error", "detail": {"model": model}})
    return out


def _service_problem(model: str, slug: str,
                     services: dict[str, dict]) -> dict | None:
    """The card warning for a model mapped to `slug`: a service nobody knows
    (`model_unregistered`), or a direct service that answers and serves the
    model under another name (`model_not_served` — vLLM refuses a request for
    a name it does not serve). A direct service that does not answer says
    nothing: that is this minute, not the graph."""
    svc = services.get(slug)
    if svc is None:
        return {"code": "model_unregistered", "severity": "error",
                "detail": {"model": model, "slug": slug}}
    served = svc.get("served") or []
    if svc.get("direct") and served and model not in served:
        return {"code": "model_not_served", "severity": "error",
                "detail": {"model": model, "slug": slug,
                           "served": ", ".join(served)}}
    return None


@router.get("/api/model-tags")
def api_model_tags() -> dict:
    """The model tags (`mpa_corpus.model_tags`): `{name: model}`. Read by
    every model picker of the editor; a signed-in read, like the catalog."""
    from mpa_corpus import model_tags
    return {"tags": model_tags.tags(fresh=True), "prefix": model_tags.PREFIX}


@router.put("/api/admin/model-tags")
def api_set_model_tags(body: dict, request: Request,
                       lang: str | None = None) -> dict:
    """Replace the model tags — the global admin's, because a tag reaches every
    step of every group that names it. Moving one recomputes nothing: the
    steps are keyed by the tag. A name may hold letters, digits, `-`, `_`,
    `.`, `:`; a model must not itself be a tag."""
    import json
    import re

    from backend.data import app_settings
    from mpa_corpus import model_tags
    lang = normalize(lang)
    require_admin(request, lang)
    raw = body.get("tags")
    if not isinstance(raw, dict):
        raise HTTPException(422, t("err.model_tags.invalid", lang))
    clean: dict[str, str] = {}
    for name, model in raw.items():
        name = str(name).strip().lstrip(model_tags.PREFIX)
        model = str(model or "").strip()
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]*", name)
                or not model or model.startswith(model_tags.PREFIX)):
            raise HTTPException(422, t("err.model_tags.invalid", lang))
        clean[name] = model
    app_settings.set_setting(
        model_tags.SETTING,
        json.dumps(clean, ensure_ascii=False, sort_keys=True) if clean else "")
    model_tags.forget()
    return {"tags": clean, "prefix": model_tags.PREFIX}


def _store(lang: str, services: dict[str, dict] | None) -> tuple[list[dict], dict]:
    """The Ollama store's entries and what the answer says about them.

    loaded=True means: the model is currently in GPU memory, requests start
    immediately. Otherwise Ollama loads it on the first request (cold start)
    and unloads it again automatically after idle (OLLAMA_KEEP_ALIVE)."""
    if not ollama_enabled():
        # No Ollama store: the catalog is the compat services, nothing to wake.
        return [], {"ollama_awake": False, "source": "live"}
    if service_ready(services, "ollama"):
        try:
            tags = _ollama_get("/api/tags")
            loaded = {m["name"] for m in _ollama_get("/api/ps").get("models", [])}
            entries = [{**_entry(m, lang), "loaded": m["name"] in loaded}
                       for m in tags.get("models", [])]
            _models_cache.update(updated_at=time.time(), models=entries)
            return entries, {"ollama_awake": True, "source": "live"}
        except Exception:
            pass  # proxy hiccup: fall back to the cache
    if _models_cache["models"]:
        age = int(time.time() - _models_cache["updated_at"])
        return ([{**m, "loaded": False} for m in _models_cache["models"]],
                {"ollama_awake": False, "source": "cache", "cache_age_s": age})
    # No cache (fresh process) and Ollama asleep: waking once is acceptable,
    # otherwise the UI would never get a list. The wake call sits out the 503
    # phase of the spinning-up pod; if it still fails, the UI gets the compat
    # models alone with source="asleep" (no error) and asks again on its own.
    try:
        tags = _ollama_get_patient("/api/tags")
    except RuntimeError as exc:
        # Orchestrator refuses the start (e.g. no VRAM) — reason to the UI, so
        # the user knows what the issue is. The compat models stay offered:
        # they run as their own services, independent of Ollama.
        return [], {"ollama_awake": False, "source": "asleep",
                    "reason": str(exc)}
    except Exception:
        return [], {"ollama_awake": False, "source": "asleep"}
    entries = [_entry(m, lang) for m in tags.get("models", [])]
    _models_cache.update(updated_at=time.time(), models=entries)
    return entries, {"ollama_awake": False, "source": "live"}


def _catalog(lang: str) -> tuple[dict, dict]:
    """The whole catalogue as `_split` cuts it, and what is said about it."""
    services = orchestrator_services()
    compat = _compat_entries(lang, services)
    entries, meta = _store(lang, services)
    return _split(entries, compat), {"default": OLLAMA_CHAT_MODEL, **meta}


@router.get("/api/models")
def api_models(lang: str | None = None):
    """What the pickers offer: the catalogue narrowed by the installation's
    offer (`backend.data.model_offer`), with `withheld` naming what it hides."""
    split, meta = _catalog(normalize(lang))
    return {**model_offer.apply(split, model_offer.read()), **meta}


@router.get("/api/admin/model-offer")
def api_model_offer(request: Request, lang: str | None = None) -> dict:
    """The offer and the whole catalogue it chooses from, per slot — the
    global admin's, in the tab „Installation“."""
    lang = normalize(lang)
    require_admin(request, lang)
    split, meta = _catalog(lang)
    return {"offer": model_offer.read(), "source": meta["source"],
            "catalog": {slot: split[key]
                        for slot, key in model_offer.SLOTS.items()}}


@router.put("/api/admin/model-offer")
def api_set_model_offer(body: dict, request: Request,
                        lang: str | None = None) -> dict:
    """Replace the offer: `{"offer": {slot: [names] | null}}`, a slot left
    out or null offers every model that qualifies. Recomputes nothing and
    refuses nothing: a step or a turn naming a hidden model still runs."""
    lang = normalize(lang)
    require_admin(request, lang)
    offer = model_offer.clean(body.get("offer"))
    if offer is None:
        raise HTTPException(422, t("err.model_offer.invalid", lang))
    model_offer.write(offer)
    return {"offer": offer}


@router.get("/api/admin/llm-status")
def api_llm_status(request: Request) -> dict:
    """What the request classes and the swarms do in THIS process, for the
    operator (admin only):

      * `degenerate` — the vllm#55766 counters: hits, retried, recovered,
        failed. The rate before and after a vLLM upgrade is read here, not
        reconstructed from log lines;
      * `lanes` — every configured batch lane (`MPA_BATCH_LANES`) with its
        day/night bound, what is in flight, what waits, and how often and how
        long requests waited: a pipeline slice held in a lane is a blocking
        phase, and a blocking phase is shown with its numbers;
      * `swarms` — live swarm-tier waves against `MPA_SWARM_MAX_ACTIVE`.

    In-process numbers: they start at zero with every pod."""
    from backend.services import llm
    from backend.services.agentgraph import config as agent_config
    from backend.services.agentgraph import swarm_control

    require_admin(request)
    return {"degenerate": llm.degenerate_stats(),
            "lanes": llm.lane_status(),
            "night": llm.is_night(),
            "swarms": {"active": swarm_control.active_swarms(),
                       "cap": max(1, int(agent_config.SWARM_MAX_ACTIVE))}}


@router.get("/api/health")
async def api_health() -> dict:
    """Liveness. `async` on purpose, and it is the whole point of this route.

    A plain `def` endpoint is run by Starlette in the anyio worker THREADPOOL,
    and so is the body of every streaming response: `_sse_response` hands a
    sync generator to `StreamingResponse`, which drains it through
    `iterate_in_threadpool`. A research turn therefore pins one worker for as
    long as it runs — measured 2026-09-01 at 726 s for one broad question —
    and the browser's own polling (`/api/pipelines/runs`, `/api/search`,
    `/api/filters`) is sync too and queues in the same pool. With a handful of
    colleagues researching at once, a `def` health check waits behind them.

    The probe allows one second (`timeoutSeconds: 1`) and kills the container
    after five misses. So the failure was self-inflicting and looked like
    nothing at all from the outside: the pod is answering questions, the
    kubelet cannot get a health answer within its second, and the backend is
    SIGKILLed mid-turn — taking every in-flight chat with it. Observed on the
    live instance the same day (`Liveness probe failed: context deadline
    exceeded`, exit 137, restart 1).

    On the event loop the check measures what a liveness probe is supposed to
    measure — is this process still running — instead of whether a worker
    thread happens to be free. There is no I/O here, so it cannot block the
    loop it is proving."""
    return {"ok": True}
