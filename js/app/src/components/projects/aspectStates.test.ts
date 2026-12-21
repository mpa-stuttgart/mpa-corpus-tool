import { describe, expect, it } from "vitest";

import {
    chipState,
    inheritedNames,
    shortName,
    sourceScope,
    toggle,
    unanswered,
} from "./aspectStates";

/**
 *  The reading of one row of aspect chips. The sets come from the server; what
 *  is tested here is that INHERITED stays its own answer — a person must not be
 *  offered a control that cannot do anything.
 */

describe("chipState", () => {
    it("tells what the row says from what it ends up with", () => {
        expect(chipState("text", ["text"], ["text"])).toBe("own");
        expect(chipState("text", null, ["text"])).toBe("inherited");
        expect(chipState("text", [], ["text"])).toBe("inherited");
        expect(chipState("figures", ["text"], ["text"])).toBe("off");
    });

    it("calls a row's own answer its own even when something above agrees", () => {
        // Both say `text`. It is still editable here — clearing it leaves the
        // inherited one, which is a real and different state.
        expect(chipState("text", ["text"], ["text", "figures"])).toBe("own");
    });
});

describe("inheritedNames", () => {
    it("is what holds for the row because something above says so", () => {
        expect(inheritedNames(["figures"], ["figures", "text"])).toEqual(["text"]);
        expect(inheritedNames(null, ["text"])).toEqual(["text"]);
        expect(inheritedNames(["text"], ["text"])).toEqual([]);
    });
});

describe("unanswered", () => {
    it("tells nobody chose from chosen to be nothing", () => {
        // The state that looks like success: almost nothing is computed and no
        // error says so.
        expect(unanswered(null, [])).toBe(true);
        // A decision, and it gets no warning line.
        expect(unanswered([], [])).toBe(false);
        // Nothing of its own, but it inherits — so the question was answered
        // above it.
        expect(unanswered(null, ["text"])).toBe(false);
    });
});

describe("toggle", () => {
    it("adds and removes in the row's OWN set, sorted", () => {
        expect(toggle(null, "text")).toEqual(["text"]);
        expect(toggle(["text"], "figures")).toEqual(["figures", "text"]);
        expect(toggle(["figures", "text"], "text")).toEqual(["figures"]);
    });

    it("does not mutate what it was given", () => {
        const before = ["text"];
        toggle(before, "figures");
        expect(before).toEqual(["text"]);
    });
});

describe("shortName", () => {
    it("shows the bare name of a namespaced aspect", () => {
        expect(shortName("pdf/vlm-text")).toBe("vlm-text");
        expect(shortName("text")).toBe("text");
    });
});

describe("sourceScope", () => {
    it("reads an ordinary row as it always was", () => {
        expect(sourceScope(["full"], ["minimal"], null))
            .toEqual({ own: ["full"], inherited: ["minimal"], follows: false });
    });

    it("makes the source's set the row's own while nobody chose", () => {
        // The server sends the source's set inside the resolved one, so it
        // arrives as "inherited" and is taken back out: it is the row's to change.
        expect(sourceScope(null, ["minimal", "full"], ["minimal"]))
            .toEqual({ own: ["minimal"], inherited: ["full"], follows: true });
    });

    it("lets a choice on the file stand for the source, lower or higher", () => {
        expect(sourceScope([], ["full"], ["minimal"]))
            .toEqual({ own: [], inherited: ["full"], follows: false });
        expect(sourceScope(["*"], [], ["minimal"]))
            .toEqual({ own: ["*"], inherited: [], follows: false });
    });

    it("keeps an empty source set an answer", () => {
        expect(sourceScope(null, [], [])).toEqual({ own: [], inherited: [], follows: true });
    });
});
