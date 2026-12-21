import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { makeViewerContext, quietSurface } from "./viewerContext";
import { useWorkbenchSurface } from "./workbenchSurface";
import { useViewerStore } from "@/stores/viewer";
import { useWorkbenchStore } from "@/stores/workbench";

/**
 * The two directions a contributed viewer could not reach, and the third thing
 * it could not know.
 *
 * The built-in PDF reader has always had all three: an agent's citation opens
 * it AT a place with the terms behind that citation highlighted, it reports its
 * scroll position back so the column header names the open page, and it takes
 * Ctrl+F only when its column is the one a person is in. A contributed viewer
 * had none of them, which made it strictly worse than the built-in one at
 * exactly the thing the tool is for.
 *
 * They live on the SURFACE and not on the plugin, which is what these tests are
 * really about: the same viewer component is mounted where all three answers
 * are yes and where all three are no.
 */
const FILE = { id: 4, name: "bericht.pdf", mediaType: "application/pdf" };

/** Where a quote handed over by CLICKING lands, caught instead of reaching the
 *  real composer (which pulls in the agent and the settings store for nothing
 *  this file is about). */
const { quoted } = vi.hoisted(() => ({ quoted: [] as unknown[] }));
vi.mock("@/composables/useComposer", () => ({
    addComposerQuote: (quote: unknown) => { quoted.push(quote); },
}));

/** The bit of `DataTransfer` a drag uses, as a double: the suite runs without a
 *  DOM, and a real one cannot be built outside an actual drag. */
function dragEvent(): DragEvent {
    const data = new Map<string, string>();
    return {
        dataTransfer: {
            get types() { return [...data.keys()]; },
            setData(type: string, value: string) { data.set(type, value); },
            getData(type: string) { return data.get(type) ?? ""; },
            effectAllowed: "none",
        },
    } as unknown as DragEvent;
}

