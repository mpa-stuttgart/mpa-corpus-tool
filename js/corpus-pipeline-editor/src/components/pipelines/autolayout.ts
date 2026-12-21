import type { PipelineEdge, PipelineNode } from "../../stores/pipelines";

/**
 * Auto-layout for the pipeline canvas.
 *
 * A hand-dragged graph drifts: after a few edits the branch that matters sits
 * behind the node it branches from. This puts the graph back into reading order
 * — left to right along the flow, one column per dependency depth.
 *
 * ELK does the real work (`elk.layered`, the Sugiyama family). The reason to
 * take the dependency rather than keep the hand-rolled version below is the
 * long edge: in the Advanced graph the page-text projection feeds the figure
 * description five columns to its right, and a layered layout without dummy
 * nodes for such edges routes that line straight through the detection column.
 * ELK breaks long edges across the layers they span and orders each layer to
 * minimise crossings, which is exactly the part that is tedious to get right.
 *
 * It is loaded LAZILY, on the button press: elkjs is ~500 kB and the editor
 * must not pay for it on every page load. If the import fails — an offline
 * cache miss, a stripped deployment — `fallbackLayout` runs instead: a plain
 * longest-path layering that is worse on long edges but always available.
 * A layout button that does nothing would be the worse failure.
 *
 * The result is ONE row, however long the pipeline gets. It was folded into
 * bands for a while, so that a nineteen-step graph would fit the canvas at a
 * readable zoom — and it bought that at a price no zoom pays back: a band ends
 * where the flow does not, so every connection across the fold leaves the last
 * step on the right, runs the whole width back on a channel of its own and
 * enters the next band from the left. Four of those, on the standard graph,
 * drawn through the gap between the bands. A reader following the flow loses it
 * at every fold, and the lines that carry it are the longest in the drawing.
 * A row that runs off the right edge costs a pan, and the minimap says where
 * one is. That is the cheaper of the two.
 *
 * ELK is told about the individual outcome ports, not just the boxes. That is
 * what makes a branching graph readable: it then knows the "difficult" arm
 * leaves below the "simple" one and orders the layers to match. It is also told
 * the MEASURED height of each node, which varies with the number of ports — a
 * constant guess puts a five-port node through the row below it.
 *
 * What it is deliberately NOT told is where the nodes currently are. Seeding a
 * layered layout with the existing arrangement (`semiInteractive`,
 * `considerModelOrder`) keeps a bad drawing bad: it preserves the very ordering
 * the user pressed the button to get rid of.
 *
 * The result is written back as node positions and saved with the graph like
 * any other edit — the layout belongs to the pipeline, not to this browser.
 * Hand-placed edge waypoints are dropped by the same edit, since a route drawn
 * around the old arrangement means nothing in the new one.
 */

/** Node box as rendered by {@link StepNode}: its FLOOR width (w-56) and a body
 *  whose height grows with the number of outcome ports. Measured sizes are used
 *  when the canvas can supply them; these are the fallback for a node that has
 *  never been drawn — the floor and not the ceiling, because that is where most
 *  cards sit, and spacing every graph for the widest one is a worse guess than
 *  occasionally running a little close. */
const NODE_WIDTH = 224;
const NODE_HEIGHT = 150;

/** The ceiling a card grows to (max-w-80). Only the emergency grid below needs
 *  it: nothing is measured there, so its columns are kept wide enough that even
 *  the widest card cannot reach into the next one. */
const NODE_MAX_WIDTH = 320;

/** Column pitch and row pitch of the fallback, in canvas units. */
const COLUMN = NODE_MAX_WIDTH + 80;
const ROW = 190;

