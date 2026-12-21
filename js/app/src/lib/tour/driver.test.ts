import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { clearBand, placingNext, sideFor } from "./driver";

/**
 * The one piece of the tour's geometry that can be checked without a browser:
 * where the box goes when driver.js has run out of room and would otherwise
 * pin it to the bottom edge of the window — which is where the composer is.
 */
describe("clearBand", () => {
    // A control at the foot of a short window: the composer's row of doors.
    const doors = { top: 380, bottom: 412 };
    const VIEWPORT = 460;

    it("puts the box in the band that has room, clear of the thing it explains", () => {
        const band = clearBand(doors, 210, VIEWPORT);
        expect(band.height).toBe(210);
        expect(band.top + band.height).toBeLessThan(doors.top);
    });

    it("goes under a control near the top of the window", () => {
        const band = clearBand({ top: 40, bottom: 72 }, 210, VIEWPORT);
        expect(band.top).toBeGreaterThan(72);
        expect(band.top + band.height).toBeLessThanOrEqual(VIEWPORT);
    });

    it("shortens the box rather than letting it cover the subject", () => {
        const band = clearBand(doors, 400, VIEWPORT);
        expect(band.height).toBeLessThan(400);
        expect(band.top).toBeGreaterThanOrEqual(0);
        expect(band.top + band.height).toBeLessThan(doors.top);
    });
});

/**
 * And which side it opens on in the first place — the decision that keeps the
 * box attached to its control instead of leaving it to driver.js's fallback,
 * which prefers left and right and would put it over the next column.
 */
describe("sideFor", () => {
    it("explains a composer from above it", () => {
        // The docked composer: at the foot of a column, in a whole window.
        expect(sideFor({ top: 760, bottom: 792 }, 210, 820)).toBe("top");
    });

    it("opens downward under a control near the top of the window", () => {
        expect(sideFor({ top: 60, bottom: 92 }, 210, 820)).toBe("bottom");
    });

    it("takes the roomier side when neither has room for the whole box", () => {
        // The empty column centres its composer, and a short window then has
        // no room above for the box; below there is more of it.
        expect(sideFor({ top: 200, bottom: 232 }, 210, 470)).toBe("bottom");
        expect(sideFor({ top: 240, bottom: 272 }, 210, 470)).toBe("top");
    });
});

/**
 * And the one rule of the stylesheet that is not about looks at all.
 */
describe("the box that gets measured", () => {
    it("does not scale as it opens", () => {
        // driver.js measures the popover in the frame in which the animation
        // starts, and a transform is part of that measurement: a box that
        // opens from 96 % is positioned as a box 4 % shorter than it will be,
        // and comes to rest that much further down — on the thing it explains.
        const css = readFileSync(join(__dirname, "..", "..", "tour.css"), "utf8");
        expect(css).toMatch(/\.driver-popover\s*\{[^}]*--motion-shrink-anchored:\s*1/);
    });
});

/**
 * And the gate that decides when a step may be seen. A box is placed several
 * times before it is right — the stage slides over, the anchor is scrolled into
 * view, a tall anchor is aligned — and a reader should see none of that.
 */
describe("placingNext", () => {
    it("waits while the anchor is still moving", () => {
        expect(placingNext({ still: 0, waited: 300, aligned: false })).toBe("wait");
        expect(placingNext({ still: 2, waited: 300, aligned: false })).toBe("wait");
    });

    it("waits out the first frames even when nothing has moved yet", () => {
        // A smooth scroll starts a frame or two after it is asked for. An
        // anchor that has held still for three frames at 30 ms has not yet
        // been shown anything to be still about.
        expect(placingNext({ still: 5, waited: 30, aligned: false })).toBe("wait");
    });

    it("aligns a tall anchor before the box is shown, never after", () => {
        expect(placingNext({ still: 3, waited: 300, aligned: false })).toBe("align");
        expect(placingNext({ still: 3, waited: 300, aligned: true })).toBe("show");
    });

    it("shows the box at last to something that never stops moving", () => {
        // An answer streaming into the column the step points at. A box that
        // follows a moving thing beats a step that never appears.
        expect(placingNext({ still: 0, waited: 2000, aligned: false })).toBe("show");
    });
});

/**
 * The two halves of the gate have to agree: the class the stylesheet hides the
 * box with is the class the module takes off it.
 */
describe("a box that is still being placed", () => {
    it("is invisible, and does not open while it is", () => {
        const css = readFileSync(join(__dirname, "..", "..", "tour.css"), "utf8");
        const rule = css.match(/\.driver-popover\.tour-placing\s*\{[^}]*\}/)?.[0];
        expect(rule).toBeDefined();
        expect(rule).toMatch(/opacity:\s*0/);
        // Without this the opening plays out under a box nobody can see, and
        // the box then appears at the end of it, already open.
        expect(rule).toMatch(/animation:\s*none/);

        const source = readFileSync(join(__dirname, "driver.ts"), "utf8");
        expect(source).toMatch(/PLACING_CLASS = "tour-placing"/);
    });
});
