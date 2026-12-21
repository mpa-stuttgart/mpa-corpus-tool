"""Layout and control audit: every route, several widths, both themes.

Where smoke_ui.py asks "does it come up at all", this asks "does it hold
together" — and it asks the DOM rather than a screenshot, so the answer is a
list of elements and pixel counts instead of an impression (see audit_dom.js
for the five checks).

The catalogue endpoints are stubbed, deliberately and generously: the composer
only draws its data-state switch when more than one state exists. A laptop
without cluster access would see a single state and would audit the
sparsest possible row — while the row that overflows is the full one.
Stubbing also makes the run deterministic: the same catalogue every night,
independent of what the orchestrator happens to hold.

Run it through run_audit.py, which starts backend + Vite hermetically:

    uv run python tests/e2e/run_audit.py

Screenshots and the JSON report go to MPA_E2E_SHOT_DIR (default: a temp dir),
never into the repo — report content must not reach git by accident.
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
APP_URL = os.environ.get("MPA_E2E_URL", "http://localhost:5173")
OUT_DIR = Path(os.environ.get("MPA_E2E_SHOT_DIR", tempfile.gettempdir())) / "mpa_ui_audit"

USER = "audit"
PASSWORD = "audit-passwort-2026"

# Widths a research column actually gets. The composer sits in one of up to
# three columns, so the narrow end is not a phone — it is this tool with the
# reader and the sources open beside it.
WIDTHS = [1920, 1600, 1440, 1280, 1100, 960]
HEIGHT = 960

# The pipeline route names the standard pipeline: in a group that inherits it,
# /admin/pipelines explains the inheritance and has no canvas to audit.
ROUTES = [
    ("home", "/"),
    ("agent", "/agent"),
    ("runs", "/runs"),
    ("projects", "/admin/projects"),
    ("pipelines", "/admin/pipelines?scope=default"),
    ("users", "/admin/users"),
    ("compare", "/compare"),
    ("catalogs", "/compare/catalogs"),
    ("plan", "/compare/catalogs/plan"),
    ("styleguide", "/styleguide"),
]

ALLOWED_ERROR_PATTERNS = ("/api/auth/me", "401 (Unauthorized)")


# --- Stubs -------------------------------------------------------------------

def _model(name, gb, *, loaded=False, embedding=False, vision=False,
           in_use=False, hint=None):
    caps = ["embedding"] if embedding else ["completion", "tools", "thinking"]
    if vision:
        caps.append("vision")
    entry = {"name": name, "size_gb": gb, "loaded": loaded, "capabilities": caps,
             "embedding": embedding, "vision": vision, "in_use": in_use}
    if hint:
        entry["hint"] = hint
    return entry


# A store the size of the real one: the four the tool runs on, and the rest to
# scroll past. That ratio is what the "In Betrieb" grouping exists for.
CHAT_MODELS = [
    _model("qwen3.8-unsloth:27b-q8_0", 29, loaded=True, in_use=True),
    _model("nemotron3:33b", 21, in_use=True),
    _model("qwen3.6:35b-a3b", 22, vision=True, in_use=True),
    _model("paddleocr-vl", 2, vision=True, in_use=True),
    _model("phi4-reasoning-vision", 11, vision=True, in_use=True),
    _model("glm-5.2", 68, hint="Eigener Dienst glm52-hybrid"),
    _model("qwen3:32b", 20),
    _model("qwen3.5:27b", 18),
    _model("llama4.2:70b", 40),
    _model("mistral-large:123b", 73, hint="Größer als der freie Speicher"),
    _model("gemma4:27b", 17),
    _model("deepseek-r2:70b", 42),
    _model("nuextract3:8b", 5),
    _model("glm-ocr:9b", 6, vision=True),
    _model("harrier:12b", 8, vision=True),
]
EMBED_MODELS = [
    _model("nemotron-3-embed:8b", 10, loaded=True, in_use=True, embedding=True),
    _model("qwen3-embedding:4b", 4, in_use=True, embedding=True),
    _model("bge-m3:latest", 1, embedding=True),
    _model("nemotron-3-embed:1b", 1, embedding=True),
]

MODELS_PAYLOAD = {
    "models": CHAT_MODELS,
    "embedding_models": EMBED_MODELS,
    "default": "qwen3.8-unsloth:27b-q8_0",
    "ollama_awake": True,
    "source": "live",
}

CONFIGS_PAYLOAD = {
    "runs": [
        {"run_id": 2, "pipeline_id": 1, "pipeline_name": "Standard", "number": 1,
         "status": "done", "baseline": True, "selectable": True, "used": True,
         "started_at": "2026-08-14T10:00:00Z", "finished_at": "2026-08-14T12:00:00Z",
         "embed_model": "qwen3-embedding:4b", "retrieval": "hybrid"},
        {"run_id": 3, "pipeline_id": 2, "pipeline_name": "Advanced 2026-08-16",
         "number": 1, "status": "done", "baseline": False, "selectable": True,
         "used": False, "started_at": "2026-08-15T21:43:00Z",
         "finished_at": "2026-08-16T06:10:00Z",
         "embed_model": "nemotron-3-embed:8b", "retrieval": "hybrid"},
        {"run_id": 4, "pipeline_id": 2, "pipeline_name": "Advanced 2026-08-16",
         # Selectable since 0059: a run's graph is frozen when it starts, so a
         # running one can be adopted and retrieved against with the partial
         # data it has so far (`runs.is_selectable`).
         "number": 2, "status": "running", "baseline": False, "selectable": True,
         "used": False, "started_at": "2026-08-16T16:48:00Z", "finished_at": None,
         "embed_model": "nemotron-3-embed:8b", "retrieval": "hybrid"},
    ],
    "used_run_id": 2,
    "configs": [
        {"id": 1, "name": "Standard", "embed_model": "qwen3-embedding:4b",
         "retrieval": "hybrid", "active": True},
        {"id": 2, "name": "Advanced 2026-08-16", "embed_model": "nemotron-3-embed:8b",
         "retrieval": "hybrid", "active": False},
    ],
    "active_id": 1,
}


STUBS = {
    "**/api/models*": MODELS_PAYLOAD,
    "**/api/configs*": CONFIGS_PAYLOAD,
}


def install_stubs(context) -> None:
    # A closure per payload, not a default argument: playwright calls the
    # handler as (route, request), so a `body=payload` default would be bound to
    # the Request and every stub would answer with a serialisation error.
    def make(payload):
        body = json.dumps(payload)

        def handler(route, *_):
            route.fulfill(status=200, content_type="application/json", body=body)
        return handler

    for pattern, payload in STUBS.items():
        context.route(pattern, make(payload))


# --- The audit ---------------------------------------------------------------

def sign_in(context) -> str:
    """First account on a fresh index becomes admin — that is what opens the
    admin routes. Falls back to login when the scratch DB is being reused."""
    res = context.request.post(f"{APP_URL}/api/auth/register",
                               data={"username": USER, "password": PASSWORD})
    if res.ok:
        return "registered"
    res = context.request.post(f"{APP_URL}/api/auth/login",
                               data={"username": USER, "password": PASSWORD})
    if res.ok:
        return "signed in"
    return f"FAILED ({res.status})"


def sign_in_or_die(context) -> str:
    """Sign in, or stop the probe.

    A signed-out run is not a weaker run, it is a misleading one: the admin
    routes redirect to `/`, the rail hides every button that needs an account
    (history, runs), and the sweep then reports a stream of empty pages as
    clean. That happened — a whole pass came back "clean" because the dev
    proxy pointed at the wrong port and nothing behind /api answered.
    """
    state = sign_in(context)
    print(f"sign-in: {state}")
    if state.startswith("FAILED"):
        raise SystemExit(
            "  aborted: without a session this run audits a signed-out app —\n"
            "  admin routes redirect, the rail hides its buttons, and every\n"
            "  empty page reports itself clean. Is the backend running, and\n"
            "  does the Vite proxy (MPA_API_TARGET) point at it?")
    return state


def audit_page(page: Page, script: str) -> dict:
    return page.evaluate(script)


def _collect_errors(page: Page) -> list[str]:
    """Console errors, page errors and 5xx responses, as they arrive."""
    errors: list[str] = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("response", lambda r: errors.append(f"HTTP {r.status} {r.url}")
            if r.status >= 500 else None)
    return errors


def _audit_route(page: Page, script: str, errors: list[str], *, theme: str,
                 name: str, route: str, width: int, report: list[dict],
                 console_problems: list[dict]) -> None:
    """One route at one width in one theme: audit, record, screenshot."""
    page.set_viewport_size({"width": width, "height": HEIGHT})
    errors.clear()
    # NOT networkidle: the rail polls the run status every 15 s
    # and a research holds an SSE stream open, so the network
    # never goes idle and every navigation would time out.
    try:
        page.goto(f"{APP_URL}{route}", wait_until="load",
                  timeout=20000)
    except Exception as exc:   # noqa: BLE001
        # One route that will not load must not cost the other
        # nine their audit.
        print(f"  {theme:5} {width:>5}px  {name:<11} "
              f"NOT LOADED: {type(exc).__name__}", flush=True)
        report.append({"route": name, "path": route,
                       "landed": "?", "width": width,
                       "theme": theme, "findings": [],
                       "error": str(exc)[:200]})
        return
    page.wait_for_timeout(900)   # stores fetch, transitions settle

    landed = page.evaluate("location.pathname")
    result = audit_page(page, script)
    findings = result["findings"]

    severe = [e for e in errors
              if not any(a in e for a in ALLOWED_ERROR_PATTERNS)]
    if severe:
        console_problems.append(
            {"route": name, "width": width, "theme": theme,
             "errors": severe[:6]})

    report.append({
        "route": name, "path": route, "landed": landed,
        "width": width, "theme": theme,
        "findings": findings,
    })

    if findings:
        shot = OUT_DIR / f"{name}_{width}_{theme}.png"
        page.screenshot(path=str(shot), full_page=False)

    flag = f"{len(findings)} findings" if findings else "clean"
    redirected = "" if landed == route else f"  [-> {landed}]"
    print(f"  {theme:5} {width:>5}px  {name:<11} {flag}{redirected}",
          flush=True)


def _unique_findings(report: list[dict]) -> tuple[dict[str, int], dict[tuple, dict]]:
    """Findings counted by kind, and folded into one slot per place."""
    by_kind: dict[str, int] = {}
    unique: dict[tuple, dict] = {}
    for entry in report:
        for f in entry["findings"]:
            by_kind[f["kind"]] = by_kind.get(f["kind"], 0) + 1
            key = (f["kind"], f["path"], f.get("other", ""))
            slot = unique.setdefault(key, {**f, "routes": set(), "widths": set()})
            slot["routes"].add(entry["route"])
            slot["widths"].add(entry["width"])
    return by_kind, unique


def _summarise(report: list[dict], console_problems: list[dict]) -> int:
    by_kind, unique = _unique_findings(report)

    print(f"\n{'=' * 72}\nFINDINGS by kind:")
    for kind, count in sorted(by_kind.items(), key=lambda kv: -kv[1]):
        print(f"  {kind:<20} {count:>4}")
    print(f"\nunique places: {len(unique)}")
    for slot in sorted(unique.values(), key=lambda s: (s["kind"], -len(s["widths"]))):
        routes = ",".join(sorted(slot["routes"]))
        widths = ",".join(str(w) for w in sorted(slot["widths"]))
        print(f"\n  [{slot['kind']}] {slot['path']}")
        if slot.get("text"):
            print(f"      text:   {slot['text']!r}")
        print(f"      {slot['detail']}")
        print(f"      pages: {routes}   widths: {widths}")

    if console_problems:
        print(f"\n{'=' * 72}\nCONSOLE/SERVER:")
        for c in console_problems:
            print(f"  {c['route']} {c['width']}px {c['theme']}: {c['errors']}")

    print(f"\nreport + screenshots: {OUT_DIR}")
    # The exit code has to carry the verdict, or `--all` reports OK for a run
    # that found something. Console/server errors count as well: a 5xx behind a
    # page that still renders is exactly the kind of thing that goes unnoticed.
    return 1 if (unique or console_problems) else 0


def run() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    script = (HERE / "audit_dom.js").read_text(encoding="utf-8")
    report: list[dict] = []
    console_problems: list[dict] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = quiet_context(browser, viewport={"width": WIDTHS[0], "height": HEIGHT})
        install_stubs(context)
        sign_in_or_die(context)

        page = context.new_page()
        errors = _collect_errors(page)

        for theme in ("light", "dark"):
            page.goto(f"{APP_URL}/", wait_until="domcontentloaded")
            page.evaluate("t => localStorage.setItem('mpa-theme', t)", theme)

            for name, route in ROUTES:
                for width in WIDTHS:
                    _audit_route(page, script, errors, theme=theme, name=name,
                                 route=route, width=width, report=report,
                                 console_problems=console_problems)

        browser.close()

    (OUT_DIR / "report.json").write_text(
        json.dumps({"report": report, "console": console_problems},
                   indent=2, ensure_ascii=False), encoding="utf-8")

    return _summarise(report, console_problems)

if __name__ == "__main__":
    sys.exit(run())
