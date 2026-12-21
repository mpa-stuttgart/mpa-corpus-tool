"""Switching the model and the embedding model, clicked through as a user.

The unit tests pin what `groupModels` and `models_in_use` decide; this asks
whether the decision survives the trip into three real pickers — the composer,
the settings dialog and the pipeline inspector — and whether a switch actually
sticks.

What it checks per picker:

  * the list opens and carries BOTH headings ("In Betrieb" / "Weitere Modelle"),
  * the models a pipeline names really lead — the first heading is the top one,
  * picking an entry closes the list and the trigger shows the new model,
  * the embedding slot offers embedding models, not chat models (a picker that
    offers qwen3.8 as an embedder invites a corpus-wide recompute).

Stubs come from ui_audit, so the catalog is the same every night.

    uv run python tests/e2e/run_audit.py --models
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from audit_context import quiet_context

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from ui_audit import USER, PASSWORD, install_stubs, sign_in_or_die   # noqa: E402

APP_URL = os.environ.get("MPA_E2E_URL", "http://localhost:5273")
OUT_DIR = Path(os.environ.get("MPA_E2E_SHOT_DIR", tempfile.gettempdir())) / "mpa_models"

TRIGGER = "[data-slot='select-trigger']"
CONTENT = "[data-slot='select-content']"
LABEL = "[data-slot='select-label']"
ITEM = "[data-slot='select-item']"

failures: list[str] = []


def check(condition: bool, message: str) -> bool:
    if condition:
        print(f"    ok   {message}", flush=True)
    else:
        print(f"    FAIL {message}", flush=True)
        failures.append(message)
    return condition


def open_list(page: Page, trigger) -> None:
    trigger.click()
    page.wait_for_selector(CONTENT, timeout=5000)
    page.wait_for_timeout(250)


def read_groups(page: Page) -> tuple[list[str], list[str]]:
    """Headings in order, and the item texts in order."""
    content = page.locator(CONTENT).last
    labels = [t.strip() for t in content.locator(LABEL).all_inner_texts()]
    items = [t.strip().split("\n")[0] for t in content.locator(ITEM).all_inner_texts()]
    return labels, items


def close_list(page: Page) -> None:
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)


def model_trigger(page: Page, root=None):
    """The model picker among the several selects on a surface.

    Identified by the shape of an Ollama tag — `name:tag` carries a colon
    with no whitespace on either side of it, and no other picker's value does
    (a language reads "Deutsch", a data state "Standard · Bestand", a date
    "Datum"). Matching on a model NAME would break the moment the test switches
    the model, which is the one thing it is here to do.

    The space AFTER the colon is what this has to look at: the sort picker
    renders its own label as "Sortierung:" followed by the value, so a test
    that only asked for "a colon with nothing before it" picked up the sort
    control, found no model groups in it, and died on an empty list."""
    scope = root or page
    triggers = scope.locator(TRIGGER)
    for i in range(triggers.count()):
        el = triggers.nth(i)
        if not el.is_visible():
            continue
        text = el.inner_text().strip()
        if re.search(r"\S:\S", text):
            return el
        # Nothing picked yet: the settings dialog shows its placeholder until
        # someone chooses, because the effective default lives on the server.
        if text in ("Modell wählen", "Choose a model"):
            return el
    raise AssertionError("no model picker found "
                         f"(trigger texts: {triggers.all_inner_texts()})")


def audit_composer(page: Page) -> None:
    print("  composer (/agent)", flush=True)
    page.goto(f"{APP_URL}/agent", wait_until="load", timeout=20000)
    page.wait_for_timeout(1500)

    trigger = model_trigger(page)
    before = trigger.inner_text().strip()
    check(bool(before), f"the model picker shows a model ({before!r})")

    open_list(page, trigger)
    labels, items = read_groups(page)
    page.screenshot(path=str(OUT_DIR / "composer_model_list.png"))

    check(labels[:2] == ["In Betrieb", "Weitere Modelle"],
          f"both headings, in this order: {labels}")
    check(items and "qwen3.8-unsloth:27b-q8_0" in items[0],
          f"the default model leads the list (first entry: {items[0]!r})")
    check(all("embed" not in i for i in items),
          "no embedding model in the chat picker")

    # Switching: take something from the lower group and see it arrive.
    target = "gemma4:27b"
    page.locator(ITEM).filter(has_text=target).first.click()
    page.wait_for_timeout(600)
    after = model_trigger(page).inner_text().strip()
    check(target in after, f"switch to {target} taken (picker shows {after!r})")

    # And it survives moving around IN the app — the composer keeps prompt,
    # filters and model in useComposer so the chat can move it between its
    # centered and docked placements without losing the pick.
    #
    # pushState + popstate, NOT page.goto: goto is a full reload, which drops
    # every module-level store by definition and would test the browser rather
    # than the app.
    for path in ("/", "/agent"):
        page.evaluate(
            "p => { history.pushState({}, '', p);"
            "       window.dispatchEvent(new PopStateEvent('popstate')); }", path)
        page.wait_for_timeout(900)

    kept = model_trigger(page).inner_text().strip()
    check(target in kept, f"the pick survives navigating in the app (now {kept!r})")


def audit_settings(page: Page) -> None:
    print("  settings dialog", flush=True)
    page.goto(f"{APP_URL}/agent", wait_until="load", timeout=20000)
    page.wait_for_timeout(1200)

    # Reachable BY NAME — that is what the rail's aria-label buys.
    button = page.get_by_role("button", name="Einstellungen")
    if not check(button.count() > 0, "the settings button ('Einstellungen') is found by its name"):
        return
    button.first.click()
    page.wait_for_timeout(800)

    dialog = page.locator("[role='dialog']")
    if not check(dialog.count() > 0, "the dialog opens"):
        return

    # The dialog also holds the language and theme pickers — take the one whose
    # value looks like a model tag, not simply the first.
    trigger = model_trigger(page, dialog)
    open_list(page, trigger)
    labels, items = read_groups(page)
    page.screenshot(path=str(OUT_DIR / "settings_model_list.png"))

    check(labels[:2] == ["In Betrieb", "Weitere Modelle"],
          f"both headings in the dialog: {labels}")
    check(len(items) > 5, f"the whole catalogue is offered ({len(items)} entries)")
    close_list(page)
    page.keyboard.press("Escape")
    page.wait_for_timeout(400)


def _check_inspector_pickers(page: Page, found_model: bool,
                             found_embed: bool) -> tuple[bool, bool]:
    """The model pickers of the open inspector, each kind checked once;
    which kinds have been found so far."""
    triggers = page.locator(f"aside {TRIGGER}, [class*='inspector'] {TRIGGER}")
    if triggers.count() == 0:
        triggers = page.locator(TRIGGER)
    for j in range(triggers.count()):
        trig = triggers.nth(j)
        if not trig.is_visible():
            continue
        text = trig.inner_text().strip().lower()
        # Same tag heuristic as model_trigger: a model value carries a colon.
        if ":" not in text:
            continue
        is_embed = "embed" in text
        is_model = not is_embed
        if (is_embed and found_embed) or (is_model and found_model):
            continue

        open_list(page, trig)
        labels, items = read_groups(page)
        kind = "embedding" if is_embed else "model"
        page.screenshot(path=str(OUT_DIR / f"inspector_{kind}.png"))

        check("In Betrieb" in labels,
              f"the {kind} picker in the inspector is grouped (headings: {labels})")
        if is_embed:
            check(any("embed" in i for i in items),
                  "the embedding picker offers embedding models")
            check(not any(i.startswith("qwen3.8-unsloth") for i in items),
                  "the embedding picker offers NO chat model")
            found_embed = True
        else:
            check(all("embed" not in i for i in items),
                  "the model picker offers no embedding model")
            found_model = True
        close_list(page)
    return found_model, found_embed


def audit_pipeline_inspector(page: Page) -> None:
    print("  pipeline inspector (/admin/pipelines?scope=default)", flush=True)
    # A group without a pipeline of its own inherits the standard pipeline, and
    # its /admin/pipelines explains that instead of drawing a canvas. The
    # standard pipeline itself belongs to the installation; the global admin
    # (the first account of the scratch instance) edits it under ?scope=default.
    page.goto(f"{APP_URL}/admin/pipelines?scope=default", wait_until="load",
              timeout=20000)
    page.wait_for_timeout(2000)

    # Pick a step that carries a model. `.vue-flow__node`, not `[data-id]` —
    # the latter matches the EDGES too, and an edge swallows the click behind
    # its invisible updater circles.
    nodes = page.locator(".vue-flow__node")
    if not check(nodes.count() > 0, f"pipeline nodes on the canvas ({nodes.count()})"):
        return

    found_model, found_embed = False, False
    for i in range(nodes.count()):
        node = nodes.nth(i)
        if not node.is_visible():
            continue
        # Once the inspector is open it covers the right-hand part of the
        # canvas, so some nodes simply cannot be reached any more. Skipping
        # those is correct — the test needs A model slot and AN embedding slot,
        # not every node.
        try:
            node.click(timeout=2500)
        except Exception:                                  # noqa: BLE001
            continue
        page.wait_for_timeout(700)

        found_model, found_embed = _check_inspector_pickers(
            page, found_model, found_embed)

        if found_model and found_embed:
            break

    check(found_model, "a model picker was reachable in the inspector")
    check(found_embed, "an embedding picker was reachable in the inspector")


def run() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = quiet_context(browser, viewport={"width": 1600, "height": 1000})
        install_stubs(context)
        sign_in_or_die(context)

        page = context.new_page()
        page.on("pageerror", lambda e: failures.append(f"pageerror: {e}"))

        for step in (audit_composer, audit_settings, audit_pipeline_inspector):
            try:
                step(page)
            except Exception as exc:                      # noqa: BLE001
                print(f"    ABORTED in {step.__name__}: {exc}", flush=True)
                failures.append(f"{step.__name__}: {exc}")

        browser.close()

    print(f"\n{'=' * 60}")
    if failures:
        print(f"{len(failures)} PROBLEMS:")
        for f in failures:
            print(f"  - {f}")
    else:
        print("model and embedding switch: all clean")
    print(f"screenshots: {OUT_DIR}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run())
