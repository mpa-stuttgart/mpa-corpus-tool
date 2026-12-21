import { ref } from "vue";
import { describe, expect, it } from "vitest";
import type { PluginHost } from "@mpa/plugin-sdk";
import { DOCM, LEGACY, MEDIA_TYPES } from "./items";
import { register } from "./register";

/** The host as the loader builds it, reduced to what this module touches. */
function fakeHost(id = "office", locale = "de"): PluginHost {
    return {
        plugin: { id, version: "2026-10-04.1" },
        uiSdk: "3",
        user: ref({}),
        locale: ref(locale),
        theme: ref("light"),
        contentUrl: (fileId: number) => `/api/content/${fileId}`,
    } as unknown as PluginHost;
}

describe("what the plugin contributes", () => {
    it("claims the formats and every type a citation can point into", () => {
        const [viewer] = register(fakeHost()).viewers!;
        expect(viewer.contentTypes).toEqual([
            ...Object.values(MEDIA_TYPES), DOCM,
            LEGACY.docx.mediaType, LEGACY.pptx.mediaType, LEGACY.xlsx.mediaType,
            "office/section", "office/slide", "office/sheet",
            "office/section_figure", "office/slide_figure",
        ]);
        expect(viewer.component).toBeTruthy();
    });

    it("namespaces its types with the id it was REGISTERED under", () => {
        const [viewer] = register(fakeHost("buero")).viewers!;
        expect(viewer.contentTypes).toContain("buero/slide");
        expect(viewer.contentTypes).not.toContain("office/slide");
    });

    it("labels a citation the way the manifest does, in the page's language", () => {
        const item = { fileId: 1, type: "office/slide", id: 3, locator: { slide_no: 4 } };
        expect(register(fakeHost()).viewers![0].label!(item)).toBe("Folie 4");
        expect(register(fakeHost("office", "en-US")).viewers![0].label!(item))
            .toBe("slide 4");
    });

    it("draws no embed of its own — a figure is shown as the picture it is", () => {
        expect(register(fakeHost()).embeds).toBeUndefined();
    });
});
