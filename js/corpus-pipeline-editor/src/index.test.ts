import { describe, expect, it } from "vitest";

import { FileItemsView, PipelineEditorView, RunsView } from "./index";

/**
 * What a host PLACES IN A TEMPLATE has to be a component.
 *
 * In a template a bare function is a FUNCTIONAL component: Vue calls it and
 * renders what comes back. A lazy import returns a promise, so the tab read
 * `[object Promise]` — no warning, no error, and nothing the type checker or
 * the build could see, because `Component` accepts both shapes and the host is
 * right to trust the name.
 *
 * A route component may stay a loader; vue-router awaits it. The split is the
 * point of this test, so both halves are stated.
 */
describe("what the package exports to be mounted", () => {
    it("hands the item tree over as a component, not as a loader", () => {
        expect(typeof FileItemsView).toBe("object");
        expect(FileItemsView).toHaveProperty("__asyncLoader");
    });

    it("leaves the two route views as loaders", () => {
        expect(typeof PipelineEditorView).toBe("function");
        expect(typeof RunsView).toBe("function");
    });
});
