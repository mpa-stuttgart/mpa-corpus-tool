import { describe, expect, it } from "vitest";
import { MAX_LABEL, isBuiltinType, opensAsFile, ownerOfType, pictureUrl, renderLocator, sameItem } from "./citations";

describe("citation addresses", () => {
    it("treats a citation without an address as one of the engine's", () => {
        // Every chat stored before stage 7 looks like this.
        expect(isBuiltinType(undefined)).toBe(true);
        expect(isBuiltinType("mpa/page")).toBe(true);
    });

    it("knows a plugin's own kind of part from the engine's", () => {
        expect(isBuiltinType("sheets/sheet")).toBe(false);
    });

    it("reads the owner off the namespace, so a type it has never seen lands", () => {
        // The rule replaced a list of the three types the engine ships, which
        // is the same answer only until there is a fourth — and the browser is
        // the last place that would find out. A part type from a plugin that
        // was installed this morning arrives in a citation, not in a release.
        expect(ownerOfType("xlsx/sheet")).toBe("xlsx");
        expect(ownerOfType("mpa/page")).toBe("");
        expect(ownerOfType(undefined)).toBe("");
    });

    it("opens the file itself where the address names no part of one", () => {
        // The corpus listing addresses every row this way, and so does a hit
        // on a filename: what matched is the report. Routing these as items
        // asked the registry which plugin owns `mpa/file` — a question with no
        // possible answer, and the whole list gave it.
        expect(opensAsFile({ item_type: "mpa/file", locator: {} })).toBe(true);
        expect(opensAsFile({})).toBe(true);
    });

    it("leaves a part somebody drew to whoever drew it", () => {
        expect(opensAsFile({ item_type: "mpa/page", locator: { page_no: 7 } })).toBe(false);
        expect(opensAsFile({ item_type: "sheets/sheet", locator: { sheet: "A" } })).toBe(false);
        // A crop included, since 2026-08-24. It was the second structural case
        // here — the host cut it and no manifest claimed the type — and the
        // plugin that makes them claims them now.
        expect(opensAsFile({ item_type: "pdf/figure", locator: { page_no: 4 } })).toBe(false);
    });

    it("compares two citations by the item, not by where it sits", () => {
        // What the lists mark the open find with. They compared page numbers,
        // which is a comparison only a find on a page can take part in — and
        // page 7 of two generations of one report is two different things.
        const page = { item_type: "mpa/page", item_id: 12, locator: { page_no: 7 } };
        expect(sameItem(page, { item_type: "mpa/page", item_id: 12 })).toBe(true);
        expect(sameItem(page, { item_type: "mpa/page", item_id: 13 })).toBe(false);
        expect(sameItem(page, { item_type: "sheets/sheet", item_id: 12 })).toBe(false);
        // A citation that never learned where it pointed is the same place as
        // nothing at all.
        expect(sameItem({}, {})).toBe(false);
        expect(sameItem(null, page)).toBe(false);
    });
});

describe("the place a type names", () => {
    const templates = { de: "Blatt {sheet}", "en-US": "Sheet {sheet}" };

    it("renders in the language on screen, falling back rather than going empty", () => {
        expect(renderLocator(templates, { sheet: "Zugversuch" }, "de"))
            .toBe("Blatt Zugversuch");
        expect(renderLocator(templates, { sheet: "Zugversuch" }, "en-US"))
            .toBe("Sheet Zugversuch");
        expect(renderLocator(templates, { sheet: "A" }, "fr")).toBe("Blatt A");
    });

    it("renders nothing when the locator lacks a field the template names", () => {
        // Half a label, braces showing, is worse than none — and the caller
        // has its own fallback for exactly this.
        expect(renderLocator(templates, { page_no: 3 }, "de")).toBeUndefined();
        expect(renderLocator(templates, undefined, "de")).toBeUndefined();
        expect(renderLocator(undefined, { sheet: "A" }, "de")).toBeUndefined();
    });

    it("cuts a template that would take the row over", () => {
        expect(renderLocator({ de: "B".repeat(500) }, {}, "de")).toHaveLength(MAX_LABEL);
    });
});

describe("pictureUrl", () => {
    it("addresses every picture through the one door", () => {
        // There were two: `/api/figure/{id}` for the crops of a PDF, a route
        // named after one type, and this one for everything else. The first
        // went with that type's table — the host now asks the TYPE how it gets
        // a picture and either cuts it out of the report or asks the plugin.
        expect(pictureUrl(42, "pdf/figure")).toBe("/api/items/pdf/figure/42/media");
        expect(pictureUrl(7, "image/picture")).toBe("/api/items/image/picture/7/media");
    });
});
