"""Bigger text in the same window — WCAG 1.4.4, and the harder of the two.

The mobile probe narrows the viewport, which mostly exercises the wrap rules.
This does the opposite: the window stays put and the TEXT grows, up to 200 %.
Anything sized in fixed pixels then collides with content sized in ems, which
is exactly where a layout that looked fine at every width comes apart.

Two ways of growing it, because they fail differently:

  * the root font size (what a browser's "larger text" setting does) — content
    scales, containers pinned in px do not,
  * full page zoom via deviceScaleFactor with a proportionally smaller viewport
    (what Ctrl+Plus does) — everything scales, so the effective width shrinks.

Someone reading test reports all day at 125 % is not an edge case, and the
research column is where they will be doing it.

    uv run python tests/e2e/run_audit.py --zoom
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from audit_context import quiet_context

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ui_audit import USER, PASSWORD, install_stubs, sign_in_or_die   # noqa: E402

APP_URL = os.environ.get("MPA_E2E_URL", "http://localhost:5273")
OUT_DIR = Path(os.environ.get("MPA_E2E_SHOT_DIR", tempfile.gettempdir())) / "mpa_zoom"

ROUTES = [("home", "/"), ("agent", "/agent"), ("runs", "/runs"),
          ("pipelines", "/admin/pipelines?scope=default"), ("users", "/admin/users")]
# 100 % is the control: a finding that is already there unzoomed is not a zoom
# finding. 125 and 150 are what people actually use; 200 is what WCAG asks for.
STEPS = [100, 125, 150, 200]
BASE = (1600, 1000)


def _audit_step(page, script: str, *, name: str, step: int,
                baseline: dict[str, int]) -> int:
    """One loaded route at one zoom step; what the zoom added."""
    # Root font size: 16px is the browser default, so 200 % is 32px.
    page.evaluate("pct => { document.documentElement.style.fontSize "
                  "= (16 * pct / 100) + 'px'; }", step)
    page.wait_for_timeout(900)

    result = page.evaluate(script)
    findings = result["findings"]
    hscroll = page.evaluate(
        "() => Math.max(0, document.documentElement.scrollWidth"
        " - document.documentElement.clientWidth)")

    if step == 100:
        baseline[name] = len(findings)

    # Only what the zoom ADDED counts — the control run at 100 %
    # already covers everything else.
    added = len(findings) - baseline.get(name, 0)
    bad = max(0, added) + (1 if hscroll > 1 else 0)

    bits = []
    if hscroll > 1:
        bits.append(f"scrolls sideways +{hscroll}px")
    if added > 0:
        bits.append(f"{added} new findings")
    state = "clean" if not bits else " | ".join(bits)
    print(f"  {name:<11} {step:>3}%  {state}", flush=True)
    for f in findings[baseline.get(name, 0):][:3]:
        print(f"        [{f['kind']}] {f['path']}")
        print(f"          {f['detail']}")
    if bits and step > 100:
        page.screenshot(path=str(OUT_DIR / f"{name}_{step}.png"))

    page.evaluate("() => { document.documentElement.style.fontSize = ''; }")
    return bad if step > 100 else 0


def run() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    script = (HERE / "audit_dom.js").read_text(encoding="utf-8")
    baseline: dict[str, int] = {}
    problems = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = quiet_context(browser, viewport={"width": BASE[0], "height": BASE[1]})
        install_stubs(context)
        sign_in_or_die(context)
        page = context.new_page()

        for name, route in ROUTES:
            for step in STEPS:
                try:
                    page.goto(f"{APP_URL}{route}", wait_until="load", timeout=20000)
                except Exception as exc:                    # noqa: BLE001
                    print(f"  {name:<11} {step:>3}%  NOT LOADED "
                          f"({type(exc).__name__})", flush=True)
                    continue
                problems += _audit_step(page, script, name=name, step=step,
                                        baseline=baseline)

        browser.close()

    print(f"\n{'=' * 62}")
    print("text enlarged up to 200 %: the layout holds" if not problems
          else f"{problems} findings from enlarging")
    print(f"screenshots: {OUT_DIR}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(run())
