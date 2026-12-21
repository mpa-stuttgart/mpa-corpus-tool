import { describe, expect, it } from "vitest";
import { crossCount, estimateParts, judgeCallCount, sourceHighlight } from "./eval";

describe("crossCount", () => {
    it("multiplies models, data states and questions", () => {
        expect(crossCount(3, 2, 40)).toBe(240);
        expect(crossCount(0, 2, 40)).toBe(0);
    });
});

describe("judgeCallCount", () => {
    it("grades every answer of a ground-truth question", () => {
        // 10 GT questions x 4 configs, 30 open questions x 2 listwise passes.
        expect(judgeCallCount(10, 40, 4)).toBe(100);
    });
    it("has nothing to rank with a single configuration", () => {
        expect(judgeCallCount(10, 40, 1)).toBe(10);
    });
    it("never counts more ground-truth questions than there are", () => {
        expect(judgeCallCount(99, 5, 2)).toBe(10);
    });
});

describe("estimateParts", () => {
    it("scales to hours for a real overnight run", () => {
        const parts = estimateParts(240, 100);
        expect(parts?.unit).toBe("h");
    });
    it("returns null for an empty run", () => {
        expect(estimateParts(0, 0)).toBeNull();
    });
});

describe("sourceHighlight", () => {
    it("keeps usable terms and caps the list", () => {
        const terms = Array.from({ length: 20 }, (_, i) => `begriff${i}`);
        expect(sourceHighlight({ matches: terms })).toHaveLength(16);
        expect(sourceHighlight({ matches: ["a", "ok"] })).toEqual(["ok"]);
        expect(sourceHighlight({})).toEqual([]);
    });
});
