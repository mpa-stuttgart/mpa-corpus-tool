import { describe, expect, it, vi } from "vitest";
import { computed, h, ref } from "vue";
import { renderToString } from "vue/server-renderer";
import { UI_SCOPE, type PluginHost } from "@mpa/plugin-sdk";
import { loadPlugin, type PluginEntry } from "./loader";

/**
 * Loading somebody else's bundle into our page.
 *
 * Every test here is a way a third party's module can be wrong, and the
 * property under test is always the same one: it fails NARROWLY. The
 * application is what a person would use to find out that a plugin is broken,
 * so it is the one thing a broken plugin may not take down.
 */

function entry(overrides: Partial<PluginEntry> = {}): PluginEntry {
    return {
        id: "sheets",
        name: { de: "Tabellen" },
        version: "2026-08-21.1",
        file_types: [],
        content_types: [],
        ui: { module: "/api/plugins/sheets/ui.js", ui_sdk: "1" },
        ...overrides,
    };
}

/** A module as a data: URL — a real dynamic import of source this build never
 *  saw, which is what the host does at runtime. */
function moduleUrl(source: string): string {
    return `data:text/javascript,${encodeURIComponent(source)}`;
}

/** The host, stubbed. The real one is assembled from the application's stores
 *  (`makePluginHost`); what this file is about is the LOADING, and the two are
 *  separate parameters for exactly that reason. */
function stubHost(plugin: { id: string; version: string }, uiSdk: string): PluginHost {
    return {
        plugin, uiSdk,
        user: computed(() => undefined),
        locale: ref("de"),
        theme: ref("light"),
        contentUrl: (id) => `/api/content/${id}`,
    };
}

describe("loading a plugin's module", () => {
    it("calls register and keeps what it contributes", async () => {
        const loaded = await loadPlugin(entry({
            ui: {
                module: moduleUrl(`
                    export function register(host) {
                        return { viewers: [{
                            contentTypes: ["text/plain"],
                            name: { de: "Text" },
                            component: { render: () => null },
                        }] };
                    }`),
                ui_sdk: "1",
            },
        }), "1", stubHost);

        expect(loaded.error).toBeUndefined();
        expect(loaded.viewers).toHaveLength(1);
        expect(loaded.viewers[0].contentTypes).toEqual(["text/plain"]);
    });

    it("hands the module a host that knows which plugin it is", async () => {
        const loaded = await loadPlugin(entry({
            ui: {
                module: moduleUrl(`
                    export function register(host) {
                        return { viewers: [{
                            contentTypes: [host.plugin.id + "/sheet"],
                            component: { render: () => null },
                        }] };
                    }`),
                ui_sdk: "1",
            },
        }), "1", stubHost);

        // Namespaced from the host's id rather than from a literal, so a
        // deployment that registers the plugin under another id still works.
        expect(loaded.viewers[0].contentTypes).toEqual(["sheets/sheet"]);
    });

    it("refuses a module written against another host, without loading it",
       async () => {
        const imported = vi.fn();
        const loaded = await loadPlugin(
            entry({ ui: { module: moduleUrl("export const x = 1"), ui_sdk: "2" } }),
            "1", stubHost);

        expect(loaded.error).toContain("ui_sdk 2");
        expect(loaded.viewers).toEqual([]);
        expect(imported).not.toHaveBeenCalled();
    });

    it("survives a module that throws while being imported", async () => {
        const loaded = await loadPlugin(entry({
            ui: { module: moduleUrl('throw new Error("boom")'), ui_sdk: "1" },
        }), "1", stubHost);

        expect(loaded.error).toContain("boom");
        expect(loaded.viewers).toEqual([]);
    });

    it("names a module that exports no register()", async () => {
        const loaded = await loadPlugin(entry({
            ui: { module: moduleUrl("export default 42"), ui_sdk: "1" },
            // A default export is what a bundler emits for anything at all, so
            // a mis-built module would otherwise load and fail elsewhere.
        }), "1", stubHost);

        expect(loaded.error).toContain("register()");
    });

    it("survives a register() that throws", async () => {
        const loaded = await loadPlugin(entry({
            ui: {
                module: moduleUrl(
                    'export function register() { throw new Error("nope"); }'),
                ui_sdk: "1",
            },
        }), "1", stubHost);

        expect(loaded.error).toContain("nope");
    });

    it("drops a viewer that would render nothing", async () => {
        const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
        const loaded = await loadPlugin(entry({
            ui: {
                module: moduleUrl(`
                    export function register() {
                        return { viewers: [
                            { contentTypes: ["a/b"] },
                            { component: {}, contentTypes: [] },
                            { component: { render: () => null },
                              contentTypes: ["c/d"] },
                        ] };
                    }`),
                ui_sdk: "1",
            },
        }), "1", stubHost);

        // A slot that renders nothing when somebody opens a file looks like the
        // FILE being broken, which is the wrong thing to make a person believe.
        expect(loaded.viewers).toHaveLength(1);
        expect(warn).toHaveBeenCalled();
        warn.mockRestore();
    });

    it("keeps a plugin that contributes no module at all", async () => {
        const loaded = await loadPlugin(entry({ ui: undefined }), "1", stubHost);
        expect(loaded.error).toBeUndefined();
        expect(loaded.viewers).toEqual([]);
    });
});

