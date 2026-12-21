import type { SubagentEntry, SwarmFind, ToolResult, ToolStep } from "@/composables/useAgent";

/**
 * What a swarm found, as the rows of its `delegate` step (2026-09-28:
 * "wenn ich '5 Treffer' aufklappe, sehe ich gar nicht die Treffer … volle
 * Transparenz").
 *
 * Every find of every worker, once, in the shape a search's rows have, so it
 * opens through the same door (`viewer.openCited`): numbered as the answer
 * cites it (`SwarmInfo.numbers`), with the passage a worker's call matched
 * where one did, a picture with its crop. The numbered rows come first, in the
 * answer's order; a find that did not reach the merge after them, in the order
 * it was found — it was found, so it stays. A chat stored before the workers
 * were stored with it (2026-10-15) reopens with nothing else of its swarm.
 *
 * Pure: the store serializes what this returns, and the tests read it.
 */
export function swarmResultRows(
    workers: readonly SubagentEntry[],
    numbers: Readonly<Record<string, number>> = {},
): ToolResult[] {
    const passages = new Map<string, string>();
    for (const w of workers) {
        for (const step of w.log ?? []) {
            if (step.kind !== "tool") continue;
            for (const hit of (step as ToolStep).results ?? []) {
                if (hit.key && hit.snippet && !passages.has(hit.key)) {
                    passages.set(hit.key, hit.snippet);
                }
            }
        }
    }
    const rows = new Map<string, ToolResult>();
    for (const w of workers) {
        for (const find of [...(w.finds ?? []), ...(w.cites ?? [])]) {
            if (!find?.key || !find.file || rows.has(find.key)) continue;
            rows.set(find.key, findRow(find, numbers[find.key], passages.get(find.key)));
        }
    }
    const all = [...rows.values()];
    const numbered = all.filter((r) => r.no !== undefined).sort((a, b) => a.no! - b.no!);
    return [...numbered, ...all.filter((r) => r.no === undefined)];
}

/** One find as a result row: its key, its address, its place, its terms. A
 *  worker's hits are drawn as these rows under its tool steps (2026-10-15). */
export function findRow(find: SwarmFind, no?: number, snippet?: string): ToolResult {
    const row: ToolResult = { key: find.key, file: find.file };
    if (no !== undefined) row.no = no;
    if (find.place) row.place = find.place;
    if (find.matches?.length) row.matches = [...find.matches];
    if (snippet) row.snippet = snippet;
    if (find.file_id != null) row.file_id = find.file_id;
    if (find.file_version != null) row.file_version = find.file_version;
    if (find.item_type) row.item_type = find.item_type;
    if (find.item_id != null) row.item_id = find.item_id;
    if (find.locator) row.locator = { ...find.locator };
    const figure = find.figure;
    if (figure?.figure_id != null) {
        row.figure_id = figure.figure_id;
        if (figure.item_type) row.item_type = figure.item_type;
        if (figure.image_key) row.image_key = figure.image_key;
        if (figure.kind === "figure" || figure.kind === "table") row.kind = figure.kind;
        if (figure.caption) row.caption = figure.caption;
        if (figure.bbox?.length === 4) row.bbox = [...figure.bbox];
    }
    return row;
}
