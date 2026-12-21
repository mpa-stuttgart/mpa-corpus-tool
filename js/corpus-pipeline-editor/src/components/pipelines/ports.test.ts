import { describe, expect, it } from "vitest";
import { madeBy, outcomeParamOf, portsOf } from "./ports";
import type { NodeTypeSpec, PipelineNode } from "../../stores/pipelines";

function spec(over: Partial<NodeTypeSpec>): NodeTypeSpec {
    return { kind: "route.file", group: "flow", outputs: ["other"],
             dynamic_outputs: null, params: {}, ...over } as NodeTypeSpec;
}

function node(params: Record<string, unknown>): PipelineNode {
    return { node_id: "kind", kind: "route.file", params } as unknown as PipelineNode;
}

describe("portsOf", () => {
    it("uses the kind's own ports where nothing is declared", () => {
        expect(portsOf(node({}), spec({ outputs: ["out", "error"] })))
            .toEqual(["out", "error"]);
    });

    it("names an unknown kind's one port rather than none", () => {
        expect(portsOf(node({}), undefined)).toEqual(["out"]);
    });

    it("puts the declared ports first and the fixed ones after", () => {
        const s = spec({ dynamic_outputs: "outcomes", outputs: ["other", "error"] });
        expect(portsOf(node({ outcomes: [{ id: "ja" }, { id: "nein" }] }), s))
            .toEqual(["ja", "nein", "other", "error"]);
    });

    it("draws one port per OUTCOME, not one per rule", () => {
        // The seeded file router: one rule per media type, all five of them
        // leaving by `picture`. Five handles with one name is an edge attached
        // to whichever came first.
        const s = spec({ dynamic_outputs: "rules", outputs: ["other"] });
        const rules = ["image/bmp", "image/gif", "image/jpeg", "image/png", "image/tiff"]
            .map((value) => ({ id: "picture", field: "content_type", op: "==", value }))
            .concat([{ id: "page", field: "content_type", op: "==", value: "application/pdf" }]);
        expect(portsOf(node({ rules }), s)).toEqual(["picture", "page", "other"]);
    });

    it("ignores a row with no outcome yet, and keeps a fixed port named twice once", () => {
        const s = spec({ dynamic_outputs: "rules", outputs: ["other", "error"] });
        expect(portsOf(node({ rules: [{ id: "  " }, { id: "other" }] }), s))
            .toEqual(["other", "error"]);
    });

    it("falls back to the parameter's default where the node has none", () => {
        const s = spec({ dynamic_outputs: "rules", outputs: ["other"],
                         params: { rules: { type: "rules",
                                            default: [{ id: "scan" }] } } as never });
        expect(portsOf(node({}), s)).toEqual(["scan", "other"]);
    });
});

describe("outcomeParamOf", () => {
    it("names the classifier's outcomes, which have no columns", () => {
        expect(outcomeParamOf(spec({ dynamic_outputs: "outcomes",
                                     params: { outcomes: { type: "outcomes" } } as never })))
            .toBe("outcomes");
    });

    it("refuses a router's rules, which are a table", () => {
        expect(outcomeParamOf(spec({ dynamic_outputs: "rules",
                                     params: { rules: { type: "rules",
                                        columns: ["id", "field", "op", "value"] } } as never })))
            .toBeNull();
    });

    it("is null for a kind with fixed ports, and for an unknown one", () => {
        expect(outcomeParamOf(spec({}))).toBeNull();
        expect(outcomeParamOf(undefined)).toBeNull();
    });
});

describe("madeBy", () => {
    // The card asks this of a kind to name its `out` port. Every case here is
    // one of the eleven cards of the standard graph that used to read "weiter".
    it("names a source after its own type", () => {
        // Nothing arrives at it, so what leaves is what it is about.
        expect(madeBy(spec({ inputs: [], input_type: "mpa/file", writes: [] })))
            .toEqual({ what: "items", type: "mpa/file" });
    });

    it("names a subdivider after the type it produces, not the one it read", () => {
        expect(madeBy(spec({
            group: "ingest", inputs: ["in"], input_type: "mpa/file",
            output_type: "mpa/page",
            // A subdivider offers a candidate text of the parts as well; the
            // port is about the parts, which is what leaves it.
            writes: [{ what: "items", tier: "derived" },
                     { what: "text", tier: "derived" }],
        }))).toEqual({ what: "items", type: "mpa/page" });
    });

    it("names a step that only writes a text after the text", () => {
        expect(madeBy(spec({
            group: "model", inputs: ["in"], input_type: "mpa/page",
            writes: [{ what: "text", tier: "derived" }],
        }))).toEqual({ what: "text" });
    });

    it("says nothing for a projection", () => {
        // It publishes what it was handed. Nothing new leaves it, and the
        // badge beside it already says where what it got goes.
        expect(madeBy(spec({
            group: "projection", inputs: ["text", "items"], input_type: "*item",
            writes: [{ what: "text", tier: "projection" },
                     { what: "vectors", tier: "live" }],
        }))).toBeNull();
    });

    it("says nothing for a step that only decides", () => {
        expect(madeBy(spec({
            group: "flow", inputs: ["in"], input_type: "mpa/file", writes: [],
        }))).toBeNull();
    });
});
