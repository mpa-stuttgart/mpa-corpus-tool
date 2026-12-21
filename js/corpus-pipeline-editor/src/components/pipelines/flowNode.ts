import { spentModel, writesOf } from "../../lib/runs";
import type {
    GraphWarning, NodeProgress, NodeTypeSpec, PipelineNode,
} from "../../stores/pipelines";
import { portsOf } from "./ports";

/** What the node mapper needs to know about the canvas around a node. */
export interface NodeContext {
    byKind: Record<string, NodeTypeSpec>;
    /** The node as the server resolved it (artefact, gate, aspects). */
    derivedOf: (n: PipelineNode) => PipelineNode;
    progress?: Record<string, NodeProgress>;
    edgeCounts?: Record<string, number>;
    selected: string | null;
    /** The nodes on the selected node's artefact path (`artefactPath`). */
    onPath: Set<string>;
    /** The step the worker is in right now, by label. */
    running: string | null;
    /** Nodes whose text is the fallback reading (`fallbackTextNodes`). */
    fallbacks: Set<string>;
    warnings: Record<string, GraphWarning[]>;
    problems: Record<string, string[]>;
    /** Per node, how the aspect preview treats it; null while no preview is on. */
    aspectStates: Record<string, string> | null;
}

/** One pipeline node as the VueFlow node the editor canvas draws. */
export function flowNodeOf(n: PipelineNode, c: NodeContext) {
    const spec = c.byKind[n.kind];
    // Of the NODE and not of the kind: a step whose model half is switched
    // off names no model and badges no vector.
    const model = spentModel(spec, n.params);
    const derived = c.derivedOf(n);
    const live = c.progress?.[n.node_id];
    return {
        id: n.node_id,
        type: "step",
        position: { x: n.pos_x, y: n.pos_y },
        data: {
            kind: n.kind,
            label: n.label,
            // The RESOLVED artefact, which the server answers per node
            // (`_artefact_of`). Without it every card whose kind declares
            // a FACET printed the facet — `*item`, `*described` — which
            // names a question rather than a thing, and it is exactly the
            // thing the dashed/solid rule beside it is about: whether a
            // line brings the card ITS items. The run canvas has passed it
            // since the card rebuild; this one never did.
            itemType: derived.item_type,
            spec: spec && { ...spec, writes: writesOf(spec, n.params) },
            ports: portsOf(n, spec),
            model,
            progress: live,
            edgeCounts: c.edgeCounts ?? {},
            selected: n.node_id === c.selected,
            onPath: c.onPath.has(n.node_id),
            running: c.running === (n.label || n.node_id),
            fallback: c.fallbacks.has(n.node_id),
            warnings: c.warnings[n.node_id],
            problems: c.problems[n.node_id],
            gate: derived.gate,
            declaredAspects: derived.declared_aspects,
            aspectState: c.aspectStates ? c.aspectStates[n.node_id] : undefined,
        },
    };
}
