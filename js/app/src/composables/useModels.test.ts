import { afterEach, describe, expect, it, vi } from "vitest";
import { groupModels, resolveModel } from "./useModels";

/**
 * The two groups every model picker draws — the composer, the settings dialog
 * and the pipeline inspector all call this one function, so what it decides is
 * what a user sees in three places at once.
 *
 * The point of the split is that the store holds twenty tags while the tool
 * runs on a handful: "In Betrieb" is the shortlist, "Weitere Modelle" is the
 * rest. These tests pin what lands in the shortlist, and that a picker never
 * grows a heading it does not need.
 */

const m = (name: string, extra: Partial<{ loaded: boolean; in_use: boolean }> = {}) =>
    ({ name, loaded: false, in_use: false, ...extra });

describe("groupModels", () => {
    it("leads with what the tool runs on", () => {
        const groups = groupModels([
            m("idle-a"),
            m("named-by-a-pipeline", { in_use: true }),
            m("warm", { loaded: true }),
            m("the-default"),
            m("idle-b"),
        ], "the-default");

        expect(groups.map((g) => g.key)).toEqual(["inUse", "more"]);
        expect(groups[0].models.map((x) => x.name)).toEqual([
            "named-by-a-pipeline", "warm", "the-default",
        ]);
        expect(groups[1].models.map((x) => x.name)).toEqual(["idle-a", "idle-b"]);
    });

    it("keeps the backend's order inside each group", () => {
        // The catalog arrives sorted (preferred first, then by size); grouping
        // must not reshuffle it, or the picker would contradict the API.
        const groups = groupModels([
            m("small-warm", { loaded: true }),
            m("large-warm", { loaded: true }),
            m("small-idle"),
            m("large-idle"),
        ]);

        expect(groups[0].models.map((x) => x.name)).toEqual(["small-warm", "large-warm"]);
        expect(groups[1].models.map((x) => x.name)).toEqual(["small-idle", "large-idle"]);
    });

    it("drops an empty group instead of drawing an empty heading", () => {
        const onlyIdle = groupModels([m("a"), m("b")]);
        expect(onlyIdle).toHaveLength(1);
        expect(onlyIdle[0].key).toBe("more");

        const onlyUsed = groupModels([m("a", { in_use: true })]);
        expect(onlyUsed).toHaveLength(1);
        expect(onlyUsed[0].key).toBe("inUse");
    });

    it("returns nothing for an empty catalog", () => {
        // A picker that has not loaded yet draws no headings at all — an
        // "In Betrieb" label over nothing would read as "there is nothing".
        expect(groupModels([])).toEqual([]);
    });

    it("lets nothing lead while the default is still unknown", () => {
        // The catalog arrives before `default` does on a cold load, and a
        // picker drawn in that moment must not promote an arbitrary model into
        // "In Betrieb" — it would move again a tick later.
        const groups = groupModels([m("a"), m("b")], "");

        expect(groups).toHaveLength(1);
        expect(groups[0].key).toBe("more");
    });

    it("never loses or duplicates a model", () => {
        const list = [
            m("a", { in_use: true }), m("b"), m("c", { loaded: true }),
            m("d"), m("e", { in_use: true, loaded: true }),
        ];
        const flat = groupModels(list, "b").flatMap((g) => g.models.map((x) => x.name));

        expect(flat.sort()).toEqual(["a", "b", "c", "d", "e"]);
    });
});

/**
 * The model a picker settles on: what is chosen while it is offered, else
 * the settings' default, else the server's. There is no staged agent any
 * more (2026-10-14, "A swarm starts only at the button"): a default stored as
 * "auto" is a name the catalogue does not offer, and gives way.
 */
describe("resolveModel", () => {
    const list = [{ name: "qwen3.8-27b-int4" }, { name: "gemma4:31b" }];
    const base = { persisted: "", serverDefault: "qwen3.8-27b-int4" };

    it("falls back to the server's default where nothing is set", () => {
        expect(resolveModel("", list, base)).toBe("qwen3.8-27b-int4");
        expect(resolveModel("", list, { persisted: "", serverDefault: "" }))
            .toBe("qwen3.8-27b-int4");
    });

    it("keeps a model chosen in the settings", () => {
        expect(resolveModel("", list, { ...base, persisted: "gemma4:31b" })).toBe("gemma4:31b");
    });

    it("never replaces a model picked by hand", () => {
        expect(resolveModel("gemma4:31b", list, base)).toBe("gemma4:31b");
    });

    it("lets a name the catalogue does not offer give way", () => {
        expect(resolveModel("auto", list, base)).toBe("qwen3.8-27b-int4");
        expect(resolveModel("", list, { ...base, persisted: "auto" })).toBe("qwen3.8-27b-int4");
    });

    it("chooses nothing from an empty catalogue", () => {
        expect(resolveModel("", [], base)).toBe("");
    });
});

describe("the catalogue", () => {
    afterEach(() => {
        vi.unstubAllGlobals();
        vi.resetModules();
    });

    it("offers no staged agent, whatever an older backend says", async () => {
        vi.resetModules();
        vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({
            models: [{ name: "qwen3.8-27b-int4", size_gb: 17, loaded: true, capabilities: [],
                       embedding: false, vision: true }],
            embedding_models: [], default: "qwen3.8-27b-int4", ollama_awake: true,
            source: "live", triage: { enabled: true, model: "auto" },
        }))));
        const mod = await import("./useModels");
        const models = mod.useModels();
        await models.load();
        expect(models.models.value.map((m) => m.name)).toEqual(["qwen3.8-27b-int4"]);
        expect("auto" in models).toBe(false);
        expect("triage" in models).toBe(false);
    });
});
