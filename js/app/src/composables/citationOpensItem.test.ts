import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { useViewerStore } from "@/stores/viewer";

/**
 * A citation number in an answer opens the PLACE it cites.
 *
 * A source has carried its address (`item_type`, `item_id`, `locator`)
 * instead of a page number since 2026-08-25, and every list that opens one
 * asks `openItem` where there is an address. The `[n]` in the answer text did
 * not: it opened the report and named no place in it, so the first click
 * showed page 1 and every later click into the same report left the page
 * where it was (2026-09-26: [6], then [13], one page).
 */

const REPORT = "MPA-2024-17.pdf";
const SOURCES = [
    // document_info: the report itself, no place in it.
    { no: 2, file: REPORT, file_id: 17 },
    { no: 6, file: REPORT, file_id: 17, file_version: 1, item_type: "pdf/figure",
      item_id: 601, locator: { page_no: 5 }, place: "S. 5", matches: ["APALT-HST-CR-039"] },
    { no: 13, file: REPORT, file_id: 17, file_version: 1, item_type: "pdf/figure",
      item_id: 613, locator: { page_no: 9 }, place: "S. 9" },
    { no: 14, file: REPORT, file_id: 17, file_version: 1, item_type: "mpa/page",
      item_id: 1408, locator: { page_no: 8 }, place: "S. 8", matches: ["Tabelle"] },
];

/** What the browser asked `/api/evidence` for, per click. */
let evidenceCalls: Array<{ item_type: string; item_id: number; claim: string }> = [];

beforeEach(() => {
    // The settings store paints the theme class on <html>; there is no DOM here.
    vi.stubGlobal("document", { documentElement: { classList: { toggle: () => {} } } });
    setActivePinia(createPinia());
    evidenceCalls = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
        if (String(url) === "/api/evidence") {
            const body = JSON.parse(String(init?.body));
            evidenceCalls.push(body);
            return new Response(JSON.stringify({
                sentences: [`Belegsatz zu: ${body.claim}`], method: "dense",
                readings: 1, candidates: 5, ms: { split: 1, rank: 1 },
            }), { headers: { "Content-Type": "application/json" } });
        }
        if (String(url) === "/api/agent") {
            const frames = [
                { type: "session", session_id: "t1" },
                { type: "result", status: "done", session_id: "t1",
                  answer: "Die Probennummern stehen in Tabelle 2 [14]. Mehrfach in den Figuren [6][13]; Bericht [2].",
                  sources: SOURCES },
            ];
            const encoder = new TextEncoder();
            const body = new ReadableStream({
                start(controller) {
                    for (const f of frames) {
                        controller.enqueue(encoder.encode(`data: ${JSON.stringify(f)}\n\n`));
                    }
                    controller.enqueue(encoder.encode("data: [DONE]\n\n"));
                    controller.close();
                },
            });
            return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
        }
        return new Response("{}", { status: 404 });
    }));
});
afterEach(() => {
    vi.unstubAllGlobals();
});

async function answered() {
    const { useAgent } = await import("./useAgent");
    const agent = useAgent();
    await agent.send("Probennummern");
    return agent;
}

describe("a citation number in the answer", () => {
    it("opens the item it cites, and a second number moves the reader on", async () => {
        const agent = await answered();
        const viewer = useViewerStore();

        agent.openCitation(6);
        expect(viewer.target?.file).toBe(REPORT);
        expect(viewer.target?.item).toMatchObject(
            { item_type: "pdf/figure", item_id: 601, locator: { page_no: 5 } });
        expect(viewer.target?.hl).toEqual(["APALT-HST-CR-039"]);
        expect(viewer.showingItem(SOURCES[1])).toBe(true);

        // Same report, another figure: the address changes, so the reader's
        // wanted page changes with it. It used to stay where it was.
        agent.openCitation(13);
        expect(viewer.target?.item).toMatchObject({ item_id: 613, locator: { page_no: 9 } });
        expect(viewer.showingItem(SOURCES[1])).toBe(false);

        // A page cited by text opens through the same door as a figure.
        agent.openCitation(14);
        expect(viewer.target?.item).toMatchObject(
            { item_type: "mpa/page", item_id: 1408, locator: { page_no: 8 } });
        expect(viewer.target?.hl).toEqual(["Tabelle"]);
    });

    it("opens a document-level source as the report, with its id and no place", async () => {
        const agent = await answered();
        const viewer = useViewerStore();

        agent.openCitation(2);
        expect(viewer.target).toMatchObject({ file: REPORT, file_id: 17 });
        expect(viewer.target?.item).toBeUndefined();
        expect(viewer.at).toBeNull();
    });

});

async function settled() {
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
}

describe("what a click paints at the cited place", () => {
    it("paints the sentences the clicked sentence rests on, over the search words", async () => {
        const agent = await answered();
        const viewer = useViewerStore();

        agent.openCitation(14, "Die Probennummern stehen in Tabelle 2.");
        expect(viewer.target?.hl).toEqual(["Tabelle"]);
        await settled();
        expect(evidenceCalls).toEqual([{ item_type: "mpa/page", item_id: 1408,
                                         claim: "Die Probennummern stehen in Tabelle 2." }]);
        expect(viewer.target?.passages).toEqual(["Belegsatz zu: Die Probennummern stehen in Tabelle 2."]);
    });

    it("gives a click from the sources list or the gallery the answer's own sentence", async () => {
        const agent = await answered();
        const viewer = useViewerStore();

        // No claim: the click came from a list, not from the number in the
        // answer. The sentence around the answer's number stands in for it.
        agent.openCitation(14);
        await settled();
        expect(evidenceCalls.map((c) => c.claim)).toEqual(["Die Probennummern stehen in Tabelle 2."]);
        expect(viewer.target?.passages).toEqual(["Belegsatz zu: Die Probennummern stehen in Tabelle 2."]);

        agent.openCitation(6);
        await settled();
        expect(evidenceCalls.map((c) => c.claim).at(-1)).toBe("Mehrfach in den Figuren; Bericht.");
    });

    it("asks nothing for a document-level source", async () => {
        const agent = await answered();
        agent.openCitation(2);
        await settled();
        expect(evidenceCalls).toEqual([]);
    });
});
