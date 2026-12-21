"""Keyboard reachability and focus visibility.

A tool people work in all day gets used from the keyboard, and two failures
make that impossible without ever showing up in a screenshot:

  * a control that Tab never reaches — mouse-only, invisible to anyone
    navigating by key,
  * a control that Tab reaches but that does not SHOW it has focus, which
    leaves the user typing blind.

The walk presses Tab until the focus returns to where it started (or a
generous cap), recording what it lands on and whether that element paints a
focus indicator. Real Tab presses, not element.focus() — `:focus-visible`
only applies to keyboard interaction, and it is the rule Tailwind's
`focus-visible:ring-*` hangs on, so a scripted focus would report every
control as invisible.

    uv run python tests/e2e/run_audit.py --keyboard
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
OUT_DIR = Path(os.environ.get("MPA_E2E_SHOT_DIR", tempfile.gettempdir())) / "mpa_keyboard"

ROUTES = [("agent", "/agent"), ("runs", "/runs"),
          ("pipelines", "/admin/pipelines?scope=default"), ("users", "/admin/users"),
          ("projects", "/admin/projects"),
          ("plan", "/compare/catalogs/plan")]

# Generous: the pipeline canvas alone is 40-odd focusable nodes, and the walk
# has to come all the way back round to prove it cycled rather than ran out.
MAX_TABS = 180

# What the focused element looks like, and whether it shows focus at all.
FOCUS_PROBE = """
() => {
    const el = document.activeElement;
    if (!el || el === document.body) return null;
    // Anything Tab lands on that was not stamped as a candidate (a canvas node,
    // a scroll container) still needs a stable identity, or the cycle check
    // cannot tell two of them apart.
    if (!el.dataset.kbdAudit) {
        window.__kbdN = (window.__kbdN || 1000) + 1;
        el.dataset.kbdAudit = `x${window.__kbdN}`;
    }
    const st = getComputedStyle(el);
    const name = (el.getAttribute('aria-label')
        || (el.textContent || '').replace(/\\s+/g, ' ').trim()
        || el.getAttribute('placeholder') || '').slice(0, 40);
    const r = el.getBoundingClientRect();

    // A focus indicator is an outline or a ring (box-shadow); Tailwind's
    // focus-visible:ring-* lands in boxShadow.
    const paints = (n) => {
        const s = getComputedStyle(n);
        return (s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0)
            || (s.boxShadow && s.boxShadow !== 'none');
    };
    // The ring may belong to a WRAPPER rather than the control: the composer
    // frames its textarea with focus-within:ring-3, which is a perfectly
    // visible focus — just not painted on the focused element. So the nearest
    // :focus-within ancestor counts too.
    let indicator = paints(el);
    if (!indicator) {
        for (let n = el.parentElement, hops = 0; n && hops < 4; n = n.parentElement, hops++) {
            if (n.matches(':focus-within') && paints(n)) { indicator = true; break; }
        }
    }
    return {
        tag: el.tagName.toLowerCase(),
        role: el.getAttribute('role') || '',
        name,
        key: el.dataset.kbdAudit || `?:${el.tagName.toLowerCase()}:${name}`,
        visible: r.width > 4 && r.height > 4,
        offscreen: r.right < 0 || r.left > innerWidth || r.bottom < 0 || r.top > innerHeight,
        indicator,
        tabindex: el.getAttribute('tabindex'),
    };
}
"""

# Every control the page offers, to compare against what Tab actually reached.
#
# Each one is STAMPED with an id first. Identifying a control by its position
# does not survive the walk: tabbing through a scroll area scrolls it, every
# following rect moves, and the cycle then never closes on a key it has already
# seen — which made the last two entries of a long list look unreachable.
ALL_CONTROLS = """
() => Array.from(document.querySelectorAll(
        "button, a[href], input, select, textarea, [role='button'], [role='combobox'], [role='switch'], [role='tab']"))
    .filter((el) => {
        const st = getComputedStyle(el);
        if (st.display === 'none' || st.visibility === 'hidden') return false;
        if (el.closest("[aria-hidden='true']")) return false;
        const r = el.getBoundingClientRect();
        if (r.width < 4 || r.height < 4) return false;      // sr-only
        // A roving tabindex is correct ARIA, not a gap: in a tablist or a
        // radiogroup exactly one member is tabbable and the arrow keys move
        // between them, so the others carry tabindex="-1" ON PURPOSE.
        if (el.getAttribute('tabindex') === '-1') return false;
        // The pipeline canvas is its own interaction surface: vue-flow moves
        // between nodes on the canvas rather than through the page's tab order,
        // and a graph of forty nodes in that order would bury every control
        // after it. Nodes are reached by clicking or by the canvas itself.
        if (el.closest('.vue-flow__node, .vue-flow__edge')) return false;
        return true;
    })
    .map((el, i) => {
        const name = (el.getAttribute('aria-label')
            || (el.textContent || '').replace(/\\s+/g, ' ').trim()
            || el.getAttribute('placeholder') || '').slice(0, 40);
        el.dataset.kbdAudit = `c${i}`;
        return {
            key: `c${i}`,
            name, tag: el.tagName.toLowerCase(),
            disabled: el.hasAttribute('disabled') || el.getAttribute('aria-disabled') === 'true',
            tabindex: el.getAttribute('tabindex'),
        };
    })
