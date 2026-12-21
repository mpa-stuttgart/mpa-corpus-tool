import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const src = fileURLToPath(new URL("..", import.meta.url));
const read = (...parts: string[]) => readFileSync(join(src, ...parts), "utf8");

/**
 * A question leaves with the Enter key (2026-09-26): the arrow button
 * said nothing the key did not already do, so it is gone from every composer.
 * What stays beside the box is the one thing a key cannot do — stopping the
 * running turn — and it stays the whole turn, whatever is typed.
 *
 * Read from disk like the other surface guards: no DOM, no mount, just the
 * sources saying what they offer.
 */
describe("a question leaves with the Enter key", () => {
    const composers: readonly (readonly string[])[] = [
        ["components", "agent", "AgentComposer.vue"],
        ["components", "agent", "ComparisonPanel.vue"],
    ];

    for (const parts of composers) {
        const file = parts[parts.length - 1];
        it(`${file} has no send button`, () => {
            const source = read(...parts);
            expect(source).not.toMatch(/\bArrowUp\b/);
            expect(source).not.toMatch(/\bCornerDownRight\b/);
            expect(source).not.toMatch(/["']agent\.send["']/);
            expect(source).not.toContain("agent.steerSend");
        });
    }

    it("Enter submits in every composer", () => {
        const enterKey = 'event.key === "Enter" && !event.shiftKey && !event.isComposing';
        expect(read("components", "agent", "ComposerInput.vue")).toContain(enterKey);
        expect(read("components", "agent", "ComparisonPanel.vue")).toContain(enterKey);
    });

    it("abort stands beside the main composer the whole turn, whatever is typed", () => {
        const source = read("components", "agent", "AgentComposer.vue");
        expect(source).toContain('v-if="agent.streaming.value"');
        expect(source).not.toContain('v-if="agent.streaming.value && !canSteer"');
    });

    it("the send keys are gone from both catalogues", () => {
        for (const locale of ["de.ts", "en-US.ts"]) {
            expect(read("i18n", "locales", locale)).not.toMatch(/^\s*steerSend(Swarm)?:/m);
        }
    });
});
