import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * Every list that offers a source opens it through the viewer store's one
 * door (2026-09-26, "Every source opens through one door").
 *
 * The number in the answer, the sources list, the gallery, the rows under a
 * tool step, the swarm's finds and the comparison used to open a source each
 * on its own — and each a little differently: the sources list opened the
 * same source without even its words, and only the number in the answer
 * brought the sentence its claim rests on. What a source paints is decided
 * ONCE, in `viewer.openCited`; a list that opens a source itself paints it
 * its own way again, and nothing fails but the eye. So the wiring gets a
 * test.
 */

const read = (name: string) =>
    readFileSync(fileURLToPath(new URL(`../${name}`, import.meta.url)), "utf-8");

describe("every source opens through the one door", () => {
    it("the number in the answer and the sources list, with the answer's sentence", () => {
        const agent = read("composables/useAgent.ts");
        expect(agent).toMatch(/openCited\(source, claim \|\| claimCiting\(no\)\)/);
        expect(agent).not.toMatch(/viewer\.openItem\(/);

        const browser = read("components/sources/SourcesBrowser.vue");
        expect(browser).toMatch(/function openAgentSource[\s\S]*?useAgent\(\)\.openCitation\(source\.no\)/);
    });

    it("the rows under a tool step, with their passage", () => {
        const step = read("components/agent/AgentToolStep.vue");
        expect(step).toMatch(/function openResult[\s\S]*?viewer\.openCited\(/);
        expect(step).not.toMatch(/viewer\.openItem\(|viewer\.openDocument\(/);
    });

    it("the comparison, with the sentence around the number", () => {
        const comparison = read("components/agent/ComparisonMessage.vue");
        expect(comparison).toMatch(/viewer\.openCited\(source, claim \|\| claimFor\(/);
        expect(comparison).toMatch(/openCited\(no, claimAround\(target\)\)/);
        expect(comparison).not.toMatch(/window\.open\(|viewer\.openItem\(/);
    });

    it("the swarm's finds", () => {
        const swarm = read("stores/swarm.ts");
        expect(swarm).toMatch(/function openFind[\s\S]*?openCited\(\{/);
        expect(swarm).not.toMatch(/viewer\.openItem\(|viewer\.openDocument\(/);
    });
});
