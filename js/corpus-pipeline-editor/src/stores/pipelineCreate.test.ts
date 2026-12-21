import { beforeEach, describe, expect, it, vi } from "vitest";
import { createPinia, setActivePinia } from "pinia";
import { usePipelineStore } from "./pipelines";

/**
 * A new pipeline starts as a copy or empty. The server copies whenever the
 * graph is left out of the body, so "empty" has to be an explicit empty graph
 * — a body that merely drops `copy_of` would still come back as the primary
 * pipeline's copy.
 */

function sent(): Record<string, unknown> {
    const call = vi.mocked(fetch).mock.calls[0];
    return JSON.parse(String((call[1] as RequestInit).body));
}

describe("creating a pipeline", () => {
    beforeEach(() => {
        setActivePinia(createPinia());
        vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
            ok: true, json: async () => ({ id: 7, name: "Neu" }),
        }));
    });

    it("copies the pipeline it names", async () => {
        await usePipelineStore().create("Standard (Kopie)", 3);
        expect(sent()).toEqual({ name: "Standard (Kopie)", copy_of: 3 });
    });

    it("sends an empty graph when it starts empty", async () => {
        const store = usePipelineStore();
        await store.create("Neue Pipeline", 3, true);
        expect(sent()).toEqual({ name: "Neue Pipeline", nodes: [], edges: [] });
        expect(store.pipelines.map((p) => p.id)).toEqual([7]);
    });
});
