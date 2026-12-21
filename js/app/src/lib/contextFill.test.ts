import { describe, expect, it } from "vitest";
import recording from "./stagedStreamRecording.json";
import { nextContextFill, percentOf, type ContextFill } from "./contextFill";
import type { PhaseEvent } from "./agentStream";

type Raw = Record<string, unknown>;
const scenes = recording.scenes as unknown as Record<string, Raw[]>;

/** Every phase event of a scene through the reducer, the way useAgent does. */
function replay(scene: string): ContextFill | null {
    let fill: ContextFill | null = null;
    for (const raw of scenes[scene]) {
        if (raw.type === "phase") fill = nextContextFill(fill, raw as unknown as PhaseEvent);
    }
    return fill;
}

describe("the context ring reads what the backend sends", () => {
    it("reads every figure of a recorded round, and the parts add up", () => {
        const withRounds = Object.keys(scenes).filter((s) => scenes[s].some(
            (raw) => raw.node === "llm" && raw.status === "active"));
        expect(withRounds.length).toBeGreaterThan(0);
        for (const scene of withRounds) {
            const fill = replay(scene)!;
            expect(fill.budget).toBeGreaterThan(0);
            expect(fill.model).not.toMatch(/^lokal\//);
            expect(typeof fill.counted).toBe("boolean");
            expect(fill.output).toBeGreaterThan(0);
            expect(fill.compactAt).toBeGreaterThan(0);
            expect(fill.compactAt!).toBeLessThan(fill.budget);
            const p = fill.parts!;
            expect(p.system + p.tools + p.dialog + p.results).toBe(fill.used);
            expect(fill.course.at(-1)).toEqual(
                { kind: "round", round: fill.round, used: fill.used });
        }
    });

    it("keeps the course of the turn: rounds and the compaction between them", () => {
        const round = (n: number, used: number): PhaseEvent => ({
            type: "phase", node: "llm", status: "active", round: n,
            model: "lokal/qwen", ctx_used: used, ctx_budget: 10000,
        });
        let fill: ContextFill | null = null;
        fill = nextContextFill(fill, round(1, 2000));
        fill = nextContextFill(fill, round(2, 7500));
        fill = nextContextFill(fill, {
            type: "phase", node: "compact", status: "done", round: 3,
            kind: "stand", before_tokens: 7600, after_tokens: 3100,
        });
        fill = nextContextFill(fill, round(3, 3300));
        expect(fill!.used).toBe(3300);
        expect(fill!.course).toEqual([
            { kind: "round", round: 1, used: 2000 },
            { kind: "round", round: 2, used: 7500 },
            { kind: "compact", round: 3, mode: "stand", before: 7600, after: 3100 },
            { kind: "round", round: 3, used: 3300 },
        ]);
        // An old backend without the detail still draws the ring.
        expect(fill!.parts).toBeNull();
        expect(fill!.counted).toBeNull();
    });

    it("ignores what is not about the window", () => {
        expect(nextContextFill(null, { type: "phase", node: "tool", status: "active" })).toBeNull();
        expect(nextContextFill(null, { type: "phase", node: "compact", status: "done" })).toBeNull();
        expect(percentOf(5, 0)).toBe(0);
        expect(percentOf(20000, 10000)).toBe(100);
    });
});
