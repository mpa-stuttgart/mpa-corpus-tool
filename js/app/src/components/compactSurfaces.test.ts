import { afterEach, describe, expect, it } from "vitest";
import { createSSRApp, h, type Component } from "vue";
import { renderToString } from "vue/server-renderer";
import { i18n } from "@/i18n";
import { TooltipProvider } from "@/components/ui/tooltip";
import AgentCompactStep from "@/components/agent/AgentCompactStep.vue";
import type { CompactStep } from "@/composables/useAgent";

/**
 * "Verlauf verdichtet" on screen (2026-09-26): the row the timeline shows
 * when the transcript was condensed before a round — rendered server-side in
 * both states the stream can put it in (the older rounds as a Stand, their
 * results stubbed) and in both languages, plus the one wiring the template
 * must keep: the Stand's text unfolds behind a button, a stub row has none.
 */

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

const STAND = "FRAGE: Welche Bewertungsgruppe hat Bericht 752329?\n"
    + "ERKENNTNISSE:\n- Gruppe B [Quelle 1].\nBELEGE:\n- [Quelle 1] a.pdf S. 1: Gruppe B.";

const stand: CompactStep = {
    key: "c1", kind: "compact", active: false, mode: "stand", count: 10, throughRound: 4,
    model: "qwen3:8b", ms: 2100, beforeTokens: 31_000, afterTokens: 9_000, text: STAND,
    round: 5,
};
const stub: CompactStep = {
    key: "c2", kind: "compact", active: false, mode: "stub", count: 3,
    beforeTokens: 12_000, afterTokens: 8_000, round: 5,
};

describe("the compaction row", () => {
    it("names the rounds, the model and the tokens of a Stand — never the time", async () => {
        const html = await render(AgentCompactStep, { step: stand });
        expect(html).toContain("Verlauf verdichtet");
        expect(html).toContain("Runden 1–4 → Stand");
        expect(html).toContain("qwen3:8b");
        expect(html).not.toContain("2,1");
        expect(html).toContain("31.000 → 9.000 Token");
        expect(html).toContain('data-compact-mode="stand"');
        // The Stand unfolds behind a button; folded by default.
        expect(html).toContain("<button");
        expect(html).toContain('aria-expanded="false"');
        expect(html).not.toContain("data-compact-text");
    });

    it("says how many results were stubbed, with nothing to unfold", async () => {
        const html = await render(AgentCompactStep, { step: stub });
        expect(html).toContain("Verlauf verdichtet");
        expect(html).toContain("3 frühere Werkzeug-Ergebnisse gekürzt");
        expect(html).toContain("12.000 → 8.000 Token");
        expect(html).toContain('data-compact-mode="stub"');
        expect(html).not.toContain("<button");
        expect(html).not.toContain("aria-expanded");
        // One result, one form.
        const one = await render(AgentCompactStep, { step: { ...stub, count: 1 } });
        expect(one).toContain("ein früheres Werkzeug-Ergebnis gekürzt");
    });

    it("reads in English too", async () => {
        i18n.global.locale.value = "en-US";
        const html = await render(AgentCompactStep, { step: stand });
        expect(html).toContain("History condensed");
        expect(html).toContain("rounds 1–4 → Stand");
        expect(html).not.toContain("2.1");
        expect(html).toContain("31,000 → 9,000 tokens");
        const stubbed = await render(AgentCompactStep, { step: stub });
        expect(stubbed).toContain("3 earlier tool results stubbed");
    });

    it("stands as a row of the timeline, with the rail trimmed at the ends", async () => {
        const html = await render(AgentCompactStep, { step: stand, first: true, last: true });
        expect(html).toContain("data-compact-step");
        // A first-and-last row draws no connector line at all.
        expect(html).not.toContain("bg-border");
    });
});
