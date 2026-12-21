import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";
import { defineComponent } from "vue";
import type { ItemRef } from "@mpa/plugin-sdk";
import type { LoadedPlugin } from "@/plugins/loader";
import { usePluginsStore } from "./plugins";

/**
 * How a cited item reads to a person is the job of whoever owns its type.
 *
 * The host cannot do it: it would have to read a locator whose shape it
 * deliberately does not know ("page 12" and "Blatt Zugversuch" are the same
 * field of two different types). So it asks — and everything about that asking
 * has to survive the plugin being wrong, because a sources list is what a
 * person uses to find out that something is wrong.
 */

const component = defineComponent({ render: () => null });

function loaded(label?: (item: ItemRef) => string | undefined,
                content_types: LoadedPlugin["content_types"] = []): LoadedPlugin[] {
    return [{
        id: "sheets",
        name: { de: "Tabellen" },
        version: "2026-08-21.1",
        file_types: [],
        content_types,
        viewers: [{ contentTypes: ["sheets/sheet"], component, label }],
        embeds: [],
    } as unknown as LoadedPlugin];
}

const sheet = {
    file_id: 4, file_version: 2, item_type: "sheets/sheet", item_id: 9,
    locator: { sheet: "Zugversuch" },
};

describe("the label of a cited item", () => {
    beforeEach(() => setActivePinia(createPinia()));

    it("is written by the plugin that owns the type", () => {
        const store = usePluginsStore();
        store.plugins = loaded((item) => `Blatt ${item.locator?.sheet}`);
        expect(store.labelFor(sheet)).toBe("Blatt Zugversuch");
    });

    it("is absent when nobody claims the type", () => {
        const store = usePluginsStore();
        store.plugins = loaded((item) => `Blatt ${item.locator?.sheet}`);
        expect(store.labelFor({ ...sheet, item_type: "mpa/page" })).toBeUndefined();
        // …and for a citation that has no address at all, which is every one
        // stored before stage 7.
        expect(store.labelFor({})).toBeUndefined();
    });

    it("is absent when the plugin's viewer offers no label", () => {
        const store = usePluginsStore();
        store.plugins = loaded();
        expect(store.labelFor(sheet)).toBeUndefined();
    });

    it("survives a plugin that throws", () => {
        const store = usePluginsStore();
        store.plugins = loaded(() => { throw new Error("kaputt"); });
        expect(store.labelFor(sheet)).toBeUndefined();
    });

    it("hands the plugin the whole address, locator untouched", () => {
        const seen: ItemRef[] = [];
        const store = usePluginsStore();
        store.plugins = loaded((item) => { seen.push(item); return "x"; });
        store.labelFor(sheet);
        expect(seen[0]).toEqual({
            fileId: 4, fileVersion: 2, type: "sheets/sheet", id: 9,
            locator: { sheet: "Zugversuch" },
        });
    });
});

describe("the place a citation names, without a browser module", () => {
    beforeEach(() => setActivePinia(createPinia()));

    const declared = [{ id: "sheets/sheet", label: { de: "Blatt {sheet}" } }];

    it("comes from the manifest when the plugin ships no label", () => {
        // A storage or analysis plugin contributes types and no module at all;
        // its citations still have to read like something.
        const store = usePluginsStore();
        store.plugins = loaded(undefined, declared);
        expect(store.labelFor(sheet, "de")).toBe("Blatt Zugversuch");
    });

    it("is overridden by the viewer's own label where there is one", () => {
        const store = usePluginsStore();
        store.plugins = loaded(() => "Blatt 3 von 7", declared);
        expect(store.labelFor(sheet, "de")).toBe("Blatt 3 von 7");
    });

    it("falls back to the manifest when the viewer's label declines", () => {
        // `label()` returning undefined is a plugin saying "not for this one",
        // not a plugin saying "nothing".
        const store = usePluginsStore();
        store.plugins = loaded(() => undefined, declared);
        expect(store.labelFor(sheet, "de")).toBe("Blatt Zugversuch");
    });
});

