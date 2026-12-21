import type { NodeTypeSpec, NodeWrite } from "../stores/pipelines";
import type { EditorResultAddress } from "../host";
import {
    clamp, nodeState, type NodeState, type RunEdge, type RunGraph, type RunNode, type RunSched,
    type RunSlice, type RunsPipeline,
} from "./runModel";

/* --- graph -> VueFlow --------------------------------------------------------
 *
 * The runs page draws the SAME canvas as the editor, from the runs payload
 * alone. These mappers mirror PipelineView's flowNodes/flowEdges minus the
 * editor's writing states (wiring, edge updating) and plus what only the
 * operation view has: the per-step figures and the flow animation.
 */

/** The slice a node has in flight, if any. A step that works item by item may
 *  run several at once (`MPA_SCHEDULER_STEP_SLICES`): they are folded into one
 *  here — items and done summed, the oldest start, the item of the oldest that
 *  has one — with `count` saying how many. */
export function sliceOf(p: RunGraph, nodeId: string): RunSlice | null {
    const mine = (p.slices ?? []).filter((s) => s.node_id === nodeId);
    if (mine.length <= 1) return mine[0] ?? null;
    const oldest = mine.reduce((a, b) => (b.started_ago_s > a.started_ago_s ? b : a));
    return {
        ...oldest,
        size: mine.reduce((sum, s) => sum + s.size, 0),
        batch: mine.reduce((sum, s) => sum + s.batch, 0),
        done: mine.reduce((sum, s) => sum + s.done, 0),
        item: oldest.item ?? mine.find((s) => s.item)?.item ?? null,
        count: mine.length,
    };
}

/** Whether the machine is in this node right now. */
export function isRunning(p: RunGraph, n: { node_id: string }): boolean {
    return sliceOf(p, n.node_id) != null;
}

/**
 * Whether the version on the canvas is being computed at all.
 *
 * A closed run moves nothing, and neither does a draft nobody has started —
 * whatever the counters on its cards last read. They are that version's
 * numbers, not a report from a machine that is still at work.
 */
export function isComputing(p: RunsPipeline): boolean {
    return p.run_id != null
        && p.runs.some((r) => r.id === p.run_id && r.status === "running");
}

/**
 * The arrangement a viewer made for themselves.
 *
 * The drawing belongs to the pipeline and is saved by the editor, not here —
 * but watching is not editing: laying the graph out for a look must not write
 * to the server, and most people on this page may not write to it at all. So a
 * layout pressed here overrides the payload positions in this browser only, and
 * survives the five-second poll that replaces the payload underneath it.
 */
export interface RunLayout {
    positions: Record<string, { x: number; y: number }>;
    /** Edge routes, keyed like the edge ids below. */
    routes: Record<string, { x: number; y: number }[]>;
}

/** View state the mappers need beyond the payload. */
export interface RunView {
    layout?: RunLayout | null;
    selected?: string | null;
    /** The sub-graph one stored result came out of (`tracedGraph`), while one
     *  is open in the sidebar. */
    traced?: { nodes: Set<string>; edges: Set<string> } | null;
    /** The traced step whose output is being read — one of `traced.nodes`. */
    focus?: string | null;
}

/* --- flow animation ---------------------------------------------------------
 *
 * What travels the connections is the BATCHING, not a tracked document: the
 * scheduler gives one step the slot, that step claims up to `batch_size` items
 * and works them off, then the ranking is made again. So the dots do not
 * trickle as an even stream — they cross as a PACKET, one packet per slice, as
 * many dots as the step at the end of the line takes at once. That is the
 * mechanism the picture is supposed to teach, and the two numbers it is built
 * from (batch size, items/min) are printed on the node card next to it.
 *
 * The mapping is BUCKETED on purpose. The rate is re-measured every few
 * seconds; a duration that followed it exactly would restart the animation on
 * every poll and the packet would stutter instead of run.
 */
