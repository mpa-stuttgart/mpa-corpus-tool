import { describe, expect, it } from "vitest";
import {
    canResume,
    currentRun,
    durationParts,
    edgeAnchor,
    etaParts,
    fallbackTextNodes,
    flowOf,
    itemHangs,
    openFileHref,
    jamOf,
    historicRuns,
    soleInput,
    sliceOf,
    slotLanes,
    zoomSteps,
    doneText,
    nodeState,
    pct,
    runningRuns,
    fileHref,
    runFlowEdges,
    runFlowNodes,
    spentModel,
    withLastCounts,
    writesOf,
    type RunGraph,
    type RunNode,
    type RunSlice,
    type RunSlot,
    type PipelineRun,
    type RunsPipeline,
} from "./runs";

// The helpers the runs page reads its numbers through. German test strings and
// expected German locale output are intentional (see project language rules).

describe("pct", () => {
    it("clamps and survives an empty scope", () => {
        expect(pct(0, 0)).toBe(0);
        expect(pct(5, 10)).toBe(50);
        expect(pct(20, 10)).toBe(100);
    });
});

describe("fallbackTextNodes", () => {
    const nodes = [
        { node_id: "source", kind: "source.documents" },
        { node_id: "native", kind: "layout.native" },
        { node_id: "paddle", kind: "layout.paddle" },
        // A CONTRIBUTED reader, which is the case the catalogue lookup exists
        // for: it could never have been in a list of kinds written here.
        { node_id: "transcribe", kind: "pdf:transcribe" },
        { node_id: "project", kind: "store.item" },
    ];
    const edges = [
        { from_node: "source", to_node: "native" },
        { from_node: "source", to_node: "paddle" },
        { from_node: "source", to_node: "transcribe" },
        { from_node: "transcribe", to_node: "project" },
    ];

    it("marks the text versions the projection does not pick", () => {
        // Which kinds store a text version comes from the CATALOGUE now, not
        // from a list in the module: the same question the engine answers from
        // each node's own declaration, asked once instead of three times.
        const byKind = {
            "pdf:transcribe": { writes: [{ what: "text", tier: "derived" as const }] },
            "layout.native": { writes: [{ what: "text", tier: "derived" as const }] },
            "layout.paddle": { writes: [{ what: "text", tier: "derived" as const }] },
            "store.item": { writes: [{ what: "text", tier: "projection" as const }] },
        };
        const marked = fallbackTextNodes(nodes, edges, byKind);
        expect(marked).toEqual(new Set(["native", "paddle"]));
    });

    it("stays silent without a projection to compare against", () => {
        const without = nodes.filter((n) => n.kind !== "store.item");
        expect(fallbackTextNodes(without, edges).size).toBe(0);
    });

    it("asks every projection, not the first one it finds", () => {
        // A graph that publishes a report's pages AND the crops on them has
        // two. Asking only the first marked the whole picture branch as a
        // dead end: the describe step is upstream of the crops' projection
        // and of nothing else.
        const twoBranches = [
            ...nodes,
            { node_id: "detect", kind: "pdf:figures" },
            { node_id: "describe", kind: "vision.describe" },
            { node_id: "pictures", kind: "store.item" },
        ];
        const wired = [
            ...edges,
            { from_node: "source", to_node: "detect" },
            { from_node: "detect", to_node: "describe" },
            { from_node: "describe", to_node: "pictures", to_port: "text" },
            { from_node: "detect", to_node: "pictures", to_port: "items" },
        ];
        const byKind = {
            "pdf:transcribe": { writes: [{ what: "text", tier: "derived" as const }] },
            "layout.native": { writes: [{ what: "text", tier: "derived" as const }] },
            "layout.paddle": { writes: [{ what: "text", tier: "derived" as const }] },
            "vision.describe": { writes: [{ what: "text", tier: "derived" as const }] },
            "store.item": {
                writes: [{ what: "text", tier: "projection" as const }],
                inputs: ["text", "items"],
            },
        };
        expect(fallbackTextNodes(twoBranches, wired, byKind))
            .toEqual(new Set(["native", "paddle"]));
    });

    it("walks a projection's text port and not the one carrying its items", () => {
        // A reader wired only into `items` is not a candidate reading — it is
        // what the readings are ABOUT. Counting it as upstream would silence
        // the badge on a step nothing publishes.
        const wired = [
            { from_node: "source", to_node: "transcribe" },
            { from_node: "transcribe", to_node: "project", to_port: "items" },
            { from_node: "source", to_node: "project", to_port: "text" },
        ];
        const byKind = {
            "pdf:transcribe": { writes: [{ what: "text", tier: "derived" as const }] },
            "store.item": {
                writes: [{ what: "text", tier: "projection" as const }],
                inputs: ["text", "items"],
            },
        };
        const marked = fallbackTextNodes(
            nodes.filter((n) => !["native", "paddle"].includes(n.node_id)),
            wired, byKind);
        expect(marked).toEqual(new Set(["transcribe"]));
    });
});

