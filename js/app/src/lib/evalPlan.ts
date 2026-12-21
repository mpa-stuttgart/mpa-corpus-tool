import { crossCount, judgeCallCount, ROUGH_ITEM_S, ROUGH_JUDGE_CALL_S } from "./eval";
import { etaParts } from "./eta";
import type { EvalRunCreate } from "@/stores/evalLab";

/**
 * The comparison-run planner's model — everything about a plan that is not
 * pixels: the column/judge shapes the editor edits, the fixed-topology
 * canvas layout, the payload the create endpoint takes and the honest
 * preview. Here rather than in the components so it is testable (the web
 * suite has no DOM).
 *
 * The lab is STRICTLY LOCAL (decision 2026-08-17): columns and judge name
 * local models only.
 */

export interface PlanColumn {
    /** Client-side key, stable across edits (not the server id). */
    key: number;
    model: string;
    /** Data state (pipeline id); null = the primary one. */
    configId: number | null;
    think: boolean;
    /** Custom display label; "" = the automatic one. */
    label: string;
}

export interface PlanJudge {
    enabled: boolean;
    /** Local model name. */
    model: string;
    guidance: string;
}

export function emptyJudge(): PlanJudge {
    return { enabled: false, model: "", guidance: "" };
}

let columnKey = 1;
export function newColumn(model = "", configId: number | null = null): PlanColumn {
    return { key: columnKey++, model, configId, think: true, label: "" };
}

/** A fresh column with the source's settings — the ceteris-paribus move:
 *  copy, then change the one variable under test. The label is not copied
 *  (two identical names would hide which is which; the automatic label
 *  keeps them apart). */
export function duplicateColumn(source: PlanColumn): PlanColumn {
    return { ...source, key: columnKey++, label: "" };
}

/** The dimensions a variant fan-out crosses. Each list must be non-empty —
 *  a dimension nobody varies carries the base column's single value. */
export interface VariantAxes {
    models: string[];
    configIds: (number | null)[];
    think: boolean[];
}

/**
 * The factorial design: one column per point of models x data states x
 * thinking, everything else inherited from the base column.
 */
export function expandVariants(base: PlanColumn, axes: VariantAxes): PlanColumn[] {
    const out: PlanColumn[] = [];
    for (const model of axes.models) {
        for (const configId of axes.configIds) {
            for (const think of axes.think) {
                out.push({ ...base, key: columnKey++, model, configId,
                           think, label: "" });
            }
        }
    }
    return out;
}

/**
 * Keys of the columns whose automatic label would not tell them apart: same
 * model, same data state, no custom label. The backend names a column
 * "model · state" — when thinking is the varied dimension, two leaderboard
 * rows would read identically, so the planner spells the difference into an
 * explicit label for exactly these columns.
 */
export function ambiguousColumnKeys(columns: PlanColumn[]): Set<number> {
    const byIdentity = new Map<string, PlanColumn[]>();
    for (const c of columns) {
        if (c.label.trim()) continue;
        const identity = `${c.model}|${c.configId ?? "active"}`;
        byIdentity.set(identity, [...(byIdentity.get(identity) ?? []), c]);
    }
    const out = new Set<number>();
    for (const group of byIdentity.values()) {
        if (group.length > 1) for (const c of group) out.add(c.key);
    }
    return out;
}

/* --- layout ---------------------------------------------------------------
 *
 * The plan graph has a FIXED topology — catalog feeds every column, every
 * column feeds the judge (or, judge off, the result), the judge feeds the
 * result. So the layout is arithmetic, not a solver: four lanes left to
 * right, the columns stacked in the middle, single nodes vertically centred
 * on the stack.
 */

export const PLAN_NODE_W = 256;
export const PLAN_ROW_PITCH = 128;
export const PLAN_LANE_GAP = 120;

/** The backend's MAX_CONFIGS — mirrored so the planner says it before the
 *  create endpoint has to. */
export const MAX_PLAN_COLUMNS = 16;

export interface PlanPosition { x: number; y: number }

export function planLayout(columns: number): {
    catalog: PlanPosition;
    columns: PlanPosition[];
    judge: PlanPosition;
    result: PlanPosition;
} {
    const n = Math.max(1, columns);
    const centerY = ((n - 1) * PLAN_ROW_PITCH) / 2;
    const lane = (i: number) => i * (PLAN_NODE_W + PLAN_LANE_GAP);
    return {
        catalog: { x: lane(0), y: centerY },
        columns: Array.from({ length: columns }, (_, i) => ({
            x: lane(1), y: i * PLAN_ROW_PITCH,
        })),
        judge: { x: lane(2), y: centerY },
        result: { x: lane(3), y: centerY },
    };
}

/* --- payload --------------------------------------------------------------- */

export interface PlanFrame {
    catalogId: number;
    name: string;
    columns: PlanColumn[];
    judge: PlanJudge;
    filters: Record<string, unknown>;
    budgetMin: number;
    /** The adopted pipeline id — a column pointing at it sends null. */
    activeConfigId: number | null;
}

export function buildPayload(plan: PlanFrame): EvalRunCreate {
    const configs = plan.columns.map((c) => ({
        model: c.model,
        config_id: c.configId === plan.activeConfigId ? null : c.configId,
        think: c.think,
        label: c.label.trim() || undefined,
    }));
    const out: EvalRunCreate = {
        catalog_id: plan.catalogId,
        name: plan.name.trim(),
        configs,
        item_budget_s: plan.budgetMin ? plan.budgetMin * 60 : null,
    };
    if (plan.judge.enabled && plan.judge.model) {
        out.judge = {
            model: plan.judge.model,
            guidance: plan.judge.guidance.trim() || null,
        };
    }
    if (Object.keys(plan.filters).length) out.filters = plan.filters;
    return out;
}

/* --- preview --------------------------------------------------------------- */

export interface PlanEstimate {
    items: number;
    judgeCalls: number;
    eta: { unit: "h" | "min" | "s"; value: string } | null;
}

export function planEstimate(
    plan: Pick<PlanFrame, "columns" | "judge">,
    questions: number, gtQuestions: number, locale = "de-DE",
): PlanEstimate {
    const items = crossCount(plan.columns.length, 1, questions);
    const judgeCalls = plan.judge.enabled && plan.judge.model
        ? judgeCallCount(gtQuestions, questions, plan.columns.length) : 0;
    return {
        items, judgeCalls,
        eta: etaParts(items * ROUGH_ITEM_S + judgeCalls * ROUGH_JUDGE_CALL_S,
                      locale),
    };
}

/* --- validation ------------------------------------------------------------ */

export interface PlanProblem {
    /** i18n key under evalLab.plan.problem */
    key: string;
    params?: Record<string, unknown>;
}

/** What still blocks the start — rendered next to the button, one line each.
 *  Mirrors the backend's refusals so nobody meets them as an HTTP 400. */
export function planProblems(plan: PlanFrame, questions: number): PlanProblem[] {
    const problems: PlanProblem[] = [];
    if (!plan.catalogId || questions <= 0) problems.push({ key: "noCatalog" });
    if (!plan.columns.length) problems.push({ key: "noColumns" });
    if (plan.columns.length > MAX_PLAN_COLUMNS) {
        problems.push({ key: "tooManyColumns",
                        params: { max: MAX_PLAN_COLUMNS,
                                  n: plan.columns.length } });
    }
    if (plan.columns.some((c) => !c.model.trim())) {
        problems.push({ key: "columnModel" });
    }
    if (plan.judge.enabled && !plan.judge.model) {
        problems.push({ key: "judgeModel" });
    }
    return problems;
}
