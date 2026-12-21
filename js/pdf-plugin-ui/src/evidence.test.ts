import { describe, expect, it } from "vitest";
import { findEvidence } from "./evidence";
import { findLoose } from "./looseMatch";

// A text layer as pdf.js concatenates it: items glued, a hyphenated line break,
// a ligature, typographic quotes.
const LAYER =
    "Die Zugprobe Z1 wurde bei Raumtemperatur geprüft.Die Zugfestig-keit Rm lag bei 235 MPa, " +
    "die Dehngrenze bei 180 MPa. Die Oberﬂäche der Naht war „glatt“ und ohne Risse. " +
    "Tabelle 3 zeigt die Werte.";

const slice = (m: { start: number; end: number }) => LAYER.slice(m.start, m.end);

describe("the sentences a claim rests on, on one page", () => {
    it("finds a sentence across glued items and a line-break hyphen", () => {
        const got = findEvidence(LAYER, ["Die Zugfestigkeit Rm lag bei 235 MPa, die Dehngrenze bei 180 MPa."]);
        expect(got).toHaveLength(1);
        expect(slice(got[0])).toBe("Die Zugfestig-keit Rm lag bei 235 MPa, die Dehngrenze bei 180 MPa.");
    });

    it("reads a ligature and straight quotes as the layer's", () => {
        const got = findEvidence(LAYER, ['Die Oberfläche der Naht war "glatt" und ohne Risse.']);
        expect(got).toHaveLength(1);
        expect(slice(got[0])).toContain("Oberﬂäche");
    });

    it("lights the runs of a sentence that differs in one word", () => {
        // "Raumtemperatur" misread in the reading: the runs around it still match.
        const got = findEvidence(LAYER, [
            "Die Zugprobe Z1 wurde bei Raumtemparatur geprüft. Die Zugfestigkeit Rm lag bei 235 MPa, die Dehngrenze bei 180 MPa.",
        ]);
        expect(got.length).toBeGreaterThan(0);
        expect(got.map(slice).join(" ")).toContain("235 MPa");
    });

    it("finds nothing for a sentence from another page", () => {
        expect(findEvidence(LAYER, ["Im Schliffbild zeigt die Naht keine intermetallischen Phasen."])).toEqual([]);
    });

    it("returns stretches in page order, merged when they touch", () => {
        const got = findEvidence(LAYER, [
            "Tabelle 3 zeigt die Werte.",
            "Die Zugprobe Z1 wurde bei Raumtemperatur geprüft.",
        ]);
        expect(got.map(slice)).toEqual([
            "Die Zugprobe Z1 wurde bei Raumtemperatur geprüft.",
            "Tabelle 3 zeigt die Werte.",
        ]);
    });
});

describe("the loose match", () => {
    it("reads a decomposed or a LaTeX umlaut in the layer as the quote's", () => {
        // `u` + U+0308 and a spacing `¨` before the letter, as some PDFs set
        // them; compared one code unit at a time neither met the `ü`.
        expect(findLoose("Die Pru\u0308fung", "Prüfung")).toEqual([{ start: 4, end: 12 }]);
        expect(findLoose("Die Pr\u00A8ufung", "Prüfung")).toEqual([{ start: 4, end: 12 }]);
    });

    it("reads a Symbol glyph's private-use code as the letter the stored text has", () => {
        // A Word-made PDF writes σ as U+F073; the stored page says σ.
        expect(findLoose("Spannung \uF073n = 5", "Spannung σn")).toEqual([{ start: 0, end: 11 }]);
    });

    it("still refuses a needle of almost nothing", () => {
        expect(findLoose(LAYER, "„“ -")).toEqual([]);
    });
});
