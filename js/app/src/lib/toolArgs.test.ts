import { describe, expect, it } from "vitest";
import { argLine, fieldName, toolArgParts } from "@/lib/toolArgs";

/**
 * A tool call's arguments as the reader reads them — the lead's tool rows and
 * a swarm worker's row share this one reading. The worker's row showed the
 * backend's `query=Riss, material_group=Stahl, year_from=2015` before: English
 * schema names on a German page.
 */
const words = {
    t: (key: string, params?: Record<string, unknown>) =>
        `${key}${params ? JSON.stringify(params) : ""}`,
    nameOf: (id: string) => ({ material_group: "Werkstoffgruppe", year: "Jahr" }[id] ?? id),
};

describe("a tool call's arguments", () => {
    it("reads the query plainly and labels a filter by its declared name", () => {
        const parts = toolArgParts({ query: "Riss", material_group: "Stahl" }, "x", words);
        expect(parts).toEqual([{ value: "Riss" }, { label: "Werkstoffgruppe", value: "Stahl" }]);
        expect(argLine(parts)).toBe("Riss · Werkstoffgruppe: Stahl");
        expect(argLine(parts)).not.toContain("=");
    });

    it("reads a range as one part", () => {
        expect(toolArgParts({ year_from: 2015, year_to: 2020 }, undefined, words))
            .toEqual([{ label: "Jahr", value: "2015–2020" }]);
        expect(toolArgParts({ year_from: 2015 }, undefined, words))
            .toEqual([{ label: "Jahr", value: 'filters.range.fromShort{"value":2015}' }]);
    });

    it("labels a file and gives a page as the position asked for", () => {
        expect(toolArgParts({ file: "B123.pdf", page: 3 }, undefined, words)).toEqual([
            { label: "agent.fileArg", value: "B123.pdf" },
            { value: 'agent.pageArg{"page":3}' },
        ]);
    });

    it("falls back to the display string where no structured arguments came", () => {
        expect(toolArgParts(undefined, "Riss", words)).toEqual([{ value: "Riss" }]);
        expect(toolArgParts(undefined, undefined, words)).toEqual([]);
    });

    it("names a field in the reader's language, else by its id", () => {
        const fields = [{ id: "material_group",
                          name: { de: "Werkstoffgruppe", "en-US": "Material group" } }];
        expect(fieldName(fields, "material_group", "de")).toBe("Werkstoffgruppe");
        expect(fieldName(fields, "material_group", "fr")).toBe("Material group");
        expect(fieldName(fields, "mandant", "de")).toBe("mandant");
        expect(fieldName(undefined, "mandant", "de")).toBe("mandant");
    });
});
