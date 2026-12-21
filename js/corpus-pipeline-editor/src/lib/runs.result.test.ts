import { describe, expect, it } from "vitest";

import { edgeKey, parseResultItem, resultLocation, stepsAbove, tracedGraph } from "./runs";

/**
 * The sub-graph one stored result came out of, as the canvas marks it beside
 * the panel that lists the same steps.
 *
 * The shape below is the seeded graph in miniature: one file branch that
 * splits into a page arm, a picture arm, an OCR arm and a file-wide metadata
 * step. A trace is the item's FAMILY — the page's rows and its file's — so all
 * four turn up in the list beside the canvas, and only one of them stands
 * above a page's publication.
 */
const EDGES = [
    { from_node: "src", from_port: "next", to_node: "kind" },
    { from_node: "kind", from_port: "page", to_node: "divide" },
    { from_node: "kind", from_port: "page", to_node: "meta" },
    { from_node: "kind", from_port: "scan", to_node: "ocr" },
    { from_node: "kind", from_port: "picture", to_node: "imgpick" },
    // A merge stores no completion of its own, so a trace never lists it.
    { from_node: "divide", from_port: "next", to_node: "merge" },
    { from_node: "merge", from_port: "next", to_node: "transcribe" },
    { from_node: "transcribe", from_port: "next", to_node: "publish" },
    { from_node: "divide", from_port: "next", to_node: "detect" },
    { from_node: "detect", from_port: "next", to_node: "describe" },
];

/** What the trace of one page answers with: its own steps AND its file's. */
const TRACE = [{ node_id: "meta" }, { node_id: "ocr" },
               { node_id: "divide" }, { node_id: "transcribe" }];

const key = (from: string, port: string, to: string) =>
    edgeKey({ from_node: from, from_port: port, to_node: to });

describe("stepsAbove", () => {
    // Both halves of a result page ask this: the canvas marks inside the
    // answer and the panel beside it lists inside it, so a listed step and a
    // marked card are the same set.
    it("is the ancestry of the step, itself included", () => {
        expect([...stepsAbove(EDGES, "publish")].sort())
            .toEqual(["divide", "kind", "merge", "publish", "src", "transcribe"]);
    });

    it("leaves out what merely shares the file", () => {
        const above = stepsAbove(EDGES, "publish");

        // Each of these has a row in a page's trace, because a trace answers
        // with the item's family — and none of them is above the page's text.
        for (const beside of ["meta", "ocr", "imgpick", "detect", "describe"]) {
            expect(above.has(beside)).toBe(false);
        }
    });

    it("shrinks when the same item is read under a step further up", () => {
        expect([...stepsAbove(EDGES, "divide")].sort())
            .toEqual(["divide", "kind", "src"]);
    });

    it("is empty without a step to stand above", () => {
        expect(stepsAbove(EDGES, null).size).toBe(0);
    });
});

describe("tracedGraph", () => {
    it("marks the traced steps that stand above the result's own step", () => {
        const g = tracedGraph(TRACE, EDGES, "publish");

        expect([...g.nodes].sort()).toEqual(["divide", "transcribe"]);
    });

    it("draws the arrow into the step the result belongs to", () => {
        const g = tracedGraph(TRACE, EDGES, "publish");

        // The step that produced the result is a projection: it records no
        // completion, so it is in no trace — and the first cut, which asked
        // only whether an edge ran between two TRACED steps, left the result's
        // own card hanging unconnected.
        expect(g.edges.has(key("transcribe", "next", "publish"))).toBe(true);
        expect([...g.edges].sort()).toEqual([
            key("divide", "next", "merge"),
            key("kind", "page", "divide"),
            key("merge", "next", "transcribe"),
            key("src", "next", "kind"),
            key("transcribe", "next", "publish"),
        ].sort());
    });

    it("leaves the arms the file went down beside this one", () => {
        const g = tracedGraph(TRACE, EDGES, "publish");

        // All three said something about this page's FILE, which is why they
        // are in the trace — and none of them is above the page's text.
        for (const dark of ["meta", "ocr", "imgpick"]) {
            expect(g.nodes.has(dark)).toBe(false);
        }
        expect(g.edges.has(key("kind", "page", "meta"))).toBe(false);
        expect(g.edges.has(key("kind", "scan", "ocr"))).toBe(false);
        // Nor the sibling arm out of a step that IS above it.
        expect(g.edges.has(key("divide", "next", "detect"))).toBe(false);
    });

    it("bridges the steps a trace does not record", () => {
        const g = tracedGraph(TRACE, EDGES, "publish");

        // The item reached `transcribe` through the merge, so the connection
        // is lit — but the merge said nothing about it and has no row in the
        // list beside the canvas, so its card stays dark.
        expect(g.edges.has(key("divide", "next", "merge"))).toBe(true);
        expect(g.edges.has(key("merge", "next", "transcribe"))).toBe(true);
        expect(g.nodes.has("merge")).toBe(false);
    });

    it("moves with the step the same item is read under", () => {
        // The arrow in the result panel: the item does not move, the step that
        // owns the page does — and with it the whole picture.
        const g = tracedGraph(TRACE, EDGES, "divide");

        expect([...g.nodes]).toEqual(["divide"]);
        expect(g.edges.has(key("merge", "next", "transcribe"))).toBe(false);
        expect(g.edges.has(key("kind", "page", "divide"))).toBe(true);
    });

    it("marks nothing without a step to stand above", () => {
        const g = tracedGraph(TRACE, EDGES, null);

        expect(g.nodes.size).toBe(0);
        expect(g.edges.size).toBe(0);
    });

    it("terminates on a graph that is not a DAG", () => {
        const cyclic = [
            { from_node: "a", from_port: "next", to_node: "b" },
            { from_node: "b", from_port: "next", to_node: "a" },
        ];

        expect(() => tracedGraph([{ node_id: "a" }], cyclic, "a")).not.toThrow();
    });
});

describe("the address of one result", () => {
    it("names the graph and the version in the path, the place in the query", () => {
        // What the link is ABOUT goes where a reader looks first, and where
        // inside it stays in the query: /runs/2/7?step=…&item=…
        expect(resultLocation({
            pipeline_id: 2, run_id: 7, node_id: "describe_figure",
            target_kind: "pdf/figure", target_id: 41,
        })).toEqual({
            params: { pipeline: "2", run: "7" },
            query: { step: "describe_figure", item: "pdf/figure:41" },
        });
    });

    it("leaves the version unsaid where the caller has none", () => {
        const at = resultLocation({
            pipeline_id: 2, node_id: "n", target_kind: "page", target_id: 1,
        });

        expect("run" in at.params).toBe(false);
    });

    it("reads back a discriminator with a namespace in it", () => {
        expect(parseResultItem("pdf/figure:41"))
            .toEqual({ kind: "pdf/figure", id: 41 });
        expect(parseResultItem("page:7")).toEqual({ kind: "page", id: 7 });
    });

    it("answers nothing rather than half an address", () => {
        for (const raw of [undefined, "", "page", "page:", "page:0",
                           ":7", "page:x", ["page:7"]]) {
            expect(parseResultItem(raw)).toBeNull();
        }
    });
});
