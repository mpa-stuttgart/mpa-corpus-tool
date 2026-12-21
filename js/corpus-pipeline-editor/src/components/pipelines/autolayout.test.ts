import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { autoLayout, fallbackLayout, layerOf } from "./autolayout";
import type { PipelineEdge, PipelineNode } from "../../stores/pipelines";

function node(id: string): PipelineNode {
    return { node_id: id, kind: "merge", label: null, params: {}, pos_x: 0, pos_y: 0 };
}

function edge(from: string, to: string, port = "out"): PipelineEdge {
    return { from_node: from, from_port: port, to_node: to, to_port: "in" };
}

describe("pipeline auto-layout (fallback path)", () => {
    it("puts every node to the right of all of its predecessors", () => {
        // A diamond with a long arm: `late` must land behind `long2`, not
        // beside `short` — shortest-path layering would get this wrong and draw
        // an edge running backwards.
        const nodes = ["src", "short", "long1", "long2", "late"].map(node);
        const edges = [
            edge("src", "short"),
            edge("src", "long1"),
            edge("long1", "long2"),
            edge("short", "late"),
            edge("long2", "late"),
        ];
        const layer = layerOf(nodes, edges);
        expect(layer.get("src")).toBe(0);
        expect(layer.get("long2")).toBe(2);
        expect(layer.get("late")).toBe(3);

        const laid = fallbackLayout(nodes, edges);
        const x = Object.fromEntries(laid.map((n) => [n.node_id, n.pos_x]));
        for (const e of edges) {
            expect(x[e.to_node]).toBeGreaterThan(x[e.from_node]);
        }
    });

    it("separates the nodes of one column", () => {
        const nodes = ["src", "a", "b", "c"].map(node);
        const edges = [edge("src", "a"), edge("src", "b"), edge("src", "c")];
        const laid = fallbackLayout(nodes, edges);
        const column = laid.filter((n) => n.node_id !== "src");
        const ys = column.map((n) => n.pos_y);
        expect(new Set(ys).size).toBe(3);
        expect(new Set(column.map((n) => n.pos_x)).size).toBe(1);
    });

    it("is deterministic — the same graph lays out the same way", () => {
        const nodes = ["src", "a", "b"].map(node);
        const edges = [edge("src", "a"), edge("src", "b")];
        expect(fallbackLayout(nodes, edges)).toEqual(fallbackLayout(nodes, edges));
    });

    it("survives a cycle instead of hanging", () => {
        // Validation rejects cycles, but a draft may hold one and the button
        // must still do something rather than lock the browser up.
        const nodes = ["a", "b"].map(node);
        const edges = [edge("a", "b"), edge("b", "a")];
        expect(() => fallbackLayout(nodes, edges)).not.toThrow();
    });

    it("leaves a column wide enough for the widest card", () => {
        // This grid has nothing measured to go on — it runs when ELK could not
        // — so its column pitch has to clear the WIDEST a card can get. How
        // wide that is stands in a class on the card, one file over, and this
        // is the only thing that ties the two together. A card that grows to
        // its content (2026-08-24) can otherwise reach into its neighbour here
        // and nowhere else, which is the kind of thing nobody sees until ELK
        // fails on someone's graph.
        const card = readFileSync(
            fileURLToPath(new URL("./StepNode.vue", import.meta.url)), "utf8");
        const ceiling = /class="w-max min-w-56 max-w-(\d+) /.exec(card);
        expect(ceiling,
            "the card no longer declares its width as `w-max min-w-56 max-w-<n>`"
            + " — teach this test the new ceiling").not.toBeNull();
        // Tailwind spacing: one unit is 0.25rem, and the canvas is unzoomed CSS
        // pixels at the root font size.
        const widest = Number(ceiling![1]) * 4;

        const laid = fallbackLayout(["a", "b"].map(node), [edge("a", "b")]);
        const x = Object.fromEntries(laid.map((n) => [n.node_id, n.pos_x]));
        expect(x.b - x.a).toBeGreaterThan(widest);
    });

    it("leaves an empty graph alone", () => {
        expect(fallbackLayout([], [])).toEqual([]);
    });
});