describe("doneText", () => {
    const t = (key: string, values?: Record<string, unknown>) =>
        values ? `${key}:${values.n}` : key;
    it("says complete only when nothing failed for good", () => {
        expect(doneText(t, 0)).toBe("runs.node.done");
        expect(doneText(t, undefined)).toBe("runs.node.done");
        expect(doneText(t, 278)).toBe("runs.node.doneWithErrors:278");
    });
});

describe("nodeState", () => {
    it("shows an untouched step as waiting, not as hidden", () => {
        expect(nodeState({ total: 0, done: 0 })).toBe("waiting");
        expect(nodeState({ total: 10, done: 3 })).toBe("running");
        expect(nodeState({ total: 10, done: 10 })).toBe("done");
    });
});

describe("etaParts", () => {
    it("picks the unit a person reads at a glance", () => {
        expect(etaParts(40)).toEqual({ unit: "s", value: "40" });
        expect(etaParts(300)).toEqual({ unit: "min", value: "5" });
        expect(etaParts(11520)).toEqual({ unit: "h", value: "3,2" });
    });

    it("uses the locale for the decimal", () => {
        expect(etaParts(11520, "en-US")).toEqual({ unit: "h", value: "3.2" });
    });

    it("says nothing rather than something wrong", () => {
        expect(etaParts(null)).toBeNull();
        expect(etaParts(0)).toBeNull();
        expect(etaParts(-5)).toBeNull();
    });
});

describe("durationParts", () => {
    it("reads two ISO stamps", () => {
        expect(
            durationParts("2026-08-14T17:00:00Z", "2026-08-14T17:12:00Z"),
        ).toEqual({ unit: "min", value: "12" });
    });

    it("refuses a broken interval", () => {
        expect(durationParts("kaputt", "2026-08-14T17:12:00Z")).toBeNull();
        expect(
            durationParts("2026-08-14T18:00:00Z", "2026-08-14T17:00:00Z"),
        ).toBeNull();
    });
});

describe("run selection", () => {
    const p = {
        id: 1,
        name: "Advanced",
        active: false,
        paused: false,
        nodes: [],
        current_run_id: 9,
        runs: [
            { id: 9, number: 3, status: "running", current: true, started_at: "", finished_at: null, summary: null },
            { id: 7, number: 2, status: "running", current: false, started_at: "", finished_at: null, summary: null },
            { id: 5, number: 1, status: "stopped", current: false, started_at: "", finished_at: "", summary: null },
        ],
    } as unknown as RunsPipeline;

    it("splits the draft's version from the rest", () => {
        expect(currentRun(p)?.number).toBe(3);
        // Older versions, whatever they are doing: one of them is still
        // computing, which is a thing a run may do now that an edit does not
        // close it.
        expect(historicRuns(p).map((r) => r.number)).toEqual([2, 1]);
        expect(runningRuns(p).map((r) => r.number)).toEqual([3, 2]);
    });

    const run = (over: Partial<PipelineRun>): PipelineRun => ({
        id: 1, number: 1, status: "done", started_at: "", finished_at: "",
        summary: null, selectable: true, graph_key: "k",
        current: false, owed: null, ...over,
    });

    it("offers resume only where resuming would do something", () => {
        // A closed version with work left is what the button is for.
        expect(canResume(run({ status: "done", owed: 34 }))).toBe(true);
        expect(canResume(run({ status: "stopped", owed: 34 }))).toBe(true);
        // One that owes nothing would reopen, be counted and close again — the
        // whole effect of pressing it would be a new finish timestamp.
        expect(canResume(run({ status: "done", owed: 0 }))).toBe(false);
        expect(canResume(run({ status: "stopped", owed: 0 }))).toBe(false);
        // A run that is computing is stopped, not resumed.
        expect(canResume(run({ status: "running", owed: 12 }))).toBe(false);
        // Unanswered: offer it. A missing button is the worse mistake.
        expect(canResume(run({ status: "done", owed: null }))).toBe(true);
    });

    it("says nothing is current once the draft has been edited", () => {
        const edited = { ...p, current_run_id: null,
                         runs: p.runs.map((r) => ({ ...r, current: false })) };
        expect(currentRun(edited)).toBeNull();
        expect(historicRuns(edited)).toHaveLength(3);
    });
});