export interface EdgeFlow {
    /** Dots in one packet — the batch, scaled down to something countable. */
    dots: number;
    /** Seconds a packet takes from port to port; roughly one slice. */
    dur: number;
    /** Seconds between two dots of the same packet — this is what makes it read
     *  as a packet instead of a stream. */
    gap: number;
    /** On the step the worker is in right now: drawn in the accent colour. */
    hot: boolean;
    /** Dots parked in front of the step at the end of the line: items that
     *  cannot get in. Zero means the line runs clean. */
    stuck: number;
    /** How many items that pile really is — the dots are only its picture. */
    stuckCount: number;
    /** The packet itself does not get through either: it runs up to the step
     *  and holds there instead of crossing. */
    blocked: boolean;
    /** The pile is finally failed work, not a queue that will move by itself. */
    severe: boolean;
}

/* --- jams -------------------------------------------------------------------
 *
 * A step can hold work up in three ways, and they need different pictures:
 *
 *   errors    — items that spent their attempt budget. They are out of the
 *               queue and will never move again on their own: a person has to
 *               put them back (the failure panel does that).
 *   retrying  — items that stumbled and still have attempts. They are stuck for
 *               now and free themselves.
 *   blocked   — the step itself cannot run: paused, both brakes on, a cold
 *               model below its minimum batch, or a step only a person does.
 *               Then everything waiting in front of it stands still.
 *
 * Waiting for one's TURN is not a jam. Most steps of a graph are behind the one
 * holding the slot at any moment; marking that as trouble would paint the whole
 * canvas red and teach nobody anything.
 */
const BLOCKING_REASONS = new Set([
    "paused", "models_paused", "not_ready", "unknown_kind",
    "cold_below_min_batch",
    // Both mean the step cannot run AT ALL, which is the whole test above:
    // its queue stands, and everything behind it stands with it.
    "plugin_unreachable", "service_restarting", "step_failing",
]);

// `waiting_for_input` is deliberately NOT in that set. A step whose upstream
// has not published its text yet is waiting for its turn in the most ordinary
// way there is — the graph is working, one step along — and it clears itself.
// Painting it as a jam would mark half a running pipeline red.

export interface NodeJam {
    /** Items that tried this step and could not pass (failed + stumbling). */
    count: number;
    /** Items waiting in front of a step that cannot run at all — a different
     *  quantity from `count`, and worth keeping apart: one is broken work, the
     *  other is work nobody has got to yet. */
    waiting: number;
    /** Finally failed among them — this pile needs a person. */
    severe: boolean;
    /** The step cannot run at all, so its whole queue stands. */
    blocked: boolean;
    /** Why it cannot run, when that is the case. */
    reason: string | null;
}

export function jamOf(n: RunNode, running = false): NodeJam | null {
    const count = (n.errors ?? 0) + (n.retrying ?? 0);
    const reason = n.sched?.reason ?? null;
    const blocked = !running && n.pending > 0 && reason !== null
        && BLOCKING_REASONS.has(reason);
    if (!count && !blocked) return null;
    return {
        count,
        waiting: blocked ? n.pending : 0,
        severe: (n.errors ?? 0) > 0,
        blocked,
        reason: blocked ? reason : null,
    };
}

/** Dots for a pile — a picture of the count, never the count itself. */
function stuckDots(count: number): number {
    if (count <= 0) return 0;
    if (count >= 100) return 4;
    if (count >= 20) return 3;
    if (count >= 5) return 2;
    return 1;
}

/** Half-second steps: fine enough to feel different, coarse enough that a
 *  re-measured rate rarely changes it. */
function halves(v: number): number {
    return Math.round(v * 2) / 2;
}

export function flowOf(
    rate: number | null | undefined,
    hot: boolean,
    batch?: number | null,
): EdgeFlow | null {
    const r = rate ?? 0;
    // Nothing measured and nothing running: a still line is the honest picture.
    if (!hot && r <= 0) return null;
    // Packet size from the real batch, scaled: 32 items are not 32 countable
    // dots, but they must read as clearly more than 8.
    const dots = batch && batch > 0
        ? clamp(Math.round(batch / 8), 2, 6)
        : r >= 1000 ? 4 : r >= 100 ? 3 : r >= 10 ? 2 : 1;
    // How long a slice of that size takes at the measured rate — that is the
    // cadence of the packets, clamped into something watchable.
    const dur = batch && batch > 0 && r > 0
        ? halves(clamp((batch / r) * 60, 2, 9))
        : r >= 1000 ? 1.5 : r >= 100 ? 2.5 : r >= 10 ? 4 : r > 0 ? 5 : 6;
    // The dots of a packet follow each other closely; the rest of the cycle is
    // the pause between slices.
    const gap = clamp(Math.round(dur * 6) / 100, 0.12, 0.28);
    return { dots, dur, gap, hot, stuck: 0, stuckCount: 0, blocked: false,
             severe: false };
}

