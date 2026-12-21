import { describe, expect, it } from "vitest";
import type { SearchRing } from "@/stores/groups";
import { UTF8_BOM, clashOf, decodeCsv, fromCsv, matches, nextRole, toCsv, withTerm } from "./searchRings";
import { i18n } from "@/i18n";

const ring: SearchRing = {
    kind: "synonym",
    members: [
        { term: "alpha", role: "both" },
        { term: "beta gamma", role: "target" },
    ],
};

describe("the search-ring editor", () => {
    it("writes a term as the server stores it and never twice", () => {
        expect(withTerm(ring, "  Delta   Epsilon ").members.at(-1)).toEqual({ term: "delta epsilon", role: "both" });
        expect(withTerm(ring, "ALPHA")).toBe(ring);
        expect(withTerm(ring, "  ")).toBe(ring);
    });

    it("turns a role round", () => {
        expect([nextRole("both"), nextRole("input"), nextRole("target")]).toEqual(["input", "target", "both"]);
    });

    it("finds a ring by any of its members", () => {
        expect(matches(ring, "GAMMA")).toBe(true);
        expect(matches(ring, "zeta")).toBe(false);
        expect(matches(ring, "")).toBe(true);
    });

    it("goes out as CSV and comes back the same", () => {
        const rings: SearchRing[] = [
            ring,
            { kind: "material", members: [{ term: "ab 1,5", role: "both" }, { term: 'x"y', role: "input" }] },
        ];
        const csv = toCsv(rings);
        expect(csv.split("\n")[0]).toBe("ring;kind;term;role");
        expect(csv).toContain('2;material;"ab 1,5";both');
        expect(fromCsv(csv)).toEqual({ rings, skipped: 0 });
    });

    it("keeps its umlauts through a spreadsheet, whichever encoding it saves in", () => {
        // German Excel read the export without a byte order mark as
        // `PrÃ¼fung`, and saved it back as Windows-1252, which the import
        // read as UTF-8: every umlaut became U+FFFD (2026-12-09).
        const rings: SearchRing[] = [
            { kind: "synonym", members: [{ term: "prüfung", role: "both" }, { term: "größe", role: "input" }] },
        ];
        const exported = new TextEncoder().encode(UTF8_BOM + toCsv(rings));
        expect([...exported.slice(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
        expect(fromCsv(decodeCsv(exported))).toEqual({ rings, skipped: 0 });

        // "1;synonym;Prüfung;both\r\n1;synonym;Größe;input" as Excel writes it.
        const cp1252 = Uint8Array.from([
            ..."1;synonym;Pr".split("").map((c) => c.charCodeAt(0)), 0xfc,
            ..."fung;both\r\n1;synonym;Gr".split("").map((c) => c.charCodeAt(0)), 0xf6, 0xdf,
            ..."e;input\r\n".split("").map((c) => c.charCodeAt(0)),
        ]);
        expect(fromCsv(decodeCsv(cp1252))).toEqual({ rings, skipped: 0 });
    });

    it("still reads the comma files it wrote before", () => {
        const { rings, skipped } = fromCsv('ring,kind,term,role\n1,material,"ab 1,5",both\n1,material,ä,input\n');
        expect(rings).toEqual([{ kind: "material", members: [{ term: "ab 1,5", role: "both" }, { term: "ä", role: "input" }] }]);
        expect(skipped).toBe(0);
    });

    it("reads a spreadsheet's semicolons and skips what it cannot read", () => {
        const { rings, skipped } = fromCsv("1;synonym;Foo;both\n1;synonym;bar;input\n2;colour;a;both\n3;synonym;;both\n");
        expect(rings).toEqual([{ kind: "synonym", members: [{ term: "foo", role: "both" }, { term: "bar", role: "input" }] }]);
        expect(skipped).toBe(2);
    });

    it("marks a ring that holds two values of one vocabulary, by its terms in any order", () => {
        // The server's answer (2026-12-04, `rings.clashes`): saved, but it
        // spells neither value.
        const warning = { terms: ["1.4301", "1.4404", "edelstahl"], group: "Werkstoffgruppe",
                          values: ["1.4301", "1.4404"] };
        const both: SearchRing = { kind: "synonym", members: [
            { term: "Edelstahl", role: "both" }, { term: "1.4404", role: "input" },
            { term: "1.4301", role: "both" }] };
        expect(clashOf(both, [warning])).toBe(warning);
        expect(clashOf(ring, [warning])).toBeUndefined();
        expect(clashOf(both, [])).toBeUndefined();
        expect(i18n.global.t("groups.rings.clash", { values: "1.4301, 1.4404", group: "Werkstoffgruppe" }))
            .toBe("Enthält 1.4301, 1.4404 aus dem Vokabular Werkstoffgruppe: dieser Ring gilt für keinen dieser Werte in Filtern und Zählungen.");
    });
});
