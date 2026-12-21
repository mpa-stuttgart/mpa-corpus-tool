import { describe, expect, it } from "vitest";
import {
    clampZoom, isDrawing, itemsUrl, itemTypeOf, mediaUrl, pictureLabel, SIZES,
    summarise,
} from "./items";

describe("how a citation into one of our pictures reads", () => {
    it("says nothing, on purpose", () => {
        // A label names a PLACE WITHIN a file. There is none here: the item IS
        // the file. "Bild 1" would be an ordinal the corpus does not have, in
        // a citation somebody is going to check — and the manifest agrees, by
        // declaring no label template at all.
        expect(pictureLabel()).toBeUndefined();
    });
});

describe("the addresses this viewer fetches", () => {
    it("asks for its OWN type, escaped, with the description", () => {
        // `text=1` because the description IS the content of a picture card.
        expect(itemsUrl(42, "image/picture"))
            .toBe("/api/files/42/items?type=image%2Fpicture&text=1");
    });

    it("addresses a picture through the host, at the chosen size", () => {
        // Through the host: the browser knows no plugin address and holds no
        // plugin secret, and the host's URL carries the file's generation.
        expect(mediaUrl({ id: 7, type: "image/picture" }, 1024))
            .toBe("/api/items/image/picture/7/media?max_px=1024");
    });
});

describe("the zoom", () => {
    it("stays inside the sizes it has", () => {
        expect(clampZoom(-3)).toBe(0);
        expect(clampZoom(99)).toBe(SIZES.length - 1);
        expect(clampZoom(1)).toBe(1);
    });
});

describe("the description under a picture", () => {
    it("collapses whitespace and keeps a short one whole", () => {
        expect(summarise("  Schliffbild\n der  Naht ")).toBe("Schliffbild der Naht");
    });

    it("cuts a long one at a word boundary", () => {
        const long = "Schliffbild der Schweißnaht mit deutlich erkennbarer "
            + "Wärmeeinflusszone und feinkörnigem Grundwerkstoff";
        const cut = summarise(long, 40);
        expect(cut.endsWith("…")).toBe(true);
        expect(cut.length).toBeLessThanOrEqual(41);
        // No half word before the ellipsis — a truncated Werkstoff name reads
        // as a different Werkstoff.
        expect(long.startsWith(cut.slice(0, -1))).toBe(true);
        expect(cut).not.toMatch(/\s…$/);
    });

    it("has nothing to say about a picture nobody has described", () => {
        expect(summarise(undefined)).toBe("");
        expect(summarise("   ")).toBe("");
    });
});


describe("which of our types a file was divided into", () => {
    it("an SVG into a drawing, everything else into a picture", () => {
        // The same rule the manifest's file types state: SVG subdivides into
        // `drawing`, the rasters into `picture`. Asking for the wrong one
        // finds nothing and shows a file as never analysed.
        expect(itemTypeOf("image/svg+xml", "image")).toBe("image/drawing");
        expect(itemTypeOf("image/png", "image")).toBe("image/picture");
        expect(itemTypeOf("image/tiff", "image")).toBe("image/picture");
    });

    it("reads the media type the way a header writes it", () => {
        expect(itemTypeOf("Image/SVG+XML; charset=utf-8", "image"))
            .toBe("image/drawing");
    });

    it("namespaces with the id the plugin was registered under", () => {
        expect(itemTypeOf("image/svg+xml", "bilder")).toBe("bilder/drawing");
        expect(isDrawing("bilder/drawing")).toBe(true);
        expect(isDrawing("bilder/picture")).toBe(false);
    });
});
