import { describe, expect, it } from "vitest";
import { ALL, flip, rowsOf, union } from "./aspectLevels";

const levels = [{ id: "full" }, { id: "minimal" }];

describe("rowsOf", () => {
    it("keeps the operator's order, then what the graph serves, then what is held", () => {
        expect(rowsOf(levels, ["minimal", "figures", "full"], ["gone", "minimal"]))
            .toEqual(["full", "minimal", "figures", "gone"]);
    });

    it("never offers everything as a row of its own", () => {
        expect(rowsOf([], ["minimal"], [ALL])).toEqual(["minimal"]);
    });
});

describe("flip", () => {
    const rows = ["minimal", "standard", "full"];

    it("turns one aspect on and off beside the others", () => {
        expect(flip(["minimal"], "full", rows)).toEqual(["full", "minimal"]);
        expect(flip(["full", "minimal"], "minimal", rows)).toEqual(["full"]);
        expect(flip(null, "standard", rows)).toEqual(["standard"]);
    });

    it("lets everything stand alone", () => {
        expect(flip(["minimal"], ALL, rows)).toEqual([ALL]);
        expect(flip([ALL], ALL, rows)).toEqual([]);
    });

    it("reads a click under everything as all but that one", () => {
        expect(flip([ALL], "standard", rows)).toEqual(["full", "minimal"]);
        expect(flip([ALL], "standard", rows, ["minimal"])).toEqual(["full"]);
    });
});

describe("union", () => {
    it("adds what a row says to what it inherits", () => {
        expect(union(["text"], ["figures"])).toEqual(["figures", "text"]);
        expect(union(["text"], null)).toEqual(["text"]);
    });

    it("lets everything swallow the names beside it", () => {
        expect(union(["text"], [ALL])).toEqual([ALL]);
    });
});
