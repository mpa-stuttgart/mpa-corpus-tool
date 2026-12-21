import { describe, expect, it } from "vitest";
import { createLayoutStorage, restorable, writable } from "./layoutStorage";

/**
 * A column dragged too small folds to its rail, and the splitter saves the
 * layout it last drew — with that panel at 0. Restored, the panel would mount
 * folded and fold again at once: a column that can never be opened. These pin
 * that a folded layout is neither written nor read.
 */
const entry = (layout: number[]) => ({ expandToSizes: {}, layout });
const state = (layouts: Record<string, number[]>) =>
    JSON.stringify(Object.fromEntries(Object.entries(layouts).map(([k, l]) => [k, entry(l)])));

describe("column layout storage", () => {
    it("reads an ordinary layout back as it was", () => {
        const raw = state({ "agent,sources": [30, 70] });
        expect(JSON.parse(restorable(raw)!)).toEqual(JSON.parse(raw));
    });

    it("does not restore a layout with a folded panel", () => {
        expect(restorable(state({ "agent,sources": [0, 100] }))).toBeNull();
        const mixed = JSON.parse(restorable(state({ a: [0, 100], b: [40, 60] }))!);
        expect(Object.keys(mixed)).toEqual(["b"]);
    });

    it("keeps the last good layout instead of writing a folded one", () => {
        const stored = state({ "agent,sources": [30, 70] });
        const next = state({ "agent,sources": [0, 100] });
        expect(JSON.parse(writable(next, stored))).toEqual(JSON.parse(stored));
    });

    it("writes nothing for a folded layout it has no good one for", () => {
        expect(JSON.parse(writable(state({ a: [0, 100] }), null))).toEqual({});
    });

    it("survives broken or missing storage", () => {
        expect(restorable("{not json")).toBeNull();
        const store = createLayoutStorage(null);
        expect(store.getItem("x")).toBeNull();
        expect(() => store.setItem("x", "{}")).not.toThrow();
        const throwing = createLayoutStorage({
            getItem: () => { throw new Error("blocked"); },
            setItem: () => { throw new Error("blocked"); },
        });
        expect(throwing.getItem("x")).toBeNull();
        expect(() => throwing.setItem("x", "{}")).not.toThrow();
    });

    it("round-trips through a backend", () => {
        const data = new Map<string, string>();
        const store = createLayoutStorage({
            getItem: (k) => data.get(k) ?? null,
            setItem: (k, v) => void data.set(k, v),
        });
        store.setItem("g", state({ p: [25, 75] }));
        store.setItem("g", state({ p: [0, 100] }));
        expect(JSON.parse(store.getItem("g")!).p.layout).toEqual([25, 75]);
    });
});