describe("flowOf", () => {
    it("makes a packet out of the batch, not a stream out of the rate", () => {
        // 32 per slice at 30/min: one packet of four every ~64 s, clamped to 9.
        expect(flowOf(30, true, 32)).toMatchObject({ dots: 4, dur: 9, gap: 0.28, hot: true });
        // The same batch drained quickly is the same packet, arriving faster.
        expect(flowOf(600, false, 32)).toMatchObject({ dots: 4, dur: 3, gap: 0.18 });
        // A small batch is a small packet, never fewer than two dots.
        expect(flowOf(600, false, 4)).toMatchObject({ dots: 2, dur: 2, gap: 0.12 });
        // A packet on its own is never a jam.
        expect(flowOf(600, false, 4)).toMatchObject({ stuck: 0, blocked: false });
    });

    it("falls back to rate buckets where no batch is known", () => {
        expect(flowOf(2, false)).toMatchObject({ dots: 1, dur: 5, gap: 0.28, hot: false });
        expect(flowOf(40, false)).toMatchObject({ dots: 2, dur: 4 });
        expect(flowOf(300, false)).toMatchObject({ dots: 3, dur: 2.5 });
        expect(flowOf(4000, true)).toMatchObject({ dots: 4, dur: 1.5 });
    });

    it("keeps one slow dot on a step that works before its rate is measurable", () => {
        expect(flowOf(null, true)).toMatchObject({ dots: 1, dur: 6 });
    });

    it("says nothing where nothing moves", () => {
        expect(flowOf(null, false)).toBeNull();
        expect(flowOf(0, false)).toBeNull();
    });
});

describe("itemHangs", () => {
    it("holds its tongue while the step is inside its own pace", () => {
        // 30/min = two seconds an item; ten seconds is nothing, and even a
        // minute stays inside the grace period.
        expect(itemHangs(10, 30)).toBe(false);
        expect(itemHangs(90, 30)).toBe(false);
    });

    it("calls it stuck when one item runs far past that pace", () => {
        expect(itemHangs(200, 30)).toBe(true);
    });

    it("measures against the step's own pace, not a fixed number", () => {
        // A slow step: 0,2/min = five minutes an item. Three minutes on one
        // item is business as usual there, twenty-five minutes is not.
        expect(itemHangs(180, 0.2)).toBe(false);
        expect(itemHangs(1500, 0.2)).toBe(true);
    });

    it("falls back to the grace period where there is no pace yet", () => {
        expect(itemHangs(60, null)).toBe(false);
        expect(itemHangs(300, null)).toBe(true);
    });
});

describe("fileHref", () => {
    it("points at the file, and composes no page anchor", () => {
        // `#page=` was a PDF convention, and composing it here meant this
        // surface knew that a part of a file is a page — from a number the
        // host had read out of somebody else's locator. What a place is
        // CALLED travels rendered by its own type (`place`) since
        // 2026-08-25; where a viewer lands is the viewer's business.
        expect(fileHref(42)).toBe("/api/content/42?rendition=searchable");
    });

    it("has no link for an item whose file is not known", () => {
        // A link to nowhere is worse than none: it looks like the item can be
        // opened and answers 404.
        expect(fileHref(null)).toBeNull();
        expect(fileHref(undefined)).toBeNull();
    });
});

describe("jamOf", () => {
    const node = (over: Partial<RunNode> = {}): RunNode => ({
        node_id: "review", label: "Prüfung", kind: "llm.review", pos_x: 0,
        pos_y: 0, input_type: "mpa/figure", inputs: ["in"], ports: ["out"], model: "m",
        trackable: true, total: 100, done: 60, pending: 40, errors: 0,
        retrying: 0, rate_per_min: 5, eta_s: 60,
        sched: {
            pending: 40, model: "m", warm: true, batch: 32, min_batch: 8,
            priority: 1, max_attempts: 3, score: 160, rank: 2, reason: null,
        },
        ...over,
    });

    it("says nothing about a step that is merely waiting its turn", () => {
        // Rank 2 is the normal state of most steps: not a jam.
        expect(jamOf(node())).toBeNull();
    });

    it("counts what tried and could not pass", () => {
        expect(jamOf(node({ errors: 12, retrying: 2 }))).toMatchObject({
            count: 14, severe: true, blocked: false, waiting: 0,
        });
        expect(jamOf(node({ retrying: 3 }))).toMatchObject({
            count: 3, severe: false, blocked: false,
        });
    });

    it("keeps a standing queue apart from broken work", () => {
        const cold = node({
            sched: { ...node().sched!, reason: "cold_below_min_batch" },
        });
        expect(jamOf(cold)).toMatchObject({
            count: 0, waiting: 40, blocked: true, severe: false,
            reason: "cold_below_min_batch",
        });
    });

    it("does not call the running step blocked, whatever the last ranking said", () => {
        const paused = node({ sched: { ...node().sched!, reason: "paused" } });
        expect(jamOf(paused, true)).toBeNull();
    });
});