"""


def _tab_through(page) -> tuple[list[dict], list[dict], set]:
    """Tab round the page once: the stops reached, those without a visible
    focus, and the keys seen."""
    reached, no_indicator, seen = [], [], set()
    for _ in range(MAX_TABS):
        page.keyboard.press("Tab")
        stop = page.evaluate(FOCUS_PROBE)
        if stop is None:
            continue
        if stop["key"] in seen:
            break                       # cycled back — full round done
        seen.add(stop["key"])
        reached.append(stop)
        if not stop["indicator"] and stop["visible"]:
            no_indicator.append(stop)
    return reached, no_indicator, seen


def _audit_route(page, name: str, problems: list[str], report: list) -> None:
    """One loaded route: every enabled control reached by Tab, every stop
    with a visible focus, no positive tabindex."""
    controls = page.evaluate(ALL_CONTROLS)
    page.evaluate("() => document.body.focus()")

    reached, no_indicator, seen = _tab_through(page)

    enabled = [c for c in controls if not c["disabled"]]
    missed = [c for c in enabled if c["key"] not in seen]
    positive = [c for c in controls
                if c["tabindex"] and c["tabindex"].isdigit()
                and int(c["tabindex"]) > 0]

    for c in missed:
        problems.append(f"{name}: never reached by Tab — "
                        f"{c['tag']} {c['name']!r}")
    for f in no_indicator:
        problems.append(f"{name}: no visible focus — "
                        f"{f['tag']} {f['name']!r}")
    for c in positive:
        problems.append(f"{name}: positive tabindex={c['tabindex']} — "
                        f"{c['tag']} {c['name']!r}")

    report.append({"route": name, "reached": len(reached),
                   "controls": len(enabled), "missed": len(missed),
                   "noIndicator": len(no_indicator)})
    issues = len(missed) + len(no_indicator) + len(positive)
    state = "clean" if not issues else f"{issues} FINDINGS"
    print(f"  {name:<11} {len(reached):>3} of "
          f"{len(enabled):>3} controls reached by Tab   {state}", flush=True)


def _print_problems(problems: list[str]) -> None:
    print(f"\n{'=' * 70}")
    if problems:
        print(f"{len(problems)} findings:")
        for p_ in problems[:40]:
            print(f"  - {p_}")
        if len(problems) > 40:
            print(f"  … and {len(problems) - 40} more")
    else:
        print("keyboard: everything reachable, focus visible everywhere")


def run() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []
    report = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = quiet_context(browser, viewport={"width": 1600, "height": 1000})
        install_stubs(context)
        res = context.request.post(f"{APP_URL}/api/auth/register",
                                   data={"username": USER, "password": PASSWORD})
        if not res.ok:
            context.request.post(f"{APP_URL}/api/auth/login",
                                 data={"username": USER, "password": PASSWORD})

        page = context.new_page()

        for name, route in ROUTES:
            try:
                page.goto(f"{APP_URL}{route}", wait_until="load", timeout=20000)
            except Exception as exc:                        # noqa: BLE001
                print(f"  {name:<11} NOT LOADED: {exc}", flush=True)
                continue
            page.wait_for_timeout(1200)
            _audit_route(page, name, problems, report)

        browser.close()

    (OUT_DIR / "keyboard.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    _print_problems(problems)
    return 1 if problems else 0

if __name__ == "__main__":
    sys.exit(run())
