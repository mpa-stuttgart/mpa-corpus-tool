"""The tool on a phone — is it usable, and where does it stop being usable?

This is not the surface the tool was designed for: three research columns, a
pipeline canvas and a PDF reader are desktop shapes. The question is therefore
not "is it perfect on a phone" but "what actually breaks", so that reading a
report or asking the agent from a phone is either possible or knowingly not.

Checked per device, in both orientations:

  * the page must not scroll HORIZONTALLY — the one thing that makes a mobile
    page feel broken rather than cramped,
  * touch targets: 24x24 is the hard line (WCAG 2.5.8 AA), 44x44 the
    recommendation (2.5.5 AAA), reported but not enforced,
  * text below the house's 11 px caption size, i.e. outliers rather than the
    house style (WCAG asks that text scale, not that it start large — that is
    what the zoom probe checks),
  * plus the standard DOM audit (controls out of the box, overlaps, unnamed
    controls) at phone width.

    uv run python tests/e2e/run_audit.py --mobile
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
from ui_audit import USER, PASSWORD, install_stubs, sign_in_or_die   # noqa: E402

APP_URL = os.environ.get("MPA_E2E_URL", "http://localhost:5273")
OUT_DIR = Path(os.environ.get("MPA_E2E_SHOT_DIR", tempfile.gettempdir())) / "mpa_mobile"

# Real devices rather than invented widths: the viewport, the pixel ratio and
# the touch flag together decide what the layout does.
DEVICES = [
    ("iPhone 13", 390, 844),
    ("Pixel 7", 412, 915),
    ("iPhone SE", 375, 667),      # the small end still in use
]
ROUTES = [("home", "/"), ("agent", "/agent"), ("runs", "/runs"),
          ("projects", "/admin/projects")]

# Two thresholds, both from WCAG rather than invented: 2.5.5 (AAA) asks for
# 44x44, 2.5.8 (AA) for 24x24. A wide, flat filter chip (113x28) clears AA
# comfortably and is easy to hit despite failing AAA — reporting it as a defect
# would bury the ones that matter, so AA is the hard line and AAA the note.
TARGET_MIN = 44      # WCAG 2.5.5 (AAA) — the recommendation
TARGET_HARD = 24     # WCAG 2.5.8 (AA) — below this it is a real mis-tap risk

MOBILE_PROBE = """
() => {
    const de = document.documentElement;
    const vw = de.clientWidth;

    const vis = (el) => {
        const st = getComputedStyle(el);
        if (st.display === 'none' || st.visibility === 'hidden') return false;
        if (el.closest("[aria-hidden='true']")) return false;
        const r = el.getBoundingClientRect();
        // sr-only is a 1x1 clipped box — invisible by design, and it would
        // otherwise be reported as the smallest touch target on the page.
        return r.width > 4 && r.height > 4;
    };
    const name = (el) => (el.getAttribute('aria-label')
        || (el.textContent || '').replace(/\\s+/g, ' ').trim() || el.tagName).slice(0, 32);

    // 1. Horizontal page scroll.
    const hscroll = Math.max(0, de.scrollWidth - de.clientWidth);

    // 2. What sticks out to the right, if anything does.
    const stickingOut = [];
    if (hscroll > 1) {
        for (const el of document.querySelectorAll('*')) {
            if (!vis(el)) continue;
            const r = el.getBoundingClientRect();
            if (r.right > vw + 2 && r.width < vw * 1.5) {
                stickingOut.push({ name: name(el),
                    cls: (el.getAttribute('class') || '').slice(0, 70),
                    over: Math.round(r.right - vw) });
                if (stickingOut.length >= 6) break;
            }
        }
    }

    // 3. Touch targets.
    const small = [], tiny = [];
    for (const el of document.querySelectorAll(
            "button, a[href], [role='button'], [role='switch'], [role='tab'], input, select")) {
        if (!vis(el)) continue;
        const r = el.getBoundingClientRect();
        const side = Math.min(r.width, r.height);
        if (side < TARGET_HARD_JS) tiny.push({ name: name(el), size: `${Math.round(r.width)}x${Math.round(r.height)}` });
        else if (side < TARGET_MIN_JS) small.push({ name: name(el), size: `${Math.round(r.width)}x${Math.round(r.height)}` });
    }

    // 4. Text below the house minimum.
    //
    // 11px is this app's size for secondary captions and appears in twenty-odd
    // places by design; WCAG sets no minimum font size at all — it asks that
    // text SCALE, which the zoom probe verifies to 200 %. So the line is drawn
    // under the house size: anything smaller is an outlier that slipped in,
    // which is what this should report.
    const smallText = new Set();
    for (const el of document.querySelectorAll('span, p, div, li, td, label, h1, h2, h3')) {
        if (el.children.length || !vis(el)) continue;
        const txt = (el.textContent || '').trim();
        if (txt.length < 4) continue;
        const px = parseFloat(getComputedStyle(el).fontSize);
        if (px && px < 11) smallText.add(`${px}px: ${txt.slice(0, 30)}`);
    }

    return {
        vw, hscroll, stickingOut,
        tiny: tiny.slice(0, 10), tinyCount: tiny.length,
        small, smallCount: small.length,
        smallText: Array.from(smallText),
        smallTextCount: smallText.size,
    };
}
"""


def _issues_of(r: dict) -> list[str]:
    issues = []
    if r["hscroll"] > 1:
        issues.append(f"scrolls sideways +{r['hscroll']}px")
    if r["tinyCount"]:
        issues.append(f"{r['tinyCount']} targets below WCAG AA "
                      f"({TARGET_HARD}px)")
    if r["smallCount"]:
        issues.append(f"{r['smallCount']} below the {TARGET_MIN}px "
                      f"recommendation")
    if r["smallTextCount"]:
        issues.append(f"{r['smallTextCount']}x text below 11px")
    return issues


def _audit_route(page, probe: str, *, dev: str, orient: str, name: str,
                 vw: int, vh: int, report: list) -> int:
    """One loaded route on one device and orientation; its hard findings."""
    r = page.evaluate(probe)
    issues = _issues_of(r)
    # Only the hard failures decide the verdict; the AAA
    # recommendation and small print are reported, not enforced.
    problems = (1 if r["hscroll"] > 1 else 0) + r["tinyCount"]

    state = "clean" if not issues else " | ".join(issues)
    print(f"  {dev:<10} {orient:<9} {name:<10} {vw}x{vh}  {state}",
          flush=True)
    for s in r["stickingOut"][:3]:
        print(f"        out +{s['over']}px: {s['name']} [{s['cls']}]")
    for t in r["tiny"][:4]:
        print(f"        small {t['size']}: {t['name']}")
    # The full list only once per page (portrait on the first device): it
    # is the work list for the fixes.
    if dev == DEVICES[0][0] and orient == "portrait":
        for s in r["small"]:
            print(f"        below 44px  {s['size']:>9}  {s['name']}")
        for t in r["smallText"]:
            print(f"        tiny text   {t}")

    report.append({"device": dev, "orientation": orient,
                   "route": name, **r})
    page.screenshot(path=str(
        OUT_DIR / f"{dev.replace(' ', '')}_{orient}_{name}.png"),
        full_page=False)
    return problems


def run() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    probe = (MOBILE_PROBE.replace("TARGET_HARD_JS", str(TARGET_HARD))
                         .replace("TARGET_MIN_JS", str(TARGET_MIN)))
    report, problems = [], 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        for dev, w, h in DEVICES:
            for orient, (vw, vh) in (("portrait", (w, h)), ("landscape", (h, w))):
                context = quiet_context(browser, 
                    viewport={"width": vw, "height": vh},
                    device_scale_factor=3, is_mobile=True, has_touch=True,
                )
                install_stubs(context)
                sign_in_or_die(context)
                page = context.new_page()

                for name, route in ROUTES:
                    try:
                        page.goto(f"{APP_URL}{route}", wait_until="load", timeout=20000)
                    except Exception as exc:                # noqa: BLE001
                        print(f"  {dev:<10} {orient:<9} {name:<10} NOT LOADED: "
                              f"{type(exc).__name__}", flush=True)
                        continue
                    page.wait_for_timeout(1100)
                    problems += _audit_route(page, probe, dev=dev, orient=orient,
                                             name=name, vw=vw, vh=vh, report=report)

                context.close()

        browser.close()

    (OUT_DIR / "mobile.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n{'=' * 70}")
    print("phone: no hard findings" if not problems
          else f"{problems} hard findings (sideways scroll / targets below {TARGET_HARD}px)")
    print(f"screenshots: {OUT_DIR}")
    return 1 if problems else 0

if __name__ == "__main__":
    sys.exit(run())
