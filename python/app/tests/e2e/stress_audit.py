"""Layout under content pressure — long names, many entries, both languages.

Every other probe feeds the app well-behaved data, and well-behaved data is
exactly what never breaks a layout. The live catalogue already holds
`hf.co/numind/NuExtract3-GGUF:Q8_0`; a pipeline may be called whatever someone
typed; German labels run longer than the English ones they were measured in.

So this runs the same DOM audit against a deliberately hostile catalogue:

  * model names near 60 characters, and one with no word break at all,
  * ten data states instead of three, with long pipeline names,
  * both locales, because a control sized for "Runs" has to hold "Läufe"
    and one sized for "Settings" has to hold "Einstellungen".

    uv run python tests/e2e/run_audit.py --stress
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from audit_context import quiet_context

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ui_audit import USER, PASSWORD, _model   # noqa: E402

APP_URL = os.environ.get("MPA_E2E_URL", "http://localhost:5273")
OUT_DIR = Path(os.environ.get("MPA_E2E_SHOT_DIR", tempfile.gettempdir())) / "mpa_stress"

ROUTES = [("home", "/"), ("agent", "/agent"), ("runs", "/runs"),
          ("pipelines", "/admin/pipelines?scope=default"), ("compare", "/compare")]
WIDTHS = [1920, 1400, 1100, 960]

# Names that actually turn up, plus the worst shapes they can take.
LONG = "hf.co/numind/NuExtract3-GGUF-Instruct-Long-Context-Edition:Q8_0-abliterated"
NOBREAK = "qwen3.8unslothabliteratedlongcontextinstructq8experimental:270b-q8_0"

CHAT = [
    _model("qwen3.8-unsloth:27b-q8_0", 29, loaded=True, in_use=True),
    _model(LONG, 12, in_use=True),
    _model(NOBREAK, 140, hint="Größer als der verfügbare Grafikspeicher dieses Knotens"),
    _model("hf.co/numind/NuExtract3-GGUF:Q8_0", 5, in_use=True),
    _model("paddleocr-vl", 2, vision=True, in_use=True),
] + [_model(f"füllmodell-{i}:{i}b", i) for i in range(3, 19)]

EMBED = [
    _model("nemotron-3-embed:8b", 10, loaded=True, in_use=True, embedding=True),
    _model("hf.co/Abiray/Nemotron-3-Embed-8B-GGUF-Multilingual:Q8_0", 9,
           embedding=True),
]

MODELS = {"models": CHAT, "embedding_models": EMBED,
          "default": "qwen3.8-unsloth:27b-q8_0",
          "ollama_awake": True, "source": "live"}

# Ten states, long pipeline names — the composer's data-state switch and the
# comparison columns both draw from this.
RUNS = []
for i in range(1, 11):
    RUNS.append({
        "run_id": i, "pipeline_id": 1 + (i % 3),
        "pipeline_name": ("Advanced Vollanalyse mit Strukturerkennung "
                          f"und Plausibilitätsprüfung {2026}-08-{i:02d}"),
        "number": i, "status": "done" if i < 9 else "running",
        "baseline": i == 1, "selectable": i < 9, "used": i == 2,
        "started_at": "2026-08-14T10:00:00Z",
        "finished_at": "2026-08-14T12:00:00Z" if i < 9 else None,
        "embed_model": LONG if i % 2 else "nemotron-3-embed:8b",
        "retrieval": "hybrid",
    })
CONFIGS = {"runs": RUNS, "used_run_id": 2,
           "configs": [{"id": 1, "name": "Standard", "embed_model": LONG,
                        "retrieval": "hybrid", "active": True}],
           "active_id": 1}

STUBS = {
    "**/api/models*": MODELS,
    "**/api/configs*": CONFIGS,
}


def install(context) -> None:
    def make(payload):
        body = json.dumps(payload)

        def handler(route, *_):
            route.fulfill(status=200, content_type="application/json", body=body)
        return handler
    for pattern, payload in STUBS.items():
        context.route(pattern, make(payload))


def run() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    script = (HERE / "audit_dom.js").read_text(encoding="utf-8")
    total = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = quiet_context(browser, viewport={"width": WIDTHS[0], "height": 1000})
        install(context)
        res = context.request.post(f"{APP_URL}/api/auth/register",
                                   data={"username": USER, "password": PASSWORD})
        if not res.ok:
            context.request.post(f"{APP_URL}/api/auth/login",
                                 data={"username": USER, "password": PASSWORD})
        page = context.new_page()

        for lang in ("de", "en-US"):
            page.goto(f"{APP_URL}/", wait_until="load", timeout=20000)
            page.evaluate("l => localStorage.setItem('mpa-language', l)", lang)

            for name, route in ROUTES:
                for width in WIDTHS:
                    page.set_viewport_size({"width": width, "height": 1000})
                    try:
                        page.goto(f"{APP_URL}{route}", wait_until="load", timeout=20000)
                    except Exception as exc:                # noqa: BLE001
                        print(f"  {lang:5} {name:<11} {width:>5}px  NOT LOADED "
                              f"({type(exc).__name__})", flush=True)
                        continue
                    page.wait_for_timeout(1000)

                    findings = page.evaluate(script)["findings"]
                    total += len(findings)
                    state = "clean" if not findings else f"{len(findings)} FINDINGS"
                    print(f"  {lang:5} {name:<11} {width:>5}px  {state}", flush=True)
                    for f in findings[:4]:
                        print(f"        [{f['kind']}] {f['path']}")
                        print(f"          {f['detail']}")
                    if findings:
                        page.screenshot(
                            path=str(OUT_DIR / f"{lang}_{name}_{width}.png"))

        browser.close()

    print(f"\n{'=' * 66}")
    print("extreme values: the layout holds" if not total else f"{total} findings")
    print(f"screenshots: {OUT_DIR}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(run())
