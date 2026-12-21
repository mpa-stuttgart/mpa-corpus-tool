import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * The guard over the conversation's measure (`chat-measure`, index.css).
 *
 * The transcript was a fixed `max-w-3xl` while the docked composer spanned its
 * column, so collapsing the holdings beside the chat widened the sheet and the
 * input box and left the conversation where it was (2026-09-25). The fix is
 * three places agreeing — the container on the chat, the measure on the
 * transcript, the same measure on the docked composer — and a fixed cap
 * written back into any one of them brings the report back without failing
 * anything else. The browser probe (`tests/e2e/layout_adapt_audit.py`) sees
 * the effect; this sees the cause without a browser.
 */

const here = fileURLToPath(new URL(".", import.meta.url));
const read = (name: string) =>
    readFileSync(join(here, name), "utf8")
        .replace(/<!--[\s\S]*?-->/g, "")
        .replace(/\/\*[\s\S]*?\*\//g, "");

describe("the chat's measure follows its column", () => {
    it("the chat is the container the measure is taken against", () => {
        expect(read("AgentChat.vue")).toMatch(/class="@container\/chat\b/);
    });

    it("the transcript wears the measure and no fixed cap", () => {
        const timeline = read("AgentTimeline.vue");
        const content = timeline.match(/<div ref="content"[^>]*>/)?.[0] ?? "";
        expect(content).toContain("chat-measure");
        expect(content).not.toMatch(/max-w-(?:\d?xl|prose|\[)/);
    });

    it("the docked composer wears the same measure", () => {
        expect(read("AgentComposer.vue")).toMatch(/'chat-measure':\s*docked/);
    });

    it("the measure is defined, relative to the container", () => {
        const css = readFileSync(join(here, "..", "..", "index.css"), "utf8");
        const rule = css.match(/@utility chat-measure \{[^}]*\}/)?.[0] ?? "";
        expect(rule).toMatch(/max-width:\s*var\(--chat-measure,\s*clamp\([^)]*cqi/);
        expect(rule).toMatch(/width:\s*100%/);
    });
});

/**
 * The reader can drag the conversation wider or narrower (2026-09-26), and
 * "Neue Recherche" wears the same measure instead of a fixed 42rem — which
 * left a narrow box in a wide white sheet.
 */
describe("the chat's measure can be dragged", () => {
    it("the empty state wears the measure and no fixed cap", () => {
        const chat = read("AgentChat.vue");
        const empty = chat.match(/<div\s+data-chat-empty[^>]*>/)?.[0] ?? "";
        expect(empty).toContain("chat-measure");
        expect(empty).not.toMatch(/max-w-(?:\d?xl|prose|\[)/);
    });

    it("the chat hands the dragged width to the measure and carries the grips", () => {
        const chat = read("AgentChat.vue");
        expect(chat).toMatch(/"--chat-measure"/);
        expect(chat).toMatch(/<ChatMeasureGrips\s*\/>/);
    });

    it("the grips lie on the measure's own edges", () => {
        const grips = read("ChatMeasureGrips.vue");
        expect(grips).toMatch(/class="chat-measure pointer-events-none absolute inset-0/);
        expect(grips).toMatch(/role="separator"/);
        expect(grips).toMatch(/@dblclick="chat\.reset\(\)"/);
    });
});
