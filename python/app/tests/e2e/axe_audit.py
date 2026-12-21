"""The accessibility audit, with axe-core — the industry standard rule set.

The DOM audit in audit_dom.js checks what THIS project kept getting wrong
(controls leaving their box, controls without a name). axe checks the rest of
the catalogue: colour contrast below WCAG AA, form fields without labels, ARIA
attributes that contradict their role, heading levels that skip, landmarks,
duplicate ids, focus order traps. It is the standard tool for exactly this, and
it finds the things a hand-written check never thinks to look for.

axe-core is loaded from node_modules and injected into the page, so the run
stays offline and pinned to whatever the checkout has.

Impact levels are reported separately: critical/serious are defects, moderate
is worth a look, minor is noise for a tool used by a handful of engineers on
desktop browsers. The exit code follows critical/serious only.

    uv run python tests/e2e/run_audit.py --axe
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
# HERE is the directory, so this is one level fewer than the runner's
# `Path(__file__).resolve().parents[4]`, which counts from the file.
REPO_ROOT = HERE.parents[3]


def _axe_path() -> Path:
    """Where axe-core lies, or the place to install it into.

    The path used to be `web/node_modules` under a REPO_ROOT that pointed at
    `python/app` — two moves out of date at once, so this probe answered
    "axe-core is missing" and skipped itself silently for as long as nobody read the
    report. npm hoists workspace dependencies to `js/node_modules`; the nested
    directory is the fallback, and the environment wins over both.
    """
    override = os.environ.get("MPA_AXE_PATH")
    if override:
        return Path(override)
    for base in (REPO_ROOT / "js" / "node_modules",
                 REPO_ROOT / "js" / "app" / "node_modules"):
        candidate = base / "axe-core" / "axe.min.js"
        if candidate.exists():
            return candidate
    return REPO_ROOT / "js" / "node_modules" / "axe-core" / "axe.min.js"


AXE_PATH = _axe_path()

sys.path.insert(0, str(HERE))
from ui_audit import ROUTES, USER, PASSWORD, install_stubs, sign_in_or_die   # noqa: E402

APP_URL = os.environ.get("MPA_E2E_URL", "http://localhost:5273")
OUT_DIR = Path(os.environ.get("MPA_E2E_SHOT_DIR", tempfile.gettempdir())) / "mpa_axe"

# One width is enough for the rule set — contrast and labelling do not depend on
# the viewport. Both themes DO matter: contrast is a property of the palette.
WIDTH, HEIGHT = 1600, 1000

# Rules that do not apply to this tool, with the reason. Kept explicit and
# short — a suppression list is where an audit goes to die.
SKIP_RULES = {
    # The app is a full-height shell; the region rule wants every node inside a
    # landmark, which would mean wrapping the canvas and the rail in <section>s
    # that describe nothing. Reconsider if the app ever grows a document view.
    "region",
}


def _axe_route(page, axe_source: str, *, theme: str, name: str,
              by_rule: dict[str, dict]) -> int:
    """Run axe on the loaded page, fold its violations into `by_rule`; the
    number of serious ones."""
    page.evaluate(axe_source)
    result = page.evaluate(
        """async () => await axe.run(document, {
            resultTypes: ['violations'],
            runOnly: { type: 'tag',
                       values: ['wcag2a','wcag2aa','wcag21a','wcag21aa','best-practice'] },
        })"""
    )

    violations = [v for v in result["violations"]
                  if v["id"] not in SKIP_RULES]
    bad = [v for v in violations
           if v["impact"] in ("critical", "serious")]

    for v in violations:
        slot = by_rule.setdefault(v["id"], {
            "impact": v["impact"], "help": v["help"],
            "helpUrl": v.get("helpUrl", ""), "where": set(),
            "samples": [],
        })
        slot["where"].add(f"{name}/{theme}")
        for node in v["nodes"][:2]:
            sample = node["target"][0] if node.get("target") else "?"
            if sample not in slot["samples"] and len(slot["samples"]) < 4:
                slot["samples"].append(sample)

    state = "clean" if not violations else (
        f"{len(violations)} rules violated "
        f"({len(bad)} serious)")
    print(f"  {theme:5} {name:<11} {state}", flush=True)
    return len(bad)


def _print_rules(by_rule: dict[str, dict]) -> None:
    order = {"critical": 0, "serious": 1, "moderate": 2, "minor": 3}
    print(f"\n{'=' * 70}")
    if not by_rule:
        print("axe: no violations")
    else:
        for rid, slot in sorted(by_rule.items(),
                                key=lambda kv: order.get(kv[1]["impact"], 9)):
            print(f"\n  [{slot['impact']}] {rid}: {slot['help']}")
            print(f"      where: {', '.join(sorted(slot['where'])[:6])}"
                  f"{' …' if len(slot['where']) > 6 else ''}")
            for s in slot["samples"]:
                print(f"      e.g. {s}")


def run() -> int:
    if not AXE_PATH.exists():
        print(f"axe-core is missing: {AXE_PATH}\n"
              f"  it is a dev dependency of the js/ workspace: run `npm ci` in js/")
        return 2

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    axe_source = AXE_PATH.read_text(encoding="utf-8")
    by_rule: dict[str, dict] = {}
    serious = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = quiet_context(browser, viewport={"width": WIDTH, "height": HEIGHT})
        install_stubs(context)
        sign_in_or_die(context)

        page = context.new_page()

        for theme in ("light", "dark"):
            page.goto(f"{APP_URL}/", wait_until="load", timeout=20000)
            page.evaluate("t => localStorage.setItem('mpa-theme', t)", theme)

            for name, route in ROUTES:
                try:
                    page.goto(f"{APP_URL}{route}", wait_until="load", timeout=20000)
                except Exception as exc:                    # noqa: BLE001
                    print(f"  {theme:5} {name:<11} NOT LOADED: {exc}", flush=True)
                    continue
                page.wait_for_timeout(900)
                serious += _axe_route(page, axe_source, theme=theme, name=name,
                                      by_rule=by_rule)

        browser.close()

    _print_rules(by_rule)

    (OUT_DIR / "axe.json").write_text(
        json.dumps({k: {**v, "where": sorted(v["where"])} for k, v in by_rule.items()},
                   indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nreport: {OUT_DIR / 'axe.json'}")
    print(f"serious violations in total: {serious}")
    return 1 if serious else 0

if __name__ == "__main__":
    sys.exit(run())