describe("slotLanes", () => {
    const slot = (nodeId: string, agoS: number, durS: number): RunSlot => ({
        pipeline_id: 2, node_id: nodeId, label: nodeId, kind: "vision.describe",
        model: null, warm: true, items: 32, done: 32, error: false,
        started_ago_s: agoS, dur_s: durS, slices: 1,
    });

    it("lays the slices out over the window, in the order the graph runs them", () => {
        const lanes = slotLanes(
            [slot("describe", 1800, 60), slot("structure", 3000, 120), slot("describe", 600, 60)],
            [],
            3600,
            ["structure", "describe"],
        );
        expect(lanes.map((l) => l.nodeId)).toEqual(["structure", "describe"]);
        // 1800 s ago in an hour-long window: the middle.
        expect(lanes[1].bars[0].left).toBeCloseTo(50, 5);
        expect(lanes[1].bars[0].width).toBeCloseTo((60 / 3600) * 100, 5);
        expect(lanes[1].bars.length).toBe(2);
    });

    const inFlight = (seq: number, nodeId: string, agoS: number): RunSlice => ({
        seq, pipeline_id: 2, node_id: nodeId, label: nodeId,
        kind: "vision.describe", model: null, warm: true, size: 32,
        batch: 32, done: 17, max_attempts: 3, started_ago_s: agoS,
        item: null,
    });

    it("carries the slice in flight as the bar that reaches now", () => {
        const lanes = slotLanes([], [inFlight(3, "describe", 90)], 3600);
        const bar = lanes[0].bars[0];
        expect(bar.running).toBe(true);
        expect(bar.left + bar.width).toBeCloseTo(100, 5);
        expect(bar.done).toBe(17);
    });

    it("draws every slice in flight, one per step, side by side", () => {
        const lanes = slotLanes(
            [slot("gate", 120, 2)],
            [inFlight(3, "describe", 600), inFlight(4, "gate", 10)],
            3600,
            ["gate", "describe"],
        );
        expect(lanes.map((l) => l.nodeId)).toEqual(["gate", "describe"]);
        expect(lanes[1].bars[0].running).toBe(true);
        expect(lanes[1].bars[0].left).toBeCloseTo((3000 / 3600) * 100, 5);
        expect(lanes[0].bars.map((b) => b.running)).toEqual([false, true]);
    });

    it("keeps a two-second slice visible instead of rounding it away", () => {
        const lanes = slotLanes([slot("gate", 120, 2)], [], 3600);
        expect(lanes[0].bars[0].width).toBeGreaterThanOrEqual(0.35);
    });

    it("clips a slice that started before the window", () => {
        const lanes = slotLanes([slot("gate", 4000, 600)], [], 3600);
        expect(lanes[0].bars[0].left).toBe(0);
    });
});

describe("zoomSteps", () => {
    const HOUR = 3600;
    const SERVED = 12 * HOUR;

    it("offers the close steps on a run that just started", () => {
        expect(zoomSteps(0, SERVED)).toEqual([900, 1800, HOUR]);
    });

    it("adds a step only once a bar reaches past the one below it", () => {
        // Two hours of history: three is worth offering, six is not — it could
        // only add empty space to the left of the same bars.
        expect(zoomSteps(2 * HOUR, SERVED)).toEqual([900, 1800, HOUR, 3 * HOUR]);
        expect(zoomSteps(4 * HOUR, SERVED))
            .toEqual([900, 1800, HOUR, 3 * HOUR, 6 * HOUR]);
        expect(zoomSteps(7 * HOUR, SERVED))
            .toEqual([900, 1800, HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR]);
    });

    it("never offers more than the server sent", () => {
        // The hour the view used to answer with. A step past it cannot show a
        // bar that was never in the payload, so it must not be offered — this
        // is the shape the bug had: a twelve-hour axis over one hour of bars.
        expect(zoomSteps(11 * HOUR, HOUR)).toEqual([900, 1800, HOUR]);
    });
});

