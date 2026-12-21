/**
 * The runs payload: a pipeline with its run history, per-step progress and
 * the scheduler's view of each step, plus the small helpers that read it.
 * Re-exported by `./runs`, which is where callers import it from.
 */
/**
 * The step's place in the scheduler's ranking — the batching, as the worker
 * itself sees it.
 *
 * `reason === null` means runnable: `rank` 1 is the step that gets the next
 * slot. Every other value is a machine-readable reason the step is out of the
 * running, translated in the UI ("cold_below_min_batch", "paused", …). The
 * operating parameters travel with it, because "why is nothing happening here"
 * is almost always answered by one of them.
 */
export interface RunSched {
    pending: number;
    model: string | null;
    warm: boolean;
    batch: number;
    min_batch: number;
    priority: number;
    max_attempts: number;
    score: number | null;
    rank: number | null;
    reason: string | null;
    /** With `reason === "step_failing"`: what the last slice threw, when the
     *  step is offered again (epoch seconds), and how many slices in a row have
     *  thrown. A step that keeps failing waits longer each time, so "nothing is
     *  happening" and "this has been broken for half an hour" are tellable
     *  apart without reading a log. */
    error?: string;
    retry_at?: number;
    failures?: number;
    /** With `reason === "service_restarting"`: what broke off (a plugin that
     *  stopped answering, a refused connection), since when this run of
     *  throws has lasted (epoch seconds), and the plugin, for a plugin step.
     *  The planner's memory, written nowhere and charged to no item — so it is
     *  `cause` and never `error`, which would paint the step as broken. */
    cause?: string;
    since?: number | null;
    plugin?: string;
}

/** When a condition began, as a time of day — with the date once it is not
 *  today's. A moment, never a duration. */
export function clockOf(epochS: number, locale: string): string {
    const at = new Date(epochS * 1000);
    const today = at.toDateString() === new Date().toDateString();
    return today
        ? at.toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" })
        : at.toLocaleString(locale, { dateStyle: "short", timeStyle: "short" });
}

/** The single item in the model right now — the report page (or figure crop)
 *  the machine has on the table this second. */
export interface RunSliceItem {
    target_id: number;
    /** The file it is in — what a link to it needs. The name alone was an
     *  address only while a corpus was a flat heap of reports. */
    doc_id: number | null;
    filename: string | null;
    place: string;
    figure_id: number | null;
    /** The content type of the item in the model — decides where its picture
     *  comes from (`pictureUrl`). It named `mpa/figure` and nothing else,
     *  which is what a corpus with one kind of picture looks like from here. */
    item_type?: string | null;
    /** Seconds this ONE item has been in the model. */
    since_s: number;
}

/** The batch in flight: what the worker is chewing through right now. */
export interface RunSlice {
    seq: number;
    pipeline_id: number;
    node_id: string;
    label: string;
    kind: string;
    model: string | null;
    warm: boolean;
    /** Items claimed for this slice (at most `batch`). */
    size: number;
    batch: number;
    /** Of those, how many have landed in the DB — counted against the reading
     *  the slice started from, so a step that commits at the end shows a block
     *  rather than a lie. */
    done: number;
    max_attempts: number;
    started_ago_s: number;
    /** Null between two items, and on a step that reports none. */
    item: RunSliceItem | null;
    /** How many slices of the step this stands for (`sliceOf` folds the
     *  slices of a step that runs several at once); absent = one. */
    count?: number;
}

/** A slice that has run — one segment on the slot strip. Older than the
 *  scheduler's detail window (`SLOT_DETAIL_S`), one segment is a run of a
 *  step's slices folded together: `slices` says how many, `items`/`done` are
 *  their sums and `dur_s` the wall time from the first start to the last end. */
export interface RunSlot {
    pipeline_id?: number;
    node_id: string;
    label: string;
    kind?: string;
    model?: string | null;
    warm?: boolean;
    items: number;
    done: number;
    error: boolean;
    started_ago_s: number;
    dur_s: number;
    slices: number;
}

