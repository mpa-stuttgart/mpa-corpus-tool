import { describe, expect, it } from "vitest";

import { createHistory } from "./history";

interface Graph { n: string[] }

describe("createHistory", () => {
    it("goes back and forward through recorded states", () => {
        const h = createHistory<Graph>();
        h.reset({ n: ["a"] });
        expect(h.canUndo()).toBe(false);

        h.record({ n: ["a", "b"] });
        h.record({ n: ["a", "b", "c"] });

        expect(h.undo()).toEqual({ n: ["a", "b"] });
        expect(h.undo()).toEqual({ n: ["a"] });
        expect(h.undo()).toBeNull();
        expect(h.redo()).toEqual({ n: ["a", "b"] });
        expect(h.redo()).toEqual({ n: ["a", "b", "c"] });
        expect(h.redo()).toBeNull();
    });

    it("records nothing when the state has not moved", () => {
        // The watcher behind this fires on every keystroke and on every frame
        // of a drag; without this an undo would take back nothing visible.
        const h = createHistory<Graph>();
        h.reset({ n: ["a"] });
        expect(h.record({ n: ["a"] })).toBe(false);
        expect(h.canUndo()).toBe(false);
    });

    it("keeps a copy, not a reference into the live draft", () => {
        const h = createHistory<Graph>();
        const live: Graph = { n: ["a"] };
        h.reset(live);
        h.record({ n: ["a", "b"] });
        live.n.push("mutated");
        expect(h.undo()).toEqual({ n: ["a"] });
    });

    it("abandons the redo branch as soon as a new edit lands", () => {
        const h = createHistory<Graph>();
        h.reset({ n: ["a"] });
        h.record({ n: ["a", "b"] });
        h.undo();
        h.record({ n: ["a", "c"] });
        expect(h.canRedo()).toBe(false);
    });

    it("drops the oldest step at the limit, not the newest", () => {
        const h = createHistory<Graph>(2);
        h.reset({ n: ["0"] });
        h.record({ n: ["1"] });
        h.record({ n: ["2"] });
        h.record({ n: ["3"] });
        expect(h.depth().past).toBe(2);
        expect(h.undo()).toEqual({ n: ["2"] });
        expect(h.undo()).toEqual({ n: ["1"] });
        expect(h.undo()).toBeNull();
    });

    it("forgets both sides on a reset — a switch is not an edit", () => {
        const h = createHistory<Graph>();
        h.reset({ n: ["a"] });
        h.record({ n: ["a", "b"] });
        h.undo();
        h.reset({ n: ["x"] });
        expect(h.canUndo()).toBe(false);
        expect(h.canRedo()).toBe(false);
    });
});
