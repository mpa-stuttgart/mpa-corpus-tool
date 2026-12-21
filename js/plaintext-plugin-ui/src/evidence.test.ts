import { describe, expect, it } from "vitest";
import { findEvidence, findLoose, findTerms, lineSegments, paintFor } from "./evidence";

describe("where a sentence stands", () => {
    it("matches across line breaks, emphasis and quotation marks", () => {
        const text = "Die **Zugfestigkeit** lag bei\n„520 MPa“ im Mittel.";
        const [found] = findLoose(text, 'Die Zugfestigkeit lag bei "520 MPa" im Mittel.');
        expect(text.slice(found.start, found.end)).toBe(text);
    });

    it("folds case and compatibility forms", () => {
        const text = "Ergebnis: ﬁnale Prüfung";
        const [found] = findLoose(text, "FINALE prüfung");
        expect(text.slice(found.start, found.end)).toBe("ﬁnale Prüfung");
    });

    it("paints a sentence that does not stand whole in runs of its words", () => {
        const text = "Die Probe wurde bei Raumtemperatur geprüft und zeigte keinerlei Risse an der Oberfläche.";
        const sentence = "Die Probe wurde bei Raumtemperatur geprüft und danach zeigte sie keinerlei Risse an der Oberfläche.";
        const found = findEvidence(text, [sentence]);
        expect(found.length).toBeGreaterThan(0);
        expect(text.slice(found[0].start, found[0].end)).toContain("Raumtemperatur");
    });

    it("falls back to the terms where the evidence does not stand", () => {
        const text = "Härte 210 HB, gemessen nach Brinell.";
        expect(paintFor(text, ["Ein ganz anderer Satz über etwas anderes."], ["Brinell"]))
            .toEqual(findTerms(text, ["Brinell"]));
        expect(findTerms(text, ["HB"])).toEqual([]); // too short to paint alone
    });
});

describe("painted lines", () => {
    it("cuts each line at the painted ranges, over a line break too", () => {
        const lines = ["alpha beta", "gamma"];
        const segments = lineSegments(lines, [{ start: 6, end: 13 }]);
        expect(segments).toEqual([
            [{ text: "alpha ", mark: false }, { text: "beta", mark: true }],
            [{ text: "ga", mark: true }, { text: "mma", mark: false }],
        ]);
        expect(lineSegments([""], [])).toEqual([[{ text: "", mark: false }]]);
    });
});
