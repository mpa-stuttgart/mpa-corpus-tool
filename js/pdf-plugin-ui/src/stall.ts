/**
 * A deadline for silence, not for work.
 *
 * pdf.js loads a large report in many range requests, and when one of them
 * breaks off mid-body — the store behind the host restarted, a proxy dropped
 * the connection — the loading task neither resolves nor rejects: it waits
 * for bytes that will not come, and the reader said "Dokument wird geladen …"
 * for as long as anybody looked (2026-09-26). A deadline on the whole load
 * would be wrong the other way: a 120 MB scan over a slow line takes as long
 * as it takes. So the clock runs from the last sign of progress and is reset
 * by every one — the same rule the host keeps with a plugin's run.
 */

/** Silence after which a load counts as stalled. */
export const STALL_MS = 30_000;
/** How often the watch looks. */
const TICK_MS = 2_000;

export interface StallWatch {
    /** Something arrived: the clock starts again. */
    progress(): void;
    /** The load ended, either way: stop watching. */
    stop(): void;
}

/** Call `onStall` once, when `ms` pass without {@link StallWatch.progress}. */
export function watchStall(onStall: () => void, ms = STALL_MS,
                           now: () => number = Date.now): StallWatch {
    let last = now();
    let timer: ReturnType<typeof setInterval> | null = setInterval(() => {
        if (now() - last < ms) return;
        stop();
        onStall();
    }, Math.min(TICK_MS, ms));
    function stop() {
        if (timer !== null) clearInterval(timer);
        timer = null;
    }
    return { progress: () => { last = now(); }, stop };
}
