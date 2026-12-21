import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { correction } from "./holdClicked";

/** The guard over holding a clicked row in view while its column narrows. */
describe("hold clicked", () => {
    it("scrolls by how far the row slid, and not for less than a pixel", () => {
        expect(correction(120, 180)).toBe(60);
        expect(correction(120, 90)).toBe(-30);
        expect(correction(120, 120.4)).toBe(0);
    });

    it("is wired into the workbench", () => {
        const columns = readFileSync(
            fileURLToPath(new URL("../components/workbench/WorkbenchColumns.vue", import.meta.url)),
            "utf-8",
        );
        expect(columns).toContain("holdClicked(region.value)");
    });
});