/**
 * The flow on one connection.
 *
 * Rate and batch are the CONSUMER's: what a connection carries is what the step
 * at its end claims and works off. A pass-through target (merge, store) has no
 * counter of its own, so the producer's rate stands in. A paused pipeline
 * animates nothing — that stillness is the whole point of the pause.
 *
 * The rate says how FAST, never THAT anything moves. It is measured over ten
 * minutes, so a step keeps one long after its last item — and a line whose work
 * was over went on running dots for the rest of that window, in grey, which is
 * the picture of a machine still busy. What is left to cross is a count, and
 * nothing crosses a version nobody is computing at all.
 */
export function edgeFlow(p: RunsPipeline, e: RunEdge, byId: Map<string, RunNode>): EdgeFlow | null {
    const from = byId.get(e.from_node);
    const to = byId.get(e.to_node);
    // A jam belongs to the step at the END of the line, and it is drawn even on
    // a paused pipeline: that the work is standing there is exactly what a
    // pause means.
    const jam = to ? jamOf(to, isRunning(p, to)) : null;
    if (p.paused && !jam) return null;

    const rate = (to?.trackable ? to.rate_per_min : null) ?? from?.rate_per_min ?? null;
    const hot = !p.paused
        && Boolean((from && isRunning(p, from)) || (to && isRunning(p, to)));
    // What is left to cross: what the step at the end has waiting, plus what the
    // step at the start still owes it — a packet is on its way as soon as its
    // producer has something to make, before the consumer's own scope exists.
    const waiting = (to?.trackable ? to.pending : 0)
        + (from?.trackable ? from.pending : 0);
    const still = p.paused || !isComputing(p) || !(hot || waiting > 0);
    const moving = still ? null : flowOf(rate, hot, to?.sched?.batch ?? null);
    if (!moving && !jam) return null;

    const base: EdgeFlow = moving ?? {
        dots: 0, dur: 6, gap: 0.2, hot: false,
        stuck: 0, stuckCount: 0, blocked: false, severe: false,
    };
    if (!jam) return base;
    return {
        ...base,
        // A blocked step takes the packet with it: it runs up to the step and
        // holds instead of crossing.
        dots: jam.blocked || p.paused ? Math.min(base.dots, 2) : base.dots,
        // A step that cannot run at all holds its whole queue, so the line
        // gets a standing pile even when nothing has failed there yet.
        stuck: Math.max(stuckDots(jam.count), jam.blocked ? 2 : 0),
        stuckCount: jam.count || jam.waiting,
        blocked: jam.blocked || p.paused,
        severe: jam.severe,
    };
}

/** Does this step store a text VERSION of its own?
 *
 *  Read off the catalogue and not off a list of kinds written here. It WAS
 *  such a list — `["vlm.page_transcribe", "ocr.tesseract", "text.extract"]` —
 *  which is the same question the engine answers from the node's own
 *  declaration, asked a third time and kept in step by hand. A contributed
 *  step that produces a reading would never have been in it, and a built-in
 *  one that stopped producing would have stayed.
 *
 *  `derived` and not `projection`: `store.item` writes text too, and it
 *  is the step that PICKS rather than one of the pickable ones. */
function storesTextVersion(spec?: { writes: NodeWrite[] }): boolean {
    return !!spec?.writes.some((w) => w.what === "text" && w.tier === "derived");
}

/** Does this edge bring the target node the ITEMS it works on?
 *
 *  An edge carries items when it comes from a node holding the SAME artefact
 *  or from the node that MAKES it; anything else reaches the target with
 *  something other than its items — the page reading into the describe step,
 *  over which no crop travels.
 *
 *  It answered a second question until 2026-09-04: which edges to draw dashed.
 *  That stroke is gone, and with it the idea that a canvas should say this
 *  about every edge of a graph at rest — where a step really reads two
 *  different things, it says so with two named ports, in words, on the card.
 *  What is left is the ONE question a person asks by clicking a card: where
 *  did THIS card's items come from (`artefactPath`). */