/* A two-step run payload for the graph mapping: a source feeding a describe
 * step that is in the middle of its work, with an error edge back. */
const GRAPH_SOURCE: RunNode = {
    node_id: "source",
    label: null,
    kind: "source.documents",
    pos_x: 0,
    pos_y: 40,
    input_type: "mpa/file",
    inputs: [],
    ports: ["out"],
    model: null,
    trackable: false,
    total: 0,
    done: 0,
    pending: 0,
    errors: 0,
    retrying: 0,
    rate_per_min: null,
    eta_s: null,
    sched: null,
};
const GRAPH_DESCRIBE: RunNode = {
    node_id: "describe",
    label: "Beschreiben",
    kind: "vision.describe",
    pos_x: 220,
    pos_y: 40,
    input_type: "mpa/figure",
    inputs: ["in"],
    ports: ["out", "error"],
    model: "qwen3.6:35b-a3b",
    trackable: true,
    total: 13131,
    done: 9042,
    pending: 4089,
    errors: 12,
    retrying: 2,
    rate_per_min: 41.3,
    eta_s: 5940,
    sched: {
        pending: 4089,
        model: "qwen3.6:35b-a3b",
        warm: true,
        batch: 32,
        min_batch: 8,
        priority: 1,
        max_attempts: 3,
        score: 32712,
        rank: 1,
        reason: null,
    },
};
const GRAPH_PIPELINE: RunsPipeline = {
    id: 2,
    name: "Advanced",
    active: true,
    paused: false,
    run_id: 4,
    draft_key: "abc",
    current_run_id: 4,
    nodes: [GRAPH_SOURCE, GRAPH_DESCRIBE],
    edges: [
        { from_node: "source", from_port: "out", to_node: "describe", to_port: "in", waypoints: [] },
        {
            from_node: "describe",
            from_port: "error",
            to_node: "source",
            to_port: "in",
            waypoints: [{ x: 260, y: 120 }],
        },
    ],
    edge_counts: { "describe:error": 12 },
    // The machine is in `describe`.
    slices: [{
        seq: 1, pipeline_id: 2, node_id: "describe", label: "Beschreiben",
        kind: "vision.describe", model: null, warm: true, size: 32,
        batch: 32, done: 0, max_attempts: 3, started_ago_s: 5, item: null,
    }],
    // The version on the canvas, and it is computing: what a line carries
    // is only ever true of a run somebody is actually running.
    runs: [{
        id: 4, number: 1, status: "running", current: true,
        started_at: "2026-08-27T09:00:00Z", finished_at: null,
        summary: null, selectable: true,
        graph_key: "abc", owed: null,
    }],
};

