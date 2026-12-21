/**
 * How long a research turn took, and where the time went — for the comparison
 * tool only.
 *
 * Everywhere else the interface shows no durations ("The interface shows
 * no durations"): beside an answer, a time is decoration, and a counter makes
 * a working research look slow. In the comparison the time IS one of the
 * things compared — two models, two runs, two levels on the same question —
 * so there it stands ("A comparison measures how long"), like the average per
 * configuration of the catalog side always did.
 *
 * The total is the page's own clock (`AgentMessage.elapsedMs`); the parts come
 * from the steps, which have carried their seconds in the stream all along.
 */
import type { InjectionKey } from "vue";
import type { AgentMessage } from "@/composables/useAgent";

/** Provided by a surface whose step rows say how long each step took — the
 *  comparison panel. Unprovided, a step row shows no time. */
export const SHOW_DURATIONS: InjectionKey<boolean> = Symbol("show-durations");

export interface TurnTiming {
    /** The whole turn, ms. */
    total: number;
    /** Loading the answering model into a GPU first (cold start), seconds. */
    load: number;
    /** The model's reasoning, seconds. */
    thought: number;
    /** The tool calls, seconds, and how many there were. */
    tools: number;
    calls: number;
}

/**
 * A duration as a person compares it: milliseconds under a second (a keyword
 * search is a few of them, and "0,0 s" would say it took nothing), a decimal
 * under ten seconds (where a tenth still tells two columns apart), whole
 * seconds under a minute, then minutes with their seconds, then hours with
 * their minutes.
 */
export function formatElapsed(ms: number, locale = "de-DE"): string {
    const seconds = Math.max(0, ms) / 1000;
    if (seconds < 1) return `${Math.round(seconds * 1000)} ms`;
    if (seconds < 10) {
        const value = new Intl.NumberFormat(locale, {
            minimumFractionDigits: 1, maximumFractionDigits: 1,
        }).format(Math.floor(seconds * 10) / 10);
        return `${value} s`;
    }
    const whole = Math.floor(seconds);
    if (whole < 60) return `${whole} s`;
    const minutes = Math.floor(whole / 60);
    if (minutes < 60) return `${minutes} min ${String(whole % 60).padStart(2, "0")} s`;
    return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")} min`;
}

/** Where a settled turn's time went; null while it has no total (a turn
 *  still running, or one stored before turns were timed). */
export function turnTiming(message: AgentMessage): TurnTiming | null {
    if (message.elapsedMs === undefined) return null;
    const out: TurnTiming = { total: message.elapsedMs, load: 0, thought: 0,
                              tools: 0, calls: 0 };
    for (const step of message.steps) {
        if (step.kind === "model") out.load += step.durationS ?? 0;
        else if (step.kind === "thinking") out.thought += step.durationS ?? 0;
        else if (step.kind === "tool" && step.durationS !== undefined) {
            out.tools += step.durationS;
            out.calls += 1;
        }
    }
    return out;
}
