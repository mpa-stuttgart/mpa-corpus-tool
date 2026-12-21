import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * The guard over the folded sources of an answer (2026-09-26).
 *
 * A document's places are folded under a quiet count, and that is only safe
 * as long as whatever points at a place unfolds its document first: the
 * citation number in the answer scrolls the list to `data-source-nr`, and a
 * folded place is not in the DOM. Drop the `revealNo` wiring and the click
 * still opens the report, the list just never moves — nothing fails but the
 * eye, so it gets a test.
 */

const read = (name: string) =>
    readFileSync(fileURLToPath(new URL(`./${name}`, import.meta.url)), "utf-8");

describe("folded sources", () => {
    it("hands the citation a click asked for to every document", () => {
        const browser = read("SourcesBrowser.vue");
        expect(browser).toMatch(/:reveal-no="sources\.scrollTarget\?\.no/);
    });

    it("unfolds a document for the citation or the place in view", () => {
        const group = read("SourceGroup.vue");
        expect(group).toMatch(/props\.selectedNo, props\.revealNo/);
        expect(group).toContain("unfolded.value = true");
    });

    it("says it unfolds, to a screen reader too", () => {
        const group = read("SourceGroup.vue");
        expect(group).toContain(':aria-expanded="unfolded"');
        expect(group).toContain(':aria-controls="placesId"');
    });
});
