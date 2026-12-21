"""The swarm column on screen (2026-09-26): screenshots of the states a
person sees, against the dev pair with the recorded stream played slowly
(`swarm_stream_stub.py` between Vite and the backend).

At each width: a question is typed and sent, the recorded comparison plays
as a swarm — the column opens by itself — and the probe captures
(2026-10-15, "A worker looks like the agent")

  1. the column while the swarm runs: the worker list, and the shown
     worker's work as the chat's step rows;
  2. a source opened from the column's sources list while the swarm runs:
     the document column opens at the place (the dev pair has no such
     report, so the column opens onto its empty state — what is measured is
     WHICH columns stand: the swarm keeps its place, the chat yields where
     only two fit);
  3. the merged swarm with its sources numbered as the answer cites them;
  4. the delegate row in the chat with the same worker rows, where the
     chat is on screen;
  5. at a narrow width, the chat on its rail beside the column.

    python tests/e2e/swarm_stream_stub.py --port 8191 --backend 8140 &
    MPA_API_TARGET=http://127.0.0.1:8191 npm run dev -- --port 5273
    python tests/e2e/swarm_column_probe.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from audit_context import quiet_context   # noqa: E402
from layout_adapt_audit import dismiss_tour   # noqa: E402
from ui_audit import PASSWORD, USER, install_stubs        # noqa: E402

APP_URL = os.environ.get("MPA_E2E_URL", "http://localhost:5273")
OUT_DIR = Path(os.environ.get("MPA_E2E_SHOT_DIR", tempfile.gettempdir())) / "mpa_swarm"
QUESTION = "Vergleiche die Befunde der Berichte 752329 und 752466."
HEIGHT = 950
#: Wide: three columns stand (holdings, chat, swarm) — the card is visible.
#: Two: chat and swarm; a find click folds the chat. Narrow: one column.
WIDTHS = [(1600, "wide"), (1280, "two"), (900, "narrow")]

COLUMNS = """
() => [...document.querySelectorAll('[data-workbench-region] [data-column]')]
  .filter((el) => !el.parentElement.closest('[data-column]'))
  .map((el) => el.dataset.column + (el.hasAttribute('data-rail') ? '(rail)' : ''))
