import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { inNoGroup } from "./noGroup";

/** The guard over the notice for somebody in no group (2026-11-06). */
describe("in no group", () => {
    it("replaces a page that reads in a group, and only that", () => {
        expect(inNoGroup({ group: null }, { corpus: true })).toBe(true);
        expect(inNoGroup({ group: undefined }, { corpus: true })).toBe(true);
        expect(inNoGroup({ group: 3 }, { corpus: true })).toBe(false);
        // The administration pages stay: the global admin adds people there.
        expect(inNoGroup({ group: null }, {})).toBe(false);
        expect(inNoGroup(undefined, { corpus: true })).toBe(false);
    });

    it("marks the research, the chats and the projects page", () => {
        const routes = readFileSync(fileURLToPath(new URL("../router/index.ts", import.meta.url)), "utf-8");
        for (const name of ["home", "agent", "chat", "projects"]) {
            expect(routes).toMatch(new RegExp(`name: "${name}"[^}]*meta: \\{ corpus: true \\}`));
        }
        const shell = readFileSync(
            fileURLToPath(new URL("../components/workbench/Workbench.vue", import.meta.url)), "utf-8");
        expect(shell).toContain("inNoGroup(auth.user, route.meta)");
    });
});
