import { describe, expect, it } from "vitest";
import { findLoose, normalizeLoose } from "./looseMatch";

describe("normalizeLoose", () => {
    it("maps every character back to where it came from", () => {
        const { norm, map } = normalizeLoose("Zug- festigkeit");
        expect(norm).toBe("zugfestigkeit");
        expect(map[0]).toBe(0);
        // "f" is the 6th character of the original string.
        expect(map[norm.indexOf("f")]).toBe(5);
    });
});

describe("findLoose", () => {
    it("finds a phrase the PDF text layer glued together", () => {
        const page = "DieZugfestigkeitbetrug480MPa.";
        const [match] = findLoose(page, "Die Zugfestigkeit betrug 480 MPa.");
        expect(page.slice(match.start, match.end)).toBe("DieZugfestigkeitbetrug480MPa.");
    });

    it("finds a passage the quote de-hyphenated", () => {
        const page = "Die Zug-\nfestigkeit lag hoch";
        const [match] = findLoose(page, "Die Zugfestigkeit lag hoch");
        expect(page.slice(match.start, match.end)).toBe("Die Zug-\nfestigkeit lag hoch");
    });

    it("ignores case", () => {
        expect(findLoose("Werkstoff S355", "werkstoff s355")).toHaveLength(1);
    });

    it("returns every occurrence, without overlap", () => {
        expect(findLoose("Probe A, Probe B, Probe C", "Probe")).toHaveLength(3);
    });

    it("reports nothing for a needle that carries no letters", () => {
        expect(findLoose("Seite 12 - Anhang", " - ")).toEqual([]);
    });

    it("reports nothing when the phrase is not there", () => {
        expect(findLoose("Die Zugfestigkeit betrug 480 MPa.", "Kerbschlagarbeit")).toEqual([]);
    });
});

describe("decomposed and spacing accents", () => {
    // A PDF text layer may spell an umlaut as `u` + U+0308 or, from LaTeX, as
    // a spacing `¨` before the letter; the quote has the composed `ü`.
    it("finds a composed passage in a decomposed text, and the other way round", () => {
        const nfd = "Die Pru\u0308fung ergab Gro\u0308ße";
        expect(findLoose(nfd, "Prüfung ergab Größe")).toEqual([{ start: 4, end: nfd.length }]);
        expect(findLoose("Die Prüfung", "Pru\u0308fung")).toEqual([{ start: 4, end: 11 }]);
    });

    it("reads a spacing diaeresis before its letter as the umlaut", () => {
        const latex = "Pr\u00A8ufung bestanden";
        expect(findLoose(latex, "Prüfung")).toEqual([{ start: 0, end: 8 }]);
    });

    it("ends a match after the marks of its last letter", () => {
        expect(findLoose("Gru\u0308n", "grü")).toEqual([{ start: 0, end: 4 }]);
    });

    // The stored text is spelled one way (mpa_corpus.spelling); the layer is
    // what pdfTeX wrote: an acute on a dotless ı, a cedilla after its letter.
    it("reads an accent on a dotless i and a trailing cedilla as the stored letter", () => {
        expect(findLoose("Echeverr\u00B4\u0131a", "Echeverría")).toEqual([{ start: 0, end: 11 }]);
        expect(findLoose("Elc\u00B8i", "Elçi")).toEqual([{ start: 0, end: 5 }]);
    });

    it("reads the increment sign as the Greek delta the stored text has", () => {
        expect(findLoose("Der Wert \u2206K betrug", "ΔK betrug")).toEqual([{ start: 9, end: 18 }]);
    });
});
