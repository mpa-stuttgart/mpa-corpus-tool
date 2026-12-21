/**
 * The holdings, by the group that holds them (2026-10-14).
 *
 * Several departments use one installation, and a person may see the projects
 * of more than one of them — their own groups, and what was shared with them.
 * When the projects they see come from more than one group, the listing says
 * which is which: one section per group, under its name. With one group there
 * is nothing to tell apart, and the listing stays as it was.
 *
 * Within a section the rows keep the order the listing gave them, so a sort
 * still sorts; the sections themselves go by name.
 */

export interface GroupRef {
    id: number;
    name: string;
}

export interface HoldingsSection<T> {
    /** `null` for rows whose project's group is not known here. */
    group: GroupRef | null;
    /** The rows of this section, each with its place in the whole listing —
     *  what the first-row tour marker and the infinite scroll go by. */
    rows: { item: T; index: number }[];
}

/** Whether the projects a person sees span more than one group. */
export function spansGroups(groupOf: ReadonlyMap<number, GroupRef | null>): boolean {
    const ids = new Set<number | null>();
    for (const group of groupOf.values()) ids.add(group?.id ?? null);
    return ids.size > 1;
}

/**
 * The listing in sections, or `null` when it is not to be divided — one group
 * (or none known) across everything the person sees.
 */
export function sectionsByGroup<T extends { project_id?: number | null }>(
    items: readonly T[],
    groupOf: ReadonlyMap<number, GroupRef | null>,
): HoldingsSection<T>[] | null {
    if (!spansGroups(groupOf)) return null;
    const sections = new Map<number | null, HoldingsSection<T>>();
    items.forEach((item, index) => {
        const group = item.project_id == null ? null : groupOf.get(item.project_id) ?? null;
        const key = group?.id ?? null;
        let section = sections.get(key);
        if (!section) {
            section = { group, rows: [] };
            sections.set(key, section);
        }
        section.rows.push({ item, index });
    });
    // Known groups by name; whatever has no known group last.
    return [...sections.values()].sort((a, b) => {
        if (!a.group) return 1;
        if (!b.group) return -1;
        return a.group.name.localeCompare(b.group.name);
    });
}
