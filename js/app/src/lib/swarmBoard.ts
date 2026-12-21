import type { SubagentEntry, SwarmNote } from "@/composables/useAgent";

/**
 * The swarm's board, as plain functions (2026-09-26): whom a note travels
 * to, which says who has read it. Kept out of the components so the rule can
 * be tested without a DOM. The person reads the board and does not write on
 * it (2026-11-29).
 */

/** Whom a note travels to: the worker it names, or every worker but its
 *  writer. */
export function noteRecipients(note: SwarmNote, workers: readonly SubagentEntry[]): number[] {
    if (note.to !== null) return [note.to];
    return workers.filter((w) => w.index !== note.from).map((w) => w.index);
}
