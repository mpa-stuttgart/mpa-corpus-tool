import { describe, expect, it } from "vitest";
import { ALL } from "@/components/projects/aspectLevels";
import { levelRows, picked, pickLevel } from "./comparisonLevels";

const LEVELS = [{ id: "minimal" }, { id: "standard" }, { id: "full" }, { id: "draft" }];
const SERVED = ["full", "minimal", "standard", "figures"];
const ROWS = ["minimal", "standard", "full", "figures"];

describe("the levels a column can be limited to", () => {
    it("are the ones its state serves, in the operator's order, then the rest", () => {
        // `draft` is a level the graph does not serve: not on offer.
        expect(levelRows(LEVELS, SERVED)).toEqual(ROWS);
    });

    it("keep a level the column holds that its state no longer serves", () => {
        expect(levelRows(LEVELS, ["minimal"], ["standard"])).toEqual(["minimal", "standard"]);
    });
});

describe("a click on a level", () => {
    it("leaves every other one when the column read everything", () => {
        expect(pickLevel(null, "full", ROWS)).toEqual(["figures", "minimal", "standard"]);
    });

    it("toggles one when the column is limited", () => {
        expect(pickLevel(["minimal"], "standard", ROWS)).toEqual(["minimal", "standard"]);
        expect(pickLevel(["minimal", "standard"], "standard", ROWS)).toEqual(["minimal"]);
    });

    it("never leaves nothing: the last level stays", () => {
        expect(pickLevel(["minimal"], "minimal", ROWS)).toEqual(["minimal"]);
        expect(pickLevel(null, "minimal", ["minimal"])).toBeNull();
    });

    it("is everything again once every level is ticked", () => {
        expect(pickLevel(["minimal", "standard", "figures"], "full", ROWS)).toBeNull();
    });

    it("on everything goes back to as computed", () => {
        expect(pickLevel(["minimal"], ALL, ROWS)).toBeNull();
    });
});

describe("what is ticked", () => {
    it("is every level and everything while the column reads everything", () => {
        expect(picked(null, "minimal")).toBe(true);
        expect(picked(null, ALL)).toBe(true);
    });

    it("is the column's levels, not everything, once it is limited", () => {
        expect(picked(["minimal"], "minimal")).toBe(true);
        expect(picked(["minimal"], "full")).toBe(false);
        expect(picked(["minimal"], ALL)).toBe(false);
    });
});
