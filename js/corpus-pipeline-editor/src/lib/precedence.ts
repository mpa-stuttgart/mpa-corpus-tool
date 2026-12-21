import type { PipelineEdge } from "../stores/pipelines";

/**
 * Which of several readings a merge takes, as the editor shows and changes it.
 *
 * A merge (`text.compose`, a projection) takes, per item, the NEAREST reading
 * that says something. Two readings one edge away are equally near — Tesseract's
 * for every scanned page and a model's for the weak ones — and the edge they
 * arrive by decides: higher `precedence` first, ties in the order the server
 * keeps edges (by source node, then source port). This mirrors
 * `mpa_corpus.work._ranked`, which is what decides; this only draws it.
 *
 * Moving a reading writes a precedence onto every edge of the list, and none
 * at all where the order asked for is the one the edges have anyway: a graph
 * nobody ranked stays a graph without precedences.
 */

/** The port a reading arrives on. */
export const READING_PORT = "text";

/** Code-point order, as the database sorts the ids (`graph_of`), and not the
 *  reader's collation, which ranks `_` differently. */
const byCode = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

function tie(a: PipelineEdge, b: PipelineEdge): number {
    return byCode(a.from_node, b.from_node) || byCode(a.from_port, b.from_port);
}

/** The readings arriving at `nodeId`, in the order the merge takes them. */
export function readingOrder(edges: PipelineEdge[], nodeId: string): PipelineEdge[] {
    return edges
        .filter((e) => e.to_node === nodeId && e.to_port === READING_PORT)
        .sort((a, b) => (b.precedence ?? 0) - (a.precedence ?? 0) || tie(a, b));
}

const key = (e: PipelineEdge) => `${e.from_node}\u0000${e.from_port}`;

/** The edges with the reading at `index` moved by `delta` (-1 up, +1 down)
 *  in the list of `nodeId`. Unchanged where the move leaves the list. */
export function moveReading(edges: PipelineEdge[], nodeId: string,
                            index: number, delta: number): PipelineEdge[] {
    const order = readingOrder(edges, nodeId);
    const target = index + delta;
    if (index < 0 || index >= order.length || target < 0 || target >= order.length) {
        return edges;
    }
    const next = [...order];
    [next[index], next[target]] = [next[target], next[index]];
    const natural = [...next].sort(tie);
    const plain = natural.every((e, i) => key(e) === key(next[i]));
    const rank = new Map(next.map((e, i) => [key(e), next.length - 1 - i]));
    return edges.map((e) => {
        if (e.to_node !== nodeId || e.to_port !== READING_PORT) return e;
        const { precedence: _old, ...rest } = e;
        const value = plain ? 0 : rank.get(key(e)) ?? 0;
        return value ? { ...rest, precedence: value } : rest;
    });
}
