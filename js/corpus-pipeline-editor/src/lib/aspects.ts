/**
 *  What a chosen set of aspects would keep alive, as the canvas draws it.
 *
 *  The GATE of a node — which aspects keep it alive at all — is computed on the
 *  server and arrives in the payload (`mpa_corpus.aspects`, `_gate_of`). It is
 *  an inference over the whole graph, a cap here and an inheritance there, and
 *  recomputing it here would be a second answer to "does this run".
 *
 *  What is here is the other half, and it is deliberately trivial: intersecting
 *  that gate with what somebody has ticked. That belongs in the browser because
 *  it has to answer on every click without a round trip — the point of the
 *  selector is watching the graph light up while you choose. The backlog a
 *  step owes is a count over the corpus and belongs to the runs page;
 *  `POST …/aspect-preview` answers from the graph alone.
 */

/** A node's gate as the payload carries it: `null` means nothing gates it. */
export type Gate = string[] | null | undefined

/**
 *  The three states a node can be in for a given selection.
 *
 *  `always` is the one worth having and the reason this is not a boolean. A node
 *  nothing gates costs the same whatever anybody ticks — those are the nodes
 *  somebody forgot to annotate, and they are what eats the saving. Folded into
 *  `runs` they would be invisible exactly when a person is hunting for them,
 *  which is the question "why does this selective project still cost
 *  everything?".
 */
export type AspectState = "runs" | "off" | "always"

/** The wildcard a file may want: every aspect, including ones added later. */
export const ALL = "*"

/** What this selection does to one node. */
export function nodeState(gate: Gate, selected: Iterable<string>): AspectState {
    if (gate === null || gate === undefined) return "always"
    const wanted = selected instanceof Set ? selected : new Set(selected)
    // `*` is everything (`mpa_corpus.aspects.ALL`): it opens every gate that
    // can be opened, and a gate nothing can open stays shut.
    if (wanted.has(ALL)) return gate.length ? "runs" : "off"
    return gate.some((a) => wanted.has(a)) ? "runs" : "off"
}

/** Whether the canvas should draw this node as set aside. */
export function isDimmed(state: AspectState): boolean {
    return state === "off"
}

export interface AspectNode {
    node_id: string
    gate?: Gate
}

export interface AspectSummary {
    runs: number
    off: number
    always: number
}

/** How many nodes each state holds, for the line under the selector. */
export function summarise(
    nodes: AspectNode[],
    selected: Iterable<string>,
): AspectSummary {
    const wanted = selected instanceof Set ? selected : new Set(selected)
    const out: AspectSummary = { runs: 0, off: 0, always: 0 }
    for (const node of nodes) out[nodeState(node.gate, wanted)] += 1
    return out
}

/** Every node's state, keyed by id — what the canvas paints from. */
export function states(
    nodes: AspectNode[],
    selected: Iterable<string>,
): Record<string, AspectState> {
    const wanted = selected instanceof Set ? selected : new Set(selected)
    const out: Record<string, AspectState> = {}
    for (const node of nodes) out[node.node_id] = nodeState(node.gate, wanted)
    return out
}

/**
 *  A node's declaration, flattened for a chip row.
 *
 *  The payload sends either a bare list or a map keyed by channel — the keyed
 *  form is what a publish needs, whose text half and vector half are paid for
 *  separately. Both shapes are drawn as one row of chips, because a person
 *  reading a card wants to know what the step is FOR; which channel a name
 *  belongs to is a question for the inspector.
 */
export function declaredNames(
    declared: string[] | Record<string, string[]> | null | undefined,
): string[] {
    if (!declared) return []
    if (Array.isArray(declared)) return [...declared].sort()
    const out = new Set<string>()
    for (const names of Object.values(declared)) {
        for (const name of names ?? []) out.add(name)
    }
    return [...out].sort()
}

/** A node's declaration as the wire carries it: a bare list is the base
 *  (`text`) channel, a map keys each channel. */
export type Declared = string[] | Record<string, string[]> | null | undefined

/** The names ONE channel declares. A bare list is the text channel; a channel
 *  the map does not name declares nothing (and follows the text channel). */
export function channelNames(declared: Declared, channel: "text" | "vector"): string[] {
    if (!declared) return []
    if (Array.isArray(declared)) return channel === "text" ? [...declared] : []
    return [...(declared[channel] ?? [])]
}

/**
 *  Replace one channel of a declaration, in the shortest spelling that says it.
 *
 *  A publish's vector half NARROWS its text half (`aspects.channel_gate`): the
 *  vector is made where the file wants the text aspect AND the vector aspect.
 *  An empty vector channel means "embed whatever is published", so it is left
 *  out of the map, and a map with only a text channel is written as the plain
 *  list every other node uses. Nothing at all is `null` — back to inheriting.
 */
export function withChannel(
    declared: Declared,
    channel: "text" | "vector",
    names: readonly string[],
): string[] | Record<string, string[]> | null {
    const text = channel === "text" ? [...names] : channelNames(declared, "text")
    const vector = channel === "vector" ? [...names] : channelNames(declared, "vector")
    if (!vector.length) return text.length ? text : null
    return text.length ? { text, vector } : { vector }
}

/**
 *  Is this node's own annotation the reason it is gated, or an inherited one?
 *
 *  Both have to be visible and they are different facts: a declaration is
 *  editable here, an inherited gate is the graph's conclusion and is not. Drawing
 *  only the gate would make an inherited value look like something a person could
 *  clear on this card, and clearing it would appear to do nothing.
 */
export function isInherited(
    declared: string[] | Record<string, string[]> | null | undefined,
    gate: Gate,
): boolean {
    return declaredNames(declared).length === 0 && !!gate
}

/**
 *  A short label for an aspect id.
 *
 *  A plugin's aspect is namespaced (`pdf/vlm-text`) for the same reason its
 *  fields and capabilities are: two plugins may both have an opinion called
 *  `figures`. The prefix is who is answering and not what is being asked, so a
 *  chip shows the bare name and the title attribute carries the whole id.
 */
export function shortName(aspect: string): string {
    const cut = aspect.indexOf("/")
    return cut < 0 ? aspect : aspect.slice(cut + 1)
}

/** The owning plugin of a namespaced aspect, empty for one of the engine's. */
export function ownerOf(aspect: string): string {
    const cut = aspect.indexOf("/")
    return cut < 0 ? "" : aspect.slice(0, cut)
}

/**
 *  Toggle one aspect in a selection, returning a new sorted list.
 *
 *  A list rather than a Set on the way out, because it is what the request body
 *  takes and what a URL query would hold — and sorted, so the same selection is
 *  the same value however it was clicked together.
 */
export function toggle(selected: readonly string[], aspect: string): string[] {
    const next = new Set(selected)
    if (next.has(aspect)) next.delete(aspect)
    else next.add(aspect)
    return [...next].sort()
}
