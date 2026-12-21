"""The workbench under open and close: does the chat take the space it is given?

A review report (2026-09-25): closing the panel titled "Quellen dieser Antwort"
— the holdings column showing the sources of an answer — left the chat where it
was. What was measured: the COLUMN grew, but the conversation inside it was a
fixed 48rem, centred, over a composer that spanned the column. So the text
stayed put in a sheet that had doubled, and the box under it disagreed with it
by 700 px. A second defect sat on the same path: a citation click claimed the
layout for the holdings, so on a window with room for two columns the chat the
click came from folded to its rail, and on one with room for one the report it
had just opened was closed again.

This walks exactly that flow at every width the workbench is used at, and then
every other column that can open and close beside the chat:

  1. a stored conversation whose answer cites two places (stubbed
     `/api/chats/<id>`), so the holdings show "Quellen dieser Antwort";
  2. the holdings collapsed from their header: the chat column must fill the
     region, and the transcript and the composer must grow WITH it and keep one
     pair of edges;
  3. expanded again from the rail: every width back to what it was (no stale
     sizes kept by the resizable group);
  4. a citation clicked in the answer: the report opens, the chat stays
     expanded wherever two columns fit, and the report is never closed by the
     reveal;
  5. the holdings collapsed and the report closed: the chat fills again;
  6. the swarm column (2026-09-26) opened beside the chat — through the
     store, the way a starting swarm opens it —, collapsed from its header,
     expanded from its rail and closed: the chat must fill its space at every
     width, and never fold for the column where two fit;
  7. a reload: a sane layout with no overflow;
  8. the first screen on `/` — the question and the holdings, both open where
     two columns fit, the holdings on their rail where one does — and the
     agent closed from it: the holdings take the space both had.

After each step the same invariants: the columns and the grooves between them
fill the region (no dead space), no horizontal overflow, no header clipped.

    uv run python tests/e2e/run_audit.py --layout
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from audit_context import NO_AUTO_TOURS

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from ui_audit import PASSWORD, USER, install_stubs   # noqa: E402

APP_URL = os.environ.get("MPA_E2E_URL", "http://localhost:5273")
OUT_DIR = Path(os.environ.get("MPA_E2E_SHOT_DIR", tempfile.gettempdir())) / "mpa_layout"

WIDTHS = [1920, 1600, 1440, 1280, 1100, 900]
HEIGHT = 950
# The workbench keeps as many expanded columns as fit at this width each
# (WorkbenchColumns.MIN_COLUMN_WIDTH).
MIN_COLUMN_WIDTH = 440
GAP = 6            # gap-1.5 between segments, and the handle inside a group
TOLERANCE = 2      # sub-pixel rounding of flex-grow percentages
SETTLE_MS = 700    # farewell (150) + reflow (300) + slack

CHAT_ID = "layoutaudit"
CITED_FILE = "Layout-Probe.pdf"
CHAT = {
    "id": CHAT_ID, "title": "Layout-Probe", "active_child_id": "u1", "meta": None,
    "nodes": [
        {"id": "u1", "parent_id": None, "active_child_id": "a1", "role": "user",
         "content": "Welche Schweißverfahren wurden geprüft?", "sources": None,
         "tools": None, "steps": None, "references": None},
        {"id": "a1", "parent_id": "u1", "active_child_id": None, "role": "agent",
         # Long enough that every line of the answer reaches the measure: a
         # short answer would not show whether the transcript grew.
         "content": ("Geprüft wurde das Unterpulverschweißen an Blechen [1]. " * 14
                     + "\n\n"
                     + "Die Ergebnisse zeigen eine gleichmäßige Naht [2]. " * 12),
         "sources": [
             {"no": 1, "file": CITED_FILE, "place": "S. 2", "text": "Unterpulverschweißen"},
             {"no": 2, "file": CITED_FILE, "place": "S. 3", "text": "Naht"},
         ],
         "tools": None, "steps": None, "references": None},
    ],
}


MEASURE = r"""
() => {
  const box = (el) => {
    const b = el.getBoundingClientRect();
    return { l: Math.round(b.left), r: Math.round(b.right), w: Math.round(b.width) };
  };
  const region = document.querySelector('[data-workbench-region]');
  if (!region) return { found: false };
  const cols = [...region.querySelectorAll('[data-column]')]
    .filter((el) => el.closest('[data-workbench-region]') === region
                    && !el.parentElement.closest('[data-column]'))
    .map((el) => {
      const header = el.querySelector(':scope > header');
      return {
        id: el.dataset.column,
        rail: el.hasAttribute('data-rail'),
        // Mid-farewell (WorkbenchColumn): not part of the layout any more.
        closing: el.classList.contains('motion-column-out') || el.classList.contains('w-0'),
        ...box(el),
        headerClipped: header ? header.scrollWidth > header.clientWidth + 1 : false,
        title: header ? (header.querySelector('p')?.textContent || '').trim() : '',
      };
    });
  const out = {
    found: true,
    vw: innerWidth,
    docW: document.documentElement.scrollWidth,
    region: box(region),
    cols,
  };
  const agent = region.querySelector('[data-column="agent"]:not([data-rail])');
  if (agent) {
    const transcript = agent.querySelector('[data-chat-transcript]');
    const composer = agent.querySelector('.rounded-xl.border-input');
    if (transcript) out.transcript = box(transcript);
    if (composer) out.composer = box(composer);
  }
  return out;
}
"""


def dismiss_tour(page) -> None:
    for _ in range(3):
        if not page.locator(".driver-overlay").count():
            return
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)


def col(m: dict, cid: str) -> dict | None:
    return next((c for c in m["cols"] if c["id"] == cid), None)


def fills_region(m: dict) -> list[str]:
    """The invariants every settled layout must meet."""
    problems = []
    if not m.get("found"):
        return ["workbench region not found"]
    cols = [c for c in m["cols"] if not c["closing"]]
    used = sum(c["w"] for c in cols) + GAP * max(0, len(cols) - 1)
    dead = m["region"]["w"] - used
    if abs(dead) > TOLERANCE * max(1, len(cols)):
        problems.append(f"columns fill {used}px of a {m['region']['w']}px region "
                        f"({dead:+}px dead space)")
    if m["docW"] > m["vw"] + 1:
        problems.append(f"horizontal overflow {m['docW'] - m['vw']}px")
    for c in cols:
        if c["headerClipped"]:
            problems.append(f"{c['id']}: header clipped")
    if "transcript" in m and "composer" in m:
        t, k = m["transcript"], m["composer"]
        # Same measure, same edges. The composer sits inside the bar's p-2, so
        # in a column narrower than the measure it is 16px narrower.
        if abs(t["w"] - k["w"]) > 16 or abs(t["l"] - k["l"]) > 8:
            problems.append(f"transcript ({t['l']}..{t['r']}) and composer "
                            f"({k['l']}..{k['r']}) disagree about their edges")
    return problems


def describe(m: dict) -> str:
    parts = [f"{c['id']}{'(rail)' if c['rail'] else ''}={c['w']}" for c in m["cols"]]
    if "transcript" in m:
        parts.append(f"text={m['transcript']['w']}")
    if "composer" in m:
        parts.append(f"composer={m['composer']['w']}")
    return " ".join(parts)


class Report:
    def __init__(self, width: int, page) -> None:
        self.width, self.page, self.bad, self.rows = width, page, 0, []

    def step(self, name: str, extra: list[str] | None = None, *, settle=True) -> dict:
        if settle:
            self.page.wait_for_timeout(SETTLE_MS)
        m = self.page.evaluate(MEASURE)
        problems = fills_region(m) + (extra or [])
        self.bad += len(problems)
        state = "ok" if not problems else f"{len(problems)} PROBLEM(S)"
        print(f"  {self.width:>5}px  {name:<38} {describe(m):<58} {state}", flush=True)
        for p in problems:
            print(f"           {p}")
        slug = name.replace(" ", "_").replace("/", "-")
        self.page.screenshot(path=str(OUT_DIR / f"{self.width}_{len(self.rows):02d}_{slug}.png"))
        self.rows.append({"width": self.width, "step": name, "problems": problems, **m})
        return m

    def check(self, name: str, fn) -> dict:
        """A step whose own expectation needs the measurement first."""
        self.page.wait_for_timeout(SETTLE_MS)
        m = self.page.evaluate(MEASURE)
        return self.step(name, fn(m), settle=False)


def header_button(page, cid: str, icon: str):
    return page.locator(
        f'[data-workbench-region] [data-column="{cid}"]:not([data-rail]) '
        f'> header button:has(svg.lucide-{icon})')


# The workbench store, reached the way the devtools reach it: the mounted
# app's pinia. What a starting swarm does (stores/swarm.observe) is
# `openColumn("swarm")`; the probe does the same without a swarm — the layout
# is the question here, not the research.
OPEN_SWARM = """
() => {
  const app = document.querySelector('#app')?.__vue_app__;
  const pinia = app?.config?.globalProperties?.$pinia;
  const store = pinia?._s?.get('workbench');
  if (!store) return false;
  store.openColumn('swarm');
  return true;
}
"""


def swarm_column_steps(page, rep: "Report", slots: int) -> None:
    """The swarm column beside the chat: opened, collapsed, expanded, closed."""
    if not page.evaluate(OPEN_SWARM):
        rep.bad += 1
        print(f"  {rep.width:>5}px  the workbench store is not reachable — swarm column not opened")
        return
    page.wait_for_timeout(400)

    def opened(m):
        out = []
        s = col(m, "swarm")
        if not s:
            return ["the swarm column did not open"]
        if s["rail"]:
            out.append("the swarm column opened onto its rail")
        a = col(m, "agent")
        if slots >= 2 and (not a or a["rail"]):
            out.append(f"the chat folded to its rail for the swarm although {slots} columns fit")
        if slots == 1 and a and not a["rail"]:
            out.append("with room for one column, the chat and the swarm are both expanded")
        return out
    before = rep.check("swarm opened", opened)

    collapse = header_button(page, "swarm", "panel-left-close")
    if collapse.count():
        collapse.first.click()

        def chat_grew(m):
            out = []
            s = col(m, "swarm")
            if not s or not s["rail"]:
                return ["the swarm column did not collapse to its rail"]
            a0, a1 = col(before, "agent"), col(m, "agent")
            if a1 and not a1["rail"] and a0 and not a0["rail"] and a1["w"] <= a0["w"]:
                out.append(f"chat did not take the swarm's width ({a0['w']} -> {a1['w']}px)")
            if slots >= 2 and (not a1 or a1["rail"]):
                out.append("the chat is not expanded after the swarm collapsed")
            return out
        rep.check("swarm collapsed", chat_grew)

        page.locator('[data-workbench-region] [data-column="swarm"][data-rail] button').first.click()

        def back(m):
            out = []
            for c0 in before["cols"]:
                c1 = col(m, c0["id"])
                if not c1 or abs(c1["w"] - c0["w"]) > TOLERANCE:
                    out.append(f"{c0['id']}: {c0['w']}px before, "
                               f"{c1['w'] if c1 else 'gone'} after re-expanding the swarm")
            return out
        rep.check("swarm re-expanded", back)
    else:
        # By design: a column folds when it is dragged narrower than half its
        # minimum (columnResize.test.ts); only the holdings carry a fold button.
        print(f"  {rep.width:>5}px  swarm column has no fold button (it folds by dragging)")

    close = header_button(page, "swarm", "x")
    if not close.count():
        rep.bad += 1
        print(f"  {rep.width:>5}px  no close button on the swarm column")
        return
    close.first.click()

    def gone(m):
        out = [] if not col(m, "swarm") else ["the swarm column is still there after closing"]
        a = col(m, "agent")
        if not a or a["rail"]:
            out.append("the chat did not come back after the swarm closed")
        return out
    rep.check("swarm closed", gone)


def _signed_in_page(browser, width: int):
    """A fresh context at `width`, signed in, with the stored chat served."""
    ctx = browser.new_context(viewport={"width": width, "height": HEIGHT})
    ctx.add_init_script(NO_AUTO_TOURS)
    install_stubs(ctx)
    res = ctx.request.post(f"{APP_URL}/api/auth/register",
                           data={"username": USER, "password": PASSWORD})
    if not res.ok:
        ctx.request.post(f"{APP_URL}/api/auth/login",
                         data={"username": USER, "password": PASSWORD})
    body = json.dumps(CHAT)
    ctx.route(f"**/api/chats/{CHAT_ID}",
              lambda route, *_: route.fulfill(status=200, content_type="application/json",
                                              body=body))
    page = ctx.new_page()
    return ctx, page


def _chat_with_cited_sources(page, rep: "Report") -> dict:
    # 1. The conversation with its cited sources.
    page.goto(f"{APP_URL}/chat/{CHAT_ID}", wait_until="load", timeout=30000)
    page.wait_for_selector('[data-column="agent"]', timeout=20000)
    page.wait_for_timeout(1500)
    dismiss_tour(page)

    def cited_mode(m):
        s = col(m, "sources")
        if s and not s["rail"] and s["title"] != "Quellen dieser Antwort":
            return [f"holdings show '{s['title']}', not the answer's sources"]
        a = col(m, "agent")
        if not a or a["rail"]:
            return ["the chat is not expanded after loading it"]
        return []
    before = rep.check("chat with cited sources", cited_mode)
    return before


def _sources_collapse_and_come_back(page, rep: "Report", slots: int, before: dict) -> None:
    # 2. "Quellen dieser Antwort" collapsed from its header.
    collapse = header_button(page, "sources", "panel-left-close")
    if collapse.count():
        collapse.first.click()
        page.wait_for_timeout(80)
        rep.step("sources collapsed (+80 ms)", settle=False)

        def grew(m):
            out = []
            a0, a1 = col(before, "agent"), col(m, "agent")
            if not a1 or a1["rail"]:
                return ["the chat is not expanded after the holdings collapsed"]
            if a1["w"] <= a0["w"]:
                out.append(f"chat column did not grow ({a0['w']} -> {a1['w']}px)")
            for key in ("transcript", "composer"):
                if key in before and key in m and m[key]["w"] < before[key]["w"]:
                    out.append(f"{key} shrank ({before[key]['w']} -> {m[key]['w']}px)")
            # The measure must follow the column: with 150px more room and the
            # text not yet at its cap, the text must be wider than before.
            if ("transcript" in before and "transcript" in m
                    and a1["w"] - a0["w"] >= 150 and before["transcript"]["w"] < 1400
                    and m["transcript"]["w"] <= before["transcript"]["w"]):
                out.append(f"transcript stayed at {m['transcript']['w']}px "
                           f"while the column grew by {a1['w'] - a0['w']}px")
            return out
        collapsed = rep.check("sources collapsed", grew)

        # 3. And back from the rail: every width as it was.
        page.locator('[data-workbench-region] [data-column="sources"][data-rail] button').first.click()

        def restored(m):
            out = []
            for c0 in before["cols"]:
                c1 = col(m, c0["id"])
                if not c1 or abs(c1["w"] - c0["w"]) > TOLERANCE:
                    out.append(f"{c0['id']}: {c0['w']}px before, "
                               f"{c1['w'] if c1 else 'gone'} after re-expanding")
            for key in ("transcript", "composer"):
                if key in before and key in m and abs(m[key]["w"] - before[key]["w"]) > TOLERANCE:
                    out.append(f"{key}: {before[key]['w']}px before, {m[key]['w']}px after")
            return out
        rep.check("sources re-expanded", restored)
        del collapsed
    elif slots >= 2:
        rep.bad += 1
        print(f"  {rep.width:>5}px  no collapse button on the holdings although {slots} columns fit")


def _citation_opens_beside_the_chat(page, rep: "Report", slots: int) -> None:
    # 4. A citation in the answer.
    cite = page.locator('[data-workbench-region] [data-column="agent"] button[data-citation]')
    if cite.count():
        cite.first.click()
        page.wait_for_timeout(600)
        dismiss_tour(page)

        def kept(m):
            out = []
            d = col(m, "document")
            if not d:
                out.append("the cited report is not open")
            a = col(m, "agent")
            if slots >= 2 and (not a or a["rail"]):
                out.append(f"the chat folded to its rail although {slots} columns fit")
            return out
        rep.check("citation clicked", kept)

        # 5. The holdings put away (if the reveal left them expanded), then the
        #    report closed: the chat fills again.
        collapse = header_button(page, "sources", "panel-left-close")
        if collapse.count():
            collapse.first.click()
            rep.step("…sources collapsed")
        close = header_button(page, "document", "x")
        if close.count():
            close.first.click()

            def chat_back(m):
                a = col(m, "agent")
                return [] if a and not a["rail"] else ["the chat did not come back"]
            rep.check("…report closed", chat_back)
    else:
        rep.bad += 1
        print(f"  {rep.width:>5}px  no citation in the answer")


def _reload(page, rep: "Report") -> None:
    # 7. A reload.
    page.reload(wait_until="load")
    page.wait_for_selector('[data-column="agent"]', timeout=20000)
    page.wait_for_timeout(1200)
    dismiss_tour(page)
    rep.step("after reload")


def _first_screen(slots: int):
    """The first screen is the question and the holdings: both expanded where
    two columns fit; where one fits, the holdings wait on their rail."""
    def check(m):
        s, a = col(m, "sources"), col(m, "agent")
        if not s or not a or a["rail"]:
            return ["the first screen lacks the holdings or the question"]
        if slots >= 2 and s["rail"]:
            return [f"the holdings are on their rail although {slots} columns fit"]
        if slots == 1 and not s["rail"]:
            return ["with room for one column, the holdings and the question are both expanded"]
        return []
    return check


def _holdings_alone_and_the_agent_beside(page, rep: "Report", slots: int) -> None:
    # 8. The first screen on `/`, then the agent closed from it.
    page.goto(f"{APP_URL}/", wait_until="load")
    page.wait_for_timeout(1200)
    dismiss_tour(page)
    first = rep.check("first screen", _first_screen(slots))
    close = header_button(page, "agent", "x")
    if not close.count():
        rep.bad += 1
        print(f"  {rep.width:>5}px  no close button on the agent column")
        return
    close.first.click()

    def holdings_fill(m):
        s0, a0, s1 = col(first, "sources"), col(first, "agent"), col(m, "sources")
        if not s1 or s1["rail"]:
            return ["the holdings did not expand when the agent closed"]
        if s0 and a0 and s1["w"] < s0["w"] + a0["w"] - TOLERANCE:
            return [f"holdings {s1['w']}px after the agent closed, less than the "
                    f"{s0['w'] + a0['w']}px both columns had"]
        return []
    rep.check("agent closed", holdings_fill)


def audit_width(browser, width: int) -> tuple[int, list[dict]]:
    slots = max(1, (width - 60) // MIN_COLUMN_WIDTH)   # minus the sidebar rail
    ctx, page = _signed_in_page(browser, width)
    rep = Report(width, page)

    before = _chat_with_cited_sources(page, rep)
    _sources_collapse_and_come_back(page, rep, slots, before)
    _citation_opens_beside_the_chat(page, rep, slots)

    # 6. The swarm column beside the chat (2026-09-26).
    swarm_column_steps(page, rep, slots)

    _reload(page, rep)
    _holdings_alone_and_the_agent_beside(page, rep, slots)

    ctx.close()
    return rep.bad, rep.rows


def run() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    total, rows = 0, []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for width in WIDTHS:
            bad, r = audit_width(browser, width)
            total += bad
            rows.extend(r)
        browser.close()
    (OUT_DIR / "layout.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False),
                                         encoding="utf-8")
    print(f"\n{'clean' if not total else f'{total} problem(s)'} over {len(WIDTHS)} widths")
    print(f"screenshots: {OUT_DIR}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(run())