export function carriesItems(
    from: { item_type?: string; makes?: string } | undefined,
    to: { item_type?: string } | undefined,
): boolean {
    const artefact = to?.item_type;
    if (!from || !artefact) return false;
    return from.item_type === artefact || from.makes === artefact;
}

/** Where the thing a node works on CAME FROM: the nodes and edges its items
 *  actually travelled, back to whoever made them.
 *
 *  Not every edge into a step brings it what it works on. The established
 *  wiring runs a page's reading into the describe step, because a crop is
 *  described with the text of the page it was cut from, and no crop travels
 *  that edge. This is the walk that tells the two apart for one card — the
 *  same rule the derivation uses (`work.upstream_item_types` prefers a MAKER
 *  over a node that merely works on the type).
 *
 *  The rule: an edge into a node is on the path when it
 *  comes from a node holding the SAME artefact, or from the node that MAKES
 *  it. Anything else reaches the node with something other than its items.
 *  A path stops at its maker: what feeds the maker is the maker's input, not
 *  this node's.
 *
 *  Returns empty sets for a node whose artefact nothing resolved — a draft
 *  still being wired, where every answer would be a guess. */
export function artefactPath(
    nodes: { node_id: string; item_type?: string; makes?: string }[],
    edges: { from_node: string; to_node: string; from_port: string }[],
    nodeId: string,
): { nodes: Set<string>; edges: Set<string> } {
    const empty = { nodes: new Set<string>(), edges: new Set<string>() };
    const byId = new Map(nodes.map((n) => [n.node_id, n]));
    const artefact = byId.get(nodeId)?.item_type;
    if (!artefact) return empty;

    const onPath = new Set<string>([nodeId]);
    const via = new Set<string>();
    const stack = [nodeId];
    while (stack.length) {
        const current = stack.pop()!;
        // A maker is where the artefact begins; what feeds it is its own
        // input and belongs to no path of this node's.
        if (current !== nodeId && byId.get(current)?.makes === artefact) continue;
        for (const e of edges) {
            if (e.to_node !== current) continue;
            const from = byId.get(e.from_node);
            if (!carriesItems(from, { item_type: artefact })) continue;
            via.add(edgeKey(e));
            if (onPath.has(e.from_node)) continue;
            onPath.add(e.from_node);
            stack.push(e.from_node);
        }
    }
    return { nodes: onPath, edges: via };
}

/** The steps one step can be reached FROM, itself included — the ancestry, and
 *  so everything that had a hand in what it produced.
 *
 *  Asked by both halves of a result page: the canvas marks inside this set,
 *  and the panel beside it lists inside it. A trace answers with the item's
 *  FAMILY (a page's rows plus its file's), which is the right answer to "what
 *  is known about this item" and the wrong one to "why does this result say
 *  what it says" — the file's metadata extraction, the register lookup and the
 *  picture arm are all in the family and above nothing.
 *
 *  The `has` check before pushing is what makes this terminate on a graph that
 *  is not the DAG the server builds. */
export function stepsAbove(
    edges: { from_node: string; to_node: string }[],
    node: string | null,
): Set<string> {
    const above = new Set<string>();
    if (!node) return above;
    above.add(node);
    const stack = [node];
    while (stack.length) {
        const at = stack.pop()!;
        for (const e of edges) {
            if (e.to_node !== at || above.has(e.from_node)) continue;
            above.add(e.from_node);
            stack.push(e.from_node);
        }
    }
    return above;
}

