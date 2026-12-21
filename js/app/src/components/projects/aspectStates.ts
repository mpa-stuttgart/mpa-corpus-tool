/**
 * What a project or a file is analysed FOR, as one row of chips draws it.
 *
 * An aspect is the answer to "why is this file in the corpus": a step of the
 * graph says which aspects it serves, and it runs for a file when the two sets
 * intersect (`mpa_corpus.aspects`). The SETS come from the server — the
 * catalogue from the active graph, the resolved answer from `file_aspects` —
 * and nothing here recomputes either of them. What is here is the reading:
 * which of three states a name is in for one row.
 *
 * Three and not two, and the middle one is the reason this is not a checkbox
 * list. An aspect can hold for a file because the PROJECT's base says so, or
 * because a folder above it does. That is not something a person can clear on
 * the file, and drawn as an annotation it would look like something they could:
 * they would untick it, nothing would change, and the control would have lied.
 *
 * Kept out of the component for the reason `dropImport` and `treeContext` are:
 * it is the part with rules in it, and the rules are worth a test.
 */

/** What one name is, for one row. */
export type ChipState = "own" | "inherited" | "off";

/**
 *  `own` is what the row itself says — `null` when it says nothing, which is
 *  NOT the same as `[]`. `effective` is what it ends up with.
 */
export function chipState(
    aspect: string,
    own: readonly string[] | null,
    effective: readonly string[],
): ChipState {
    if ((own ?? []).includes(aspect)) return "own";
    return effective.includes(aspect) ? "inherited" : "off";
}

/** The names this row holds because something ABOVE it says so. */
export function inheritedNames(
    own: readonly string[] | null,
    effective: readonly string[],
): string[] {
    const mine = new Set(own ?? []);
    return effective.filter((a) => !mine.has(a));
}

/**
 *  Nobody has answered yet — which is not "analysed for nothing".
 *
 *  Worth saying out loud, because it is the state that looks like success: a
 *  project in it runs only the steps no aspect caps, the files arrive, the run
 *  reports done, and nothing on screen says why there are no figures. `[]` is a
 *  decision and gets no such line.
 */
export function unanswered(
    own: readonly string[] | null,
    effective: readonly string[],
): boolean {
    return own === null && effective.length === 0;
}

/**
 *  Turn one name on or off in what this row SAYS, returning a new sorted list.
 *
 *  An inherited name is not toggled here and the caller must not offer it: what
 *  would be written is the row's own set, so adding an inherited name would
 *  duplicate a decision made above and removing it would do nothing at all.
 */
export function toggle(own: readonly string[] | null, aspect: string): string[] {
    const next = new Set(own ?? []);
    if (next.has(aspect)) next.delete(aspect);
    else next.add(aspect);
    return [...next].sort();
}

/**
 *  A short label for an aspect id.
 *
 *  A plugin's aspect is namespaced (`pdf/vlm-text`) for the same reason its
 *  fields and capabilities are: two plugins may both have an opinion called
 *  `figures`. The prefix is WHO is answering and not what is being asked, so a
 *  chip shows the bare name and the title attribute carries the whole id.
 */
export function shortName(aspect: string): string {
    const cut = aspect.indexOf("/");
    return cut < 0 ? aspect : aspect.slice(cut + 1);
}

/** A row as the picker reads it once its source may have a say. */
export interface ScopeRow {
    /** What the row says — the source's set while the row follows it. */
    own: string[] | null;
    /** What it gets from folders above (never the source's set). */
    inherited: string[];
    /** The row says nothing of its own and takes its source's set. */
    follows: boolean;
}

/**
 *  A row read with its source's scope (`files.source_aspects`).
 *
 *  Where a directory agent's rule set a file's scope, that set stands in for
 *  the project's base and the file's own set REPLACES it rather than adding
 *  to it (`aspects.base_of` on the server). So the source's set is not an
 *  inheritance a person cannot touch: it is the row's own until somebody
 *  chooses, and a click starts from it. What folders above add stays
 *  inherited. `sourceBase` null is an ordinary row.
 */
export function sourceScope(
    own: readonly string[] | null,
    inherited: readonly string[],
    sourceBase: readonly string[] | null,
): ScopeRow {
    if (sourceBase === null) return { own: own ? [...own] : null, inherited: [...inherited], follows: false };
    if (own !== null) return { own: [...own], inherited: [...inherited], follows: false };
    return {
        own: [...sourceBase],
        inherited: inherited.filter((a) => !sourceBase.includes(a)),
        follows: true,
    };
}
