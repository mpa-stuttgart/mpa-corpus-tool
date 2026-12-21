import { describe, expect, it } from "vitest";
import { anchorOn, pageAt, scrollDelta } from "./zoomAnchor";

/** The guard over zooming where the reader points (zoomAnchor.ts). */
describe("zoom anchor", () => {
    const pages = [
        { page: 1, box: { left: 100, top: 0, width: 400, height: 500 } },
        { page: 2, box: { left: 100, top: 512, width: 400, height: 500 } },
    ];

    it("finds the page under the pointer, else the nearest one", () => {
        expect(pageAt(pages, { x: 300, y: 600 })?.page).toBe(2);
        expect(pageAt(pages, { x: 300, y: 505 })?.page).toBe(1);
        expect(pageAt(pages, { x: 300, y: 2000 })?.page).toBe(2);
        expect(pageAt([], { x: 0, y: 0 })).toBeNull();
    });

    it("keeps the point under the pointer when the page doubles", () => {
        const point = { x: 300, y: 762 }; // the middle of page 2
        const anchor = anchorOn(2, pages[1].box, point);
        // Doubled, scroll unchanged: page 2 now starts lower and is twice as big.
        const after = { left: 0, top: 1024, width: 800, height: 1000 };
        const delta = scrollDelta(anchor, after);
        // Scrolling by delta brings the page's middle back to the pointer.
        expect(after.left + after.width / 2 - delta.x).toBe(point.x);
        expect(after.top + after.height / 2 - delta.y).toBe(point.y);
    });

    it("does not move when nothing changed", () => {
        const point = { x: 120, y: 40 };
        const anchor = anchorOn(1, pages[0].box, point);
        expect(scrollDelta(anchor, pages[0].box)).toEqual({ x: 0, y: 0 });
    });
});