describe("graph mapping", () => {
    const source = GRAPH_SOURCE;
    const describeNode = GRAPH_DESCRIBE;
    const pipeline = GRAPH_PIPELINE;

    it("draws every node — pass-through ones without figures", () => {
        const nodes = runFlowNodes(pipeline);
        expect(nodes.map((n) => n.id)).toEqual(["source", "describe"]);
        expect(nodes[0].type).toBe("step");
        expect(nodes[0].position).toEqual({ x: 0, y: 40 });
        expect(nodes[0].data.progress).toBeUndefined();
        expect(nodes[0].data.stats).toBeUndefined();
        expect(nodes[0].data.spec).toEqual({ input_type: "mpa/file", inputs: [], writes: [] });
    });

    it("carries the operating figures of a trackable node", () => {
        const step = runFlowNodes(pipeline)[1];
        expect(step.data.spec).toEqual({ input_type: "mpa/figure", inputs: ["in"], writes: [] });
        expect(step.data.model).toBe("qwen3.6:35b-a3b");
        expect(step.data.progress).toEqual({ total: 13131, done: 9042, pending: 4089 });
        expect(step.data.stats).toEqual({
            ratePerMin: 41.3,
            etaS: 5940,
            errors: 12,
            retrying: 2,
            state: "running",
        });
        expect(step.data.edgeCounts).toEqual({ "describe:error": 12 });
    });

    it("dots every step with a slice in flight", () => {
        const one = runFlowNodes(pipeline);
        expect(one.map((n) => n.data.running)).toEqual([false, true]);
        expect(one[1].data.slice?.node_id).toBe("describe");
        const idle = runFlowNodes({ ...pipeline, slices: [] });
        expect(idle.every((n) => !n.data.running)).toBe(true);
    });

    it("draws the viewer's own arrangement over the one the payload carries", () => {
        const view = {
            layout: {
                positions: { describe: { x: 900, y: 20 } },
                routes: { "source:out->describe": [{ x: 500, y: 60 }] },
            },
            selected: "describe",
        };
        const nodes = runFlowNodes(pipeline, view);
        // Only the moved node moves; the rest keeps the server drawing.
        expect(nodes[0].position).toEqual({ x: 0, y: 40 });
        expect(nodes[1].position).toEqual({ x: 900, y: 20 });
        expect(nodes.map((n) => n.data.selected)).toEqual([false, true]);
        const edges = runFlowEdges(pipeline, view);
        expect(edges[0].data.waypoints).toEqual([{ x: 500, y: 60 }]);
        // An edge the local layout says nothing about keeps its own route.
        expect(edges[1].data.waypoints).toEqual([{ x: 260, y: 120 }]);
    });

    it("takes packet and cadence from the step at the end of the line", () => {
        const edges = runFlowEdges(pipeline);
        // source -> describe: describe takes 32 at a time and does 41.3/min,
        // so a packet of four crosses about once per slice (clamped to 9 s) —
        // and the fourteen items it cannot pass wait in front of it.
        expect(edges[0].data.flow).toMatchObject({
            dots: 4, dur: 9, gap: 0.28, hot: true,
            stuck: 2, stuckCount: 14, blocked: false, severe: true,
        });
        // describe -> source: a pass-through target has neither counter nor
        // batch of its own, so the producer's rate carries the animation — and
        // nothing piles up at a step that never holds anything.
        expect(edges[1].data.flow).toMatchObject({
            dots: 2, dur: 4, gap: 0.24, hot: true, stuck: 0, blocked: false,
        });
    });

    it("keeps the pile visible on a paused pipeline, but nothing moves", () => {
        const paused = runFlowEdges({ ...pipeline, paused: true });
        // Into the step that holds work: the queue stands, the packet does not.
        expect(paused[0].data.flow).toMatchObject({
            dots: 0, stuck: 2, stuckCount: 14, blocked: true,
        });
        // Out of it: nothing to show at all.
        expect(paused[1].data.flow).toBeNull();
    });

    it("stops the packet when the work is over, however fresh the rate is", () => {
        // The bug this rule is for: a step that has just finished keeps a rate
        // for the ten minutes the measurement window is long, and the line went
        // on running grey dots over work that was done.
        const finished: RunsPipeline = {
            ...pipeline,
            slices: [],
            nodes: [source, {
                ...describeNode, done: 13131, pending: 0, errors: 0,
                retrying: 0, rate_per_min: 41.3,
                sched: { ...describeNode.sched!, pending: 0, reason: "idle",
                         rank: null, score: null },
            }],
        };
        expect(runFlowEdges(finished).every((e) => e.data.flow === null))
            .toBe(true);
    });

    it("carries a packet ahead of the consumer's own scope", () => {
        // Nothing waits at the step yet because nothing has reached it — but
        // its producer owes items, so they are on their way.
        const ahead: RunsPipeline = {
            ...pipeline,
            slices: [],
            nodes: [
                { ...source, trackable: true, total: 9, done: 2, pending: 7 },
                { ...describeNode, total: 0, done: 0, pending: 0, errors: 0,
                  retrying: 0 },
            ],
        };
        expect(runFlowEdges(ahead)[0].data.flow)
            .toMatchObject({ hot: false, blocked: false });
    });

    it("moves nothing on a version nobody is computing", () => {
        // Same numbers, a closed run: its cards report what that version did,
        // not a machine still at work.
        const closed: RunsPipeline = {
            ...pipeline,
            slices: [],
            runs: [{ ...pipeline.runs[0], status: "done",
                     finished_at: "2026-08-27T10:00:00Z", owed: 0 }],
        };
        const [into, back] = runFlowEdges(closed);
        // The pile in front of the step stays: those items really are stuck
        // there, and a closed run is exactly when that is worth seeing.
        expect(into.data.flow).toMatchObject({ dots: 0, stuck: 2, stuckCount: 14 });
        expect(back.data.flow).toBeNull();
    });

    it("leaves a clean, cold connection alone", () => {
        const cold: RunsPipeline = {
            ...pipeline,
            slices: [],
            nodes: [source, { ...describeNode, rate_per_min: null, errors: 0,
                              retrying: 0 }],
        };
        expect(runFlowEdges(cold).every((e) => e.data.flow === null)).toBe(true);
    });

    it("holds the packet in front of a step that cannot run", () => {
        const blocked: RunsPipeline = {
            ...pipeline,
            slices: [],
            nodes: [source, {
                ...describeNode, errors: 0, retrying: 0, rate_per_min: 12,
                sched: { ...describeNode.sched!, reason: "cold_below_min_batch",
                         warm: false, rank: null, score: null },
            }],
        };
        const [into] = runFlowEdges(blocked);
        expect(into.data.flow).toMatchObject({
            blocked: true, severe: false, stuck: 2, stuckCount: 4089,
        });
        // Capped: a held packet is a couple of dots running up, not a swarm.
        expect(into.data.flow!.dots).toBeLessThanOrEqual(2);
    });

    it("maps edges with the editor's ids and colours", () => {
        const edges = runFlowEdges(pipeline);
        expect(edges.map((e) => e.id)).toEqual([
            "source:out->describe",
            "describe:error->source",
        ]);
        // No labels on either canvas: the outcome an edge leaves by is printed
        // on the card, at the anchor the line starts from.
        expect(edges.every((e) => !("label" in e))).toBe(true);
        expect(edges[0].style.stroke).toBe("var(--pipeline-edge)");
        expect(edges[1].style.stroke).toBe("var(--destructive)");
        expect(edges[1].data.waypoints).toEqual([{ x: 260, y: 120 }]);
        expect(edges.every((e) => e.data.locked)).toBe(true);
    });
});

