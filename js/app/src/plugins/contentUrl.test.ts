import { describe, expect, it, vi } from "vitest";
import { makePluginHost } from "./host";

vi.mock("@/stores/settings", () => ({
    useSettingsStore: () => ({ language: "de", theme: "light" }),
}));
vi.mock("@/stores/auth", () => ({ useAuthStore: () => ({ user: undefined }) }));

/** The one door to a byte, as a plugin's viewer addresses it. */
describe("contentUrl", () => {
    const host = () => makePluginHost({ id: "office", version: "1" }, "2.4");

    it("pins a generation and names a rendition", () => {
        expect(host().contentUrl(7, { version: 3, rendition: "docx" }))
            .toBe("/api/content/7?version=3&rendition=docx");
    });

    it("has a rendition made now only when one is named (ui_sdk 2.4)", () => {
        expect(host().contentUrl(7, { rendition: "docx", make: true }))
            .toBe("/api/content/7?rendition=docx&make=1");
        expect(host().contentUrl(7, { make: true })).toBe("/api/content/7");
    });
});
