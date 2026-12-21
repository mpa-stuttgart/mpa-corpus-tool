import { beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { forgetDocs, loadDocInfo } from "./reportFile";
import { useViewerStore } from "@/stores/viewer";

/**
 * Which file a surface means, and how it says so.
 *
 * A citation READS as a report's filename and POINTS AT an address, and
 * `file_id` is part of that address. Every list, every citation and every hit
 * has carried one since stage 7 — and the browser went on resolving the name
 * anyway, costing a round trip and asking a question a tree of projects cannot
 * answer: two projects may each hold a `Bericht.pdf`, and a file a plugin
 * placed has no `filename` at all.
 *
 * The name arm stays, for the three callers that genuinely have only a name: a
 * quote chip, a report attached to a prompt, and a citation stored before
 * addresses existed.
 */
const PAGE = { file_id: 4, file_version: 1, item_type: "mpa/page", item_id: 12,
               locator: { page_no: 7 } };

function stubFetch(): string[] {
    const asked: string[] = [];
    vi.stubGlobal("fetch", (url: string) => {
        asked.push(url);
        return Promise.resolve({
            ok: true,
            json: () => Promise.resolve({ id: 4, filename: "bericht.pdf" }),
        });
    });
    return asked;
}

describe("asking for a report", () => {
    beforeEach(() => {
        forgetDocs();
        vi.unstubAllGlobals();
    });

    it("asks by id where the caller has one", async () => {
        const asked = stubFetch();
        await loadDocInfo("bericht.pdf", 4);
        expect(asked).toEqual(["/api/doc?file_id=4"]);
    });

    it("asks by name where it does not", async () => {
        const asked = stubFetch();
        await loadDocInfo("bericht.pdf");
        expect(asked).toEqual(["/api/doc?file=bericht.pdf"]);
    });

    it("keeps the two apart in the cache", async () => {
        // Two reports of one name in two projects are two files. Caching the
        // id answer under the name would hand the second one the first one's
        // bytes — which is the whole reason the id travels.
        const asked = stubFetch();
        await loadDocInfo("bericht.pdf", 4);
        await loadDocInfo("bericht.pdf", 9);
        expect(asked).toEqual(["/api/doc?file_id=4", "/api/doc?file_id=9"]);
    });

    it("makes one request for two surfaces opening the same report", async () => {
        const asked = stubFetch();
        await Promise.all([loadDocInfo("bericht.pdf", 4),
                           loadDocInfo("bericht.pdf", 4)]);
        expect(asked).toHaveLength(1);
    });
});

describe("what the viewer store knows about the open file", () => {
    beforeEach(() => {
        setActivePinia(createPinia());
        forgetDocs();
        vi.stubGlobal("document", { documentElement: { classList: { toggle() {} } } });
    });

    it("takes the id from a cited item's address", () => {
        stubFetch();
        const viewer = useViewerStore();
        viewer.openItem("bericht.pdf", PAGE);
        expect(viewer.target?.file_id).toBe(4);
    });

    it("takes the id a document-level citation carries", () => {
        stubFetch();
        const viewer = useViewerStore();
        viewer.openDocument("bericht.pdf", undefined, 4);
        expect(viewer.target?.file_id).toBe(4);
    });

    it("opens by name where there is no id, rather than not at all", () => {
        stubFetch();
        const viewer = useViewerStore();
        viewer.openDocument("bericht.pdf");
        expect(viewer.target).toMatchObject({ file: "bericht.pdf" });
        expect(viewer.target?.file_id).toBeUndefined();
    });
});