describe("what a node writes and spends", () => {
    // `store.item`: the one kind whose vector half can be switched off, and
    // therefore the one card that has to describe the NODE rather than the
    // kind. Its gate defaults to on, and a graph stores what somebody SET —
    // so the seeded projections carry no `embed` at all.
    const projection = {
        writes: [
            { what: "text", tier: "projection" },
            { what: "vectors", tier: "live" },
        ],
        model_gate: "embed",
        model_param: "model",
        params: { embed: { default: true }, model: { default: "qwen3-embedding:4b" } },
    } as never;

    it("keeps the vector a node left at its defaults will make", () => {
        // The badge and the model chip were both missing on every seeded
        // projection, while the engine embedded and spent the model: it reads
        // the same parameters through `effective_params`, and this side read
        // the raw row.
        expect(writesOf(projection, { model: "qwen3-embedding:4b" })
            .map((w) => w.what)).toEqual(["text", "vectors"]);
        expect(spentModel(projection, { model: "qwen3-embedding:4b" }))
            .toBe("qwen3-embedding:4b");
    });

    it("drops it where the gate is switched off by hand", () => {
        expect(writesOf(projection, { embed: false }).map((w) => w.what))
            .toEqual(["text"]);
        expect(spentModel(projection, { embed: false })).toBeNull();
    });

    it("takes the run view's answer over the kind's default", () => {
        // The runs canvas has no parameters: the server tells it what the step
        // SPENDS (`nodes.spends_model`, which asks the same question), and an
        // empty answer there means the vector half is off, not unset.
        const node = { node_id: "p", kind: "store.item", label: null, input_type: "*item",
                       inputs: ["text", "items"], ports: ["out"], model: null,
                       trackable: false, total: 0, done: 0, pending: 0, errors: 0,
                       rate_per_min: 0, eta_s: 0, pos_x: 0, pos_y: 0 } as never;
        const laid = runFlowNodes(
            { id: 1, nodes: [node], edges: [], slices: [] } as never,
            {}, { "store.item": projection });
        expect(laid[0].data.spec.writes.map((w) => w.what)).toEqual(["text"]);
    });
});

/**
 * A card and an edge have to name the same anchor, and there is exactly one
 * rule for it.
 *
 * The one that got away: a projection's inputs went from two to one, so its
 * card stopped drawing the labelled band and fell back to a single nameless
 * anchor — while the stored edge still said it landed on `text`. vue-flow
 * resolves an edge's handle by id against what the card registered, finds
 * nothing, and falls back to the node's default target position: the middle of
 * the card's TOP edge. The line pointed at no anchor at all, and it was
 * invisible until the anchor moved away from where that fallback lands.
 */
describe("the anchor a card registers and the one an edge names", () => {
    it("agree for a kind with one input, whatever the edge calls it", () => {
        expect(soleInput(["text"])).toBe("text");
        // Nothing to name: the card has one anchor and an edge that names
        // none gets it. Neither side can drift from the other.
        expect(edgeAnchor(["text"], "text")).toBeUndefined();
        expect(edgeAnchor(["text"], "in")).toBeUndefined();
        expect(edgeAnchor(["in"], "in")).toBeUndefined();
    });

    it("names the port where the kind really has a choice", () => {
        expect(soleInput(["in", "text"])).toBeNull();
        expect(edgeAnchor(["in", "text"], "text")).toBe("text");
        // The old spelling of a graph drawn before the kind had named ports.
        // It means the first anchor, which is what no name means.
        expect(edgeAnchor(["in", "text"], "in")).toBeUndefined();
        expect(edgeAnchor(["in", "text"], "")).toBeUndefined();
    });

    it("has nothing to say about a kind that takes no input", () => {
        expect(soleInput([])).toBeNull();
        expect(soleInput(undefined)).toBeNull();
        expect(edgeAnchor([], "in")).toBeUndefined();
    });
});

