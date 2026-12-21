import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

/**
 * The guard over how a column is made narrow and folded away.
 *
 * 2026-09-26 a column could only be made narrow: the fold button in the
 * header read as a second way to close, and a drag past the floor folded the
 * column away under the pointer. 2026-09-28 folding came back, in two shapes
 * that avoid both complaints: a column dragged too small folds to its rail
 * when the pointer LETS GO (not under it), and the holdings, which cannot
 * close, fold from the one X every header has — still no second icon.
 *
 * The last assertion is the costly one. A handle prop written as an object
 * literal in the template is a new object on every render; the splitter then
 * re-registers the handle and drops a drag after its first step. The page
 * still looks right and every unit test passes — only a real pointer notices.
 */

const read = (name: string) =>
    readFileSync(fileURLToPath(new URL(`./${name}`, import.meta.url)), "utf-8");

describe("column resize", () => {
    it("has one button in the column header — an X that closes, or a fold icon where it cannot", () => {
        const header = read("WorkbenchColumn.vue");
        expect(header).toContain("foldsInstead");
        expect(header).toMatch(/<X v-if="canClose"[^>]*\/>\s*<PanelLeftClose v-else/);
    });

    it("folds a column dragged too small, on release", () => {
        const columns = read("WorkbenchColumns.vue");
        expect(columns).toMatch(/\bcollapsible\b/);
        expect(columns).toMatch(/@collapse="onPanelCollapse\(id\)"/);
        expect(columns).toMatch(/@dragging="onHandleDragging"/);
    });

    it("keeps no layout with a folded panel", () => {
        expect(read("WorkbenchColumns.vue")).toContain("createLayoutStorage()");
    });

    it("passes no object literal to a splitter prop", () => {
        const template = read("WorkbenchColumns.vue").split("<template>").slice(1).join("");
        expect(template).not.toMatch(/:hit-area-margins="\{/);
        expect(template).not.toMatch(/:storage="\{/);
    });

    it("keeps a group when a column joins it — keyed by its place, not by its columns", () => {
        // Keyed by its ids, opening the reader beside the holdings and the
        // chat rebuilt both: the list refetched, an opened project folded,
        // the transcript jumped to its end (2026-11-06).
        const columns = read("WorkbenchColumns.vue");
        expect(columns).toContain("key: `group-${groups++}`");
        expect(columns).not.toMatch(/:key="[^"]*segment\.ids\.join/);
    });
});
