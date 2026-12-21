/**
 * The analysis levels a person picks from — each one an aspect.
 *
 * A level IS an aspect: its id is the name steps are annotated with, and the
 * server sends it with the words an operator gave it (`AspectLevelsDialog`)
 * and in the order they put it, only where the active graph serves it. The
 * picker is a multi-select over them. "Everything" (`*`, `mpa_corpus.aspects.ALL`)
 * is not a level: every picker offers it on its own, and it takes in what a
 * step drawn later declares.
 *
 * Kept out of the components because it is the part with rules in it: which
 * rows there are, what a click on one says, and what a row ends up with once
 * it adds to what it inherits.
 */
import { toggle } from "./aspectStates";

export interface AspectLevel {
    /** The aspect this level is. */
    id: string;
    /** The words an operator gave the level (`AspectLevelsDialog`), in both
     *  languages; the server sends them with the level, so nothing here names
     *  one itself. Optional only because a level may arrive without one. */
    name_de?: string;
    name_en?: string;
    hint_de?: string;
    hint_en?: string;
}

export const ALL = "*";

/**
 * The aspects the picker shows, in the order it shows them: the levels as the
 * operator ordered them, then what the graph serves without a level, then
 * whatever the row holds that neither names — a stored aspect no step serves
 * any more, shown so it can be taken away rather than kept invisibly.
 */
export function rowsOf(
    levels: readonly AspectLevel[],
    catalog: readonly string[],
    held: readonly string[] = [],
): string[] {
    const out: string[] = [];
    const seen = new Set<string>([ALL]);
    for (const id of [...levels.map((lv) => lv.id), ...catalog, ...held]) {
        if (seen.has(id)) continue;
        seen.add(id);
        out.push(id);
    }
    return out;
}

/**
 * What a row SAYS after one aspect is clicked.
 *
 * `*` stands alone: switching it on replaces the names, switching it off
 * leaves nothing. An aspect clicked while the row's own `*` is on leaves
 * "everything" for every other aspect on offer — the one way to read "all but
 * this" — and leaves out what the row inherits, which it need not say again.
 */
export function flip(
    own: readonly string[] | null,
    aspect: string,
    rows: readonly string[],
    inherited: readonly string[] = [],
): string[] {
    const mine = own ?? [];
    if (aspect === ALL) return mine.includes(ALL) ? [] : [ALL];
    if (mine.includes(ALL)) {
        return rows.filter((a) => a !== aspect && !inherited.includes(a)).sort();
    }
    return toggle(mine, aspect);
}

/** What a row ends up with: what it inherits plus what it adds, sorted.
 *  `*` swallows everything else, because it already means all of it. */
export function union(
    inherited: readonly string[],
    own: readonly string[] | null,
): string[] {
    const all = new Set([...inherited, ...(own ?? [])]);
    return all.has(ALL) ? [ALL] : [...all].sort();
}
