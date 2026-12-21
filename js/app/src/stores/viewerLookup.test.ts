import { beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { forgetDocs } from "@/lib/reportFile";
import { useViewerStore } from "./viewer";

/**
 * What the viewer store says when the file behind a target cannot be looked
 * up.
 *
 * Five citations clicked during a rollout (2026-09-26) each got a 502 from
 * the gateway, and the document column showed its EMPTY state — "nothing
 * opened" — on a click that plainly opened something; and because the lookup
 * ran only when the target changed, clicking the same citation again did not
 * ask again. The store now names the state, and asks again on every open of
 * a target whose file it does not know.
 */
const PAGE = { file_id: 4, file_version: 1, item_type: "mpa/page", item_id: 12,
               locator: { page_no: 7 } };

/** A fetch that answers in the order given: a status per call, 200 with a
 *  document, or a rejection for a connection that dropped. */
function answering(...answers: (number | "drop")[]) {
    const calls: string[] = [];
    vi.stubGlobal("fetch", (url: string) => {
        calls.push(url);
        const next = answers.shift() ?? 200;
        if (next === "drop") return Promise.reject(new TypeError("Failed to fetch"));
        return Promise.resolve({
            ok: next === 200,
            status: next,
            json: () => Promise.resolve({ id: 4, filename: "bericht.pdf" }),
        });
    });
    return calls;
}

async function settled() {
    // A macrotask: the watcher (pre-flush), the fetch's then/finally and the
    // store's await all run in microtasks before it, however many there are.
    await new Promise((resolve) => setTimeout(resolve, 10));
}

describe("a file the lookup could not reach", () => {
    beforeEach(() => {
        setActivePinia(createPinia());
        forgetDocs();
        vi.unstubAllGlobals();
        vi.stubGlobal("document", { documentElement: { classList: { toggle() {} } } });
    });

    it("is named as unreachable, not as unknown and not as nothing", async () => {
        answering(502);
        const viewer = useViewerStore();
        viewer.openItem("bericht.pdf", PAGE);
        await settled();
        expect(viewer.docLookup).toBe("unreachable");
        expect(viewer.docInfo).toBeNull();
        expect(viewer.target?.file).toBe("bericht.pdf");
    });

    it("is unknown when the index says so", async () => {
        answering(404);
        const viewer = useViewerStore();
        viewer.openDocument("bericht.pdf", undefined, 4);
        await settled();
        expect(viewer.docLookup).toBe("unknown");
    });

    it("is asked for again by the column's button", async () => {
        const calls = answering("drop", 200);
        const viewer = useViewerStore();
        viewer.openItem("bericht.pdf", PAGE);
        await settled();
        expect(viewer.docLookup).toBe("unreachable");

        viewer.retryMeta();
        await settled();
        expect(viewer.docLookup).toBe("ready");
        expect(viewer.docInfo?.id).toBe(4);
        expect(calls).toHaveLength(2);
    });

    it("is asked for again when the same citation is opened again", async () => {
        const calls = answering(502, 200);
        const viewer = useViewerStore();
        viewer.openItem("bericht.pdf", PAGE);
        await settled();
        expect(viewer.docLookup).toBe("unreachable");

        // Same target, same key: the watcher stays silent, the open asks.
        viewer.openItem("bericht.pdf", PAGE);
        await settled();
        expect(viewer.docLookup).toBe("ready");
        expect(calls).toHaveLength(2);
    });

    it("does not ask again for a file it already knows", async () => {
        const calls = answering(200);
        const viewer = useViewerStore();
        viewer.openItem("bericht.pdf", PAGE);
        await settled();
        expect(viewer.docLookup).toBe("ready");

        viewer.openItem("bericht.pdf", PAGE);
        viewer.retryMeta();
        await settled();
        expect(calls).toHaveLength(1);
    });
});
