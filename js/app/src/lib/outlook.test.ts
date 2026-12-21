import { describe, expect, it } from "vitest";
import { reactive } from "vue";
import de from "@/i18n/locales/de";
import en from "@/i18n/locales/en-US";
import { applyPhase, type PhaseEvent } from "./agentStream";
import { outlookOf, showsCeiling, STAGE_FILL } from "./outlook";
import type { AgentMessage } from "@/composables/useAgent";

/**
 * How near a running research is to its answer (2026-09-27): users asked
 * whether there is time for a coffee. A stage in words and a meter of three,
 * from what the stream already knows — never a clock, never minutes.
 */

function turn(): AgentMessage {
    return reactive({ role: "agent", id: "m", steps: [], status: "streaming",
                      sources: [] }) as AgentMessage;
}
function feed(msg: AgentMessage, ...events: Omit<PhaseEvent, "type">[]) {
    const timer = new Map<number, number>();
    for (const raw of events) applyPhase(msg, { type: "phase", ...raw } as PhaseEvent, timer);
}

describe("the outlook of a research", () => {
    it("says nothing once the turn is over", () => {
        const msg = turn();
        msg.status = "answer";
        expect(outlookOf(msg)).toBeNull();
        expect(outlookOf(null)).toBeNull();
    });

    it("starts with the start, and a cold model is the longest wait", () => {
        const msg = turn();
        expect(outlookOf(msg)).toEqual({ stage: "start", why: "starting" });
        feed(msg, { node: "model", status: "active", model: "lokal/qwen" });
        expect(outlookOf(msg)).toEqual({ stage: "start", why: "loading" });
    });

    it("counts rounds until the model says how near it is", () => {
        const msg = turn();
        feed(msg, { node: "llm", status: "active", round: 1, round_budget: 20 });
        expect(outlookOf(msg)).toMatchObject({ stage: "start", why: "rounds", round: 1, budget: 20 });
        feed(msg, { node: "llm", status: "active", round: 2, round_budget: 20 });
        expect(outlookOf(msg)).toMatchObject({ stage: "middle", why: "rounds", round: 2 });
        // The model's own judgement wins over the count — either way.
        feed(msg, { node: "progress", round: 2, found: true, doing: "Seite lesen",
                    next: "antworten", stage: "near" });
        expect(outlookOf(msg)).toMatchObject({ stage: "near", why: "model" });
        feed(msg, { node: "progress", round: 3, found: true, doing: "", next: "",
                    stage: "start" });
        expect(outlookOf(msg)).toMatchObject({ stage: "start", why: "model" });
        // A word the page does not know is unsaid, and the count speaks again.
        feed(msg, { node: "progress", round: 3, found: true, doing: "", next: "",
                    stage: "irgendwann" });
        expect(msg.progress?.stage).toBeNull();
        expect(outlookOf(msg)).toMatchObject({ stage: "middle", why: "rounds" });
    });

    it("is near on the last round the budget allows", () => {
        const msg = turn();
        feed(msg, { node: "llm", status: "active", round: 6, round_budget: 6 });
        expect(outlookOf(msg)).toMatchObject({ stage: "near", why: "budget" });
    });

    it("is near while the answer is written, or once 'answer now' was pressed", () => {
        const msg = turn();
        feed(msg, { node: "llm", status: "active", round: 1, round_budget: 20 });
        expect(outlookOf(msg, { finalizing: true })).toEqual({ stage: "near", why: "finalizing" });
        feed(msg, { node: "answer", status: "active", round: 1 },
                  { node: "answer", status: "delta", round: 1, delta: "Die" });
        expect(outlookOf(msg)).toEqual({ stage: "near", why: "answering" });
    });

    it("reads a swarm by its own count of directions", () => {
        const msg = turn();
        feed(msg,
             { node: "tool", status: "active", round: 1, tool: "delegate", args: "" },
             { node: "swarm", status: "waiting", round: 1, active: 1, cap: 1 });
        expect(outlookOf(msg)).toEqual({ stage: "start", why: "queued" });
        feed(msg,
             { node: "swarm", status: "active", round: 1, workers: 3 },
             { node: "subagent", status: "active", round: 1, index: 0, task: "A" },
             { node: "subagent", status: "active", round: 1, index: 1, task: "B" },
             { node: "subagent", status: "active", round: 1, index: 2, task: "C" });
        expect(outlookOf(msg)).toMatchObject({ stage: "start", why: "swarm", done: 0, total: 3 });
        feed(msg, { node: "subagent", status: "done", round: 1, index: 1, steps: 3, sources: 2 });
        expect(outlookOf(msg)).toMatchObject({ stage: "middle", why: "swarm", done: 1, total: 3 });
        feed(msg, { node: "subagent", status: "stopped", round: 1, index: 0, steps: 1, sources: 0 },
                  { node: "subagent", status: "done", round: 1, index: 2, steps: 2, sources: 1 });
        expect(outlookOf(msg)).toMatchObject({ stage: "near", why: "merging", done: 3, total: 3 });
        // Merged: the lead goes on with its own rounds.
        feed(msg, { node: "swarm", status: "done", round: 1, workers: 3, ms: 1, sources: 3 },
                  { node: "llm", status: "active", round: 2, round_budget: 20 });
        expect(outlookOf(msg)).toMatchObject({ stage: "middle", why: "rounds" });
    });

    it("says the ceiling only in the last stretch", () => {
        expect(showsCeiling({ stage: "middle", why: "rounds", round: 3, budget: 20 })).toBe(false);
        expect(showsCeiling({ stage: "middle", why: "rounds", round: 18, budget: 20 })).toBe(true);
        expect(showsCeiling({ stage: "start", why: "starting" })).toBe(false);
        expect(STAGE_FILL).toEqual({ start: 1, middle: 2, near: 3 });
    });
});

describe("the outlook never names a time", () => {
    // "The interface shows no durations" (2026-09-26) holds for what is to
    // come: no minutes, no seconds, no countdown in any of its words.
    const TIME = /\d\s*(s|sek|min|h)\b|minute|sekunde|second|stunde|hour|uhr\b|clock/i;
    for (const [lang, messages] of [["de", de], ["en-US", en]] as const) {
        it(`in ${lang}`, () => {
            const outlook = (messages as { agent: { outlook: Record<string, unknown> } }).agent.outlook;
            const words: string[] = [];
            const walk = (node: unknown) => {
                if (typeof node === "string") words.push(node);
                else if (node && typeof node === "object") Object.values(node).forEach(walk);
            };
            walk({ stage: outlook.stage, why: outlook.why });
            expect(words.length).toBeGreaterThan(10);
            for (const word of words) expect(word).not.toMatch(TIME);
        });
    }
});
