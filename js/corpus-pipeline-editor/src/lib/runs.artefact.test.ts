import { describe, expect, it } from "vitest";

import { artefactPath, carriesItems, edgeKey } from "./runs";

/**
 * A graph has two kinds of edge and draws them alike: one carries ITEMS, the
 * other carries GROUNDING. The established wiring runs the page projection
 * into the describe step, because a crop is described with the text of the
 * page it was cut from — and no crop travels that edge. Telling the two apart
 * is what reading a graph means, and nothing on the canvas said which was
 * which.
 */
const NODES = [
    { node_id: "src", item_type: "mpa/file" },
    { node_id: "divide", item_type: "mpa/file", makes: "mpa/page" },
    { node_id: "project", item_type: "mpa/page" },
    { node_id: "detect", item_type: "mpa/page", makes: "pdf/figure" },
    { node_id: "describe", item_type: "pdf/figure" },
    { node_id: "figures", item_type: "pdf/figure" },
];

const EDGES = [
    { from_node: "src", from_port: "out", to_node: "divide" },
    { from_node: "divide", from_port: "out", to_node: "project" },
    { from_node: "divide", from_port: "out", to_node: "detect" },
    { from_node: "detect", from_port: "out", to_node: "describe" },
    // Grounding: the page text a crop is described with. No crop travels it.
    { from_node: "project", from_port: "out", to_node: "describe" },
    { from_node: "describe", from_port: "out", to_node: "figures" },
];

describe("artefactPath", () => {
    it("follows the items back to whoever made them", () => {
        const path = artefactPath(NODES, EDGES, "figures");
        expect([...path.nodes].sort()).toEqual(
            ["describe", "detect", "figures"].sort());
    });

    it("leaves the grounding edge out", () => {
        const path = artefactPath(NODES, EDGES, "describe");
        const grounding = edgeKey(
            { from_node: "project", from_port: "out", to_node: "describe" });
        expect(path.edges.has(grounding)).toBe(false);
        expect(path.edges.has(edgeKey(
            { from_node: "detect", from_port: "out", to_node: "describe" })))
            .toBe(true);
        // And the page projection is not on the path at all: it reaches this
        // step with something other than its items.
        expect(path.nodes.has("project")).toBe(false);
    });

    it("stops at the maker", () => {
        // What feeds the divider is the divider's input, not the page's.
        const path = artefactPath(NODES, EDGES, "project");
        expect([...path.nodes].sort()).toEqual(["divide", "project"]);
        expect(path.nodes.has("src")).toBe(false);
    });

    it("answers with nothing where the artefact has not resolved", () => {
        const path = artefactPath(
            [{ node_id: "draft" }], [], "draft");
        expect(path.nodes.size).toBe(0);
    });
});

describe("carriesItems", () => {
    const byId = new Map(NODES.map((n) => [n.node_id, n]));
    const answer = (from: string, to: string) =>
        carriesItems(byId.get(from), byId.get(to));

    it("says no about an edge that only grounds the step", () => {
        // The page reading into the describe step: no crop travels it, so it
        // is not on the path back to where a crop came from.
        expect(answer("project", "describe")).toBe(false);
    });

    it("says yes when the source MAKES what the target works on", () => {
        expect(answer("divide", "project")).toBe(true);
        expect(answer("detect", "describe")).toBe(true);
    });

    it("says yes when both ends hold the same artefact", () => {
        expect(answer("describe", "figures")).toBe(true);
        expect(answer("src", "divide")).toBe(true);
    });

    it("says no where either end has no artefact", () => {
        expect(carriesItems(undefined, byId.get("project"))).toBe(false);
        expect(carriesItems(byId.get("project"), { item_type: "" })).toBe(false);
    });
});
