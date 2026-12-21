import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useViewerStore } from "./viewer";

/**
 * One door for every list that offers a source (2026-09-26).
 *
 * The number in an answer, the sources list beside it, the gallery, a row
 * under a tool step, a swarm's find, the comparison — each opened a source
 * on its own, and each a little differently: the sources list without even
 * the matched words. `openCited` decides once: where it opens, and what it paints —
 * the sentences a claim rests on where there is a claim, the passage the
 * source carried where there is one, the matched words otherwise.
 */

const PAGE = { file: "MPA-2024-17.pdf", file_id: 17, file_version: 1,
               item_type: "mpa/page", item_id: 1408, locator: { page_no: 8 } };

function evidenceFetch(sentences: string[]) {
    const calls: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
        if (String(url) === "/api/evidence") {
            calls.push(JSON.parse(String(init?.body)));
            return new Response(JSON.stringify(
                { sentences, method: "dense", readings: 1, candidates: 9, ms: { split: 1, rank: 2 } }),
                { headers: { "Content-Type": "application/json" } });
        }
        return new Response("{}", { status: 404 });
    }));
    return calls;
}

async function settled() {
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
}

describe("opening a cited source through the one door", () => {
    beforeEach(() => {
        setActivePinia(createPinia());
        vi.stubGlobal("document", { documentElement: { classList: { toggle() {} } } });
        vi.stubGlobal("fetch", () => Promise.resolve({ ok: false }));
    });
    afterEach(() => {
        vi.unstubAllGlobals();
    });

    it("opens the item with its words, then paints the sentences the claim rests on", async () => {
        const calls = evidenceFetch(["Die Zugfestigkeit Rm lag bei 235 MPa."]);
        const viewer = useViewerStore();
        expect(viewer.openCited({ ...PAGE, matches: ["Rm", "MPa"] }, "Rm lag bei 235 MPa."))
            .toBe(true);
        expect(viewer.target).toMatchObject({ file: PAGE.file, file_id: 17, hl: ["MPa"] });
        expect(viewer.target?.item).toEqual({ file_id: 17, file_version: 1, item_type: "mpa/page",
                                              item_id: 1408, locator: { page_no: 8 } });
        expect(viewer.target?.passages).toBeUndefined();
        await settled();
        expect(calls).toEqual([{ item_type: "mpa/page", item_id: 1408, claim: "Rm lag bei 235 MPa." }]);
        expect(viewer.target?.passages).toEqual(["Die Zugfestigkeit Rm lag bei 235 MPa."]);
    });

    it("paints the passage a find carried at once, FTS marks and the cut removed", () => {
        const viewer = useViewerStore();
        viewer.openCited({ ...PAGE, matches: ["Riss"],
                           snippet: "… der >>Riss<< begann in der Wärmeeinflusszone und lief …" });
        expect(viewer.target?.hl).toEqual(["Riss"]);
        expect(viewer.target?.passages)
            .toEqual(["der Riss begann in der Wärmeeinflusszone und lief"]);
    });

    it("falls back to the passage when the claim finds no sentence", async () => {
        evidenceFetch([]);
        const viewer = useViewerStore();
        viewer.openCited({ ...PAGE, snippet: "Der Riss begann in der Wärmeeinflusszone." },
                         "Etwas ganz anderes.");
        expect(viewer.target?.passages).toBeUndefined();
        await settled();
        expect(viewer.target?.passages).toEqual(["Der Riss begann in der Wärmeeinflusszone."]);
    });

    it("paints nothing for a filename-only match or a passage too short to be one", () => {
        const viewer = useViewerStore();
        viewer.openCited({ ...PAGE, snippet: ">>Match in filename<< Bericht" });
        expect(viewer.target?.passages).toBeUndefined();
        viewer.openCited({ ...PAGE, snippet: ">>Rm<< 235" });
        expect(viewer.target?.passages).toBeUndefined();
    });

    it("does not paint a slower answer over a place opened since", async () => {
        evidenceFetch(["Erster Satz."]);
        const viewer = useViewerStore();
        viewer.openCited({ ...PAGE }, "Erster.");
        viewer.openCited({ ...PAGE, item_id: 1409, locator: { page_no: 9 } });
        await settled();
        expect(viewer.target?.item).toMatchObject({ item_id: 1409 });
        expect(viewer.target?.passages).toBeUndefined();
    });

    it("opens a document-level source at its report, by id", () => {
        const viewer = useViewerStore();
        expect(viewer.openCited({ file: "B.pdf", file_id: 3, matches: ["Kunde"] })).toBe(true);
        expect(viewer.target).toMatchObject({ file: "B.pdf", file_id: 3, hl: ["Kunde"] });
        expect(viewer.target?.item).toBeUndefined();
    });

    it("opens nothing without a file", () => {
        const viewer = useViewerStore();
        expect(viewer.openCited({ file: null, matches: ["x"] })).toBe(false);
        expect(viewer.target).toBeNull();
    });
});
