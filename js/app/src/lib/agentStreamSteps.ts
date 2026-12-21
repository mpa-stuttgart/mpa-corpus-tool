import type {
    AgentMessage,
    Step,
    StepKind,
    ToolStep,
} from "@/composables/agentTimeline";

/** Step lookups and keys shared by the reducers of the agent stream. */

/** The newest active step of `kind` in `msg`. */
export function lastActive(msg: AgentMessage, kind: StepKind): Step | null {
    for (let i = msg.steps.length - 1; i >= 0; i--) {
        const s = msg.steps[i];
        // A swarm's own host row is closed by the swarm, never by the `done`
        // of whatever tool happens to run next.
        if (s.kind === "tool" && (s as ToolStep).swarmHost) continue;
        if (s.kind === kind && s.active) return s;
    }
    return null;
}

/** The most recent tool step of a given tool name (active or settled) — used to
 *  attach subagent events to their running `delegate` step. */
export function lastToolStep(msg: AgentMessage, tool: string): ToolStep | null {
    for (let i = msg.steps.length - 1; i >= 0; i--) {
        const s = msg.steps[i];
        if (s.kind === "tool" && (s as ToolStep).tool === tool) return s as ToolStep;
    }
    return null;
}


/** A step's key: unique for the life of the page (2026-11-06). It was the
 *  kind, the round and the step's place in the list — a removed row (a failed
 *  quick search) gave the next row a key already taken, and two turns at the
 *  same place in the timeline (a version switched) shared their rows' keys,
 *  so one row came up open because another had been opened. */
let stepSeq = 0;
export function stepKey(kind: string, round: number | undefined): string {
    stepSeq += 1;
    return `${kind}-${round ?? -1}-${stepSeq}`;
}
