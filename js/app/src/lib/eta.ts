/**
 * Two display helpers the comparison lab shares with the analysis: a clamped
 * fill ratio and a remaining time in the unit a person reads at a glance.
 *
 * Their own module rather than a corner of `lib/runs.ts`: a catalog run shows
 * its progress the same way a pipeline run does, and the comparison lab should
 * not have to import the pipeline editor's ledger to say "noch 4 min".
 * Pure, and tested here: the web suite has no DOM.
 */

/** Fill ratio for the progress bar, clamped to [0, 100]. */
export function pct(done: number, total: number): number {
    if (!total || total <= 0) return 0;
    return Math.max(0, Math.min(100, (done / total) * 100));
}

/**
 * A remaining time in the unit a person reads at a glance. Returns the unit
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
