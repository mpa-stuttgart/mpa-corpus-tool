import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * Where a running research reports from.
 *
 * It used to report out of the step tree, in the trailing "working" row — a row
 * that exists only in the gaps between steps, so anything in it flashed up and
 * vanished again. The status moved to the model (which has just read the
 * results and is the only thing that can say where it stands) and the display
 * to the composer, which holds still.
 *
 * A guard rather than a convention, because the old shape is the obvious one to
 * write again: a status belongs with the steps, and the steps are right there.
 */

const COMPONENTS = fileURLToPath(new URL(".", import.meta.url));

const read = (...parts: string[]) => readFileSync(join(COMPONENTS, ...parts), "utf8");
const template = (source: string) => source.slice(source.indexOf("<template>"));

describe("the running research reports over the composer", () => {
    it("the composer carries the strip, hovering over the timeline", () => {
        const source = read("agent", "AgentComposer.vue");
        expect(source).toContain("AgentProgressHint");
        // `bottom-full` inside a `relative` box: it hangs over the conversation
        // instead of taking a row, so the composer never moves under the hands
        // of somebody typing.
        expect(template(source)).toContain('class="relative"');
        expect(template(read("agent", "AgentProgressHint.vue"))).toContain("bottom-full");
    });

    it("the strip stands on the conversation's measure, not the column's edge", () => {
        // The composer box and the transcript are centred on `chat-measure`.
        // A strip spanning the whole column with `items-start` hung at the
        // column's left edge, beside everything else (2026-09-26).
        const source = template(read("agent", "AgentProgressHint.vue"));
        expect(source).toMatch(/class="chat-measure[^"]*items-start/);
    });

    it("the status does not spin beside the spinner", () => {
        // The step tree spins for the whole turn. A second turning thing on
        // the same screen reads as a second thing happening, and this box is
        // not a progress indicator — it is a sentence about the research, and
        // it holds still. No mark beside it either (2026-09-26): a face there
        // read as a mascot.
        const source = read("agent", "AgentProgressHint.vue");
        expect(source).not.toContain("AgentMark");
        expect(template(source)).not.toContain("animate-spin");
    });

    it("says how near the answer is, in words and a meter that holds still", () => {
        // 2026-09-27: whether there is time for a coffee. A stage from the
        // stream (lib/outlook), never a clock — and nothing that turns.
        const source = read("agent", "AgentProgressHint.vue");
        const markup = template(source);
        expect(source).toContain("outlookOf(live.value, { finalizing: agent.finalizing.value })");
        expect(markup).toContain("data-agent-outlook");
        expect(markup).toContain("data-outlook-meter");
        expect(markup).toContain('v-for="segment in 3"');
        expect(markup).toContain("agent.outlook.stage.");
        expect(markup).toContain("showStatus || showOutlook");
        expect(markup).not.toContain("animate-spin");
        expect(markup).not.toContain("animate-pulse");
        // No clock behind it either: nothing here ticks (2026-10-15, the
        // seconds counter it once had is gone with its composable).
        expect(source).not.toMatch(/useElapsed|setInterval/);
    });

    it("has no line for a question of the swarm, nor a row in the chat", () => {
        // 2026-11-29: a swarm asks the person nothing — the lead manages its
        // workers — so neither the caption nor the timeline has a question
        // of the swarm to show.
        const source = read("agent", "AgentProgressHint.vue");
        const markup = template(source);
        expect(markup).not.toContain("data-agent-asking");
        expect(markup).not.toContain("data-agent-review");
        expect(source).not.toContain("askingWorkers");
        expect(template(read("agent", "AgentMessage.vue"))).not.toContain("<AgentAskStep");
    });

    it("offers no way out of the house", () => {
        // 2026-10-14: nothing leaves the house — the caption carries no offer
        // to ask outside, and the step tree no side door.
        const markup = template(read("agent", "AgentProgressHint.vue"));
        expect(markup).toContain('v-if="showStatus"');
        expect(markup).not.toContain("showOffer");
        expect(read("agent", "AgentMessage.vue")).not.toContain("agent.switchExternal");
    });
});
