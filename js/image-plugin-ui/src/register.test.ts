import { ref } from "vue";
import { describe, expect, it } from "vitest";
import type { PluginHost } from "@mpa/plugin-sdk";
import { MEDIA_TYPES, register } from "./register";

/** The host as the loader builds it, reduced to what this module touches. */
function fakeHost(id = "image", locale = "de"): PluginHost {
    return {
        plugin: { id, version: "2026-08-22.1" },
        uiSdk: "1",
        user: ref({}),
        locale: ref(locale),
        theme: ref("light"),
        contentUrl: (fileId: number) => `/api/files/${fileId}/content`,
        cite: () => {},
    } as unknown as PluginHost;
}

describe("what the plugin contributes", () => {
    it("claims the formats it can decode, and its own pictures and drawings", () => {
        const [viewer] = register(fakeHost()).viewers!;
        expect(viewer.contentTypes).toEqual(
            [...MEDIA_TYPES, "image/picture", "image/drawing"]);
        expect(viewer.contentTypes).toContain("image/svg+xml");
        expect(viewer.component).toBeTruthy();
    });

    it("claims no format the plugin cannot open", () => {
        // A viewer offered for a HEIC the plugin cannot decode is an empty
        // frame with a spinner in it — worse than no viewer at all. This list
        // is the manifest's list.
        expect(MEDIA_TYPES).not.toContain("image/heic" as never);
    });

    it("namespaces its type with the id it was REGISTERED under", () => {
        // A deployment may run a second image service under another id. A
        // literal `image/picture` here would make it claim the first one's
        // items.
        const [viewer] = register(fakeHost("bilder")).viewers!;
        expect(viewer.contentTypes).toContain("bilder/picture");
        expect(viewer.contentTypes).toContain("bilder/drawing");
        expect(viewer.contentTypes).not.toContain("image/picture");
    });

    it("labels a cited picture with nothing at all", () => {
        const item = { fileId: 1, type: "image/picture", id: 3, locator: {} };
        expect(register(fakeHost()).viewers![0].label!(item)).toBeUndefined();
    });
});
