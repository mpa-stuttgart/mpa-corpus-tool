/**
 * Undo/redo for the pipeline canvas — in this browser tab and nowhere else.
 *
 * The graph itself lives on the server and is written as it is edited (there is
 * no save button any more). What is deliberately NOT on the server is this: a
 * history is a property of one person's session at one desk. Shared, an undo
 * would take back a colleague's edit, and "how far back can I go" would depend
 * on who else had the page open.
 *
 * States are kept as serialised JSON rather than as objects. That makes the
 * comparison that decides whether anything actually changed a string compare,
 * and it makes every entry a real copy — a history of references into the live
 * draft would rewrite its own past every time the draft moved.
 */

/** How many steps back a session can go. Beyond this the oldest is dropped:
 *  the point of the stack is the afternoon's work, not the year's. */
export const HISTORY_LIMIT = 100;

export interface History<T> {
    /** Begin again from this state — a different pipeline, or a fresh load.
     *  Both stacks go: undoing across a switch would write one pipeline's
     *  graph into another one. */
    reset(state: T): void;
    /** Note a state. A no-op when it equals the current one, so a watcher may
     *  call it as often as it likes. Returns whether anything was recorded. */
    record(state: T): boolean;
    /** One step back / forward, or null when there is none. */
    undo(): T | null;
    redo(): T | null;
    canUndo(): boolean;
    canRedo(): boolean;
    /** How many steps are on each side — for a tooltip, and for the tests. */
    depth(): { past: number; future: number };
}

export function createHistory<T>(limit = HISTORY_LIMIT): History<T> {
    const past: string[] = [];
    const future: string[] = [];
    let present: string | null = null;

    function parse(raw: string): T {
        return JSON.parse(raw) as T;
    }

    return {
        reset(state: T): void {
            past.length = 0;
            future.length = 0;
            present = JSON.stringify(state);
        },
        record(state: T): boolean {
            const next = JSON.stringify(state);
            if (next === present) return false;
            if (present !== null) {
                past.push(present);
                // The oldest goes, not the newest: a stack that refused new
                // entries at the limit would silently stop recording after a
                // long session and undo would jump somewhere unexpected.
                if (past.length > limit) past.shift();
            }
            present = next;
            // A new edit after an undo abandons what was undone. Keeping it
            // would mean redo lands in a branch nobody is on any more.
            future.length = 0;
            return true;
        },
        undo(): T | null {
            const previous = past.pop();
            if (previous === undefined) return null;
            if (present !== null) future.push(present);
            present = previous;
            return parse(previous);
        },
        redo(): T | null {
            const next = future.pop();
            if (next === undefined) return null;
            if (present !== null) past.push(present);
            present = next;
            return parse(next);
        },
        canUndo: () => past.length > 0,
        canRedo: () => future.length > 0,
        depth: () => ({ past: past.length, future: future.length }),
    };
}
