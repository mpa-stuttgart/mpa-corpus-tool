import { describe, expect, it } from "vitest";
import {
    CROP_MAX_DPI, DPI, clampZoom, cropDpi, cropPictures, cropRatio, cropUrl, itemsUrl, mediaUrl, pageLabel, pageNumber,
} from "./items";

describe("which page an item is", () => {
    it("reads the locator, which is 1-based like the viewer", () => {
        expect(pageNumber({ ordinal: 0, locator: { page_no: 1 } })).toBe(1);
        expect(pageNumber({ ordinal: 11, locator: { page_no: 12 } })).toBe(12);
    });

    it("falls back to the ordinal when the locator carries no page", () => {
        expect(pageNumber({ ordinal: 7, locator: null })).toBe(7);
        expect(pageNumber({ ordinal: 7 })).toBe(7);
    });
});

describe("how a citation into one of our pages reads", () => {
    it("says the same as the manifest's template, in both languages", () => {
        expect(pageLabel({ page_no: 12 }, "de")).toBe("S. 12");
        expect(pageLabel({ page_no: 12 }, "en-US")).toBe("p. 12");
    });

    it("invents nothing when there is no page number", () => {
        // The host's fallback is better than a made-up "S. undefined", and a
        // locator without a page is a locator this plugin did not write.
        expect(pageLabel({}, "de")).toBeUndefined();
        expect(pageLabel(null)).toBeUndefined();
        expect(pageLabel({ page_no: "12" } as Record<string, unknown>)).toBeUndefined();
    });
});

describe("the addresses this viewer fetches", () => {
    it("asks for its OWN type, escaped", () => {
        expect(itemsUrl(42, "pdf/page")).toBe("/api/files/42/items?type=pdf%2Fpage");
    });

    it("addresses a picture through the host, at the chosen resolution", () => {
        expect(mediaUrl({ id: 9, type: "pdf/page" }, DPI[0]))
            .toBe("/api/items/pdf/page/9/media?dpi=80");
    });

    it("keeps the zoom on the ladder", () => {
        expect(clampZoom(-3)).toBe(0);
        expect(clampZoom(99)).toBe(DPI.length - 1);
        expect(clampZoom(2)).toBe(2);
    });
});

describe("cropDpi", () => {
    // A crop is drawn on demand, so how sharp it comes back is a number this
    // plugin chooses. The host cannot: it would have to read the rectangle.
    it("scales the resolution to the rectangle so a small crop still fills the screen", () => {
        // 200 points wide (about a third of an A4 column) -> well above the
        // 72 dpi a thumbnail is drawn at.
        const small = cropDpi({ page_no: 3, x0: 100, y0: 100, x1: 300, y1: 260 });
        const wide = cropDpi({ page_no: 3, x0: 40, y0: 100, x1: 560, y1: 260 });
        expect(small).toBeGreaterThan(wide!);
    });

    it("does not render a poster for a sliver", () => {
        expect(cropDpi({ x0: 0, y0: 0, x1: 4, y1: 4 })).toBe(CROP_MAX_DPI);
    });

    it("says nothing without a rectangle, and the host's default then stands", () => {
        // An item stored before the locator carried one. Not an error: the
        // picture still arrives, at whatever the host asks for.
        expect(cropDpi({ page_no: 3 })).toBeUndefined();
        expect(cropDpi(undefined)).toBeUndefined();
        expect(cropUrl("/api/items/pdf/figure/9/media", { page_no: 3 }))
            .toBe("/api/items/pdf/figure/9/media");
    });

    it("adds itself to whatever address the host handed over", () => {
        // Composed onto the host's URL, never spelled out here: how an item's
        // picture is addressed is the host's to change.
        expect(cropUrl("/api/items/pdf/figure/9/media?version=2",
                       { x0: 0, y0: 0, x1: 360, y1: 200 }))
            .toBe("/api/items/pdf/figure/9/media?version=2&dpi=320");
        expect(cropUrl("", { x0: 0, y0: 0, x1: 360, y1: 200 })).toBe("");
    });
});

describe("cropRatio", () => {
    it("is the shape of the rectangle, so the box is reserved before the bytes", () => {
        expect(cropRatio({ x0: 10, y0: 20, x1: 410, y1: 220 })).toBe("400 / 200");
        expect(cropRatio({ page_no: 1 })).toBeUndefined();
    });
});


describe("the two pictures of a crop", () => {
    const box = { page_no: 3, x0: 100, y0: 100, x1: 500, y1: 400 };

    it("paints what the answer already showed, then the sharp one", () => {
        // The base address is the one the chat rendered, so it is in the
        // browser's cache; the sharp one is a fresh rasterisation at the DPI
        // the rectangle asks for. Opening the gallery used to show neither
        // until the second had arrived.
        const { first, sharp } = cropPictures("/api/items/pdf/figure/9/media", box);
        expect(first).toBe("/api/items/pdf/figure/9/media");
        expect(sharp).toBe("/api/items/pdf/figure/9/media?dpi=288");
    });

    it("has nothing to show early when both would be the same request", () => {
        // No rectangle, so no DPI to ask for: the sharp one IS the plain one,
        // and a swap would be a second request for identical bytes.
        const { first, sharp } = cropPictures("/api/items/pdf/figure/9/media", null);
        expect(first).toBe("");
        expect(sharp).toBe("/api/items/pdf/figure/9/media");
    });

    it("has nothing at all without an address", () => {
        expect(cropPictures(undefined, box)).toEqual({ first: "", sharp: "" });
    });
});
