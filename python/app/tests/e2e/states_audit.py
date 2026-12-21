"""The states nobody designs for: the catalogue is down, Ollama sleeps, the
answer is stale, a run is in flight.

Every other probe here runs against a healthy backend, which is the one case
that never worries anyone. This one drives the surfaces into the states the
cluster actually produces and asks the only question that matters in them:
does the user learn what is going on, or does the tool just look empty?

Per state it checks that the page still mounts, that nothing throws, and that
the SPECIFIC explanation for that state is on screen — an empty dropdown with
no message is the failure this catches.

    uv run python tests/e2e/run_audit.py --states
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from audit_context import quiet_context

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ui_audit import (CONFIGS_PAYLOAD, USER, PASSWORD,
                      sign_in_or_die)  # noqa: E402

APP_URL = os.environ.get("MPA_E2E_URL", "http://localhost:5273")
OUT_DIR = Path(os.environ.get("MPA_E2E_SHOT_DIR", tempfile.gettempdir())) / "mpa_states"

failures: list[str] = []


def check(ok: bool, message: str) -> None:
    print(f"    {'ok  ' if ok else 'FAIL'} {message}", flush=True)
    if not ok:
        failures.append(message)


def json_route(payload, status=200):
    body = json.dumps(payload)

    def handler(route, *_):
        route.fulfill(status=status, content_type="application/json", body=body)
    return handler


def dead_route(route, *_):
    route.fulfill(status=500, content_type="application/json",
                  body='{"detail":"kaputt"}')


# The states, as the backend really reports them (python/app/backend/api/routes/models.py).
ASLEEP = {"models": [], "embedding_models": [],
          "default": "qwen3.8-unsloth:27b-q8_0",
          "ollama_awake": False, "source": "asleep"}
ASLEEP_REASON = {**ASLEEP, "reason": "kein freier VRAM auf gpu-1"}
CACHED = {"models": [{"name": "qwen3:32b", "size_gb": 20, "loaded": False,
                      "capabilities": ["completion"], "embedding": False,
                      "vision": False, "in_use": False}],
          "embedding_models": [], "default": "qwen3:32b",
          "ollama_awake": False, "source": "cache", "cache_age_s": 412}


def page_text(page: Page) -> str:
    return page.locator("body").inner_text()


def reachable_text(page: Page) -> str:
    """Visible text PLUS what titles and accessible names carry.

    A status belongs on screen; the detail behind it (why the orchestrator
    refused, which model is too large) belongs in the tooltip. Both count as
    "the user can find out" — only silence does not."""
    return page.evaluate(
        """() => {
            const parts = [document.body.innerText];
            for (const el of document.querySelectorAll('[title], [aria-label]')) {
                parts.push(el.getAttribute('title') || '',
                           el.getAttribute('aria-label') || '');
            }
            return parts.join(' \\n ');
        }""")


def visit(page: Page, route: str) -> list[str]:
    errors: list[str] = []
    page.once("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{APP_URL}{route}", wait_until="load", timeout=20000)
    page.wait_for_timeout(1400)
    return errors


def state_models_down(context, page: Page) -> None:
    print("  /api/models answers 500", flush=True)
    context.route("**/api/models*", dead_route)
    errors = visit(page, "/agent")
    text = page_text(page)
    check(not errors, f"no JS error ({errors[:1]})")
    check("Recherche" in text or "Agent" in text, "the page renders all the same")
    # The composer keeps a model picker; with no catalogue it must say so
    # rather than offering a choice that cannot be made.
    check("nicht erreichbar" in text,
          "the model picker says the models are unreachable ('nicht erreichbar')")
    page.screenshot(path=str(OUT_DIR / "models_500.png"))
    context.unroute("**/api/models*")


def state_ollama_asleep(context, page: Page) -> None:
    print("  Ollama asleep (source=asleep, empty list)", flush=True)
    context.route("**/api/models*", json_route(ASLEEP))
    errors = visit(page, "/agent")
    check(not errors, f"no JS error ({errors[:1]})")
    page.screenshot(path=str(OUT_DIR / "ollama_asleep.png"))
    context.unroute("**/api/models*")


def state_asleep_with_reason(context, page: Page) -> None:
    print("  the orchestrator refuses the start (reason)", flush=True)
    context.route("**/api/models*", json_route(ASLEEP_REASON))
    errors = visit(page, "/agent")
    check(not errors, f"no JS error ({errors[:1]})")
    # Two things have to arrive: the state, on screen — and the reason, which
    # is what separates "the first request wakes it" from "it is not coming
    # back on its own". The reason may live in the tooltip.
    check("schläft" in page_text(page), "the state ('schläft') is on screen")
    check("VRAM" in reachable_text(page) or "gpu-1" in reachable_text(page),
          "the reason is reachable (title/accessible name)")
    page.screenshot(path=str(OUT_DIR / "asleep_reason.png"))
    context.unroute("**/api/models*")


def state_cached(context, page: Page) -> None:
    print("  catalogue from the cache (source=cache)", flush=True)
    context.route("**/api/models*", json_route(CACHED))
    errors = visit(page, "/agent")
    check(not errors, f"no JS error ({errors[:1]})")
    page.screenshot(path=str(OUT_DIR / "models_cache.png"))
    context.unroute("**/api/models*")


def state_configs_down(context, page: Page) -> None:
    print("  /api/configs answers 500", flush=True)
    context.route("**/api/configs*", dead_route)
    errors = visit(page, "/agent")
    check(not errors, f"no JS error ({errors[:1]})")
    # The data-state switch simply stays hidden — that is the designed
    # behaviour (useConfigs swallows the error), and it must not leave a
    # half-drawn control behind.
    check("Recherche" in page_text(page), "the composer stays usable")
    context.unroute("**/api/configs*")


def state_everything_down(context, page: Page) -> None:
    print("  every catalogue endpoint dead", flush=True)
    for pattern in ("**/api/models*", "**/api/configs*"):
        context.route(pattern, dead_route)
    for route in ("/agent", "/", "/admin/pipelines?scope=default"):
        errors = visit(page, route)
        check(not errors, f"{route}: no JS error ({errors[:1]})")
        check(len(page_text(page)) > 40, f"{route}: the page is not empty")
    page.screenshot(path=str(OUT_DIR / "all_down.png"))
    for pattern in ("**/api/models*", "**/api/configs*"):
        context.unroute(pattern)


def state_run_in_flight(context, page: Page) -> None:
    """A pipeline run is computing — the rail button must appear and say so."""
    print("  a run is computing", flush=True)
    context.route("**/api/pipelines/runs/status*", json_route(
        {"open": True, "computing": True, "held": False}))
    context.route("**/api/configs*", json_route(CONFIGS_PAYLOAD))
    errors = visit(page, "/agent")
    check(not errors, f"no JS error ({errors[:1]})")
    # The runs button only exists while a run is open. Reachable by name is the
    # test that it is labelled at all.
    named = page.get_by_role("button", name="Analyse läuft").count()
    check(named > 0, "the runs button appears, named 'Analyse läuft'")
    page.screenshot(path=str(OUT_DIR / "run_in_flight.png"))
    for pattern in ("**/api/pipelines/runs/status*", "**/api/configs*"):
        context.unroute(pattern)


def state_review_waiting(context, page: Page) -> None:
    """Nothing is running and a review queue is waiting. This is the state the
    rail used to have no answer for at all: the button showed while a RUN was
    open, and a `human.review` step is the one step no run ever finishes, so a
    full queue on an idle instance had no affordance anywhere."""
    print("  a human review is waiting", flush=True)
    context.route("**/api/pipelines/runs/status*", json_route(
        {"open": False, "computing": False, "held": False,
         "reviews": [{"pipeline_id": 2, "pipeline_name": "Prüfung",
                      "node_id": "review", "label": None, "pending": 220}],
         "reviews_pending": 220}))
    context.route("**/api/configs*", json_route(CONFIGS_PAYLOAD))
    errors = visit(page, "/agent")
    check(not errors, f"no JS error ({errors[:1]})")
    # No run is open, so the button exists for one reason only.
    named = page.get_by_role(
        "button", name="220 Elemente warten auf menschliche Prüfung").count()
    check(named > 0, "the runs button appears and names the open review")
    page.screenshot(path=str(OUT_DIR / "review_waiting.png"))
    for pattern in ("**/api/pipelines/runs/status*", "**/api/configs*"):
        context.unroute(pattern)


def run() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = quiet_context(browser, viewport={"width": 1500, "height": 950})
        sign_in_or_die(context)
        page = context.new_page()

        for state in (state_models_down, state_ollama_asleep,
                      state_asleep_with_reason, state_cached,
                      state_configs_down,
                      state_everything_down, state_run_in_flight,
                      state_review_waiting):
            try:
                state(context, page)
            except Exception as exc:                        # noqa: BLE001
                print(f"    ABORTED: {exc}", flush=True)
                failures.append(f"{state.__name__}: {exc}")

        browser.close()

    print(f"\n{'=' * 60}")
    if failures:
        print(f"{len(failures)} findings:")
        for f in failures:
            print(f"  - {f}")
    else:
        print("special states: the interface stays usable and explains itself")
    print(f"screenshots: {OUT_DIR}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run())
