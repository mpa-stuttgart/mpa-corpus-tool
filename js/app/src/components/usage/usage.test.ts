import { describe, expect, it } from "vitest";
import {
    byModel,
    byPurpose,
    dayShares,
    derived,
    derivedBytes,
    formatBytes,
    formatDuration,
    originalBytes,
    originals,
    periodQuery,
    stepTotals,
    tokenTotal,
    usagePath,
    type StepRow,
    type TokenRow,
} from "./usage";

const UNITS = { d: "d", h: "h", min: "min", s: "s" };

function token(purpose: string, detail: string, model: string, prompt: number, completion: number): TokenRow {
    return { purpose, detail, model, service: "", prompt, completion, calls: 1 };
}

function step(kind: string, over: Partial<StepRow> = {}): StepRow {
    return {
        kind, demand: false, slices: 1, slice_ms: 1000, items: 10,
        item_ms: 900, ms_items: 10, cpu_ms: 0, cpu_items: 0, ...over,
    };
}

describe("the period a usage page asks for", () => {
    const now = new Date("2026-12-16T12:00:00Z");

    it("reaches back from now for the fixed choices", () => {
        expect(periodQuery("24h", now)).toEqual({ from: "2026-12-15T12:00:00.000Z" });
        expect(periodQuery("7d", now)).toEqual({ from: "2026-12-09T12:00:00.000Z" });
    });

    it("counts the last day of a custom period whole", () => {
        expect(periodQuery("custom", now, { from: "2026-12-01", to: "2026-12-03" })).toEqual({
            from: "2026-12-01T00:00:00Z",
            to: "2026-12-04T00:00:00.000Z",
        });
    });

    it("is no period while the days are backwards or missing", () => {
        expect(periodQuery("custom", now, { from: "2026-12-05", to: "2026-12-03" })).toBeNull();
        expect(periodQuery("custom", now, { from: "", to: "2026-12-03" })).toBeNull();
    });

    it("puts from, to and the language into the query", () => {
        expect(usagePath("/api/admin/usage", { from: "a", to: "b" }, "de")).toBe(
            "/api/admin/usage?from=a&to=b&lang=de",
        );
        expect(usagePath("/x", { from: "a" })).toBe("/x?from=a");
    });
});

describe("numbers a person reads", () => {
    it("says bytes in binary units", () => {
        expect(formatBytes(0, "en")).toBe("0 B");
        expect(formatBytes(1023, "en")).toBe("1,023 B");
        expect(formatBytes(1536, "en")).toBe("1.5 KiB");
        expect(formatBytes(250 * 1024 ** 3, "en")).toBe("250 GiB");
        expect(formatBytes(1536, "de")).toBe("1,5 KiB");
    });

    it("says a duration in its two largest units", () => {
        expect(formatDuration(0, UNITS)).toBe("0 s");
        expect(formatDuration(45_000, UNITS)).toBe("45 s");
        expect(formatDuration((2 * 3600 + 13 * 60 + 9) * 1000, UNITS)).toBe("2 h 13 min");
        expect(formatDuration((3 * 86_400 + 4 * 3600 + 59) * 1000, UNITS)).toBe("3 d 4 h");
        expect(formatDuration(3600_000, UNITS)).toBe("1 h");
    });
});

describe("storage", () => {
    const kinds = {
        originals_platform: { bytes: 100, rows: 2 },
        originals_agent: { bytes: 50, rows: 1 },
        item_text: { bytes: 30, rows: 3 },
        vectors: { bytes: 70, rows: 3 },
    };

    it("keeps the originals apart by who holds them", () => {
        expect(originals(kinds).platform.rows).toBe(2);
        expect(originals({}).agent).toEqual({ bytes: 0, rows: 0 });
        expect(originalBytes(kinds)).toBe(150);
    });

    it("lists every derived kind, with zero where a group has none", () => {
        const rows = derived(kinds);
        expect(rows.map((r) => r.kind)).toContain("renditions");
        expect(rows.find((r) => r.kind === "renditions")?.bytes).toBe(0);
        expect(derivedBytes(kinds)).toBe(100);
    });
});

describe("tokens", () => {
    const rows = [
        token("pipeline", "vision.describe", "m1", 100, 10),
        token("pipeline", "vision.describe", "m2", 50, 5),
        token("research", "", "m1", 400, 40),
    ];

    it("sums per purpose, a pipeline step per kind, the largest first", () => {
        expect(byPurpose(rows)).toEqual([
            { key: "research", prompt: 400, completion: 40, calls: 1, estimated: 0 },
            { key: "pipeline:vision.describe", prompt: 150, completion: 15, calls: 2, estimated: 0 },
        ]);
    });

    it("sums per model and in all", () => {
        expect(byModel(rows).map((r) => [r.key, r.prompt])).toEqual([["m1", 500], ["m2", 50]]);
        expect(tokenTotal(rows)).toEqual({ key: "all", prompt: 550, completion: 55, calls: 3, estimated: 0 });
        expect(tokenTotal([])).toEqual({ key: "all", prompt: 0, completion: 0, calls: 0, estimated: 0 });
    });

    it("keeps what was only estimated apart, wherever it is summed", () => {
        const guessed = { ...token("pipeline", "pdf:blocks_vlm", "paddleocr-vl", 800, 40), estimated_prompt: 800, estimated_completion: 40 };
        const mixed = [...rows, guessed];
        expect(tokenTotal(mixed).estimated).toBe(840);
        expect(byModel(mixed).find((r) => r.key === "paddleocr-vl")?.estimated).toBe(840);
        expect(byModel(mixed).find((r) => r.key === "m1")?.estimated).toBe(0);
    });
});

describe("the pipeline", () => {
    it("adds the step kinds up, CPU only where it was measured", () => {
        const total = stepTotals([step("a"), step("b", { cpu_ms: 500, cpu_items: 4 })]);
        expect(total.slice_ms).toBe(2000);
        expect(total.items).toBe(20);
        expect(total.cpu_items).toBe(4);
    });

    it("draws each day against the busiest", () => {
        expect(dayShares([{ day: "a", wall_ms: 50 }, { day: "b", wall_ms: 100 }])).toEqual([0.5, 1]);
        expect(dayShares([{ day: "a", wall_ms: 0 }])).toEqual([0]);
    });
});