/** The sub-graph one stored RESULT came out of: what stands ABOVE the step it
 *  belongs to, and the connections along which the item reached it.
 *
 *  The ancestry is the influence, and nothing else is. The first cut marked
 *  every step of the trace, and a trace is deliberately the item's FAMILY —
 *  a page's rows plus its file's, so the whole story of a report reads in one
 *  place. On a normal graph that lit the metadata extraction, the register
 *  lookup, the OCR branch and the picture branch beside a page's publication,
 *  none of which the page's text passed through. So the question is asked of
 *  the graph: which steps can this one be reached FROM.
 *
 *  Marked nodes are the traced steps inside that ancestry — the ones that both
 *  stand above the result and have a row in the list beside the canvas. A card
 *  in the ancestry with nothing to say about this item (a source, a branch, a
 *  step the item took another port past) keeps its edges lit and stays dark
 *  itself, which is the honest reading: the item came through here and nothing
 *  was recorded.
 *
 *  Marked edges are every edge with both ends in the ancestry. That needs no
 *  path search: an edge's head is in the set only if it reaches the result's
 *  step, so the edge lies on a path to it by construction. It is also what
 *  bridges the gaps a trace leaves — a merge and a projection record no
 *  completion of their own, so divider -> projection -> describe would
 *  otherwise light two cards with nothing between them.
 *
 *  `owner` is the step the open result belongs to — a result is a (step, item)
 *  pair, and reading the same item under another step moves this whole
 *  picture. Without one there is nothing to be above, and nothing is marked. */
export function tracedGraph(
    steps: { node_id: string }[],
    edges: { from_node: string; from_port: string; to_node: string }[],
    owner: string | null,
): { nodes: Set<string>; edges: Set<string> } {
    const nodes = new Set<string>();
    const via = new Set<string>();
    if (!owner) return { nodes, edges: via };

    const above = stepsAbove(edges, owner);
    for (const s of steps) if (above.has(s.node_id)) nodes.add(s.node_id);
    for (const e of edges) {
        if (above.has(e.from_node) && above.has(e.to_node)) via.add(edgeKey(e));
    }
    return { nodes, edges: via };
}

/** The runs page's address for one stored result — `resultLocation` builds it,
 *  `parseResultItem` reads the half of it that is not a plain number.
 *
 *  One spelling, exported, because three surfaces link INTO this page (the
 *  editor's example, a neighbour on the projects page, the runs page itself)
 *  and the page reads it back. Two spellings would be an address that works
 *  from one of them.
 *
 *  WHAT is being looked at goes in the PATH — the pipeline, and the version
 *  where it is not the one the page would open on anyway. Where inside it goes
 *  in the query. `/runs/2/7?step=describe_figure&item=pdf/figure:41` says at a
 *  glance which graph a pasted link is about; `/runs?pipeline=2&run=7&…` said
 *  it in a place a reader skips and a chat client truncates. */
export function resultLocation(a: EditorResultAddress): {
    params: Record<string, string>;
    query: Record<string, string>;
} {
    const params: Record<string, string> = { pipeline: String(a.pipeline_id) };
    if (a.run_id != null) params.run = String(a.run_id);
    return {
        params,
        query: { step: a.node_id, item: `${a.target_kind}:${a.target_id}` },
    };
}

/** `mpa/page:41` -> the pair. Split at the LAST colon: a discriminator carries
 *  a namespace with a slash in it and never a colon, but the id is always the
 *  tail, so reading from the right needs no rule about the left. */
export function parseResultItem(
    raw: unknown,
): { kind: string; id: number } | null {
    if (typeof raw !== "string") return null;
    const cut = raw.lastIndexOf(":");
    if (cut <= 0) return null;
    const id = Number(raw.slice(cut + 1));
    if (!Number.isFinite(id) || id <= 0) return null;
    return { kind: raw.slice(0, cut), id };
}

/** The id Vue Flow gives an edge. One spelling, exported, because the path
 *  marks edges by id and the canvas draws them by id — two spellings would
 *  mark none. */
export function edgeKey(
    e: { from_node: string; from_port: string; to_node: string },
): string {
    return `${e.from_node}:${e.from_port}->${e.to_node}`;
}

/** What ONE NODE leaves behind: its kind's writes, minus what its parameters
 *  have switched off.
 *
 *  The mirror of `nodes.writes_of` on the engine side, and it exists for the
 *  same reason: `NodeTypeSpec.writes` is what a KIND can write and is what the
 *  palette shows, but a card describes an instance. One kind differs —
 *  `store.item` with its vector half off publishes text and makes no vector —
 *  and a badge promising a vector nobody will make is a card describing a step
 *  that never runs.
 *
 *  The gate guards the MODEL, so what falls away with it is what the model
 *  makes; nothing else on the node depends on it. */