const ELK_OPTIONS: Record<string, string> = {
    "elk.algorithm": "layered",
    "elk.direction": "RIGHT",
    // The edges are drawn as orthogonal steps, so ELK should reserve room for
    // orthogonal edges — with polyline routing the corners land under the nodes.
    "elk.edgeRouting": "ORTHOGONAL",
    // Generous between layers. It used to be room for the outcome labels; the
    // edges carry none any more, and the gap is now what the ROUTES need — a
    // layer's connections are assigned separate channels there, and eighteen
    // lines crossing one gap want lanes rather than a single stack.
    "elk.layered.spacing.nodeNodeBetweenLayers": "120",
    "elk.layered.spacing.edgeNodeBetweenLayers": "40",
    "elk.spacing.nodeNode": "56",
    "elk.spacing.edgeNode": "32",
    "elk.spacing.edgeEdge": "18",
    "elk.layered.nodePlacement.strategy": "NETWORK_SIMPLEX",
    "elk.layered.crossingMinimization.strategy": "LAYER_SWEEP",
    // Worth the milliseconds on a graph of this size: the branch arms of the
    // quality path cross badly at the default of 7.
    "elk.layered.thoroughness": "20",
};

/** What a consuming node's in-port is called when it has exactly one. */
const IN = "in";

function portId(nodeId: string, port: string): string {
    return `${nodeId}#${port}`;
}

export interface LayoutHints {
    /** Measured box of a node as it is currently drawn, if the canvas knows it. */
    size?: (nodeId: string) => { width: number; height: number } | undefined;
    /** Source ports of a node, top to bottom, as {@link StepNode} renders them. */
    ports?: (nodeId: string) => string[];
    /**
     * The in-ports of a node, top to bottom, empty for one that takes no
     * incoming connection.
     *
     * It was a boolean, because every consuming kind had exactly one port and
     * `in` was its name. A projection has two (`text`, `items`), and told
     * about one anonymous input ELK routes both of its incoming edges to the
     * same anchor — which draws two connections on top of each other at the
     * very place the graph is now trying to say they are different.
     */
    inPorts?: (nodeId: string) => string[];
    /**
     * Where a handle actually sits on the node, relative to its top-left, as
     * the canvas measured it. With this ELK can route to the real anchor
     * instead of to a point it invented, and the bends it returns line up with
     * the drawing rather than approximating it.
     */
    portPos?: (nodeId: string, port: string, incoming?: boolean)
        => { x: number; y: number } | undefined;
}

/** Which anchor an edge ends on: the named in-port where the far node has one
 *  by that name, its only in-port where it has one, and the node itself where
 *  the hints say nothing. An edge saved before a kind had named ports still
 *  says `in`, so the fallback is the same one `work._through` makes on the
 *  engine side. */
function inTarget(hints: LayoutHints, nodeId: string, port: string): string {
    const ports = hints.inPorts?.(nodeId) ?? [];
    if (!ports.length) return nodeId;
    return portId(nodeId, ports.includes(port) ? port : ports[0]);
}

export interface Layout {
    nodes: PipelineNode[];
    /** Edges carrying the route ELK computed, as waypoints. */
    edges: PipelineEdge[];
}

export async function autoLayout(
    nodes: PipelineNode[],
    edges: PipelineEdge[],
    hints: LayoutHints = {},
): Promise<Layout> {
    if (!nodes.length) return { nodes, edges };
    try {
        const { default: ELK } = await import("elkjs/lib/elk.bundled.js");
        const elk = new ELK();
        const laid = await elk.layout({
            ...elkGraph(nodes, edges, hints),
            layoutOptions: ELK_OPTIONS,
        });
        const boxes = new Map(
            (laid.children ?? []).map((c) => [
                c.id,
                {
                    x: c.x ?? 0,
                    y: c.y ?? 0,
                    width: c.width ?? NODE_WIDTH,
                    height: c.height ?? NODE_HEIGHT,
                },
            ]),
        );
        return {
            nodes: nodes.map((n) => {
                const p = boxes.get(n.node_id);
                return p ? { ...n, pos_x: Math.round(p.x), pos_y: Math.round(p.y) } : n;
            }),
            edges: forwards(routesOf(laid, edges), boxes),
        };
    } catch {
        return {
            nodes: fallbackLayout(nodes, edges),
            edges: edges.map((e) => ({ ...e, waypoints: [] })),
        };
    }
}

/**
 * The routes ELK drew, as waypoints on the edges.
 *
 * This is the part a hand-rolled router cannot match. ELK assigns the edges of
 * a layer to separate channels, so eighteen connections crossing the same gap
 * get eighteen lanes instead of one line drawn eighteen times; long edges are
 * carried through the layers they span rather than cut across the nodes in
 * between. Taking its bend points means the drawing shows that work instead of
 * discarding it and guessing again.
 *
 * Only the bends are taken. The end points are the ports themselves, and the
 * canvas already knows where those are — down to the half pixel, which ELK
 * does not.
 */
