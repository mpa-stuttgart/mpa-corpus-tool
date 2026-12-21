import { describe, expect, it } from "vitest";
import { ANCHOR_GAP, followStep, followTarget } from "./followScroll";

describe("following a streaming turn", () => {
    it("heads for the end while no answer streams", () => {
        expect(followTarget({ bottom: 900, anchor: null, scrollTop: 400 })).toBe(900);
    });

    it("holds on the answer's first line instead of chasing its last", () => {
        // The answer starts 300 px into the view; the conversation runs on
        // far below it.
        expect(followTarget({ bottom: 2000, anchor: 700, scrollTop: 400 })).toBe(700 - ANCHOR_GAP);
        // While the answer is still short, the end comes first.
        expect(followTarget({ bottom: 500, anchor: 700, scrollTop: 400 })).toBe(500);
    });

    it("follows a reader who went below the hold on to the end", () => {
        expect(followTarget({ bottom: 2000, anchor: 700, scrollTop: 900 })).toBe(2000);
    });

    it("glides: a share of the way per frame, never up", () => {
        const step = followStep(0, 100);
        expect(step).toBeGreaterThan(0);
        expect(step).toBeLessThan(100);
        expect(followStep(100, 40)).toBe(100);
        expect(followStep(99.5, 100)).toBe(99.5);
    });

    it("jumps for a reader who asked for less motion", () => {
        expect(followStep(0, 100, true)).toBe(100);
    });

    it("arrives", () => {
        let top = 0;
        for (let i = 0; i < 200 && top !== 300; i++) top = followStep(top, 300);
        expect(top).toBe(300);
    });
});
