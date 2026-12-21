"""Cold-start-proof Ollama status for /api/models.

The orchestrator status is touch-free; if the Ollama pod is asleep we serve
the last-seen model list from the cache instead of waking the pod just for a
model list.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from backend.services.llm import ollama_url, services_now, wake_service

_VRAM_TOTAL_GB = 80          # A100 80 GB — basis of the size hint
_models_cache: dict = {"updated_at": 0.0, "models": []}

# Capabilities per model tag, from /api/show ("completion" | "embedding" |
# "vision" | "tools" | "thinking"). Cached by (name, digest) for the process:
# the answer only changes when the tag is re-pulled, and the model pickers ask
# on every dialog open.
_caps_cache: dict[tuple[str, str], list[str]] = {}


def _ollama_get(path: str, timeout: int = 15) -> dict:
    with urllib.request.urlopen(ollama_url(path), timeout=timeout) as r:
        return json.loads(r.read().decode())


def _ollama_post(path: str, payload: dict, timeout: int = 15) -> dict:
    req = urllib.request.Request(
        ollama_url(path), data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _caps_guess(name: str) -> list[str]:
    """Fallback when /api/show is unreachable: judge by the tag name. Deliberately
    generous on the embedding side — "embed" catches both spellings in the
    catalog (qwen3-embedding, nemotron-3-embed), bge/gte/e5 are the common
    embedding families without the word in the name."""
    low = name.lower()
    if "embed" in low or low.startswith(("bge-", "gte-", "e5-")):
        return ["embedding"]
    if "-vl" in low or "vision" in low or "llava" in low:
        return ["completion", "vision"]
    return ["completion"]


def model_capabilities(name: str, digest: str = "") -> list[str]:
    """What a model can do, as Ollama reports it (/api/show). Never raises — an
    unreachable proxy falls back to the name heuristic, so the pickers stay
    usable instead of coming up empty."""
    key = (name, digest)
    cached = _caps_cache.get(key)
    if cached is not None:
        return cached
    try:
        caps = _ollama_post("/api/show", {"model": name}).get("capabilities")
        caps = [str(c) for c in caps] if caps else _caps_guess(name)
    except Exception:   # noqa: BLE001 -- proxy hiccup / older Ollama without the field
        caps = _caps_guess(name)
    _caps_cache[key] = caps
    return caps


def _ollama_get_patient(path: str, budget_s: int = 90,
                        timeout: int = 20) -> dict:
    """GET with cold-start patience: 502/503/504 from the orchestrator proxy
    mean 'pod is spinning up' — actively wake the service (proxy GETs do not
    start a service scaled to zero), then wait and retry (feedback 2026-07-14:
    the model list stayed empty after a backend restart with Ollama asleep).
    If the orchestrator refuses the start (no VRAM), a RuntimeError flies
    immediately with the reason."""
    deadline = time.time() + budget_s
    woken = False
    while True:
        try:
            return _ollama_get(path, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code not in (502, 503, 504) or time.time() > deadline:
                raise
        except urllib.error.URLError:
            if time.time() > deadline:
                raise
        if not woken:
            woken = True
            reason = wake_service()
            if reason:
                raise RuntimeError(reason)
        time.sleep(5)


def orchestrator_services(timeout: int = 5) -> dict[str, dict] | None:
    """Every model service with its live state, keyed by name
    (`llm.services_now`): what the GPU orchestrator reports where there is
    one, and a probe of each service at an address of its own.

    ONE touch-free call (`GET /services` starts nothing and counts as no
    traffic) answers for the whole catalog what /api/models previously asked
    per model: is the serving pod up (`ready`), and what does the orchestrator
    plan for it (`vram_mb`). None when the orchestrator itself is unreachable —
    then nothing behind it is reachable either, and the caller falls back to
    its cache."""
    return services_now(timeout)


def service_ready(services: dict[str, dict] | None, slug: str) -> bool:
    if not services:
        return False
    return (services.get(slug, {}).get("ready") or 0) >= 1