interface ElkSection {
    bendPoints?: { x: number; y: number }[];
}
function routesOf(
    laid: { edges?: { id: string; sections?: ElkSection[] }[] },
    edges: PipelineEdge[],
): PipelineEdge[] {
    const bends = new Map<string, { x: number; y: number }[]>();
    for (const e of laid.edges ?? []) {
        const points = (e.sections ?? []).flatMap((s) => s.bendPoints ?? []);
        bends.set(e.id, points);
    }
    return edges.map((e) => ({
        ...e,
        waypoints: (bends.get(edgeKey(e)) ?? []).map((p) => ({
            x: Math.round(p.x),
            y: Math.round(p.y),
        })),
    }));
}

/** Identifies an edge to ELK and back again — an index would break as soon as
 *  one edge is dropped for pointing at a node that no longer exists. */
function edgeKey(e: PipelineEdge): string {
    return `${e.from_node}#${e.from_port}->${e.to_node}`;
}

interface Box {
    x: number;
    y: number;
    width: number;
    height: number;
}

/**
 * Drop the route of any connection that ends up running right to left.
 *
 * In a row laid out left to right that is an edge ELK had to reverse to break
 * a ring — a cycle, which validation rejects but a draft may hold on its way to
 * something else. ELK draws such an edge in the direction it laid it out, so
 * its bends arrive in the reverse of the order this edge needs them, and it
 * turns the route at the right-hand boundary of the WHOLE drawing: several
 * hundred units out into empty canvas, a line that visibly leaves the picture.
 *
 * Handed no waypoints, the canvas draws its own return — out of the port, back
 * on a channel between the two, in from the left (`edgepath.defaultRoute`).
 * Which is the shape a reader expects of a connection that goes back.
 */
function forwards(edges: PipelineEdge[], boxes: Map<string, Box>): PipelineEdge[] {
    return edges.map((e) => {
        const from = boxes.get(e.from_node);
        const to = boxes.get(e.to_node);
        return from && to && to.x < from.x ? { ...e, waypoints: [] } : e;
    });
}

/** The graph as ELK wants it. */
function elkGraph(nodes: PipelineNode[], edges: PipelineEdge[], hints: LayoutHints) {
    const known = new Set(nodes.map((n) => n.node_id));
    return {
        id: "root",
        children: nodes.map((n) => {
            const box = hints.size?.(n.node_id);
            const width = box?.width || NODE_WIDTH;
            const height = box?.height || NODE_HEIGHT;
            const ports = hints.ports?.(n.node_id) ?? [];
            const at = (port: string, side: "EAST" | "WEST", i: number,
                       incoming = false) => {
                // Telling ELK about the ports is what makes a branching graph
                // readable: it then knows the "difficult" arm leaves BELOW the
                // "simple" one and orders the layers to match, instead of
                // treating every edge as leaving one anonymous point in the
                // middle of the node.
                //
                // With a measured position the port is pinned where the handle
                // really is, so the route ELK returns fits the drawing. Without
                // one — a node that has never been rendered — only the ORDER is
                // fixed and ELK spaces them itself. Port indices then run
                // clockwise from the top-left corner, which puts the right-hand
                // ports first, top to bottom, and the single left-hand input
                // last.
                const measured = hints.portPos?.(n.node_id, port, incoming);
                return {
                    id: portId(n.node_id, port),
                    width: 8,
                    height: 8,
                    ...(measured
                        ? { x: side === "EAST" ? width : -8, y: measured.y - 4 }
                        : {}),
                    layoutOptions: {
                        "elk.port.side": side,
                        "elk.port.index": String(i),
                    },
                };
            };
            const incoming = hints.inPorts?.(n.node_id) ?? [];
            const pinned =
                ports.length > 0 &&
                ports.every((p) => hints.portPos?.(n.node_id, p)) &&
                incoming.every((p) => hints.portPos?.(n.node_id, p, true));
            return {
                id: n.node_id,
                width,
                height,
                layoutOptions: ports.length
                    ? {
                          "elk.portConstraints": pinned ? "FIXED_POS" : "FIXED_ORDER",
                      }
                    : undefined,
                ports: [
                    ...ports.map((port, i) => at(port, "EAST", i)),
                    ...incoming.map((port, i) =>
                        at(port, "WEST", ports.length + i, true)),
                ],
            };
        }),
        edges: edges
            .filter((e) => known.has(e.from_node) && known.has(e.to_node))
            .map((e) => ({
                id: edgeKey(e),
                sources: [
                    (hints.ports?.(e.from_node) ?? []).includes(e.from_port)
                        ? portId(e.from_node, e.from_port)
                        : e.from_node,
                ],
                targets: [inTarget(hints, e.to_node, e.to_port || IN)],
            })),
    };
}

