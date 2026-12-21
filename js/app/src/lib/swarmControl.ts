import type { InjectionKey } from "vue";
import type { AgentMessage, ToolStep } from "@/composables/useAgent";

/**
 * Where a swarm is drawn (2026-11-29: the person watches a swarm and does
 * not manage it — the lead agent starts, widens and ends its workers): what
 * the surfaces that draw one learn from their owner. The research column and
 * the comparison panels draw the same swarm, so they take it from the same
 * key. Nothing here sends a request: a running turn is steered and ended as
 * a whole, through the composer.
 */

/** What the surfaces need from their owner: the thread of the running turn
 *  (the stream's `session` event, the same id the interjection steers).
 *
 *  `column` (2026-09-26): the owner has a swarm COLUMN for its swarms — the
 *  research column does, a comparison panel does not. The
 *  delegate row in the chat then lists the workers, and a click on one opens
 *  the column on it (2026-10-15); without a column, the worker opens right
 *  under the list. */
export interface SwarmControlHost {
    threadId: () => string | null;
    column?: {
        /** The column shows THIS step's swarm. */
        shows: (step: ToolStep) => boolean;
        /** The column stands open beside the chat — not closed, not folded
         *  to its rail. */
        showing: () => boolean;
        /** Open the column on this step's swarm, on worker `index` (null:
         *  the worker it would show anyway). */
        show: (step: ToolStep, message: AgentMessage, index: number | null) => void;
        /** Close the column; the row in the chat stays and reopens it. */
        close: () => void;
        /** The worker the column shows, or null. */
        picked: () => number | null;
    };
}
export const SWARM_CONTROL: InjectionKey<SwarmControlHost> = Symbol("swarm-control");
