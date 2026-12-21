import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it } from "vitest";
import { createSSRApp, h, type Component } from "vue";
import { renderToString } from "vue/server-renderer";
import { i18n } from "@/i18n";
import { TooltipProvider } from "@/components/ui/tooltip";
import AgentThinking from "@/components/agent/AgentThinking.vue";
import type { ThinkingStep } from "@/composables/useAgent";

/**
 * The reasoning can be read along, one row at a time (2026-11-06, "A row
 * unfolds only itself", replacing the browser-wide stance of
 * 2026-09-26): every row starts folded and opens by itself, a streaming row
 * shows its text in a bounded box, and opening one changes nothing about the
 * next. What the model wrote beside its tool call stands in the open under
 * the row, as an intermediate message.
 */

const here = fileURLToPath(new URL(".", import.meta.url));
const read = (...parts: string[]) => readFileSync(join(here, ...parts), "utf8");

async function render(component: Component, props: Record<string, unknown>): Promise<string> {
    const app = createSSRApp({
        render: () => h(TooltipProvider, null, () => h(component, props)),
    });
    app.use(i18n);
    return renderToString(app);
}

afterEach(() => {
    i18n.global.locale.value = "de";
});

const settled: ThinkingStep = {
    key: "t1", kind: "thinking", active: false, round: 1, durationS: 47,
    text: "Erst **suchen**, dann lesen.",
};
const streaming: ThinkingStep = {
    key: "t2", kind: "thinking", active: true, round: 2, text: "Ich suche nach",
};

const said: ThinkingStep = {
    key: "t3", kind: "thinking", active: false, round: 3, text: "Erst suchen.",
    said: "Ich sehe mir zuerst die **Zugversuche** an.",
};
const saidOnly: ThinkingStep = {
    key: "t4", kind: "thinking", active: false, round: 4, text: "",
    said: "Jetzt die Kerbschlagwerte.",
};

describe("the reasoning row", () => {
    it("starts folded", async () => {
        const html = await render(AgentThinking, { step: settled });
        expect(html).toContain("Überlegt");
        expect(html).toContain('aria-expanded="false"');
        expect(html).not.toContain("<strong>suchen</strong>");
        // Never how long (2026-09-26).
        expect(html).not.toContain("47");
    });

    it("starts folded while it streams, too", async () => {
        const html = await render(AgentThinking, { step: streaming });
        expect(html).toContain("Überlegung");
        expect(html).toContain('aria-expanded="false"');
        expect(html).not.toContain("Ich suche");
    });

    it("is its own toggle, with no stance shared between rows", () => {
        const source = read("AgentThinking.vue");
        expect(source).toContain("const open = ref(false)");
        expect(source).not.toMatch(/live\?:|follow\?:|update:follow/);
        const message = read("AgentMessage.vue");
        expect(message).not.toContain("useFollowThoughts");
        expect(message).not.toMatch(/data-agent-working[\s\S]{0,200}@click/);
    });

    it("shows what the model said beside its tool call, in the open", async () => {
        const html = await render(AgentThinking, { step: said });
        expect(html).toContain('aria-expanded="false"');
        expect(html).toContain("data-thinking-said");
        expect(html).toContain("<strong>Zugversuche</strong>");
        // The reasoning itself stays folded.
        expect(html).not.toContain("Erst suchen.");
    });

    it("is a row of words without a fold when the round only wrote", async () => {
        const html = await render(AgentThinking, { step: saidOnly });
        expect(html).toContain("Jetzt die Kerbschlagwerte.");
        expect(html).not.toContain("aria-expanded");
    });

    it("reads in English too", async () => {
        i18n.global.locale.value = "en-US";
        expect(await render(AgentThinking, { step: streaming })).toContain("Reasoning");
        expect(await render(AgentThinking, { step: settled })).toContain("Thought");
    });

    it("boxes a streaming text and pins its newest lines", () => {
        const source = read("AgentThinking.vue");
        expect(source).toContain("useStreamReveal(");
        expect(source).toContain("max-h-56 overflow-y-auto");
        expect(source).toContain("el.scrollTop = el.scrollHeight");
    });
});
