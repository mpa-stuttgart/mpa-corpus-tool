import { edgeAnchor, edgeKey } from "../../lib/runs";
import type { PipelineEdge, Waypoint } from "../../stores/pipelines";

/** What the edge mapper needs to know about the canvas around an edge. */
export interface EdgeContext {
    /** The selected node, if any. */
    selected: string | null;
    /** The edges on the selected node's artefact path (`artefactPath`). */
    onPath: Set<string>;
    locked: boolean;
    setWaypoints: (id: string, points: Waypoint[]) => void;
    /** The declared inputs of a node's kind. */
    inputsOf: (nodeId: string) => readonly string[] | undefined;
}

/** One pipeline edge as the VueFlow edge the editor canvas draws. */
export function flowEdgeOf(e: PipelineEdge, c: EdgeContext) {
    const touched =
        e.from_node === c.selected || e.to_node === c.selected;
    // On the artefact path, and not merely attached to the selection: an
    // edge that reaches the selected node with something other than its
    // items keeps the plain stroke, which is the whole point of the
    // distinction.
    const carries = c.onPath.has(edgeKey(e));
    // There WAS a second stroke here: an edge whose far end works on a
    // type its near end does not produce was drawn dashed and dimmed,
    // because such an edge carries grounding rather than items. It was
    // derived — `carriesItems` compared two resolved artefacts — and a
    // derived answer painted onto every edge of a graph at rest is not
    // information, it is a second alphabet a reader has to learn before
    // the picture says anything. The graph says it plainly now, where it
    // matters and in words: a step names the port an edge lands on — the
    // subject it works on, or the reading it reads (`nodes.P_IN` /
    // `P_TEXT`) — and an edge is labelled by that rather than by a stroke
    // pattern a reader has to decode.
    //
    // What is left is the ONE distinction that answers a question
    // somebody actually asked — "where did this card's items come from" —
    // and it is drawn on selection, in the accent, for that card alone.
    const stroke =
        e.from_port === "error"
            ? "var(--destructive)"
            : carries
              ? "var(--accent-blue)"
              : "var(--pipeline-edge)";
    return {
        id: edgeKey(e),
        source: e.from_node,
        target: e.to_node,
        sourceHandle: e.from_port,
        type: "routed",
        // Both ends can be dragged onto another port — rewiring a branch
        // must not mean deleting the connection and drawing it again.
        updatable: !c.locked,
        data: {
            waypoints: e.waypoints ?? [],
            locked: c.locked,
            setWaypoints: c.setWaypoints,
        },
        // The port an edge LANDS on, where that is a choice — the two of
        // a metadata step. A kind with one input carries nothing here:
        // its card registers a single anchor, and naming it in two places
        // is one place too many (`ports.edgeAnchor`).
        targetHandle: edgeAnchor(c.inputsOf(e.to_node), e.to_port),
        // NOT `animated`: vue-flow's own CSS draws animated edges dashed,
        // and a dashed stroke on this canvas means nothing at all now.
        //
        // No label either. An edge used to carry the name of the outcome
        // it leaves by — which is the word already printed on the card, at
        // the very anchor the line starts from, half a centimetre away.
        // Saying it twice bought nothing and cost the drawing: a word in
        // canvas units grows as the graph is zoomed out, so the labels
        // ended up larger than the cards they belonged to and lay across
        // the neighbours.
        markerEnd: "arrow",
        style: {
            stroke,
            strokeWidth: carries ? 3 : touched ? 2.5 : 2,
            // "none" explicitly, so no stylesheet dashes an edge behind
            // the canvas's back — vue-flow ships one for `animated`.
            strokeDasharray: "none",
        },
    };
}