export interface RunNode {
    node_id: string;
    label: string | null;
    kind: string;
    pos_x: number;
    pos_y: number;
    /** The content type one item of work is (`mpa/page`, …). */
    input_type: string;
    inputs: string[];
    /** The executor opens the original PDF directly — side input without an edge. */
    reads_source?: boolean;
    ports: string[];
    model: string | null;
    /** False for pass-through nodes (source, merge): part of the drawing, but
     *  they never pend and carry no counters worth showing. */
    trackable: boolean;
    total: number;
    done: number;
    pending: number;
    /** The server's counter has not reached this node yet: the numbers are
     *  the last ones the page had (or 0), and the card draws no bar until a
     *  poll brings real ones (`withLastCounts`). */
    counting?: boolean;
    /** The count itself failed — not slow, failed. Sent with `counting`, so
     *  the card keeps its last numbers, and said on the card. */
    count_error?: string | null;
    errors: number;
    /** Items that stumbled and are still in the queue with attempts left. */
    retrying: number;
    /** Items this step decided by itself that nobody has looked at yet — 0
     *  for a step nobody reviews. */
    reviews_pending?: number;
    /** Whose answer a person may revise. Read from the catalogue rather than
     *  tested against a kind's name here: there is more than one review kind
     *  since 2026-08-31, and a plugin may contribute another. */
    revisable?: boolean;
    /** WHAT this step works on, resolved: `mpa/page`, `pdf/figure`. Beside
     *  `input_type`, which is a FACET for half the catalogue and names a
     *  question rather than a thing. */
    item_type?: string;
    /** WHICH type it produces, empty when it works in place. */
    makes?: string;
    rate_per_min: number | null;
    eta_s: number | null;
    sched: RunSched | null;
    /** Set when this step is empty because something ABOVE it failed: the id of
     *  the nearest node upstream that has final errors. A step whose only
     *  feeder failed on every item has nothing arrive, so it reports
     *  `0 done, 0 pending, 0 errors` — indistinguishable from a step with
     *  genuinely nothing to do, which is how one broken step managed to leave
     *  thirteen nodes looking idle with nothing anywhere saying why. */
    blocked_by?: string;
}

export interface RunEdge {
    from_node: string;
    from_port: string;
    to_node: string;
    to_port: string;
    waypoints: { x: number; y: number }[];
}

export interface RunSummaryNode {
    node_id: string;
    label: string;
    kind: string;
    done: number;
    total: number;
}

/** A run's per-step numbers: frozen at its close, or counted now on request
 *  for one still computing (`/api/pipelines/runs/{id}/summary`). */
export interface RunSummary {
    captured_at: string;
    nodes: RunSummaryNode[];
}

export interface PipelineRun {
    id: number;
    number: number;
    /** `stopped` is halted by a person, part way: resumable, and NOT reopened
     *  by new work. `superseded` was its predecessor and is gone — an edit
     *  cannot take a run's basis away any more, because the run carries it. */
    status: "running" | "done" | "stopped";
    started_at: string;
    finished_at: string | null;
    summary: RunSummary | null;
    /** Holdings from before the run ledger existed — no real start, so the row
     *  is named after the data instead of a date. */
    /** Pinned: this run can be adopted as the data state a research retrieves
     *  against. A running one can be too — its graph is frozen when it starts,
     *  so its keys are the same on the first slice as on the last. */
    selectable: boolean;
    /** The fingerprint of the graph this run computes. */
    graph_key: string | null;
    /** This IS the draft's version — starting the draft would start nothing
     *  new. At most one run of a pipeline has it, and none does while the
     *  draft has been edited since. */
    current: boolean;
    /** How many items this version still has to compute — what resuming it
     *  would find to do. Null where the question does not arise (a run that is
     *  computing) or could not be answered. */
    owed: number | null;
}

/** One graph with the operating numbers on it. The list payload carries the
 *  run a pipeline opens on; picking another asks `/api/pipelines/runs/view/{id}`
 *  for the same shape, because the numbers are that version's. */
export interface RunGraph {
    /** The run drawn, or null when the pipeline has never been started and the
     *  DRAFT is on the canvas. */
    run_id: number | null;
    nodes: RunNode[];
    edges: RunEdge[];
    edge_counts: Record<string, number>;
    /** The slices this run has in flight, oldest first — one per busy planner
     *  slot (`MPA_SCHEDULER_WORKERS`), at most one per step. */
    slices: RunSlice[];
}

/** The slots a run has had, as the strip asks for them
 *  (`/api/pipelines/runs/{id}/slots`): merged into columns of its window. */
export interface RunSlotHistory {
    run_id: number;
    window_s: number;
    /** How far back the run's history reaches at all. */
    span_s: number;
    slots: RunSlot[];
}

export interface RunsPipeline extends RunGraph {
    id: number;
    name: string;
    active: boolean;
    paused: boolean;
    /** The fingerprint of the DRAFT. `current_run_id` is null when the draft
     *  has not been started — a state with a button on it, not an absence. */
    draft_key: string;
    current_run_id: number | null;
    runs: PipelineRun[];
    /** False for a pipeline not on screen: the poll draws only the one the
     *  page shows (`?pipeline=`), the others are a row of the picker. */
    drawn?: boolean;
    node_count?: number;
}

