import { clamp, type RunSlice, type RunSlot } from "./runModel";

/* --- slot strip -------------------------------------------------------------
 *
 * One lane per step that had a slot in the window, in the order the graph
 * runs them; every slice a bar. This is the picture of the scheduling itself —
 * which steps held a planner slot, side by side where there is more than one
 * (`MPA_SCHEDULER_WORKERS`), and how long each holder kept it.
 */
export interface SlotBar {
    /** Percent of the window, from its left edge. */
    left: number;
    width: number;
    items: number;
    done: number;
    durS: number;
    agoS: number;
    error: boolean;
    running: boolean;
    /** How many slices the bar stands for (more than one: folded history). */
    slices: number;
}

export interface SlotLane {
    nodeId: string;
    label: string;
    bars: SlotBar[];
}

/** The widths the slot strip can be read at, in seconds.
 *
 *  It stopped at the hour, which is where a long run stops being readable: a
 *  step that had the slot all morning and one that lost it at eight look the
 *  same through a one-hour window — both are simply not there, and "when did
 *  this stall" is the question the strip is opened for. */
export const ZOOM_STEPS = [900, 1800, 3600, 3 * 3600, 6 * 3600, 12 * 3600];

/** Which of them to offer: the close ones always — that is the detail view, and
 *  it reads the same on a run that started a minute ago — and a wider one once a
 *  bar actually reaches past the step below it. A button that can only add empty
 *  space to the left is a button that does nothing.
 *
 *  `windowS` is the server's reach (`SLOT_WINDOW_S`) and the hard end of it: the
 *  strip cannot show an hour it was never sent. */
export function zoomSteps(spanS: number, windowS: number): number[] {
    return ZOOM_STEPS.filter(
        (z, i) => z <= windowS && (z <= 3600 || spanS > ZOOM_STEPS[i - 1]));
}

/** Bars for the last `windowS` seconds. `order` is the node order of the graph,
 *  so the lanes read top to bottom like the pipeline itself. A slice shorter
 *  than a pixel still gets a sliver — a step that gets the slot twice a minute
 *  for two seconds each is exactly what this strip exists to show. */
export function slotLanes(
    slots: RunSlot[],
    slices: RunSlice[],
    windowS: number,
    order: string[] = [],
): SlotLane[] {
    const lanes = new Map<string, SlotLane>();
    const add = (nodeId: string, label: string, bar: SlotBar) => {
        const lane = lanes.get(nodeId) ?? { nodeId, label, bars: [] };
        lane.bars.push(bar);
        lanes.set(nodeId, lane);
    };
    const barOf = (agoS: number, durS: number): Pick<SlotBar, "left" | "width"> => {
        const start = clamp(((windowS - agoS) / windowS) * 100, 0, 100);
        const end = clamp(((windowS - agoS + durS) / windowS) * 100, 0, 100);
        return { left: start, width: Math.max(0.35, end - start) };
    };
    for (const s of slots) {
        add(s.node_id, s.label, {
            ...barOf(s.started_ago_s, s.dur_s),
            items: s.items, done: s.done, durS: s.dur_s, agoS: s.started_ago_s,
            error: s.error, running: false, slices: s.slices ?? 1,
        });
    }
    for (const slice of slices) {
        add(slice.node_id, slice.label, {
            ...barOf(slice.started_ago_s, slice.started_ago_s),
            items: slice.size, done: slice.done, durS: slice.started_ago_s,
            agoS: slice.started_ago_s, error: false, running: true, slices: 1,
        });
    }
    const rank = new Map(order.map((id, i) => [id, i]));
    return [...lanes.values()].sort(
        (a, b) => (rank.get(a.nodeId) ?? 1e6) - (rank.get(b.nodeId) ?? 1e6),
    );
}