export function writesOf(
    spec: GatedSpec,
    params: Record<string, unknown> = {},
): NodeWrite[] {
    const writes = spec?.writes ?? [];
    const gate = spec?.model_gate;
    if (!gate || effective(spec, params, gate)) return writes;
    return writes.filter(
        (w) => w.what !== "vectors" && w.what !== "visual_vectors");
}

interface GatedSpec {
    writes: NodeWrite[];
    model_gate?: string;
    params?: Record<string, { default?: unknown }>;
}

/**
 * What a parameter is worth on THIS node: the value it carries, and where it
 * carries none the default its kind declares.
 *
 * The engine reads its parameters this way (`nodes.effective_params`) and this
 * side did not, which was wrong exactly where it shows: a graph stores what
 * somebody set, so a node left at its defaults stores nothing. Every seeded
 * projection publishes a vector — `embed` defaults to true — and every one of
 * them drew a card that promised no vector and named no model, while the
 * engine embedded and spent one. A default is part of what a node IS, not a
 * fallback for a card with nothing to say.
 */
function effective(
    spec: { params?: Record<string, { default?: unknown }> } | undefined,
    params: Record<string, unknown>,
    name: string,
): unknown {
    return params[name] ?? spec?.params?.[name]?.default;
}

/** `writesOf` for the run canvas, which has no parameters to read.
 *
 *  It has what the node SPENDS instead — computed on the server by the same
 *  declaration (`nodes.spends_model`) — and for a gated kind that IS the
 *  gate's answer: no model named, no vector made. */
function runWrites(
    spec: GatedSpec,
    model: string | null,
): NodeWrite[] {
    if (!spec?.model_gate) return spec?.writes ?? [];
    return writesOf(spec, { [spec.model_gate]: model ?? "" });
}

/** The model this node will actually spend, null for one that spends none.
 *  Same reasoning as `writesOf`, for the other half of the declaration: the
 *  card must not name a model a step with its vector half off never calls. */
export function spentModel(
    spec: { model_param?: string | null; model_gate?: string;
            params?: Record<string, { default?: unknown }> } | undefined,
    params: Record<string, unknown> = {},
): string | null {
    const name = spec?.model_param;
    if (!name) return null;
    const gate = spec?.model_gate;
    if (gate && !effective(spec, params, gate)) return null;
    const value = effective(spec, params, name);
    return value ? String(value) : null;
}

/**
 * Text steps whose version the projection does NOT pick: deliberate endpoints.
 * Their stored version is reference and fallback material (OCR additionally
 * produces the searchable PDF variant) — the version of record comes from the
 * step feeding `store.item`. The cards mark them, because a branch that
 * simply ends otherwise reads as something forgotten.
 */
export function fallbackTextNodes(
    nodes: { node_id: string; kind: string }[],
    edges: { from_node: string; to_node: string; to_port?: string }[],
    byKind: Record<string, { writes: NodeWrite[]; inputs?: string[] }> = {},
): Set<string> {
    // EVERY projection, not the first one found. A graph that publishes a
    // report's pages and the crops on them has two, and asking only the first
    // marked the whole picture branch as a dead end — the describe step is
    // upstream of the crops' projection and of nothing else.
    const stores = nodes.filter((n) => n.kind === "store.item");
    if (!stores.length) return new Set();
    const upstream = new Set<string>();
    const stack = stores.map((n) => n.node_id);
    while (stack.length) {
        const current = stack.pop()!;
        // Up the TEXT port where the far end has one. What arrives on `items`
        // is the subject, not a reading of it, and a producer reachable only
        // that way is not in the precedence — which is the whole question
        // this function asks.
        //
        // Falls back to every inbound edge where nothing lands on that port,
        // which is the same fallback the engine makes (`work._through`): a
        // graph saved before the ports existed has all of its edges on `in`,
        // and answering "nothing is upstream" there would badge the whole
        // branch as a dead end.
        const declared = byKind[
            nodes.find((n) => n.node_id === current)?.kind ?? ""
        ]?.inputs ?? [];
        const inbound = edges.filter((e) => e.to_node === current);
        const onText = declared.length > 1 && declared.includes("text")
            ? inbound.filter((e) => (e.to_port || "in") === "text")
            : [];
        for (const e of onText.length ? onText : inbound) {
            if (upstream.has(e.from_node)) continue;
            upstream.add(e.from_node);
            stack.push(e.from_node);
        }
    }
    return new Set(
        nodes
            .filter((n) => storesTextVersion(byKind[n.kind])
                && !upstream.has(n.node_id))
            .map((n) => n.node_id),
    );
}

