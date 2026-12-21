import { describe, expect, it } from "vitest";
import { sectionsByGroup, spansGroups, type GroupRef } from "./holdingsByGroup";

/**
 * The holdings, divided by the group that holds them — only when a person sees
 * projects of more than one group (2026-10-14).
 */

const holz: GroupRef = { id: 2, name: "Holzbau" };
const allg: GroupRef = { id: 1, name: "Allgemein" };

describe("the holdings by group", () => {
    it("stays one plain list where everything is one group's", () => {
        const map = new Map([[10, holz], [11, holz]]);
        expect(spansGroups(map)).toBe(false);
        expect(sectionsByGroup([{ project_id: 10 }, { project_id: 11 }], map)).toBeNull();
    });

    it("divides by group, sections by name, rows in listing order", () => {
        const map = new Map([[10, holz], [11, allg], [12, holz]]);
        const sections = sectionsByGroup(
            [{ project_id: 10 }, { project_id: 11 }, { project_id: 12 }], map)!;
        expect(sections.map((s) => s.group?.name)).toEqual(["Allgemein", "Holzbau"]);
        expect(sections[1].rows.map((r) => r.index)).toEqual([0, 2]);
    });

    it("puts what has no known group last", () => {
        const map = new Map([[10, holz], [11, allg]]);
        const sections = sectionsByGroup([{ project_id: 99 }, { project_id: 10 }, { project_id: null }], map)!;
        expect(sections.map((s) => s.group?.name ?? null)).toEqual(["Holzbau", null]);
        expect(sections[1].rows.map((r) => r.index)).toEqual([0, 2]);
    });
});
