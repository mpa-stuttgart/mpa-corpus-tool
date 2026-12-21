import { ref } from "vue";
import { describe, expect, it, vi } from "vitest";
import type { PluginHost } from "@mpa/plugin-sdk";

/**
 * pdf.js touches `DOMMatrix` the moment it is imported, and this suite runs
 * without a DOM — deliberately, because what it checks is the CONTRIBUTION: the
 * list of types this plugin claims and the label a citation into one reads
 * under. Both are decided before any component is mounted, and neither is worth
 * a browser to test.
 *
 * Hoisted above the import of `./register`, which reaches pdf.js through the
 * reader component. The reader itself is exercised where it can be — in a
 * browser, by a person — and by the build, which is what proves the worker and
 * the decoders are where the module says they are.
 */
vi.mock("pdfjs-dist", () => ({
    GlobalWorkerOptions: {},
    getDocument: () => ({ promise: Promise.resolve(null), destroy: async () => {} }),
    TextLayer: class {},
}));

const { register } = await import("./register");

/** The host as the loader builds it, reduced to what this module touches. */
function fakeHost(id = "pdf", locale = "de"): PluginHost {
    return {
        plugin: { id, version: "2026-08-24.1" },
        uiSdk: "3",
        user: ref({}),
        locale: ref(locale),
        theme: ref("light"),
        contentUrl: (fileId: number) => `/api/content/${fileId}`,
    } as unknown as PluginHost;
}

describe("what the plugin contributes", () => {
    it("claims PDFs, their pages, and what is drawn on one", () => {
        const [viewer] = register(fakeHost()).viewers!;
        expect(viewer.contentTypes).toEqual(
            ["application/pdf", "mpa/page", "pdf/figure"]);
        expect(viewer.component).toBeTruthy();
    });

    it("claims its figures under the id it runs as, unlike its pages", () => {
        // The opposite of the rule below, and the ordinary one: a figure's id
        // IS this plugin's namespace, so a second service registered as
        // `pdf-neu` owns `pdf-neu/figure` and must not claim `pdf`'s.
        const [viewer] = register(fakeHost("pdf-neu")).viewers!;
        expect(viewer.contentTypes).toContain("pdf-neu/figure");
        expect(viewer.contentTypes).not.toContain("pdf/figure");
    });

    it("claims `mpa/page` under that name whatever id it runs as", () => {
        // There used to be a second, namespaced claim here (`pdf/page`), built
        // from the id the plugin was registered under so a second PDF service
        // could not take the first one's items. There is one page type now:
        // since 2026-08-24 the engine keeps the `pages` table and no longer
        // makes the rows, and this plugin's `pdf:extract` divides reports into
        // them. The id stays in the host's namespace because it is in
        // citations handed out years ago and an id cannot be renamed — so it
        // is written out and deliberately NOT varied by registration id: a
        // second PDF service reads the same pages, which is what a second
        // reader of one corpus should do.
        const [viewer] = register(fakeHost("pdf-neu")).viewers!;
        expect(viewer.contentTypes).toContain("mpa/page");
        expect(viewer.contentTypes).not.toContain("pdf-neu/page");
    });

    it("does not sit below anything any more", () => {
        // It used to declare `priority: -10`, deferring to the built-in pdf.js
        // reader. That reader is this one now, so there is nothing to defer to
        // — and a negative priority would make it lose to any plugin that
        // claimed PDFs with the default.
        expect(register(fakeHost()).viewers![0].priority).toBeUndefined();
    });

    it("labels a cited page in the host's language", () => {
        const item = { fileId: 1, type: "mpa/page", id: 3, locator: { page_no: 12 } };
        expect(register(fakeHost()).viewers![0].label!(item)).toBe("S. 12");
        expect(register(fakeHost("pdf", "en-US")).viewers![0].label!(item)).toBe("p. 12");
    });
});