/** Fill ratio for the progress bar, clamped to [0, 100]. */
/**
 *  A graph as the server sent it, with every node its counter has not reached
 *  yet (`counting`, numbers `null`) given the numbers the page last had for
 *  that node — or 0 the first time. The card still draws no bar for it; what
 *  this keeps is every sum, rate and dialog working on numbers.
 */
export function withLastCounts<G extends RunGraph>(next: G, last?: RunGraph | null): G {
    // Only from the same version: another run's cards carry other step keys.
    const same = last && last.run_id === next.run_id ? last.nodes : [];
    const before = new Map(same.map((n) => [n.node_id, n]));
    return {
        ...next,
        nodes: next.nodes.map((n) => {
            if (!n.counting) return n;
            const had = before.get(n.node_id);
            return { ...n,
                     total: had?.total ?? 0,
                     done: had?.done ?? 0,
                     pending: had?.pending ?? 0,
                     counting: had ? !!had.counting : true };
        }),
    };
}

export function pct(done: number, total: number): number {
    if (!total || total <= 0) return 0;
    return Math.max(0, Math.min(100, (done / total) * 100));
}

export type NodeState = "done" | "running" | "waiting";

/**
 * What a node row is currently doing. `waiting` means nothing has reached the
 * step yet (its scope is empty because upstream has not delivered) — shown,
 * not hidden: every phase stays visible.
 */
export function nodeState(n: { total: number; done: number }): NodeState {
    if (!n.total) return "waiting";
    return n.done >= n.total ? "done" : "running";
}

/**
 * What a finished step says of itself. `done` counts every item that has an
 * answer, and a refusal is an answer — so a step whose items all failed for
 * good is as finished as one whose items all succeeded, and "complete" beside
 * "Given up on: 278" read as a contradiction (2026-12-20). With failures it
 * says how many.
 */
export function doneText(
    t: (key: string, values?: Record<string, unknown>) => string,
    errors: number | null | undefined,
): string {
    return errors ? t("runs.node.doneWithErrors", { n: errors })
        : t("runs.node.done");
}

/**
 * A remaining-time in the unit a person reads at a glance. Returns the unit
 * key (for i18n) and the already-rounded value; null when there is nothing
 * sensible to say.
 */
export function etaParts(
    s: number | null | undefined,
    locale = "de-DE",
): { unit: "h" | "min" | "s"; value: string } | null {
    if (!s || s <= 0 || !Number.isFinite(s)) return null;
    if (s >= 5400) {
        const h = Math.round((s / 3600) * 10) / 10;
        return { unit: "h", value: h.toLocaleString(locale) };
    }
    if (s >= 90) return { unit: "min", value: String(Math.round(s / 60)) };
    return { unit: "s", value: String(Math.round(s)) };
}

/**
 * The version of the draft: the run somebody would be starting, if it has been
 * started. Null means the draft has been edited since — then the header shows
 * it as an unstarted version with a button, which is the state that used to be
 * invisible because saving started it.
 */
export function currentRun(p: RunsPipeline): PipelineRun | null {
    return p.runs.find((r) => r.current) ?? null;
}

/** Everything that is not the draft's version, newest first — the history
 *  block. A run still computing can be in here: it is an older version that
 *  somebody left running, or resumed. */
export function historicRuns(p: RunsPipeline): PipelineRun[] {
    return p.runs.filter((r) => !r.current);
}

/**
 * Whether resuming this run would do anything.
 *
 * A closed version that owes nothing reopens, gets counted once and closes
 * again — a button whose whole effect is a new finish timestamp. Unknown
 * (`null`) offers it: a missing button is the worse of the two mistakes, and a
 * run that turns out to owe nothing costs one timestamp.
 */
export function canResume(r: PipelineRun): boolean {
    return r.status !== "running" && r.owed !== 0;
}

/** The runs of a pipeline that are computing right now. */
export function runningRuns(p: RunsPipeline): PipelineRun[] {
    return p.runs.filter((r) => r.status === "running");
}

/** Elapsed time between two ISO timestamps, as etaParts (same rendering). */
export function durationParts(
    start: string,
    end: string | null,
    locale = "de-DE",
): { unit: "h" | "min" | "s"; value: string } | null {
    const a = Date.parse(start);
    const b = end ? Date.parse(end) : Date.now();
    if (!Number.isFinite(a) || !Number.isFinite(b) || b <= a) return null;
    return etaParts((b - a) / 1000, locale);
}

/** `v` held inside `[lo, hi]` — shared by the slot strip and the flow animation. */
export function clamp(v: number, lo: number, hi: number): number {
    return Math.max(lo, Math.min(hi, v));
}
