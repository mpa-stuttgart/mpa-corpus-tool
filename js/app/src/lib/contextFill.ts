import type { PhaseEvent } from "./agentStream";

/** What a round's prompt is made of, in tokens (backend `graph._ctx_parts`):
 *  the instructions, the tool schemas, the dialog (questions, answers, tool
 *  calls) and what the tools returned. Shares by characters of the measured
 *  total — they add up to `used`. */
export interface ContextParts {
    system: number;
    tools: number;
    dialog: number;
    results: number;
}

/** One entry of the turn's course: a round that opened with `used` tokens,
 *  or a compaction that took the transcript from `before` to `after`. */
export type ContextCourseEntry =
    | { kind: "round"; round: number; used: number }
    | { kind: "compact"; round: number; mode: "stand" | "stub";
        before?: number; after?: number };

/** The local model's context window as the running turn fills it — what the
 *  composer's ring draws and what it opens onto (2026-09-26). */
export interface ContextFill {
    used: number;
    budget: number;
    round: number;
    /** The model the round went to, without the `lokal/` prefix. */
    model: string;
    /** True: the engine counted the prompt; false: the backend estimated it. */
    counted: boolean | null;
    parts: ContextParts | null;
    /** Output tokens the round keeps free for its answer. */
    output: number | null;
    /** The fill at which the transcript is condensed before a round. */
    compactAt: number | null;
    course: ContextCourseEntry[];
}

const num = (v: unknown): number | null => (typeof v === "number" ? v : null);

function readParts(v: unknown): ContextParts | null {
    if (!v || typeof v !== "object") return null;
    const p = v as Record<string, unknown>;
    const system = num(p.system), tools = num(p.tools);
    const dialog = num(p.dialog), results = num(p.results);
    if (system === null || tools === null || dialog === null || results === null) return null;
    return { system, tools, dialog, results };
}

/**
 * The fill after `ev`: a round opening (`llm`/active with the context
 * figures) replaces the reading and adds itself to the course, a compaction
 * adds itself to the course. Anything else leaves it as it was.
 */
export function nextContextFill(prev: ContextFill | null, ev: PhaseEvent): ContextFill | null {
    if (ev.node === "llm" && ev.status === "active"
        && typeof ev.ctx_used === "number" && typeof ev.ctx_budget === "number") {
        const round = ev.round ?? 0;
        const course = (prev?.course ?? []).filter(
            (e) => !(e.kind === "round" && e.round === round));
        course.push({ kind: "round", round, used: ev.ctx_used });
        return {
            used: ev.ctx_used,
            budget: ev.ctx_budget,
            round,
            model: (ev.model ?? "").replace(/^lokal\//, ""),
            counted: typeof ev.ctx_counted === "boolean" ? ev.ctx_counted : null,
            parts: readParts(ev.ctx_parts),
            output: num(ev.ctx_output),
            compactAt: num(ev.ctx_compact_at),
            course,
        };
    }
    if (ev.node === "compact" && ev.status === "done" && prev) {
        return {
            ...prev,
            course: [...prev.course, {
                kind: "compact", round: ev.round ?? 0,
                mode: ev.kind === "stand" ? "stand" : "stub",
                before: num(ev.before_tokens) ?? undefined,
                after: num(ev.after_tokens) ?? undefined,
            }],
        };
    }
    return prev;
}

/** Whole per cent of `part` in `whole`, capped at 100. */
export function percentOf(part: number, whole: number): number {
    if (!whole) return 0;
    return Math.min(100, Math.round((part / whole) * 100));
}
