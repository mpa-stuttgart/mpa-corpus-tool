import { ref } from "vue";
import { describe, expect, it } from "vitest";
import type { PluginHost } from "@mpa/plugin-sdk";
import { MEDIA_TYPES, register } from "./register";

function fakeHost(id = "plaintext", locale = "de"): PluginHost {
    return {
        plugin: { id, version: "2026-12-15.1" },
        uiSdk: "3",
        user: ref({}),
        locale: ref(locale),
        theme: ref("light"),
        contentUrl: (fileId: number) => `/api/content/${fileId}`,
    } as unknown as PluginHost;
}

describe("what the plugin contributes", () => {
    it("claims plain text, Markdown and its own sections", () => {
        const [viewer] = register(fakeHost()).viewers!;
        expect(viewer.contentTypes).toEqual([...MEDIA_TYPES, "plaintext/section"]);
        expect(viewer.contentTypes).toEqual(["text/plain", "text/markdown", "plaintext/section"]);
        expect(viewer.component).toBeTruthy();
    });

    it("namespaces its type with the id it was registered under", () => {
        const [viewer] = register(fakeHost("texte")).viewers!;
        expect(viewer.contentTypes).toContain("texte/section");
        expect(viewer.contentTypes).not.toContain("plaintext/section");
    });

    it("labels a cited section by its lines, in the page's language", () => {
        const item = { fileId: 1, type: "plaintext/section", id: 3,
                       locator: { section_no: 2, first_line: 5, last_line: 9, start: 40, end: 90 } };
        expect(register(fakeHost()).viewers![0].label!(item)).toBe("Z. 5–9");
        expect(register(fakeHost("plaintext", "en-US")).viewers![0].label!(item)).toBe("lines 5–9");
    });
});
