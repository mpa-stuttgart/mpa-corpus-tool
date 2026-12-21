import { describe, expect, it } from "vitest";
import { sideFor } from "./sideCard";

describe("sideFor", () => {
    it("puts the card to the right when it fits there", () => {
        expect(sideFor({ left: 400, right: 900 }, 1366, 288)).toBe("right");
    });

    it("falls back to the left for a panel in the right corner", () => {
        expect(sideFor({ left: 900, right: 1300 }, 1366, 288)).toBe("left");
    });

    it("goes below when neither side has room", () => {
        expect(sideFor({ left: 16, right: 384 }, 400, 288)).toBe("below");
    });
});
