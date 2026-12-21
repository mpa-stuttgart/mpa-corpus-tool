import { describe, expect, it } from "vitest";
import {
    CATCH_UP_S,
    MIN_CPS,
    commonPrefix,
    nextReveal,
    stableEnd,
    toWordBoundary,
} from "./streamReveal";

describe("the pace of a streamed answer", () => {
    it("turns a burst into a flow that catches up within about a second", () => {
        // 600 characters land at once: the first frame shows a slice, not all.
        const first = nextReveal(0, 600, 16, false);
        expect(first).toBeGreaterThan(0);
        expect(first).toBeLessThan(40);
        // The catch-up is proportional, so it closes exponentially: about
        // three quarters after 1.5 time constants, nearly all after three.
        let shown = 0;
        for (let t = 0; t < 1000 * CATCH_UP_S * 1.5; t += 45) shown = nextReveal(shown, 600, 45, false);
        expect(shown).toBeGreaterThan(420);
        for (let t = 0; t < 1000 * CATCH_UP_S * 1.5; t += 45) shown = nextReveal(shown, 600, 45, false);
        expect(shown).toBeGreaterThan(560);
    });

    it("never goes slower than the floor, and never past what arrived", () => {
        expect(nextReveal(0, 5, 1000, false)).toBe(5);
        expect(nextReveal(0, 1000, 1000, false)).toBeGreaterThanOrEqual(MIN_CPS);
        expect(nextReveal(10, 10, 16, false)).toBe(10);
    });

    it("drains quicker once the stream has ended", () => {
        expect(nextReveal(0, 600, 45, true)).toBeGreaterThan(nextReveal(0, 600, 45, false));
    });

    it("a long gap (a tab in the background) is one long step, not a replay", () => {
        expect(nextReveal(0, 400, 60_000, false)).toBe(400);
    });

    it("cuts on a word boundary", () => {
        const text = "Die Zugfestigkeit betrug 520 MPa";
        expect(toWordBoundary(text, 6)).toBe(17);
        expect(toWordBoundary(text, text.length)).toBe(text.length);
    });

    it("resumes from what a restated answer shares", () => {
        expect(commonPrefix("Die Probe riss", "Die Probe brach")).toBe(10);
    });
});

describe("nothing half-formed is shown", () => {
    const all = (text: string) => text.slice(0, stableEnd(text, text.length));

    it("holds back an open bold, code or math mark on the line being typed", () => {
        expect(all("Die Probe **riss am")).toBe("Die Probe ");
        expect(all("Die Probe **riss** am")).toBe("Die Probe **riss** am");
        expect(all("Feld `schwei")).toBe("Feld ");
        expect(all("mit $\\sigma = ")).toBe("mit ");
    });

    it("holds back a citation or figure still being typed", () => {
        expect(all("belegt [Quelle 4")).toBe("belegt ");
        expect(all("belegt [Quelle 4] und")).toBe("belegt [Quelle 4] und");
        expect(all("Bild ![Riss](quelle:")).toBe("Bild ");
    });

    it("holds back an unfinished display-math block", () => {
        expect(all("Es gilt\n\n$$\n\\sigma = F/")).toBe("Es gilt\n\n");
    });

    it("holds back math in the LaTeX spelling from its backslash", () => {
        // A `\[` block over lines: neither its body nor the lone backslash
        // stands as text before the closer arrives.
        expect(all("Es gilt:\n\\[\n\\sigma = \\frac{F}{")).toBe("Es gilt:\n");
        expect(all("Es gilt:\n\\[\n\\sigma = F/A\n\\]\nfertig")).toBe(
            "Es gilt:\n\\[\n\\sigma = F/A\n\\]\nfertig",
        );
        expect(all("mit \\(R_{p0,2")).toBe("mit ");
        expect(all("mit \\(R_{p0,2}\\) und")).toBe("mit \\(R_{p0,2}\\) und");
    });

    it("does not hold back an escaped dollar as an open formula", () => {
        expect(all("kostet \\$5 und mehr")).toBe("kostet \\$5 und mehr");
    });

    it("shows a table only once it has its separator, row by complete row", () => {
        expect(all("Werte:\n\n| a | b |\n")).toBe("Werte:\n\n");
        expect(all("Werte:\n\n| a | b |\n|---|---|\n| 1 | 2")).toBe(
            "Werte:\n\n| a | b |\n|---|---|\n",
        );
        expect(all("Werte:\n\n| a | b |\n|---|---|\n| 1 | 2 |\n")).toBe(
            "Werte:\n\n| a | b |\n|---|---|\n| 1 | 2 |\n",
        );
    });

    it("moves a cut inside an already closed construct past its end", () => {
        // The bold phrase has arrived whole: it appears as one piece.
        expect(stableEnd("Die **Probe** riss", 6)).toBe(13);
        // A cut in a table's header, the separator already there: the header
        // and separator come together — the pace must never be pushed back
        // before the table again (that deadlocked the reveal, seen live).
        const table = "Werte:\n\n| a | b |\n|---|---|\n| 1 | 2 |\n";
        expect(stableEnd(table, 12)).toBe(table.indexOf("| 1"));
        expect(stableEnd(table, table.indexOf("| 1") + 2)).toBe(table.length);
        // A citation still being typed at the end of what arrived: held.
        expect(stableEnd("belegt [Quelle 4", 10)).toBe(7);
    });

    it("leaves plain prose alone", () => {
        expect(all("Die Probe riss im Grundwerkstoff.")).toBe("Die Probe riss im Grundwerkstoff.");
    });
});
