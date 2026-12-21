import { describe, expect, it } from "vitest";
import { fitSnippet, snippetSegments } from "./snippet";

const text = (snippet: string) =>
    fitSnippet(snippetSegments(snippet)).map((s) => (s.mark ? `[${s.text}]` : s.text)).join("");

// A result row has one line and truncates at its end, so what stands before
// the first match decides whether the match is on screen (2026-10-30).
describe("a snippet fitted to one line", () => {
    it("cuts a long lead-in to a few words behind an ellipsis", () => {
        const out = text("Die Probe wurde nach dem Verfahren der Norm bei Raumtemperatur geprüft und die >>Zugfestigkeit<< betrug 480 MPa");
        expect(out.startsWith("… ")).toBe(true);
        expect(out).toContain("[Zugfestigkeit] betrug 480 MPa");
        expect(out.indexOf("[Zugfestigkeit]")).toBeLessThan(30);
    });

    it("never cuts a word in half", () => {
        const out = text("Einleitung Grundwerkstoffe Schweißzusatzwerkstoffe Wärmebehandlung >>Naht<<");
        const lead = out.slice(2, out.indexOf("[")).trim();
        for (const word of lead.split(/\s+/)) {
            expect(["Einleitung", "Grundwerkstoffe", "Schweißzusatzwerkstoffe", "Wärmebehandlung"]).toContain(word);
        }
    });

    it("folds a long stretch between two matches", () => {
        const out = text(">>Naht<< wurde nach dem Schweißen über die gesamte Länge visuell und mit Ultraschall geprüft, die >>Härte<< lag bei 220 HV");
        expect(out).toMatch(/^\[Naht\] wurde nach … .*\[Härte\] lag bei 220 HV$/);
        expect(out.length).toBeLessThan(70);
    });

    it("leaves a short lead-in, short gaps and the end alone", () => {
        expect(text("Die >>Naht<< und die >>Härte<< danach sehr lang weiter bis zum Ende des Textes"))
            .toBe("Die [Naht] und die [Härte] danach sehr lang weiter bis zum Ende des Textes");
    });

    it("keeps a lead-in ellipsis the search already put there", () => {
        expect(text("… kurz >>Naht<<")).toBe("… kurz [Naht]");
    });

    it("leaves a snippet without a match as it is", () => {
        expect(text("nur Text ohne Treffer")).toBe("nur Text ohne Treffer");
    });
});
