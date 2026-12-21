"""E2E smoke test: loads the Vue SPA in headless Chromium and verifies the
app shell renders without severe console errors.

Deliberately NOT named `test_*.py`: the regular `uv run pytest` suite must run
without a network and without an index, so pytest must not collect this file.

Run it via the runner, which starts an isolated backend (8140) and Vite (5273)
on a scratch database, with workers and reloader off, and tears the process
trees down afterwards:

    .venv/bin/python python/app/tests/e2e/run_audit.py --smoke

This file only assumes both servers are up. Standalone (servers already
running): `MPA_E2E_URL=http://localhost:5173 .venv/bin/python python/app/tests/e2e/smoke_ui.py`.

The screenshot goes to MPA_E2E_SHOT_DIR (default: the system temp dir) —
never into the repo, so no report content can end up in git by accident.
"""

import os
import sys
import tempfile

from playwright.sync_api import sync_playwright

# localhost, not 127.0.0.1: on Windows the Vite dev server may bind IPv6-only
# (::1), and 127.0.0.1 is then refused while localhost resolves correctly.
APP_URL = os.environ.get("MPA_E2E_URL", "http://localhost:5173/")
SHOT_DIR = os.environ.get("MPA_E2E_SHOT_DIR", tempfile.gettempdir())

# Console-error patterns that are expected in a logged-out dev session and do
# not indicate breakage. /api/auth/me returns 401 for anonymous visitors by
# design (auth is optional, see js/app/src/stores/auth.ts).
ALLOWED_ERROR_PATTERNS = (
    "/api/auth/me",
    "401 (Unauthorized)",
)


def is_severe(text: str) -> bool:
    return not any(pattern in text for pattern in ALLOWED_ERROR_PATTERNS)


def _check_page(page, failures: list[str], console_errors: list[str],
                page_errors: list[str], server_errors: list[str]) -> str:
    """The loaded page: title, mounted app, no severe errors; the title."""
    # 1. Page loads with the expected document title.
    title = page.title()
    if "MPA" not in title:
        failures.append(f"unexpected document title: {title!r}")

    # 2. The Vue app shell mounted: #app exists and has rendered children.
    root = page.locator("#app")
    if root.count() != 1:
        failures.append("#app root element not found")
    else:
        child_count = root.evaluate("el => el.children.length")
        if child_count < 1:
            failures.append("#app is empty - Vue app did not mount")

    # 3. No severe console errors and no uncaught page errors.
    severe = [t for t in console_errors if is_severe(t)]
    if severe:
        failures.append("severe console errors: " + "; ".join(severe))
    if page_errors:
        failures.append("uncaught page errors: " + "; ".join(page_errors))
    if server_errors:
        failures.append("HTTP 5xx responses: " + "; ".join(server_errors))
    return title


def main() -> int:
    failures: list[str] = []
    console_errors: list[str] = []
    page_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
        )
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        server_errors: list[str] = []
        page.on(
            "response",
            lambda res: server_errors.append(f"{res.status} {res.url}")
            if res.status >= 500
            else None,
        )

        page.goto(APP_URL)
        page.wait_for_load_state("networkidle")

        title = _check_page(page, failures, console_errors, page_errors,
                            server_errors)

        # Screenshot as an artifact (outside the repo, see module docstring).
        os.makedirs(SHOT_DIR, exist_ok=True)
        shot_path = os.path.join(SHOT_DIR, "mpa_smoke_ui.png")
        page.screenshot(path=shot_path, full_page=True)
        print(f"screenshot: {shot_path}")

        browser.close()

    if failures:
        print("SMOKE TEST FAILED:")
        for f in failures:
            print(f"  - {f}")
        return 1

    print(f"SMOKE TEST PASSED: title={title!r}, console errors filtered="
          f"{len(console_errors) - len([t for t in console_errors if is_severe(t)])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