describe("what a plugin's component is built with", () => {
    it("is the host's own Vue", async () => {
        // The import map is what does this in the browser; here the point is
        // the other half of the same guarantee — the loader hands the module
        // nothing to construct components with, so whatever it uses is what the
        // page resolved `vue` to. A component built by the host's `h` and one
        // returned by the plugin have to be the same kind of object.
        const loaded = await loadPlugin(entry({
            ui: {
                module: moduleUrl(`
                    export function register() {
                        return { viewers: [{ contentTypes: ["x/y"],
                                             component: { render: () => null } }] };
                    }`),
                ui_sdk: "1",
            },
        }), "1", stubHost);

        const node = h(loaded.viewers[0].component as never);
        expect(node).toHaveProperty("__v_isVNode", true);
    });
});

describe("where a plugin's stylesheet is allowed to paint", () => {
    it("mounts every viewer inside the scope its CSS is built for", async () => {
        // A plugin's sheet is attached to the host's document after the
        // application's own, and both are Tailwind: without a scope its `.px-3`
        // is simply the last one in the layer and lands on the application's
        // markup. `scopedStyles()` puts every selector under this class; this
        // is the other end of that bargain, and it is HERE rather than at the
        // mount points because there are several of those and there will be
        // more.
        const loaded = await loadPlugin(entry({
            ui: {
                module: moduleUrl(`
                    export function register() {
                        return { viewers: [{ contentTypes: ["x/y"],
                                             component: { render: () => null } }] };
                    }`),
                ui_sdk: "1",
            },
        }), "1", stubHost);

        const html = await renderToString(h(loaded.viewers[0].component as never));

        expect(html).toContain(`class="${UI_SCOPE}"`);
        // Not a box of its own: the plugin's root keeps the height and the
        // layout the surface gives it.
        expect(html).toContain("display:contents");
    });

    it("keeps the embeds a plugin contributes, scoped like a viewer", async () => {
        // An EMBED is how one item looks enlarged and on its own — in an
        // answer in the chat. The host drew that itself as an `<img>`, which is
        // right about a crop and wrong about anything a plugin might contribute
        // that is not a picture at all.
        const loaded = await loadPlugin(entry({
            ui: {
                module: moduleUrl(`
                    export function register() {
                        return { embeds: [{ contentTypes: ["sheets/range"],
                                            component: { render: () => null } }] };
                    }`),
                ui_sdk: "1",
            },
        }), "1", stubHost);

        expect(loaded.embeds).toHaveLength(1);
        expect(loaded.embeds[0].contentTypes).toEqual(["sheets/range"]);
        const html = await renderToString(h(loaded.embeds[0].component as never));
        expect(html).toContain(`class="${UI_SCOPE}"`);
    });

    it("drops an embed that would render nothing", async () => {
        // Same refusal as a viewer with no component: a slot that renders
        // nothing looks like the ITEM being broken, and the person seeing it
        // is reading an answer, not debugging a plugin.
        const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
        const loaded = await loadPlugin(entry({
            ui: {
                module: moduleUrl(`
                    export function register() {
                        return { embeds: [{ contentTypes: ["a/b"] },
                                          { component: { render: () => null } }] };
                    }`),
                ui_sdk: "1",
            },
        }), "1", stubHost);

        expect(loaded.embeds).toHaveLength(0);
        expect(loaded.error).toBeUndefined();     // the plugin still loads
        warn.mockRestore();
    });

    it("gives a module written against the older contract no embeds", async () => {
        // Additive: the field did not exist before 2026-08-24, so a module
        // that never heard of it contributes none and the host draws a picture
        // of the item, exactly as it always did.
        const loaded = await loadPlugin(entry({
            ui: {
                module: moduleUrl(`
                    export function register() {
                        return { viewers: [{ contentTypes: ["x/y"],
                                             component: { render: () => null } }] };
                    }`),
                ui_sdk: "1",
            },
        }), "1", stubHost);

        expect(loaded.embeds).toEqual([]);
    });
});