"""


def shot(page, name: str) -> None:
    path = OUT_DIR / f"{name}.png"
    page.screenshot(path=str(path))
    print(f"  {name:<40} {page.evaluate(COLUMNS)}", flush=True)


def _signed_in_page(browser, width: int):
    """A fresh context at `width`, signed in, on the agent page; (ctx, page)."""
    ctx = quiet_context(browser, viewport={"width": width, "height": HEIGHT})
    install_stubs(ctx)
    res = ctx.request.post(f"{APP_URL}/api/auth/register",
                           data={"username": USER, "password": PASSWORD})
    if not res.ok:
        ctx.request.post(f"{APP_URL}/api/auth/login",
                         data={"username": USER, "password": PASSWORD})
    page = ctx.new_page()
    page.goto(f"{APP_URL}/agent", wait_until="load", timeout=30000)
    page.wait_for_selector('[data-column="agent"]', timeout=20000)
    page.wait_for_timeout(800)
    dismiss_tour(page)
    return ctx, page


def _ask(page) -> None:
    box = page.locator('[data-tour="agent.composer"] textarea').or_(
        page.locator('textarea[data-tour="agent.composer"]'))
    box.first.click()
    box.first.fill(QUESTION)
    box.first.press("Enter")


def _check_chat_rows(page, width: int, label: str, cols) -> int:
    """4. The delegate row in the chat (where the chat is on screen)."""
    rows = page.locator('[data-column="agent"] [data-swarm-workers]')
    if rows.count():
        rows.first.scroll_into_view_if_needed()
        rows.first.screenshot(path=str(OUT_DIR / f"{width}_{label}_04_chat_rows.png"))
        print(f"  {width}_{label}_04_chat_rows".ljust(42) + " (rows only)", flush=True)
    elif "agent" in cols:
        print("  the chat lists no workers although the column is open", flush=True)
        return 1
    return 0


def _check_source_opened(page, width: int, label: str) -> int:
    """2. A source opened from the column while the swarm runs."""
    bad = 0
    page.wait_for_selector('[data-swarm-column] [data-swarm-tab-sources]', timeout=10000)
    page.locator('[data-swarm-column] [data-swarm-tab-sources]').first.click()
    page.wait_for_selector('[data-swarm-column] [data-source-group]', timeout=40000)
    page.locator('[data-swarm-column] [data-source-group] [role="button"]').first.click()
    page.wait_for_selector('[data-column="document"]', timeout=10000)
    page.wait_for_timeout(900)
    dismiss_tour(page)
    cols = page.evaluate(COLUMNS)
    if "document" not in cols:
        bad += 1
        print(f"  the document column did not open: {cols}", flush=True)
    if width >= 1280 and "swarm" not in cols:
        bad += 1
        print(f"  the swarm column folded for the source it opened: {cols}", flush=True)
    if width == 1280 and "agent" in cols:
        bad += 1
        print(f"  with room for two, the chat did not yield to the report: {cols}", flush=True)
    shot(page, f"{width}_{label}_02_source_opened")
    return bad


def _check_merged_sources(page, width: int, label: str) -> int:
    """3. The merge: the sources numbered as the answer cites them. Where only
    one column fits, the report took the column's place: it comes back from
    its rail first."""
    if "swarm" not in page.evaluate(COLUMNS):
        rail = page.locator('[data-workbench-region] [data-column="swarm"][data-rail] button')
        if rail.count():
            rail.first.click()
            page.wait_for_timeout(700)
    page.wait_for_function(
        "() => (document.querySelector('[data-swarm-column] [data-swarm-head-status]')?.textContent || '')"
        "      .trim() === 'zusammengeführt'",
        timeout=60000)
    page.wait_for_timeout(1500)
    page.locator('[data-swarm-column] [data-swarm-tab-sources]').first.click()
    page.wait_for_timeout(400)
    for toggle in page.locator('[data-swarm-column] [data-source-toggle]').all():
        toggle.click()
    numbered = page.locator('[data-swarm-column] [data-source-nr]').count()
    bad = 0
    if not numbered:
        bad += 1
        print("  the sources show no numbers after the merge", flush=True)
    else:
        print(f"  sources numbered: {numbered}", flush=True)
    shot(page, f"{width}_{label}_03_merged_sources")
    return bad


def probe(browser, width: int, label: str) -> int:
    bad = 0
    print(f"\n{width}px ({label})", flush=True)
    ctx, page = _signed_in_page(browser, width)
    _ask(page)

    # 1. The column opens by itself and shows a worker at work.
    try:
        page.wait_for_selector('[data-swarm-column] [data-swarm-worker-view] [data-tool-step-head]',
                               timeout=40000)
    except Exception:
        bad += 1
        print("  the swarm column never showed a worker's step", flush=True)
        shot(page, f"{width}_{label}_00_no_work")
        ctx.close()
        return bad
    page.wait_for_timeout(300)
    cols = page.evaluate(COLUMNS)
    if "swarm" not in cols:
        bad += 1
        print(f"  the swarm column is not expanded: {cols}", flush=True)
    shot(page, f"{width}_{label}_01_running")

    bad += _check_chat_rows(page, width, label, cols)
    bad += _check_source_opened(page, width, label)
    bad += _check_merged_sources(page, width, label)

    ctx.close()
    return bad


def run() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # `--widths 900,1280` reruns a subset.
    wanted = None
    if "--widths" in sys.argv:
        wanted = {int(w) for w in sys.argv[sys.argv.index("--widths") + 1].split(",")}
    total = 0
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for width, label in WIDTHS:
            if wanted and width not in wanted:
                continue
            total += probe(browser, width, label)
        browser.close()
    print(f"\n{'clean' if not total else f'{total} problem(s)'}; screenshots: {OUT_DIR}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(run())
