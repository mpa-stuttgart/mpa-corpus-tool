import { describe, expect, it } from "vitest";
import { etaParts, pct } from "./eta";

describe("pct", () => {
    it("clamps and handles a zero total", () => {
        expect(pct(0, 0)).toBe(0);
        expect(pct(5, 10)).toBe(50);
        expect(pct(20, 10)).toBe(100);
    });
});

describe("etaParts", () => {
    it("picks the unit a person reads at a glance", () => {
        expect(etaParts(40)).toEqual({ unit: "s", value: "40" });
        expect(etaParts(300)).toEqual({ unit: "min", value: "5" });
        expect(etaParts(11520)).toEqual({ unit: "h", value: "3,2" });
    });

    it("formats the number in the caller's locale", () => {
        expect(etaParts(11520, "en-US")).toEqual({ unit: "h", value: "3.2" });
    });

    it("says nothing rather than something wrong", () => {
        expect(etaParts(null)).toBeNull();
        expect(etaParts(0)).toBeNull();
        expect(etaParts(-5)).toBeNull();
    });
});