/**
 * What draws ONE item, enlarged and on its own — in an answer in the chat.
 *
 * The host drew that itself, as an `<img>`, and that was right for exactly as
 * long as the only embeddable thing on the platform was a crop of a PDF page.
 * A type that declares `visual` says the host can OBTAIN a picture of it, not
 * that a picture IS the thing, so a plugin contributing a table or a waveform
 * was being drawn with the one element that cannot show it — silently.
 */
describe("the embed for a content type", () => {
    beforeEach(() => setActivePinia(createPinia()));

    const other = defineComponent({ render: () => null });

    function withEmbeds(...specs: { id: string; type: string;
                                    priority?: number;
                                    component?: unknown }[]): LoadedPlugin[] {
        return specs.map((spec) => ({
            id: spec.id,
            name: {},
            version: "1",
            file_types: [],
            content_types: [],
            viewers: [],
            embeds: [{ contentTypes: [spec.type], priority: spec.priority,
                       component: spec.component ?? component }],
        }) as unknown as LoadedPlugin);
    }

    it("is the plugin's, for the type it claims", () => {
        const store = usePluginsStore();
        store.plugins = withEmbeds({ id: "sheets", type: "sheets/range" });
        expect(store.embedFor("sheets/range")?.component).toBe(component);
        expect(store.embedFor("sheets/range")?.plugin).toBe("sheets");
    });

    it("is undefined for a type nobody claims — and the caller then draws a picture", () => {
        // Which is what the host did for every embed until 2026-08-24, and is
        // still the right answer for anything that IS a picture.
        const store = usePluginsStore();
        store.plugins = withEmbeds({ id: "sheets", type: "sheets/range" });
        expect(store.embedFor("pdf/figure")).toBeUndefined();
        expect(store.embedFor(undefined)).toBeUndefined();
    });

    it("resolves two claims the same way in every browser", () => {
        // Highest priority wins; a tie falls to the plugin id. Not to whichever
        // module finished loading first, which is a race that reorders itself
        // under load and would show one reader a different picture.
        const store = usePluginsStore();
        store.plugins = withEmbeds(
            { id: "zeta", type: "x/y", priority: 5, component: other },
            { id: "alpha", type: "x/y", priority: 1 });
        expect(store.embedFor("x/y")?.plugin).toBe("zeta");

        store.plugins = withEmbeds(
            { id: "zeta", type: "x/y", component: other },
            { id: "alpha", type: "x/y" });
        expect(store.embedFor("x/y")?.plugin).toBe("alpha");
    });

    it("is asked separately from the viewer", () => {
        // A plugin may reasonably contribute a reader for whole files and
        // nothing for a single item, or the other way round: a page is
        // something to READ in a column, not something to show in the middle
        // of an answer.
        const store = usePluginsStore();
        store.plugins = loaded();
        expect(store.viewerFor("sheets/sheet")).toBeDefined();
        expect(store.embedFor("sheets/sheet")).toBeUndefined();
    });
});

describe("the viewer for a file", () => {
    beforeEach(() => setActivePinia(createPinia()));

    it("is found whatever case the media type arrived in", () => {
        // A media type is case-insensitive, and the host lowercases what it
        // derives from a name: a .docm put through the upload door is
        // `…macroenabled.12`, the manifest's spelling `…macroEnabled.12`.
        const store = usePluginsStore();
        store.plugins = [{
            id: "office", name: {}, version: "1", file_types: [],
            content_types: [], embeds: [],
            viewers: [{ contentTypes: ["application/vnd.ms-word.document.macroEnabled.12"],
                        component }],
        } as unknown as LoadedPlugin];
        expect(store.viewerFor("application/vnd.ms-word.document.macroenabled.12")?.plugin)
            .toBe("office");
        expect(store.viewerFor("application/vnd.ms-word.document.macroEnabled.12")?.plugin)
            .toBe("office");
    });
});
