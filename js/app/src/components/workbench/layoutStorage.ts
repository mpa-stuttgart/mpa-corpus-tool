/**
 * Where the splitter remembers column widths, per combination of columns
 * (`autoSaveId` `mpa-columns:<ids>`, storageKeys), in this browser.
 *
 * One rule on top of plain storage: a layout in which a panel is FOLDED (size
 * at or near 0) is never kept. A column dragged too small folds to its rail
 * (2026-09-28), and the splitter saves the layout it last drew — with that
 * panel at 0. Restored the next time the same columns stand side by side, the
 * panel would mount folded, fire its collapse, and go straight back to the
 * rail: a column that could never be opened again. So a folded layout is not
 * written (the last good one stays) and, for what an older build wrote, not
 * read either.
 *
 * Storage may be missing altogether (private window, blocked site data) —
 * then nothing is remembered and the default widths apply, silently.
 */

/** A panel at or below this share (percent) counts as folded. */
export const FOLDED_SIZE = 0.5;

interface SavedEntry {
    layout?: number[];
    [key: string]: unknown;
}
type SavedState = Record<string, SavedEntry>;

function parse(raw: string | null): SavedState | null {
    if (!raw) return null;
    try {
        const value = JSON.parse(raw);
        return value && typeof value === "object" ? (value as SavedState) : null;
    } catch {
        return null;
    }
}

function folded(entry: SavedEntry | undefined): boolean {
    return (entry?.layout ?? []).some((size) => typeof size === "number" && size <= FOLDED_SIZE);
}

/** A stored state as it may be restored: its folded layouts dropped, `null`
 *  when nothing is left. */
export function restorable(raw: string | null): string | null {
    const state = parse(raw);
    if (!state) return null;
    const kept = Object.fromEntries(Object.entries(state).filter(([, entry]) => !folded(entry)));
    return Object.keys(kept).length ? JSON.stringify(kept) : null;
}

/** What to write for a new state, given what is stored: a folded layout
 *  keeps the entry it would have replaced (or none). */
export function writable(next: string, stored: string | null): string {
    const state = parse(next);
    if (!state) return next;
    const before = parse(stored) ?? {};
    for (const [key, entry] of Object.entries(state)) {
        if (!folded(entry)) continue;
        if (before[key] && !folded(before[key])) state[key] = before[key];
        else delete state[key];
    }
    return JSON.stringify(state);
}

interface Backend {
    getItem(name: string): string | null;
    setItem(name: string, value: string): void;
}

function browserStorage(): Backend | null {
    try {
        return typeof localStorage === "undefined" ? null : localStorage;
    } catch {
        return null;
    }
}

/** The storage object the splitter is handed — one object, created once:
 *  a fresh one per render would re-register the group (see the handle's
 *  hit area in WorkbenchColumns). */
export function createLayoutStorage(backend: Backend | null = browserStorage()) {
    return {
        getItem(name: string): string | null {
            try {
                return restorable(backend?.getItem(name) ?? null);
            } catch {
                return null;
            }
        },
        setItem(name: string, value: string): void {
            try {
                backend?.setItem(name, writable(value, backend.getItem(name)));
            } catch {
                /* not remembered — the drag itself still works */
            }
        },
    };
}
