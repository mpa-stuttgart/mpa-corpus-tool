import { beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { useRunsStatusStore } from "./runsStatus";

/**
 * The poll behind the sidebar rail. Two things here decide whether a review
 * queue is reachable at all — the total that shows the button, and what a
 * failed poll leaves behind — and both used to be answered by "a run is open",
 * which a review step never makes true.
 */

function reply(body: unknown, ok = true): void {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
        ok, json: async () => body,
    }));
}

describe("runsStatus", () => {
    beforeEach(() => {
        setActivePinia(createPinia());
        vi.unstubAllGlobals();
    });

    it("sums the waiting items over every review step", async () => {
        reply({
            open: false, computing: false, held: false,
            reviews: [
                { pipeline_id: 2, pipeline_name: "Prüfung", node_id: "review",
                  label: null, pending: 220 },
                { pipeline_id: 1, pipeline_name: "Standard", node_id: "figures",
                  label: "Abbildungen", pending: 14 },
            ],
        });
        const store = useRunsStatusStore();
        await store.load();
        // The button shows on this alone: nothing is running, and 234 items
        // are waiting for a person.
        expect(store.open).toBe(false);
        expect(store.computing).toBe(false);
        expect(store.reviewsPending).toBe(234);
    });

    it("has no backlog when the payload names none", async () => {
        reply({ open: true, computing: true, held: false, reviews: [] });
        const store = useRunsStatusStore();
        await store.load();
        expect(store.reviewsPending).toBe(0);
        expect(store.reviews).toEqual([]);
    });

    it("survives an API that has not learnt to report reviews", async () => {
        // The three original bits and nothing else — an older backend, or the
        // field dropped. Absent is empty, not undefined: `reviewsPending`
        // reduces over it on every render.
        reply({ open: true, computing: false, held: false });
        const store = useRunsStatusStore();
        await store.load();
        expect(store.reviews).toEqual([]);
        expect(store.reviewsPending).toBe(0);
    });

    it("drops the backlog when a poll fails", async () => {
        reply({
            open: false, computing: false, held: false,
            reviews: [{ pipeline_id: 2, pipeline_name: "Prüfung",
                        node_id: "review", label: null, pending: 220 }],
        });
        const store = useRunsStatusStore();
        await store.load();
        expect(store.reviewsPending).toBe(220);
        // 401 after sign-out, or the API restarting. Better a button that is
        // briefly gone than an amber count nobody can act on any more.
        reply({}, false);
        await store.load();
        expect(store.reviewsPending).toBe(0);
    });
});