describe("withLastCounts", () => {
    // The server's counter answers a node it has not reached yet with `null`
    // numbers and `counting`; the page keeps what it last had for that node.
    const node = (over: Partial<RunNode> = {}): RunNode => ({
        node_id: "embed", label: null, kind: "store.item", pos_x: 0, pos_y: 0,
        input_type: "mpa/page", inputs: ["text"], ports: ["out"], model: null,
        trackable: true, total: 10, done: 4, pending: 6, errors: 0, retrying: 0,
        rate_per_min: null, eta_s: null, sched: null,
        ...over,
    });
    const graph = (nodes: RunNode[], runId: number | null = 7): RunGraph => ({
        run_id: runId, nodes, edges: [], edge_counts: {}, slices: [],
    });
    const counting = node({ counting: true, total: null, done: null,
                            pending: null } as unknown as Partial<RunNode>);

    it("keeps the last numbers of the same run, and then draws them", () => {
        const out = withLastCounts(graph([counting]), graph([node()]));
        expect(out.nodes[0]).toMatchObject({ total: 10, done: 4, pending: 6,
                                             counting: false });
    });

    it("is zero and still counting the first time", () => {
        const out = withLastCounts(graph([counting]), null);
        expect(out.nodes[0]).toMatchObject({ total: 0, done: 0, pending: 0,
                                             counting: true });
    });

    it("does not carry numbers across to another run", () => {
        const out = withLastCounts(graph([counting], 8), graph([node()], 7));
        expect(out.nodes[0]).toMatchObject({ total: 0, counting: true });
    });

    it("leaves a counted node alone", () => {
        const fresh = node({ total: 12, done: 12, pending: 0 });
        expect(withLastCounts(graph([fresh]), graph([node()])).nodes[0]).toBe(fresh);
    });

    it("draws no bar for a node still counting", () => {
        const p = { ...graph([withLastCounts(graph([counting]), null).nodes[0]]),
                    id: 1, name: "P", active: true, paused: false, runs: [],
                    current_run_id: null, draft_key: "", slices: [],
                  } as unknown as RunsPipeline;
        const [card] = runFlowNodes(p, {});
        expect(card.data.progress).toBeUndefined();
    });
});

describe("openFileHref", () => {
    // A file a run names opens where the host opens files — its project, in
    // the viewer its type has — and the raw content door only where the host
    // has no such address or the file no project (a chat upload).
    const host = {
        fileLink: (f: { file_id: number; project_id: number }) =>
            `/projects?project=${f.project_id}&file=${f.file_id}`,
    }

    it("asks the host for the file in its project", () => {
        expect(openFileHref(host, 7, 3)).toBe("/projects?project=3&file=7")
    })

    it("falls back to the content door without a project or a host address", () => {
        expect(openFileHref(host, 7, null)).toBe("/api/content/7?rendition=searchable")
        expect(openFileHref({}, 7, 3)).toBe("/api/content/7?rendition=searchable")
    })

    it("is nothing where no file is named", () => {
        expect(openFileHref(host, null, 3)).toBeNull()
    })
})

describe("sliceOf", () => {
    const slice = (seq: number, nodeId: string, size: number, done: number,
                   ago: number): RunSlice => ({
        seq, pipeline_id: 1, node_id: nodeId, label: nodeId, kind: "pdf:x",
        model: null, warm: true, size, batch: size, done, max_attempts: 3,
        started_ago_s: ago, item: null,
    });

    it("folds the slices of a step that runs several at once", () => {
        const p = { slices: [slice(1, "a", 8, 2, 30), slice(2, "b", 4, 0, 5),
                             slice(3, "a", 8, 5, 10)] } as unknown as RunGraph;
        const a = sliceOf(p, "a")!;
        expect(a.count).toBe(2);
        expect(a.size).toBe(16);
        expect(a.done).toBe(7);
        expect(a.started_ago_s).toBe(30);
        expect(sliceOf(p, "b")!.count).toBeUndefined();
        expect(sliceOf(p, "c")).toBeNull();
    });
});
