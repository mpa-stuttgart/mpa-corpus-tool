import type { NodeTypeSpec, PipelineNode } from "../../stores/pipelines";

/**
 * The ports a node shows on the canvas.
 *
 * The declared ones first, in the order they were written, then whatever the
 * kind always has (`out`, `error`, a router's residual `other`). Which is the
 * same answer `nodes.outputs_of` gives on the other side, deliberately: the
 * canvas draws the handles an edge may leave by, and the engine decides which
 * outcome a step reports — two lists that disagree are an edge wired to a port
 * no run will ever name.
 *
 * DEDUPLICATED, and that is the half this file exists for. A dynamic port list
 * is either a classifier's outcomes (one row per port) or a router's rules —
 * and a rule list names an outcome PER CONDITION, so several rows may lead to
 * the same port. The seeded file router has one rule per media type and sends
 * all five raster formats out of a single `picture`, which the canvas drew five
 * times over: five handles with one name, an edge attached to whichever came
 * first, and a graph that read as five branches where the engine had one.
 */
export function portsOf(node: PipelineNode, spec: NodeTypeSpec | undefined): string[] {
    if (!spec) return ["out"];
    if (!spec.dynamic_outputs) return spec.outputs;
    const raw = (node.params[spec.dynamic_outputs]
        ?? spec.params[spec.dynamic_outputs]?.default) as { id?: string }[] | undefined;
    const declared: string[] = [];
    for (const entry of Array.isArray(raw) ? raw : []) {
        const id = (entry?.id ?? "").trim();
        if (id && !declared.includes(id)) declared.push(id);
    }
    return [...declared, ...spec.outputs.filter((p) => !declared.includes(p))];
}

/**
 * The dynamic parameter the inspector may draw as a list of OUTCOMES — a name
 * and a sentence per port — and null for every other shape.
 *
 * Both kinds of port list hang off `dynamic_outputs`, and they are not the same
 * form. A classifier's `outcomes` is exactly a port and its description, so a
 * card per port is the whole editor. A router's `rules` is a TABLE (id, field,
 * op, value) and belongs to ParamRows, which the schema says by giving the
 * parameter columns. Asking only whether a node HAS dynamic outputs drew the
 * cards over the rules as well — and since the form hides whichever parameter
 * this claims, the field, the operator and the value a router compares were
 * nowhere on it, while "add" wrote a rule with no condition in it.
 */
export function outcomeParamOf(spec: NodeTypeSpec | undefined): string | null {
    const name = spec?.dynamic_outputs;
    if (!spec || !name) return null;
    return (spec.params[name]?.columns ?? []).length ? null : name;
}

/**
 * What leaves a node's generic outcome, named after the thing that leaves it.
 *
 * `out` is the one port every kind has and the one word that says nothing:
 * eleven cards on the standard graph all read "weiter", and what actually
 * comes out of them is pages, a text, a figure, the attributes of a report.
 * The card can say so, because the kind already declares it — {@link
 * NodeTypeSpec.writes} is what a step leaves behind and `output_type` is the
 * type it makes when that is not the type it read.
 *
 * Derived and not translated per kind, deliberately: a plugin's step cannot be
 * added to this package's catalogue, and its type carries its own name
 * (`contentTypeUnit`). A word per kind would name `pdf:extract` here and leave
 * the next contributed subdivider as "weiter" forever.
 *
 * Null where nothing NEW leaves — a router, a gate, a merge — and for a
 * projection, which is an end: it publishes what it was given, and the badge
 * beside it already says where to. The generic word stands there.
 */
export interface PortMade {
    /** The write this port carries: the key under `pipeline.port.made`. */
    what: string;
    /** For items, the content type they are — its own word names the port. */
    type?: string;
}

/** The writes a port can be named after, most specific first: a step that
 *  makes items AND a text of them (a subdivider) is, at its outcome, the one
 *  that made the items. */
const MADE_ORDER = [
    "items", "text", "attributes", "statement", "rendition", "blocks",
    "semantics", "graph", "metadata", "vectors", "visual_vectors",
];

export function madeBy(
    spec: Pick<NodeTypeSpec, "inputs">
        & Partial<Pick<NodeTypeSpec, "group" | "writes" | "input_type" | "output_type">>
        | undefined,
): PortMade | null {
    if (!spec) return null;
    // A source has nothing upstream to hand on: what leaves it is its own type.
    if (!spec.inputs?.length) return { what: "items", type: spec.input_type };
    if (spec.group === "projection") return null;
    const writes = spec.writes ?? [];
    for (const what of MADE_ORDER) {
        if (!writes.some((w) => w.what === what)) continue;
        return what === "items"
            ? { what, type: spec.output_type || spec.input_type }
            : { what };
    }
    return null;
}