describe("pipeline auto-layout (ELK)", () => {
    // The Advanced shape in miniature: a classifier with two outcomes, one arm
    // short, one long, joining again at the end.
    const nodes = ["src", "judge", "store", "quality", "cross", "human"].map(node);
    const edges = [
        edge("src", "judge"),
        edge("judge", "store", "einfach"),
        edge("judge", "quality", "schwierig"),
        edge("quality", "cross"),
        edge("cross", "human"),
    ];
    const hints = {
        ports: (id: string) => (id === "judge" ? ["einfach", "schwierig"] : ["out"]),
        inPorts: (id: string) => (id === "src" ? [] : ["in"]),
    };

    it("lays every connection out left to right", async () => {
        const laid = (await autoLayout(nodes, edges, hints)).nodes;
        const at = Object.fromEntries(laid.map((n) => [n.node_id, n]));
        for (const e of edges) {
            expect(at[e.to_node].pos_x).toBeGreaterThan(at[e.from_node].pos_x);
        }
    });

    it("keeps the branch arms in port order", async () => {
        // The reason ELK is told about the ports at all: `einfach` is the upper
        // port, so its arm has to run above the `schwierig` one. Without the
        // port declaration the two are interchangeable and the arms cross.
        const laid = (await autoLayout(nodes, edges, hints)).nodes;
        const at = Object.fromEntries(laid.map((n) => [n.node_id, n]));
        expect(at.store.pos_y).toBeLessThan(at.quality.pos_y);
    });

    it("draws a long pipeline as one row rather than folding it", async () => {
        // Nineteen steps come to more than 3000 units wide, and folding them
        // into bands was once the answer to that. It is not: a fold puts the
        // flow's own connections into a lane that runs the whole width
        // backwards, and there is no zoom at which that reads. A row that runs
        // off the edge is read by panning.
        const chain = Array.from({ length: 19 }, (_, i) => node(`n${i}`));
        const links = chain.slice(1).map((n, i) => edge(`n${i}`, n.node_id));
        const laid = (await autoLayout(chain, links)).nodes;
        expect(new Set(laid.map((n) => n.pos_y)).size).toBe(1);
        const width = Math.max(...laid.map((n) => n.pos_x)) + 224;
        expect(width).toBeGreaterThan(3000);
    });

    it("sends every connection of a branching graph forwards", async () => {
        // The property a fold breaks, on a graph with something to fold: no
        // connection may run right to left, so none of them needs the long
        // return lane at all.
        const chain = Array.from({ length: 19 }, (_, i) => node(`n${i}`));
        const links = [
            ...chain.slice(1).map((n, i) => edge(`n${i}`, n.node_id)),
            ...chain.slice(1, 15).map((n, i) => edge(`n${i}`, n.node_id, "other")),
            edge("n1", "n12"),
            edge("n4", "n17"),
        ];
        const laid = await autoLayout(chain, links, {
            size: () => ({ width: 224, height: 150 }),
        });
        const at = Object.fromEntries(laid.nodes.map((n) => [n.node_id, n]));
        for (const e of links) {
            expect(at[e.to_node].pos_x).toBeGreaterThan(at[e.from_node].pos_x);
        }
    });

    it("brings ELK's own edge routes back as waypoints", async () => {
        // The point of taking the dependency at all: ELK assigns crossing edges
        // to separate channels. Throwing its routing away and re-guessing puts
        // every line back on top of its neighbour.
        const laid = await autoLayout(nodes, edges, hints);
        const routed = laid.edges.filter((e) => e.waypoints?.length);
        expect(routed.length).toBeGreaterThan(0);
        // Bends belong to the edge they were computed for, not to an index that
        // shifts when an edge is dropped.
        for (const e of laid.edges) expect(e.waypoints).toBeDefined();
    });

    it("keeps the routes inside the drawing", async () => {
        // A route is drawn between the ports it connects. One that swings out
        // past the whole graph and back — which is what a layout pass fed an
        // already laid out graph produced — is a line the reader follows off
        // the picture.
        const PORTS = ["out", "other", "error"];
        const chain = Array.from({ length: 19 }, (_, i) => node(`n${i}`));
        const links = [
            ...chain.slice(1).map((n, i) => edge(`n${i}`, n.node_id)),
            // Branches and a couple of long ones, so there is real routing to
            // do: a straight chain gives the router nothing to get wrong.
            ...chain.slice(1, 15).map((n, i) => edge(`n${i}`, n.node_id, "other")),
            edge("n1", "n12"),
            edge("n4", "n17"),
        ];
        const laid = await autoLayout(chain, links, {
            size: () => ({ width: 224, height: 150 }),
            ports: () => PORTS,
            inPorts: (id) => (id === "n0" ? [] : ["in"]),
            portPos: (_id, port) =>
                port === "in"
                    ? { x: 0, y: 75 }
                    : { x: 224, y: 100 + 17 * PORTS.indexOf(port) },
        });
        const x0 = Math.min(...laid.nodes.map((n) => n.pos_x));
        const x1 = Math.max(...laid.nodes.map((n) => n.pos_x)) + 224;
        const outside = laid.edges
            .flatMap((e) => e.waypoints ?? [])
            .map((p) => Math.max(x0 - p.x, p.x - x1));
        // An edge legitimately runs in a channel beside the nodes; nothing
        // should be anywhere near a screen further out.
        expect(Math.max(0, ...outside)).toBeLessThan(300);
    });

    it("leaves a backwards connection to the canvas", async () => {
        // A cycle is rejected by validation, but a draft on its way somewhere
        // may hold one — and it is the one thing that still puts a connection
        // right to left, because ELK reverses an edge to break the ring. Its
        // bends then arrive in the reverse order and turn at the right-hand
        // boundary of the whole drawing. Without them the canvas draws its own
        // return, which is the route a reader expects.
        const chain = Array.from({ length: 8 }, (_, i) => node(`n${i}`));
        const links = [
            ...chain.slice(1).map((n, i) => edge(`n${i}`, n.node_id)),
            edge("n7", "n2"),
        ];
        const laid = await autoLayout(chain, links, {
            size: () => ({ width: 224, height: 150 }),
        });
        const at = Object.fromEntries(laid.nodes.map((n) => [n.node_id, n]));
        const backwards = laid.edges.filter(
            (e) => at[e.to_node].pos_x < at[e.from_node].pos_x);
        expect(backwards.length,
            "the ring no longer produces a backwards edge — this test is not"
            + " exercising anything any more").toBeGreaterThan(0);
        for (const e of backwards) expect(e.waypoints).toEqual([]);
    });

    it("gives a taller node the room it needs", async () => {
        // A node measured at 400 px must not be laid over its neighbour.
        const fanOut = ["src", "a", "b"].map(node);
        const laid = (
            await autoLayout(fanOut, [edge("src", "a"), edge("src", "b")], {
                size: (id) => (id === "a" ? { width: 224, height: 400 } : undefined),
            })
        ).nodes;
        const at = Object.fromEntries(laid.map((n) => [n.node_id, n]));
        const [upper, lower] = [at.a, at.b].sort((x, y) => x.pos_y - y.pos_y);
        const height = upper.node_id === "a" ? 400 : 150;
        expect(lower.pos_y).toBeGreaterThanOrEqual(upper.pos_y + height);
    });
});
