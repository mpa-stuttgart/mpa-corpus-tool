/**
 * The filter-bar selection — WHICH FACTS this corpus can be narrowed by, and
 * which of them the user has narrowed by.
 *
 * It was a fixed seven-key object (`doc_type`, `process`, `material_group`,
 * `standard`, `customer`, `year_from`, `year_to`) and that shape was in the URL,
 * in the agent hand-off, in the comparison store and in the query-language
 * bridge. Which made the filter bar of every deployment the MPA's filter bar:
 * a department indexing contracts got badges for welding processes, and the
 * `mandant` its own pipeline extracted was reachable only by typing
 * `mandant:` into the advanced field.
 *
 * Since 2026-08-29 a field is declared by the step that states it
 * (`mpa_corpus.fields`), `GET /api/filters` publishes what the adopted run
 * declares, and the badges are drawn from that. So the bar changes when the
 * data set does — which is not a side effect but the point: what a corpus can
 * be filtered by is what the steps that made it said they can read.
 *
 * Keyed by FIELD ID (`customer`, `docx/author`), which is what `/api/search`
 * takes and what `file_field_values` holds. The query language spells the same
 * field with a dot (`docx.author`) because a slash starts a regular expression
 * in its grammar; the bridge is where the two meet, because that is the one
 * place that has the registry.
 */

/** A comparable field's two ends. One badge, two request parameters. */
export interface FilterRange {
    from: number | null;
    to: number | null;
}

/**
 * A concrete filter selection. Three maps rather than one, because a badge is
 * one of exactly three CONTROLS and which one it is follows from the field's
 * declared type: a closed list is a multi-select, free text is a text box, an
 * integer is a from/to pair. A single untyped map would make every consumer
 * re-derive that from the registry.
 */
export interface FilterState {
    /** `enum` / `multi` — the selected codes. */
    values: Record<string, string[]>;
    /** `string` / `text` / `date` — the substring to match. */
    texts: Record<string, string>;
    /** `int` — the two bounds. */
    ranges: Record<string, FilterRange>;
}

/** Which of the three a field's declared type puts it in. */
export type FilterControl = "values" | "text" | "range";

export function controlFor(type: string | undefined): FilterControl {
    if (type === "number") return "range";
    if (type === "enum") return "values";
    return "text";
}

export function emptyFilterState(): FilterState {
    return { values: {}, texts: {}, ranges: {} };
}

/** Deep copy — used when handing the browser's selection to the agent composer. */
export function cloneFilterState(state: FilterState): FilterState {
    const values: Record<string, string[]> = {};
    for (const [key, list] of Object.entries(state.values)) values[key] = [...list];
    const ranges: Record<string, FilterRange> = {};
    for (const [key, range] of Object.entries(state.ranges)) ranges[key] = { ...range };
    return { values, texts: { ...state.texts }, ranges };
}

/** Whether one badge currently carries a selection (drives its active look). */
export function isFilterActive(state: FilterState, id: string): boolean {
    if ((state.values[id] ?? []).length > 0) return true;
    if ((state.texts[id] ?? "").trim() !== "") return true;
    const range = state.ranges[id];
    return !!range && (range.from !== null || range.to !== null);
}

/** Every field the state says something about — the badges that read active. */
export function activeFilterIds(state: FilterState): string[] {
    const ids = new Set([
        ...Object.keys(state.values),
        ...Object.keys(state.texts),
        ...Object.keys(state.ranges),
    ]);
    return [...ids].filter((id) => isFilterActive(state, id));
}

/** Number of badges with an active selection (a range counts as one). */
export function activeFilterCount(state: FilterState): number {
    return activeFilterIds(state).length;
}

export function hasActiveFilters(state: FilterState): boolean {
    return activeFilterCount(state) > 0;
}

/** The state with one field's selection removed — what a badge's ✕ emits. */
export function withoutFilter(state: FilterState, id: string): FilterState {
    const next = cloneFilterState(state);
    delete next.values[id];
    delete next.texts[id];
    delete next.ranges[id];
    return next;
}

/**
 * Map a selection to `/api/search` query params. Multi-selects are comma-joined
 * (the backend splits on commas), free text stays free text, and a range emits
 * `<field>_from` / `<field>_to` — the two suffixes `shared._as_field` reads on
 * the way into SQL. Empty selections are omitted so the caller can tell a
 * filtered request from an unfiltered one.
 */
export function toSearchParams(state: FilterState): Record<string, string> {
    const params: Record<string, string> = {};
    for (const [id, list] of Object.entries(state.values)) {
        if (list.length > 0) params[id] = list.join(",");
    }
    for (const [id, text] of Object.entries(state.texts)) {
        const value = text.trim();
        if (value) params[id] = value;
    }
    for (const [id, range] of Object.entries(state.ranges)) {
        if (range.from !== null) params[`${id}_from`] = String(range.from);
        if (range.to !== null) params[`${id}_to`] = String(range.to);
    }
    return params;
}
