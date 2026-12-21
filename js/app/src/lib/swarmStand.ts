/**
 * Where a worker stands (2026-11-29, `subagent`/stand): every few steps it
 * takes stock in three labelled lines (backend `subagent.checkin`) and goes
 * on from that Stand — BISHER, what it has; OFFEN, what is missing; WEITER,
 * what it tries next and why, or "nichts". Nobody answers it; the page shows
 * it. Pure: the row draws what this returns, and the tests read it.
 */

export interface StandFields {
    have: string;
    open: string;
    next: string;
}

const LABEL = /^\s*(?:[*_]{2})?\s*(BISHER|OFFEN|WEITER)\s*(?:[*_]{2})?\s*:\s*(?:[*_]{2})?\s*/i;

/** The three lines, or null where the worker did not keep to them — the
 *  row then shows its text as it came. */
export function standFields(text: string): StandFields | null {
    const found: Record<string, string[]> = {};
    let current: string | null = null;
    for (const line of (text || "").split(/\r?\n/)) {
        const label = line.match(LABEL);
        if (label) {
            current = label[1].toUpperCase();
            found[current] = [line.slice(label[0].length).trim()];
        } else if (current && line.trim()) {
            found[current].push(line.trim());
        }
    }
    if (!found.BISHER && !found.OFFEN && !found.WEITER) return null;
    const joined = (key: string) => (found[key] ?? []).join(" ").trim();
    return { have: joined("BISHER"), open: joined("OFFEN"), next: joined("WEITER") };
}
