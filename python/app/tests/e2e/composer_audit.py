"""The composer under width pressure — the row reported as broken.

The composer lives in one of up to three research columns, so its real width is
not the window's: with the reader and the sources open beside it, a 1600px
window gives it about 450px. This walks that range down to the point where the
row must break into two, and asks the box itself rather than the window:

  * does any control leave the composer box (the literal report: "the buttons
    do not stay in the box"),
  * do two controls cover each other,
  * does the filter bar's "+" end up underneath the send button.

Every switch is forced visible through the stubs of ui_audit (book,
data-state, model picker), because the row only overflows when it is full.

    uv run python tests/e2e/run_audit.py --composer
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

from ui_audit import USER, PASSWORD, install_stubs   # noqa: E402

APP_URL = os.environ.get("MPA_E2E_URL", "http://localhost:5273")
OUT_DIR = Path(os.environ.get("MPA_E2E_SHOT_DIR", tempfile.gettempdir())) / "mpa_composer"

# From a comfortable single column down to the narrowest a docked column ever
# gets. 420 is roughly a third of a 1440px window minus the rail.
WIDTHS = [1400, 1100, 900, 760, 640, 560, 480, 420]

COMPOSER_PROBE = """
() => {
    // The composer box: the rounded frame that holds input and controls.
    const box = document.querySelector('.rounded-xl.border.border-input')
        || document.querySelector('[class*="rounded-xl"][class*="border-input"]');
    if (!box) return { found: false };

    const b = box.getBoundingClientRect();
    const controls = Array.from(box.querySelectorAll(
        "button, [role='combobox'], [role='button']"))
        .filter((el) => {
            const st = getComputedStyle(el);
            if (st.display === 'none' || st.visibility === 'hidden') return false;
            const r = el.getBoundingClientRect();
            return r.width > 0.5 && r.height > 0.5;
        });

    const name = (el) =>
        (el.getAttribute('aria-label') || el.textContent || '').replace(/\\s+/g, ' ').trim()
        || el.className.split(/\\s+/)[0] || 'control';

    const escapes = [];
    for (const el of controls) {
        const r = el.getBoundingClientRect();
        const outRight = Math.round(r.right - b.right);
        const outLeft = Math.round(b.left - r.left);
        const outBottom = Math.round(r.bottom - b.bottom);
        if (outRight > 1 || outLeft > 1 || outBottom > 1) {
            escapes.push({
                control: name(el),
                right: outRight > 1 ? outRight : 0,
                left: outLeft > 1 ? outLeft : 0,
                bottom: outBottom > 1 ? outBottom : 0,
            });
        }
    }

    const overlaps = [];
    for (let i = 0; i < controls.length; i++) {
        for (let j = i + 1; j < controls.length; j++) {
            const a = controls[i], c = controls[j];
            if (a.contains(c) || c.contains(a)) continue;
            const ra = a.getBoundingClientRect(), rc = c.getBoundingClientRect();
            const ox = Math.min(ra.right, rc.right) - Math.max(ra.left, rc.left);
            const oy = Math.min(ra.bottom, rc.bottom) - Math.max(ra.top, rc.top);
            if (ox > 3 && oy > 3) {
                overlaps.push({ a: name(a), b: name(c),
                                px: `${Math.round(ox)}x${Math.round(oy)}` });
            }
        }
    }

    // How many rows the control strip broke into — the intended answer to a
    // narrow column is "two", never "one that overflows".
    const tops = new Set(controls.map((el) =>
        Math.round(el.getBoundingClientRect().top)));

    return {
        found: true,
        boxWidth: Math.round(b.width),
        controls: controls.length,
        rows: tops.size,
        names: controls.map(name),
        escapes,
        overlaps,
    };
}
"""


def run() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    results = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = quiet_context(browser, viewport={"width": WIDTHS[0], "height": 900})
        install_stubs(context)
        res = context.request.post(f"{APP_URL}/api/auth/register",
                                   data={"username": USER, "password": PASSWORD})
        if not res.ok:
            context.request.post(f"{APP_URL}/api/auth/login",
                                 data={"username": USER, "password": PASSWORD})

        page = context.new_page()
        page.goto(f"{APP_URL}/agent", wait_until="load", timeout=20000)
        page.wait_for_timeout(1200)

        bad = 0
        for width in WIDTHS:
            page.set_viewport_size({"width": width, "height": 900})
            page.wait_for_timeout(500)
            probe = page.evaluate(COMPOSER_PROBE)

            if not probe.get("found"):
                print(f"  {width:>5}px  composer not found")
                continue

            results.append({"width": width, **probe})
            problems = len(probe["escapes"]) + len(probe["overlaps"])
            bad += problems
            state = "clean" if not problems else f"{problems} PROBLEMS"
            print(f"  {width:>5}px  box {probe['boxWidth']:>4}px  "
                  f"{probe['controls']} controls in {probe['rows']} row(s)  "
                  f"{state}", flush=True)
            for e in probe["escapes"]:
                where = ", ".join(f"{k}={v}" for k, v in e.items()
                                  if k != "control" and v)
                print(f"           OUT: {e['control']} ({where} px)")
            for o in probe["overlaps"]:
                print(f"           OVERLAP: {o['a']} / {o['b']} ({o['px']} px)")

            page.screenshot(path=str(OUT_DIR / f"composer_{width}.png"))

        browser.close()

    (OUT_DIR / "composer.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nnarrowest box: {min(r['boxWidth'] for r in results)}px" if results else "")
    print(f"screenshots: {OUT_DIR}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(run())
