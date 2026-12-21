import { etaParts } from "./eta";

/**
 * Pure helpers of the catalog-run surface — here rather than in the
 * components so they are testable (the web suite has no DOM).
 */

/** Items a run will materialize: models x data states x questions. */
export function crossCount(models: number, states: number, questions: number): number {
    return Math.max(0, models) * Math.max(0, states) * Math.max(0, questions);
}

/**
 * Judge calls of one pass: one per answer where a ground truth exists, two
 * listwise passes per remaining question — provided there are at least two
 * configurations to rank against each other.
 */
export function judgeCallCount(gtQuestions: number, totalQuestions: number, configs: number): number {
    const gt = Math.min(gtQuestions, totalQuestions) * configs;
    const rank = configs >= 2 ? (totalQuestions - Math.min(gtQuestions, totalQuestions)) * 2 : 0;
    return gt + rank;
}

/** Per-item wall-clock guess before a run has its own measurement. */
export const ROUGH_ITEM_S = 90;
export const ROUGH_JUDGE_CALL_S = 25;

/** The "roughly ~6 h" part of the creation preview. */
export function estimateParts(
    items: number, judgeCalls: number, locale = "de-DE",
): { unit: "h" | "min" | "s"; value: string } | null {
    return etaParts(items * ROUGH_ITEM_S + judgeCalls * ROUGH_JUDGE_CALL_S, locale);
}

/** Highlight terms for the PDF peek: the source's own matched terms, falling
 *  back to nothing (an unmatched source still opens the right page). */
export function sourceHighlight(source: { matches?: string[] | null }): string[] {
    return (source.matches ?? []).filter((m) => m && m.length >= 2).slice(0, 16);
}

/** Which review verdicts a question can take — one place, both for the vote
 *  bar and for guarding stale server data. */
export const REVIEW_VERDICTS = ["pick", "tie", "none"] as const;
