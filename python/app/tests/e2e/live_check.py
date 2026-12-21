"""A read-only look at the DEPLOYED instance, against the real API.

Every other probe runs against a hermetic scratch backend with stubbed
catalogues, which is what makes them repeatable — and also what keeps them one
step away from the thing users actually open. This one points the same DOM
audit at the deployment and changes nothing there: no sign-in (an audit account
on a live instance is litter), no writes, only the surfaces an anonymous
visitor sees.

    MPA_LIVE=https://recherche.example.org uv run python tests/e2e/live_check.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
LIVE = os.environ.get("MPA_LIVE", "https://recherche.example.org")
OUT_DIR = Path(os.environ.get("MPA_E2E_SHOT_DIR", tempfile.gettempdir())) / "mpa_live"

# Anonymous routes only — the admin ones bounce to home without a session, and
# signing in is exactly what this must not do.
ROUTES = [("home", "/"), ("agent", "/agent"), ("styleguide", "/styleguide")]
WIDTHS = [1920, 1440, 1100]


def run() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    script = (HERE / "audit_dom.js").read_text(encoding="utf-8")
    total, errors_seen = 0, []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_context(viewport={"width": 1920, "height": 1000}).new_page()
        page.on("pageerror", lambda e: errors_seen.append(str(e)))
        page.on("response", lambda r: errors_seen.append(f"HTTP {r.status} {r.url}")
                if r.status >= 500 else None)

        for name, route in ROUTES:
            for width in WIDTHS:
                page.set_viewport_size({"width": width, "height": 1000})
                try:
                    page.goto(f"{LIVE}{route}", wait_until="load", timeout=30000)
                except Exception as exc:                    # noqa: BLE001
                    print(f"  {name:<11} {width:>5}px  NOT REACHABLE: "
                          f"{type(exc).__name__}", flush=True)
                    return 2
                page.wait_for_timeout(1500)

                result = page.evaluate(script)
                findings = result["findings"]
                total += len(findings)
                state = "clean" if not findings else f"{len(findings)} FINDINGS"
                print(f"  {name:<11} {width:>5}px  {state}", flush=True)
                for f in findings[:4]:
                    print(f"        [{f['kind']}] {f['path']} — {f['detail']}")
                page.screenshot(path=str(OUT_DIR / f"live_{name}_{width}.png"))

        browser.close()

    severe = [e for e in errors_seen if "/api/auth/me" not in e]
    print(f"\n{'=' * 60}")
    print(f"LIVE {LIVE}")
    print("layout: clean" if not total else f"layout: {total} findings")
    print("console/server: clean" if not severe else f"console/server: {severe[:4]}")
    print(f"screenshots: {OUT_DIR}")
    return 1 if (total or severe) else 0


if __name__ == "__main__":
    sys.exit(run())