describe("what the workbench tells a viewer, and is told back", () => {
    beforeEach(() => {
        setActivePinia(createPinia());
        // The suite runs without a DOM on purpose (only pure modules are
        // tested here). The settings store paints the theme onto the root
        // element the moment it is created, so this is the smallest thing that
        // lets the stores be built.
        vi.stubGlobal("document", { documentElement: { classList: { toggle() {} } } });
        quoted.length = 0;
    });

    function view() {
        return makeViewerContext(FILE, useWorkbenchSurface());
    }

    it("passes on where to go and what to paint there", () => {
        const viewer = useViewerStore();
        const v = view();
        expect(v.focus.value).toBeUndefined();

        viewer.openItem(
            "messreihen.xlsx",
            { file_id: 4, file_version: 1, item_type: "sheets/sheet", item_id: 9,
              locator: { sheet: "Zugversuch" } },
            ["Kerbschlagarbeit", "Zugversuch"],
        );

        expect(v.focus.value?.terms).toEqual(["Kerbschlagarbeit", "Zugversuch"]);
        expect(v.focus.value?.item).toMatchObject({ item_type: "sheets/sheet", item_id: 9 });
    });

    it("routes the corpus listing's own address to the FILE, not to an item", () => {
        // Every row of the corpus list and every filename match addresses the
        // file itself. No plugin claims `mpa/file` and none ever will, so the
        // column must not go looking for one: opening a report from the list
        // said "this installation has no view for mpa/file".
        const viewer = useViewerStore();
        viewer.openItem("bericht.pdf", { file_id: 4, item_type: "mpa/file", locator: {} });

        expect(viewer.pluginTarget).toBeNull();
        // Still focused, so the file it falls through to opens where it should.
        expect(view().focus.value?.item).toMatchObject({ item_type: "mpa/file" });
    });

    it("opens a figure on the page its locator names, as its plugin's part", () => {
        const viewer = useViewerStore();
        viewer.openItem("bericht.pdf",
                        { file_id: 4, item_type: "pdf/figure", item_id: 3,
                          locator: { page_no: 12 } },
                        ["Bruchfläche"]);

        // It was `mpa/figure` and `pluginTarget` was null: the host cut those
        // crops, no manifest claimed the type, so a citation into one had
        // nowhere to go but the file. The detection is the PDF plugin's since
        // 2026-08-24 and its reader claims the type, so a crop reaches that
        // reader like any other part — with its locator whole, which is what
        // says the crop is on page 12.
        expect(viewer.pluginTarget).toMatchObject({ item_type: "pdf/figure" });
        expect(view().focus.value?.item?.locator).toMatchObject({ page_no: 12 });
        expect(view().focus.value?.terms).toEqual(["Bruchfläche"]);
    });

    it("leaves a part a plugin drew to that plugin", () => {
        const viewer = useViewerStore();
        viewer.openItem("messreihen.xlsx",
                        { file_id: 4, item_type: "sheets/sheet", item_id: 9, locator: {} });

        expect(viewer.pluginTarget).toMatchObject({ item_type: "sheets/sheet" });
    });

    it("stays reactive, because a second citation remounts nothing", () => {
        const viewer = useViewerStore();
        const v = view();
        viewer.openDocument("bericht.pdf", ["Alpha"]);
        expect(v.focus.value?.terms).toEqual(["Alpha"]);

        viewer.openDocument("bericht.pdf", ["Beta"]);

        expect(v.focus.value?.terms).toEqual(["Beta"]);
    });

    it("takes the viewer's word for what is on screen", () => {
        const viewer = useViewerStore();
        const v = view();

        v.showing({ label: "Blatt Zugversuch" });

        expect(viewer.showing?.label).toBe("Blatt Zugversuch");
    });

    it("treats nowhere in particular as an answer, not as a missing one", () => {
        // A viewer scrolled between two parts is honestly at neither, and a
        // header that guessed would put a wrong place into a citation.
        const viewer = useViewerStore();
        const v = view();
        v.showing({ label: "Blatt A" });

        v.showing(undefined);

        expect(viewer.showing).toBeUndefined();
    });

    it("forgets the old position when a different document opens", () => {
        const viewer = useViewerStore();
        const v = view();
        v.showing({ label: "Blatt A" });

        viewer.openDocument("anderer-bericht.pdf");

        expect(viewer.showing).toBeUndefined();
    });

    it("carries the same passage whether it was clicked or dragged", () => {
        // The two gestures over one selection. Dragging is the one people reach
        // for first, and it was the one the browser served: `text/plain` and
        // nothing else, so the wording arrived in the composer and the report
        // and page it came from did not. Whatever else moves here, these two
        // must not come to disagree about what a passage IS.
        const citation = { fileId: 4, file: "bericht.pdf", page: 12,
                           itemType: "mpa/page", itemId: 91,
                           locator: { page_no: 12 }, text: "480 MPa" };
        const v = view();

        v.cite(citation);
        const event = dragEvent();
        v.dragQuote(event, citation);

        const dragged = JSON.parse(
            event.dataTransfer!.getData("application/x-mpa-quote"));
        expect(dragged).toEqual(quoted[0]);
        // And it really is the passage plus where it sits — the address is what
        // lets the chip open it again.
        expect(dragged).toMatchObject({
            kind: "viewer", file: "bericht.pdf", text: "480 MPa",
            address: { file_id: 4, item_type: "mpa/page", item_id: 91 },
        });
    });

    it("owns the keyboard only while its column is the one in use", () => {
        const workbench = useWorkbenchStore();
        const v = view();
        workbench.setActiveColumn("agent");
        expect(v.active.value).toBe(false);

        workbench.setActiveColumn("document");

        expect(v.active.value).toBe(true);
    });
});

describe("a surface that hears nothing and offers nothing", () => {
    beforeEach(() => {
        setActivePinia(createPinia());
        vi.stubGlobal("document", { documentElement: { classList: { toggle() {} } } });
    });

    it("says so, rather than letting a viewer report into the void", () => {
        // The admin document preview: no header naming the open passage, no
        // chat to quote into, no claim on the keyboard. A viewer that believed
        // otherwise would offer a "quote this" that goes nowhere.
        const v = makeViewerContext(FILE, quietSurface());

        expect(v.quotable).toBe(false);
        expect(v.active.value).toBe(false);
        expect(v.focus.value).toBeUndefined();
        // And reporting is harmless rather than an error: a viewer should not
        // have to branch on which surface it is on to draw itself.
        expect(() => v.showing({ label: "Seite 3" })).not.toThrow();
    });

    it("refuses a citation instead of dropping it silently", () => {
        // A plugin author who ignored `quotable` finds out in development,
        // not from a person who quoted twenty passages into nowhere.
        const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
        const viewer = makeViewerContext(FILE, quietSurface());

        viewer.cite({ file: "bericht.pdf", page: 3, text: "…" });

        expect(warn).toHaveBeenCalled();
    });

    it("takes no dragged passage either, and leaves the drag alone", () => {
        // Same gate, same reason: where there is no composer, there is nothing
        // for a drop to land in. Leaving the drag untouched matters — the
        // browser's own text drag still works, it just carries no quote of
        // ours pointing at a composer that is not there.
        const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
        const viewer = makeViewerContext(FILE, quietSurface());
        const event = dragEvent();

        viewer.dragQuote(event, { file: "bericht.pdf", page: 3, text: "…" });

        expect(warn).toHaveBeenCalled();
        expect(event.dataTransfer!.types).toEqual([]);
    });
});