/**
 * Longest-path layering without ELK. Kept as the always-available path, and
 * tested directly: it is the one that must not break.
 *
 *  1. **Layer** by longest path from a source. Longest, not shortest — a node
 *     must sit to the right of EVERY predecessor, or an edge runs backwards.
 *  2. **Order** within a layer by the average row of the predecessors
 *     (barycentre), sweeping left to right, which keeps branch arms apart.
 *  3. **Place**: column by layer, row by order, each column centred.
 */
export function fallbackLayout(
    nodes: PipelineNode[],
    edges: PipelineEdge[],
): PipelineNode[] {
    if (!nodes.length) return nodes;
    const layer = layerOf(nodes, edges);

    const preds = new Map<string, string[]>(nodes.map((n) => [n.node_id, []]));
    for (const e of edges) {
        if (!preds.has(e.to_node) || !preds.has(e.from_node)) continue;
        preds.get(e.to_node)!.push(e.from_node);
    }

    const columns = new Map<number, string[]>();
    for (const n of nodes) {
        const l = layer.get(n.node_id) ?? 0;
        if (!columns.has(l)) columns.set(l, []);
        columns.get(l)!.push(n.node_id);
    }

    const row = new Map<string, number>();
    for (const l of [...columns.keys()].sort((a, b) => a - b)) {
        const ids = columns.get(l)!;
        const barycentre = (id: string): number => {
            const parents = (preds.get(id) ?? []).filter((p) => row.has(p));
            if (!parents.length) return Number.POSITIVE_INFINITY; // sources last
            return parents.reduce((s, p) => s + row.get(p)!, 0) / parents.length;
        };
        ids.sort((a, b) => {
            const d = barycentre(a) - barycentre(b);
            // Stable when two nodes tie, so the same graph always lays out the
            // same way.
            return d !== 0 && Number.isFinite(d) ? d : a.localeCompare(b);
        });
        ids.forEach((id, i) => row.set(id, i));
    }

    const tallest = Math.max(...[...columns.values()].map((c) => c.length));
    return nodes.map((n) => {
        const l = layer.get(n.node_id) ?? 0;
        const height = columns.get(l)!.length;
        const offset = ((tallest - height) * ROW) / 2;
        return {
            ...n,
            pos_x: l * COLUMN,
            pos_y: Math.round((row.get(n.node_id) ?? 0) * ROW + offset),
        };
    });
}

export function layerOf(
    nodes: PipelineNode[],
    edges: PipelineEdge[],
): Map<string, number> {
    const ids = nodes.map((n) => n.node_id);
    const preds = new Map<string, string[]>(ids.map((id) => [id, []]));
    for (const e of edges) {
        if (!preds.has(e.to_node) || !preds.has(e.from_node)) continue;
        preds.get(e.to_node)!.push(e.from_node);
    }

    const layer = new Map<string, number>();
    const visiting = new Set<string>();

    /** Longest path to a source. Memoised; a cycle (which validation rejects,
     *  but a draft may hold) resolves to 0 instead of hanging. */
    const depth = (id: string): number => {
        const known = layer.get(id);
        if (known !== undefined) return known;
        if (visiting.has(id)) return 0;
        visiting.add(id);
        const parents = preds.get(id) ?? [];
        const value = parents.length
            ? Math.max(...parents.map((p) => depth(p) + 1))
            : 0;
        visiting.delete(id);
        layer.set(id, value);
        return value;
    };

    for (const id of ids) depth(id);
    return layer;
}
