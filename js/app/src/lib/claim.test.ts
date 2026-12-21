import { describe, expect, it } from "vitest";
import { claimFor, claimFrom, MAX_CLAIM_CHARS } from "./claim";

// The paragraph from the report that started this (2026-09-26), as the
// rendered answer reads around its buttons.
const PARA =
    "Empfohlenes Verfahren: Das Rührreibschweißen (FSW) ist das im Bestand am häufigsten " +
    "diskutierte Verfahren für das Fügen von Aluminium mit Kupfer [18]. Es eignet sich " +
    "prinzipiell auch für artfremde Verbindungen, wobei die seitliche Positionierung der " +
    "Stoßfläche zum Werkzeug „von entscheidender Bedeutung“ ist [18]. Bei FSW liegt die " +
    "Temperatur unterhalb der Schmelztemperatur, wodurch die Bildung intermetallischer Phasen " +
    "weitgehend vermieden wird – ein wesentlicher Vorteil gegenüber Lichtbogenverfahren ";

describe("the claim around a citation", () => {
    it("is the sentence the number closes", () => {
        expect(claimFrom(PARA, "[39].")).toBe(
            "Bei FSW liegt die Temperatur unterhalb der Schmelztemperatur, wodurch die Bildung " +
            "intermetallischer Phasen weitgehend vermieden wird – ein wesentlicher Vorteil " +
            "gegenüber Lichtbogenverfahren.",
        );
    });

    it("reads past citations of earlier sentences and the other numbers of its list", () => {
        const before = "Rm lag bei 235 MPa [4]. Die Dehngrenze betrug 180 MPa [5] ";
        expect(claimFrom(before, " [6].")).toBe("Die Dehngrenze betrug 180 MPa.");
    });

    it("takes the rest of the sentence when the number stands inside it", () => {
        expect(claimFrom("Die Naht Z1 [3]", " riss bei 12 % Dehnung. Danach kam Z2."))
            .toBe("Die Naht Z1 riss bei 12 % Dehnung.");
    });

    it("does not end a sentence at an abbreviation", () => {
        expect(claimFrom("Geprüft wurde z. B. Probe Z2 bei 20 °C ", ""))
            .toBe("Geprüft wurde z. B. Probe Z2 bei 20 °C");
    });

    it("takes a number after the full stop as the sentence before it", () => {
        expect(claimFrom("Erstes. Die Probe versagte im Grundwerkstoff. ", ""))
            .toBe("Die Probe versagte im Grundwerkstoff.");
    });

    it("stays a sentence, not a paragraph", () => {
        expect(claimFrom("x ".repeat(2000), "").length).toBeLessThanOrEqual(MAX_CLAIM_CHARS);
    });
});

// A click that names the source from elsewhere — the sources list, the
// gallery, the swarm's ledger — reads the same sentence off the Markdown.
const ANSWER = [
    "## Ergebnis",
    "",
    "Die **Zugfestigkeit** lag bei 235 MPa [Quelle 4]. Die Dehngrenze betrug",
    "180 MPa [5] und die Bruchdehnung 12 % [Quelle 4, 6].",
    "",
    "- Probe Z1 riss im Grundwerkstoff [7].",
    "- Probe Z2 riss in der WEZ [1-3].",
    "",
    "| Probe | Rm | Beleg |",
    "|---|---|---|",
    "| Z3 | 240 MPa | Riss in der Naht [8] |",
    "",
    "![Bruchfläche](quelle:9)",
].join("\n");

describe("the claim behind a source's first citation in the answer", () => {
    it("is the sentence around the first number citing it, marks removed", () => {
        expect(claimFor(ANSWER, 4)).toBe("Die Zugfestigkeit lag bei 235 MPa.");
        expect(claimFor(ANSWER, 5)).toBe("Die Dehngrenze betrug 180 MPa und die Bruchdehnung 12 %.");
    });

    it("finds a number inside a list or a range, and stays in its list item", () => {
        expect(claimFor(ANSWER, 6)).toBe("Die Dehngrenze betrug 180 MPa und die Bruchdehnung 12 %.");
        expect(claimFor(ANSWER, 7)).toBe("Probe Z1 riss im Grundwerkstoff.");
        expect(claimFor(ANSWER, 2)).toBe("Probe Z2 riss in der WEZ.");
    });

    it("stays in the cell of a table row", () => {
        expect(claimFor(ANSWER, 8)).toBe("Riss in der Naht");
    });

    it("is empty where the answer cites the source only as a picture, or not at all", () => {
        expect(claimFor(ANSWER, 9)).toBe("");
        expect(claimFor(ANSWER, 42)).toBe("");
        expect(claimFor("", 4)).toBe("");
    });

    it("does not cross a blank line into the paragraph before", () => {
        expect(claimFor("Erster Absatz ohne Punkt\n\nZweiter [3]", 3)).toBe("Zweiter");
    });

    it("reads a formula as its TeX, the way the rendered answer gives it", () => {
        // KaTeX draws a formula three times over; claimAround reads its TeX
        // once (lib/mathText), and the Markdown reading says the same.
        expect(claimFor("Das Verhältnis $R_m/R_{p0,2}$ lag bei 1,3 [2].", 2)).toBe(
            "Das Verhältnis R_m/R_{p0,2} lag bei 1,3.",
        );
        expect(claimFor("Mit \\(\\sigma = F/S_0\\) folgt **235 MPa** [2].", 2)).toBe(
            "Mit \\sigma = F/S_0 folgt 235 MPa.",
        );
        expect(claimFor("Kosten $5 und 10 [2].", 2)).toBe("Kosten $5 und 10.");
    });
});
