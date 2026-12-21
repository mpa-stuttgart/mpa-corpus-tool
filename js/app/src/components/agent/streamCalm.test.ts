import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * A streaming answer can be read along (2026-09-26).
 *
 * The obvious code is the old one: render `msg.answer` as it arrives, jump to
 * the end on every change. That is what made the column hectic — bursts of
 * text, markdown flipping as it closed, a view that yanked the first lines
 * away. A guard rather than a convention, because the old shape is shorter.
 */

const here = fileURLToPath(new URL(".", import.meta.url));
const read = (...parts: string[]) => readFileSync(join(here, ...parts), "utf8");

describe("a streaming answer can be read along", () => {
    it("the answer shows what the reveal lets through, not what arrived", () => {
        const source = read("AgentMessage.vue");
        expect(source).toContain("useStreamReveal(");
        expect(source).toMatch(/renderAnswer\(shownAnswer\.value/);
        expect(source).not.toMatch(/renderAnswer\(agentMsg\.value\.answer/);
    });

    it("citations are pills while streaming, off the live registry", () => {
        expect(read("AgentMessage.vue")).toContain("sourcesStore.agentSources");
    });

    it("the actions wait until the answer is fully shown", () => {
        expect(read("AgentMessage.vue")).toMatch(/agentSettled = computed\([\s\S]{0,200}!revealing\.value/);
    });

    it("the timeline glides and holds on the answer instead of jumping to the end", () => {
        const source = read("AgentTimeline.vue");
        expect(source).toContain("followTarget(");
        expect(source).toContain("data-streaming-answer");
        // No deep watch over the transcript: it walked every message per token.
        expect(source).not.toMatch(/deep:\s*true/);
        expect(source).toContain('t("agent.toLatest")');
    });

    it("the caption steps back once the answer is written, and keeps its room", () => {
        const source = read("AgentProgressHint.vue");
        expect(source).toContain("!answering");
        expect(source).toContain("chatOverlayHeight");
        expect(read("AgentTimeline.vue")).toContain("chatOverlayHeight");
    });

    it("rows arrive through the motion role, not their own keyframes", () => {
        const message = read("AgentMessage.vue");
        expect(message).toContain("motion-stream-in");
        expect(message).not.toContain("@keyframes");
        const css = readFileSync(join(here, "..", "..", "motion.css"), "utf8");
        expect(css).toContain("@keyframes motion-stream-in");
        expect(css).toContain("--motion-stream-in:");
    });
});
