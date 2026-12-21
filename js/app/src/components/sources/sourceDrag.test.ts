import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * The guard over how a report reaches the chat (2026-09-26).
 *
 * A row of the holdings is dragged onto the composer; that is the one way.
 * The "add" button that used to stand in every row and every result group
 * said the same thing a second time and was dropped ("drag and drop reicht
 * völlig aus"). Nothing fails when somebody puts it back — the drag still
 * works beside it — so the rule gets a test that reads the sources.
 */

const read = (name: string) =>
    readFileSync(fileURLToPath(new URL(`./${name}`, import.meta.url)), "utf-8");

const ROWS = ["SourceRow.vue", "SearchResultGroup.vue"] as const;

describe("a report is dragged into the chat", () => {
    it.each(ROWS)("%s is draggable and announces the drag", (name) => {
        const row = read(name);
        expect(row).toContain('draggable="true"');
        expect(row).toMatch(/@dragstart="emit\('dragStart', \$event\)"/);
    });

    it.each(ROWS)("%s has no add button", (name) => {
        const row = read(name);
        expect(row).not.toContain("addToAgent");
        expect(row).not.toContain("sources.add");
    });

    it("the browser carries the report identity on both drags", () => {
        const browser = read("SourcesBrowser.vue");
        expect(browser).toContain('@drag-start="dragHitToAgent($event, group.project)"');
        expect(browser).toContain('@drag-start="dragHitToAgent($event, item)"');
        expect(browser).not.toContain("add-to-agent");
    });
});
