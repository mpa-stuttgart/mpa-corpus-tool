import { describe, expect, it } from "vitest";
import {
    ambiguousColumnKeys, buildPayload, duplicateColumn,
    emptyJudge, expandVariants, newColumn,
    planEstimate, planLayout, planProblems,
    MAX_PLAN_COLUMNS, PLAN_ROW_PITCH,
    type PlanFrame,
} from "./evalPlan";

function frame(overrides: Partial<PlanFrame> = {}): PlanFrame {
    return {
        catalogId: 1, name: "Nachtlauf", columns: [newColumn("qwen3:32b")],
        judge: emptyJudge(), filters: {},
        budgetMin: 15, activeConfigId: 1, ...overrides,
    };
}

describe("planLayout", () => {
    it("stacks the columns and centres the single nodes on the stack", () => {
        const layout = planLayout(3);
        expect(layout.columns.map((p) => p.y))
            .toEqual([0, PLAN_ROW_PITCH, 2 * PLAN_ROW_PITCH]);
        expect(layout.catalog.y).toBe(PLAN_ROW_PITCH);
        expect(layout.judge.y).toBe(PLAN_ROW_PITCH);
        // Four lanes, strictly left to right.
        expect(layout.catalog.x).toBeLessThan(layout.columns[0].x);
        expect(layout.columns[0].x).toBeLessThan(layout.judge.x);
        expect(layout.judge.x).toBeLessThan(layout.result.x);
    });
});

describe("duplicateColumn", () => {
    it("copies the settings under a fresh key and drops the custom label", () => {
        const base = { ...newColumn("qwen3:32b", 2), think: false,
                       label: "Referenz" };
        const copy = duplicateColumn(base);
        expect(copy.key).not.toBe(base.key);
        expect(copy.label).toBe("");
        expect(copy).toMatchObject({ model: "qwen3:32b", configId: 2,
                                     think: false });
    });
});

describe("expandVariants", () => {
    it("crosses models x data states x thinking, inheriting the rest", () => {
        const base = { ...newColumn("qwen3:32b", 1), label: "Basis" };
        const out = expandVariants(base, {
            models: ["qwen3:32b", "nemotron3:33b"],
            configIds: [1, 2],
            think: [true, false],
        });
        expect(out).toHaveLength(8);
        expect(new Set(out.map((c) => c.key)).size).toBe(8);
        expect(out.every((c) => c.label === "")).toBe(true);
        expect(out.filter((c) => c.model === "nemotron3:33b"
            && c.configId === 2 && !c.think)).toHaveLength(1);
    });
});

describe("ambiguousColumnKeys", () => {
    it("flags columns whose automatic name would collide", () => {
        const a = newColumn("qwen3:8b", 1);
        const b = { ...newColumn("qwen3:8b", 1), think: false };
        const c = newColumn("qwen3:8b", 2);         // other state — distinct
        const d = { ...newColumn("qwen3:8b", 1), label: "Referenz" };
        const keys = ambiguousColumnKeys([a, b, c, d]);
        expect(keys).toEqual(new Set([a.key, b.key]));
    });

    it("is empty when every column names a different point", () => {
        expect(ambiguousColumnKeys([newColumn("a", 1), newColumn("b", 1)]).size)
            .toBe(0);
    });
});

describe("buildPayload", () => {
    it("builds strictly local configs — no provider, no external block", () => {
        const payload = buildPayload(frame({
            columns: [newColumn("qwen3:32b", 2),
                      { ...newColumn("nemotron3:33b", 1), think: false }],
        }));
        expect(payload.configs[0]).toMatchObject({
            model: "qwen3:32b", config_id: 2, think: true,
        });
        expect(payload.configs[1]).toMatchObject({
            model: "nemotron3:33b", think: false,
        });
        expect("tool_groups" in payload.configs[1]).toBe(false);
        expect("provider" in payload.configs[0]).toBe(false);
        expect("external" in payload).toBe(false);
    });

    it("sends null for the adopted data state", () => {
        const payload = buildPayload(frame({
            columns: [newColumn("qwen3:32b", 1)], activeConfigId: 1,
        }));
        expect(payload.configs[0].config_id).toBeNull();
    });

    it("carries the judge block with the trimmed guidance", () => {
        const payload = buildPayload(frame({
            judge: { enabled: true, model: "qwen3:32b",
                     guidance: "  Normbezüge gewichten.  " },
        }));
        expect(payload.judge).toEqual({
            model: "qwen3:32b",
            guidance: "Normbezüge gewichten.",
        });
    });
});

describe("planEstimate", () => {
    it("counts items and judge calls", () => {
        const est = planEstimate({
            columns: [newColumn("qwen3:32b"), newColumn("nemotron3:33b")],
            judge: { enabled: true, model: "qwen3:32b", guidance: "" },
        }, 10, 4);
        expect(est.items).toBe(20);
        // 4 GT questions x 2 configs + 6 ranked questions x 2 passes.
        expect(est.judgeCalls).toBe(20);
        expect(est.eta).not.toBeNull();
    });
});

describe("planProblems", () => {
    it("mirrors the backend's refusals before the request", () => {
        const problems = planProblems(frame({
            columns: [newColumn("qwen3:32b"), newColumn("")],
            judge: { enabled: true, model: "", guidance: "" },
        }), 10).map((p) => p.key);
        expect(problems).toContain("columnModel");
        expect(problems).toContain("judgeModel");
    });

    it("is empty for a plain local plan", () => {
        expect(planProblems(frame(), 10)).toEqual([]);
    });

    it("mirrors the backend's configuration ceiling", () => {
        const columns = Array.from({ length: MAX_PLAN_COLUMNS + 1 },
                                   () => newColumn("qwen3:32b"));
        const problems = planProblems(frame({ columns }), 10);
        expect(problems.map((p) => p.key)).toEqual(["tooManyColumns"]);
        expect(problems[0].params).toMatchObject({ max: MAX_PLAN_COLUMNS,
                                                   n: MAX_PLAN_COLUMNS + 1 });
    });
});
