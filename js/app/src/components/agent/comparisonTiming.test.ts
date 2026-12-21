import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createPinia } from "pinia";
import { describe, expect, it } from "vitest";
import { createSSRApp, h, type Component } from "vue";
import { renderToString } from "vue/server-renderer";
import { i18n } from "@/i18n";
import { TooltipProvider } from "@/components/ui/tooltip";
import AgentToolStep from "@/components/agent/AgentToolStep.vue";
import ComparisonMessage from "@/components/agent/ComparisonMessage.vue";
import type { AgentMessage, ToolStep } from "@/composables/useAgent";
import { SHOW_DURATIONS } from "@/lib/turnTiming";

/**
 * The comparison measures how long (2026-10-04, "A comparison measures how
 * long"): under each answer the turn's time and where it went, on each step
 * row what it took, in the column header the clock. Everywhere else the
 * interface still shows no durations — the same components draw the corpus
 * chat, and there they stay silent about time.
 */

const here = fileURLToPath(new URL(".", import.meta.url));
const read = (...parts: string[]) => readFileSync(join(here, ...parts), "utf8");

async function render(component: Component, props: Record<string, unknown>,
                      timed: boolean): Promise<string> {
    const app = createSSRApp({
        render: () => h(TooltipProvider, null, () => h(component, props)),
    });
    app.use(i18n);
    app.use(createPinia());
    if (timed) app.provide(SHOW_DURATIONS, true);
    return renderToString(app);
}

const answer: AgentMessage = {
    role: "agent", id: "a1", status: "answer", sources: [],
    answer: "Bericht 9012345, S. 3.",
    elapsedMs: 41_250,
    steps: [
        { key: "m", kind: "model", active: false, model: "qwen3:32b", durationS: 20 },
        { key: "t", kind: "thinking", active: false, text: "Erst suchen.", durationS: 7.5 },
        { key: "s", kind: "tool", active: false, tool: "search", args: "Kupfer",
          count: 4, durationS: 2 },
        { key: "r", kind: "tool", active: false, tool: "read_page", args: "S. 3",
          count: 1, durationS: 1.5 },
    ],
};

describe("in the comparison", () => {
    it("an answer says how long it took and where the time went", async () => {
        const html = await render(ComparisonMessage, { message: answer }, true);
        expect(html).toContain("data-turn-timing");
        expect(html).toContain("41 s");
        expect(html).toContain("Modell laden 20 s");
        expect(html).toContain("Überlegung 7,5 s");
        expect(html).toContain("2 Werkzeuge 3,5 s");
    });

    it("every step row says what it took", async () => {
        const html = await render(ComparisonMessage, { message: answer }, true);
        expect(html.match(/data-step-duration/g)).toHaveLength(4);
        expect(html).toContain("2,0 s");
        expect(html).toContain("1,5 s");
    });

    it("a turn still running has no time under it yet", async () => {
        const running = { ...answer, status: "streaming" as const, elapsedMs: undefined };
        const html = await render(ComparisonMessage, { message: running }, true);
        expect(html).not.toContain("data-turn-timing");
    });

    it("the column header counts while it runs and keeps the last time", () => {
        const panel = read("ComparisonPanel.vue");
        expect(panel).toMatch(/provide\(SHOW_DURATIONS, true\)/);
        expect(panel).toMatch(/comparison\.runningFor/);
        expect(panel.match(/data-column-clock/g)).toHaveLength(2);
    });
});

describe("everywhere else", () => {
    it("the same answer says nothing about time", async () => {
        const html = await render(ComparisonMessage, { message: answer }, false);
        expect(html).not.toContain("data-turn-timing");
        expect(html).not.toContain("data-step-duration");
        expect(html).not.toMatch(/\d( |&nbsp;| )s\b/);
    });

    it("a tool step says nothing about time", async () => {
        const step = answer.steps[2] as ToolStep;
        const html = await render(AgentToolStep, { step }, false);
        expect(html).not.toContain("data-step-duration");
        expect(html).not.toContain("2,0 s");
    });
});
