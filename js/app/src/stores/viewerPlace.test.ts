import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useViewerStore } from "./viewer";

/**
 * Which citation a list marks as the open one, and how a viewer is opened.
 *
 * Both were page numbers. `openDocument(file, page)` carried one through every
 * list in the application, and the sources browser picked the entry whose page
 * was nearest `currentPage` — a comparison only a find on a page can take part
 * in, and one that ran against a number nothing had moved since the reader
 * became the PDF plugin's.
 *
 * Both are the ADDRESS now. What kind of place that address names is the
 * question of whoever owns the type, and no line here asks it.
 */
const PAGE = { file_id: 4, file_version: 1, item_type: "mpa/page", item_id: 12,
               locator: { page_no: 7 } };
const SHEET = { file_id: 9, item_type: "sheets/sheet", item_id: 3,
                locator: { sheet: "Kosten" } };

describe("where the viewer was sent, and what a list marks", () => {
    beforeEach(() => {
        setActivePinia(createPinia());
        vi.stubGlobal("document", { documentElement: { classList: { toggle() {} } } });
        vi.stubGlobal("fetch", () => Promise.resolve({ ok: false }));
    });

    it("opens a report at an address and keeps the locator whole", () => {
        const viewer = useViewerStore();
        viewer.openItem("bericht.pdf", PAGE, ["Riss"]);

        expect(viewer.target).toMatchObject({ file: "bericht.pdf", hl: ["Riss"] });
        expect(viewer.target?.item).toEqual(PAGE);
        // And no page beside it — there is nowhere left to read one from.
        expect("page" in (viewer.target ?? {})).toBe(false);
    });

    it("opens a report with no place named at all", () => {
        // A filename match, a document-level citation, a report attached to a
        // prompt. It used to be opened at page 1, which is a place nobody
        // found anything at.
        const viewer = useViewerStore();
        viewer.openDocument("bericht.pdf", ["Riss"]);

        expect(viewer.target).toEqual({ file: "bericht.pdf", hl: ["Riss"] });
        expect(viewer.at).toBeNull();
    });

    it("marks what it was opened at until a viewer says otherwise", () => {
        const viewer = useViewerStore();
        viewer.openItem("bericht.pdf", PAGE);

        expect(viewer.showingItem(PAGE)).toBe(true);
        expect(viewer.showingItem({ ...PAGE, item_id: 13 })).toBe(false);
        // Not a kind of part it is not, whatever the numbers happen to be.
        expect(viewer.showingItem(SHEET)).toBe(false);
    });

    it("prefers what the viewer reports over where it was sent", () => {
        const viewer = useViewerStore();
        viewer.openItem("messreihen.xlsx", SHEET);
        viewer.reportShowing({ ...SHEET, item_id: 5 }, "Blatt Erlöse");

        expect(viewer.showingItem(SHEET)).toBe(false);
        expect(viewer.showingItem({ ...SHEET, item_id: 5 })).toBe(true);
    });

    it("marks nothing for a citation that never learned where it pointed", () => {
        const viewer = useViewerStore();
        viewer.openItem("bericht.pdf", PAGE);

        expect(viewer.showingItem({})).toBe(false);
        expect(viewer.showingItem(null)).toBe(false);
    });

    it("forgets the reported position when another report opens", () => {
        const viewer = useViewerStore();
        viewer.openItem("messreihen.xlsx", SHEET);
        viewer.reportShowing(SHEET, "Blatt Kosten");

        viewer.openItem("bericht.pdf", PAGE);

        expect(viewer.showingItem(SHEET)).toBe(false);
        expect(viewer.showingItem(PAGE)).toBe(true);
    });
});
