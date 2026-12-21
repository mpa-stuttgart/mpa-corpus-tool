/**
 * A note a host adds to a tool step's title row (2026-10-15): quiet words
 * after the count, a warning in amber with its hint, and words to read when
 * the row unfolds. `AgentToolStep` draws it and knows nothing of where it
 * came from — a swarm worker's row says what a call brought
 * (`swarmWorker.workerToolNote`), the lead's rows carry none.
 */
export interface ToolStepNote {
    /** After the count, quiet: "2 neu", "nichts Neues". */
    text?: string;
    /** After that, in amber: "wie Schritt 12". */
    warn?: string;
    /** What the warning means, on hover. */
    warnHint?: string;
    /** Words the call returned, shown when the row unfolds — a call that
     *  brought no rows to open. */
    body?: string;
}
