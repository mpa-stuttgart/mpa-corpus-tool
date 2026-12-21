/**
 * Which analysis levels a comparison column reads its data state at.
 *
 * A column can be limited to some levels: the state's holdings are then read
 * AS IF they had been analysed only for those (`configs.seen_as_if` — the
 * steps those levels keep closed count as never run). It only takes away: a
 * level above what was computed cannot be simulated, so "as computed" is the
 * whole of it and the default.
 *
 * Unlike the scope of a project, nothing here is analysis that runs or stops,
 * so there is nothing to ask before applying, and "nothing" is not a choice:
 * a column that reads no holdings at all compares nothing.
 */
import { ALL, rowsOf, type AspectLevel } from "@/components/projects/aspectLevels";

/** The aspects a column can be limited to, in the picker's order: the levels
 *  the state's graph serves as the operator ordered them, then what the graph
 *  serves without a level, then whatever the column holds that it does not
 *  serve (a level stored with a column whose run changed), so it can be taken
 *  away rather than kept invisibly. */
export function levelRows(
    levels: readonly AspectLevel[],
    served: readonly string[],
    held: readonly string[] | null = null,
): string[] {
    const offered = levels.filter((lv) => served.includes(lv.id));
    return rowsOf(offered, served, held ?? []);
}

/**
 * What a column reads at after one row is clicked. `null` is "as computed".
 *
 * "Everything" (`*`) always goes back to that. A level clicked while the column
 * reads everything leaves every other level — "all but this". Otherwise the
 * click toggles the level; the last one stays (nothing is not a reading), and
 * a set that names every level on offer is everything again.
 */
export function pickLevel(
    current: readonly string[] | null,
    aspect: string,
    rows: readonly string[],
): string[] | null {
    if (aspect === ALL) return null;
    const next = current === null
        ? rows.filter((a) => a !== aspect)
        : current.includes(aspect)
            ? current.filter((a) => a !== aspect)
            : [...current, aspect];
    if (!next.length) return current === null ? null : [...current];
    if (rows.every((a) => next.includes(a))) return null;
    return [...new Set(next)].sort();
}

/** Whether a row is ticked: every level while the column reads everything. */
export function picked(current: readonly string[] | null, aspect: string): boolean {
    if (aspect === ALL) return current === null;
    return current === null || current.includes(aspect);
}
