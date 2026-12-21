"""The dialogs — the surfaces the route sweep deliberately skips.

ui_audit.py excludes overlays: a dialog legitimately covers the controls it
dims, so counting that as an overlap would drown the report. But a dialog has
its own inside, and this project has been bitten there before (the release
dialog once had three zones where the wheel went nowhere). So this opens each
dialog reachable from the rail and audits ITS box: controls that leave it,
controls covering each other, controls without a name — and the scroll rule the
house learnt the hard way, ONE scroller per dialog.

The dialogs are opened BY NAME (get_by_role("button", name=…)), which is only
possible because the rail buttons carry an accessible name. That is the same
fix this run added, used as a testing handle.

    uv run python tests/e2e/run_audit.py --dialogs
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from audit_context import quiet_context

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from ui_audit import USER, PASSWORD, install_stubs, sign_in_or_die   # noqa: E402

APP_URL = os.environ.get("MPA_E2E_URL", "http://localhost:5273")
OUT_DIR = Path(os.environ.get("MPA_E2E_SHOT_DIR", tempfile.gettempdir())) / "mpa_dialogs"

# Rail button name (matched in the German UI) -> what the dialog is called in
# the report and in screenshot names.
DIALOGS = [
    ("Einstellungen", "settings"),
    ("Verlauf", "history"),
]

WIDTHS = [1600, 1280, 1024]

DIALOG_PROBE = """
() => {
    const dlg = document.querySelector("[role='dialog']");
    if (!dlg) return { found: false };
    const b = dlg.getBoundingClientRect();
    const vw = document.documentElement.clientWidth;
    const vh = document.documentElement.clientHeight;

    const vis = (el) => {
        const st = getComputedStyle(el);
        if (st.display === 'none' || st.visibility === 'hidden') return false;
        const r = el.getBoundingClientRect();
        return r.width > 4 && r.height > 4;   // sr-only is 1x1, see audit_dom.js
    };
    const name = (el) => {
        const aria = (el.getAttribute('aria-label') || '').trim();
        if (aria) return aria;
        const txt = (el.textContent || '').replace(/\\s+/g, ' ').trim();
        return txt || '';
    };
    const path = (el) => {
        const parts = [];
        for (let n = el; n && n.nodeType === 1 && parts.length < 3; n = n.parentElement) {
            let s = n.tagName.toLowerCase();
            const cls = (n.getAttribute('class') || '').split(/\\s+/)
                .filter(Boolean).slice(0, 2).join('.');
            if (cls) s += '.' + cls;
            parts.unshift(s);
        }
        return parts.join(' > ');
    };

    const controls = Array.from(
        dlg.querySelectorAll("button, a[href], input, textarea, [role='button'], [role='combobox'], [role='switch']"))
        .filter(vis);

    const findings = [];

    // 1. Does the dialog itself fit the window?
    if (b.right > vw + 2 || b.left < -2 || b.bottom > vh + 2 || b.top < -2) {
        findings.push({ kind: 'dialog-offscreen', detail:
            `dialog ${Math.round(b.width)}x${Math.round(b.height)} does not fit the window ${vw}x${vh}` });
    }

    // 2. Controls leaving the dialog box.
    for (const el of controls) {
        const r = el.getBoundingClientRect();
        const out = Math.round(Math.max(r.right - b.right, b.left - r.left));
        if (out > 2) {
            findings.push({ kind: 'control-outside', detail:
                `${name(el) || path(el)} sits ${out} px outside the dialog` });
        }
    }

    // 3. Controls covering each other (placed ones excluded, as in audit_dom).
    const placed = (el) => ['absolute','fixed','sticky'].includes(getComputedStyle(el).position);
    for (let i = 0; i < controls.length; i++) {
        for (let j = i + 1; j < controls.length; j++) {
            const a = controls[i], c = controls[j];
            if (a.contains(c) || c.contains(a)) continue;
            if (placed(a) || placed(c)) continue;
            const ra = a.getBoundingClientRect(), rc = c.getBoundingClientRect();
            const ox = Math.min(ra.right, rc.right) - Math.max(ra.left, rc.left);
            const oy = Math.min(ra.bottom, rc.bottom) - Math.max(ra.top, rc.top);
            if (ox > 3 && oy > 3) {
                findings.push({ kind: 'overlap', detail:
                    `${name(a) || path(a)} overlaps ${name(c) || path(c)}` });
            }
        }
    }

    // 4. Unnamed controls.
    for (const el of controls) {
        if (el.matches('input, textarea')) continue;
        if (!name(el)) {
            findings.push({ kind: 'unnamed-control', detail:
                `button without a label: ${path(el)}` });
        }
    }

    // 5. One scroller per dialog — nested scroll areas latch the wheel and the
    //    user gets stuck (the lesson of an earlier release dialog).
    const scrollers = Array.from(dlg.querySelectorAll('*')).filter((el) => {
        const st = getComputedStyle(el);
        const scrolls = ['auto','scroll'].includes(st.overflowY);
        return scrolls && el.scrollHeight > el.clientHeight + 4 && vis(el);
    });
    if (scrollers.length > 1) {
        // Nested is the problem; two siblings are merely unusual.
        for (const outer of scrollers) {
            for (const inner of scrollers) {
                if (outer !== inner && outer.contains(inner)) {
                    findings.push({ kind: 'nested-scroller', detail:
                        `scroll area inside a scroll area: ${path(inner)} in ${path(outer)}` });
                }
            }
        }
    }

    return {
        found: true,
        width: Math.round(b.width), height: Math.round(b.height),
        controls: controls.length,
        scrollers: scrollers.length,
        findings,
    };
}
"""


def open_dialog(page: Page, button_name: str) -> bool:
    button = page.get_by_role("button", name=button_name)
    if button.count() == 0:
        return False
    button.first.click()
    try:
        page.wait_for_selector("[role='dialog']", timeout=4000)
    except Exception:   # noqa: BLE001
        return False
    page.wait_for_timeout(600)
    return True


def run() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    problems = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = quiet_context(browser, viewport={"width": WIDTHS[0], "height": 900})
        install_stubs(context)
        sign_in_or_die(context)

        page = context.new_page()

        for label, slug in DIALOGS:
            for width in WIDTHS:
                page.set_viewport_size({"width": width, "height": 900})
                page.goto(f"{APP_URL}/agent", wait_until="load", timeout=20000)
                page.wait_for_timeout(1200)

                if not open_dialog(page, label):
                    print(f"  {slug:<10} {width:>5}px  NOT OPENED (button {label!r} "
                          f"not found by its name)", flush=True)
                    problems += 1
                    continue

                probe = page.evaluate(DIALOG_PROBE)
                if not probe.get("found"):
                    print(f"  {slug:<10} {width:>5}px  no dialog in the DOM", flush=True)
                    problems += 1
                    continue

                findings = probe["findings"]
                problems += len(findings)
                state = "clean" if not findings else f"{len(findings)} FINDINGS"
                print(f"  {slug:<10} {width:>5}px  {probe['width']}x{probe['height']}, "
                      f"{probe['controls']} controls, "
                      f"{probe['scrollers']} scroll area(s)  {state}", flush=True)
                for f in findings:
                    print(f"        [{f['kind']}] {f['detail']}", flush=True)

                page.screenshot(path=str(OUT_DIR / f"{slug}_{width}.png"))
                page.keyboard.press("Escape")
                page.wait_for_timeout(300)

        browser.close()

    print(f"\n{'=' * 60}")
    print("dialogs: all clean" if not problems else f"{problems} findings")
    print(f"screenshots: {OUT_DIR}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(run())
