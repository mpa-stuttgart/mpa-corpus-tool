import type {
    AgentMessage,
    OutlookStage,
    ToolStep,
} from "@/composables/useAgent";
import { swarmRunning } from "@/lib/agentStream";

/**
 * How near a running research is to its answer (2026-09-27: the
 * people using it want to know whether there is time for a coffee, or
 * whether the research is almost done).
 *
 * A STAGE, not a clock. "The interface shows no durations" (2026-09-26)
 * holds for what is to come as for what was: no minutes, no countdown — a
 * countdown on a model loop is a promise nobody can keep, and one that runs
 * out and goes on is worse than none. What there is instead is what the
 * stream already knows, read in the order of how much it knows:
 *
 *   1. The answer is being written, or "answer now" was pressed: near.
 *   2. A swarm runs: its own count — none of its directions settled yet
 *      (start), some (middle), all of them, or merging (near); queued for a
 *      place is the start.
 *   3. The model is being loaded (a cold start): the start, and the longest
 *      wait there is — the one a coffee is for.
 *   4. The turn's round budget is reached: this round is the last.
 *   5. The model's own judgement (`progress.stage`, asked beside every
 *      round, agentgraph/progress.py): how near it thinks the answer is.
 *   6. Nothing said yet: the first round is the start, a later one the
 *      middle.
 *
 * Pure: the caption draws what this returns, and the tests read it.
 */

export type OutlookWhy =
    | "answering"
    | "finalizing"
    | "queued"
    | "swarm"
    | "merging"
    | "loading"
    | "budget"
    | "model"
    | "rounds"
    | "starting";

export interface Outlook {
    stage: OutlookStage;
    /** Where the stage comes from — what the caption says beside it. */
    why: OutlookWhy;
    /** A swarm: how many of its directions settled, of how many. */
    done?: number;
    total?: number;
    /** The round the model was last handed, and the most there may be. */
    round?: number;
    budget?: number;
}

/** How many segments of the meter a stage fills. */
export const STAGE_FILL: Record<OutlookStage, number> = { start: 1, middle: 2, near: 3 };

/** The delegate step whose swarm still runs, newest first. */
export function runningSwarmStep(msg: AgentMessage): ToolStep | null {
    for (let i = msg.steps.length - 1; i >= 0; i--) {
        const s = msg.steps[i];
        if (s.kind !== "tool") continue;
        const tool = s as ToolStep;
        if (tool.swarm && swarmRunning(tool.swarm)) return tool;
    }
    return null;
}

export function outlookOf(
    msg: AgentMessage | null | undefined,
    opts: { finalizing?: boolean } = {},
): Outlook | null {
    if (!msg || msg.status !== "streaming") return null;
    if (msg.answer) return { stage: "near", why: "answering" };
    if (opts.finalizing) return { stage: "near", why: "finalizing" };

    const step = runningSwarmStep(msg);
    if (step?.swarm) {
        if (step.swarm.status === "waiting") return { stage: "start", why: "queued" };
        const workers = step.subagents ?? [];
        const total = workers.length;
        const done = workers.filter((w) => w.status !== "active").length;
        if (step.swarm.status === "finishing" || (total > 0 && done >= total)) {
            return { stage: "near", why: "merging", done, total };
        }
        return { stage: done === 0 ? "start" : "middle", why: "swarm", done, total };
    }

    if (msg.steps.some((s) => s.kind === "model" && s.active)) {
        return { stage: "start", why: "loading" };
    }
    const round = msg.roundNow;
    const budget = msg.roundBudget;
    if (round === undefined) return { stage: "start", why: "starting" };
    if (budget !== undefined && round >= budget) {
        return { stage: "near", why: "budget", round, budget };
    }
    const said = msg.progress?.stage;
    if (said) return { stage: said, why: "model", round, budget };
    return { stage: round <= 1 ? "start" : "middle", why: "rounds", round, budget };
}

/** Whether the round's ceiling is worth saying: only in the last stretch.
 *  "Runde 3 von höchstens 20" early on reads as seventeen rounds to go,
 *  when most researches answer long before their ceiling. */
export function showsCeiling(outlook: Outlook): boolean {
    return outlook.round !== undefined && outlook.budget !== undefined
        && outlook.round >= outlook.budget - 2;
}