/** The runs-only figures a step card shows under its progress bar. */
export interface StepStats {
    ratePerMin: number | null;
    etaS: number | null;
    errors: number;
    retrying: number;
    state: NodeState;
}

export interface RunFlowNode {
    id: string;
    type: "step";
    position: { x: number; y: number };
    data: {
        kind: string;
        label: string | null;
        /** WHAT this step works on, resolved. `spec.input_type` is the
         *  DECLARATION and is a facet for half the catalogue. */
        itemType?: string;
        spec: {
            input_type: string;
            inputs: string[];
            writes: NodeWrite[];
            /** From the kind catalogue, like `writes`: together they say what
             *  this step MAKES, which is what its `out` port is named after. */
            group?: NodeTypeSpec["group"];
            output_type?: string;
        };
        ports: string[];
        model: string | null;
        progress: { total: number; done: number; pending: number } | undefined;
        edgeCounts: Record<string, number>;
        selected: boolean;
        running: boolean;
        stats: StepStats | undefined;
        sched: RunSched | null;
        slice: RunSlice | null;
        /** Work that cannot pass this step — the card signals it, the incoming
         *  connections pile up in front of it. */
        jam: NodeJam | null;
        /** Deliberate endpoint: a text version the projection does not pick. */
        fallback: boolean;
        /** This step has a stored result for the item open in the sidebar. */
        traced: boolean;
        /** …and it is the one whose output is being read. */
        focused: boolean;
        /** Empty because a step ABOVE it failed, naming that step. Distinct
         *  from waiting for upstream, which looks identical in the counters
         *  and calls for the opposite action. */
        blockedBy: string | null;
        /** Items this step decided by itself that nobody has looked at yet.
         *
         *  Not the step's `pending`: since 2026-08-28 a review step settles
         *  every item it is given, so its backlog is ordinary work and its
         *  QUEUE is what it left behind. The server counts it
         *  (`_reviews_pending_of`) because the queue is a predicate over
         *  stored rows and not something the canvas can derive. */
        reviewsPending: number;
    };
}

export function runFlowNodes(
    p: RunsPipeline, view: RunView = {},
    byKind: Record<string, {
        writes: NodeWrite[];
        model_gate?: string;
        group?: NodeTypeSpec["group"];
        output_type?: string;
    }> = {},
): RunFlowNode[] {
    const fallbacks = fallbackTextNodes(p.nodes, p.edges, byKind);
    return p.nodes.map((n) => ({
        id: n.node_id,
        type: "step",
        position: view.layout?.positions[n.node_id] ?? { x: n.pos_x, y: n.pos_y },
        data: {
            kind: n.kind,
            label: n.label,
            itemType: n.item_type,
            // `writes` comes from the KIND catalogue, not from the run
            // payload: what a step leaves behind is a property of its kind, and
            // the payload carries one row per node. Without it the run canvas
            // drew the same cards as the editor minus the badges that say which
            // three or four nodes the corpus actually reads from — the one
            // question a graph of forty is opened to answer.
            spec: { input_type: n.input_type, inputs: n.inputs ?? [],
                    writes: runWrites(byKind[n.kind], n.model),
                    group: byKind[n.kind]?.group,
                    output_type: byKind[n.kind]?.output_type },
            ports: n.ports,
            model: n.model,
            progress: n.trackable && !n.counting
                ? { total: n.total, done: n.done, pending: n.pending }
                : undefined,
            countError: n.trackable ? n.count_error ?? null : null,
            edgeCounts: p.edge_counts ?? {},
            selected: view.selected === n.node_id,
            running: isRunning(p, n),
            stats: n.trackable
                ? {
                      ratePerMin: n.rate_per_min,
                      etaS: n.eta_s,
                      errors: n.errors,
                      retrying: n.retrying ?? 0,
                      state: nodeState(n),
                  }
                : undefined,
            sched: n.sched ?? null,
            slice: sliceOf(p, n.node_id),
            jam: n.trackable ? jamOf(n, isRunning(p, n)) : null,
            fallback: fallbacks.has(n.node_id),
            traced: view.traced?.nodes.has(n.node_id) ?? false,
            focused: view.focus === n.node_id,
            blockedBy: n.blocked_by ?? null,
            reviewsPending: n.reviews_pending ?? 0,
        },
    }));
}

export interface RunFlowEdge {
    id: string;
    source: string;
    target: string;
    sourceHandle: string;
    /** The anchor an edge lands on, where the kind has more than one. Left
     *  out for `in`, which is what a card with a single input registers its
     *  one anchor as — vue-flow takes the first anchor when an edge names
     *  none, and drawing to a name no card carries would put the line into
     *  the top of the node instead. */
    targetHandle?: string;
    type: "routed";
    data: {
        waypoints: { x: number; y: number }[];
        locked: true;
        setWaypoints: (id: string, points: { x: number; y: number }[]) => void;
        flow: EdgeFlow | null;
    };
    markerEnd: "arrow";
    style: { stroke: string; strokeWidth: number };
}

export function runFlowEdges(
    p: RunsPipeline,
    view: RunView = {},
): RunFlowEdge[] {
    const byId = new Map(p.nodes.map((n) => [n.node_id, n]));
    const traced = view.traced?.edges ?? new Set<string>();
    return p.edges.map((e) => {
        // Same id shape as the editor's edgeId(), so nothing about the drawing
        // depends on which page built it.
        const id = `${e.from_node}:${e.from_port}->${e.to_node}`;
        return {
            id,
            source: e.from_node,
            target: e.to_node,
            sourceHandle: e.from_port,
            targetHandle: edgeAnchor(byId.get(e.to_node)?.inputs, e.to_port),
            type: "routed" as const,
            data: {
                waypoints: view.layout?.routes[id] ?? e.waypoints ?? [],
                locked: true as const,
                setWaypoints: () => {},
                flow: edgeFlow(p, e, byId),
            },
            markerEnd: "arrow" as const,
            // A connection the open result travelled is drawn in the colour
            // that marks the result everywhere on this page — the same hue as
            // the cards it joins, so the sub-graph reads as one thing.
            style: traced.has(id)
                ? { stroke: "var(--accent-amber)", strokeWidth: 2.5 }
                : {
                      stroke: e.from_port === "error"
                          ? "var(--destructive)" : "var(--pipeline-edge)",
                      strokeWidth: 2,
                  },
        };
    });
}

/**
 * The anchor a card registers for a kind with exactly ONE input.
 *
 * The card draws no label for it — one input needs none — but the anchor is
 * still CALLED what the graph calls it. Nameless, it answers to nothing: an
 * edge that names the port it lands on (`text` at a projection) finds no such
 * handle, and vue-flow then draws it to the node's default target position,
 * which is the middle of the card's TOP edge. A line pointing at no anchor at
 * all, and invisible for as long as the anchor happens to sit where that
 * fallback lands.
 */
export function soleInput(inputs: readonly string[] | undefined): string | null {
    return inputs?.length === 1 ? inputs[0] : null;
}

/**
 * The anchor an EDGE names, which is the other half of the same agreement.
 *
 * Nothing, where the kind has one input: vue-flow takes the card's first
 * anchor when an edge names none, so the two cannot disagree however either
 * side is renamed. `in` means nothing too — it is what a graph written before
 * a kind had named ports says, and every such kind has exactly one anchor to
 * mean.
 */
export function edgeAnchor(
    inputs: readonly string[] | undefined,
    toPort: string | undefined,
): string | undefined {
    if ((inputs?.length ?? 0) <= 1) return undefined;
    return toPort && toPort !== "in" ? toPort : undefined;
}
