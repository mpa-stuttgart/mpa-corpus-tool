import { describe, expect, it } from "vitest"

import {
    ALL,
    channelNames,
    withChannel,
    declaredNames,
    isDimmed,
    isInherited,
    nodeState,
    ownerOf,
    shortName,
    states,
    summarise,
    toggle,
} from "./aspects"

/**
 *  The canvas half of the aspect selector. The gate itself comes from the
 *  server; what is tested here is the intersection and the three states — and
 *  above all that `always` stays its own answer, because it is the one a person
 *  is actually hunting for.
 */

describe("nodeState", () => {
    it("lets everything open every gate that can be opened", () => {
        expect(nodeState(["figures"], [ALL])).toBe("runs")
        expect(nodeState([], [ALL])).toBe("off")
        expect(nodeState(null, [ALL])).toBe("always")
    })

    it("calls a node nothing gates `always`", () => {
        expect(nodeState(null, ["text"])).toBe("always")
        expect(nodeState(undefined, [])).toBe("always")
    })

    it("is an OR over the selection", () => {
        expect(nodeState(["text", "figures"], ["figures"])).toBe("runs")
        expect(nodeState(["text", "figures"], ["figures", "other"])).toBe("runs")
        expect(nodeState(["text", "figures"], ["other"])).toBe("off")
    })

    it("leaves a gated node off when nothing is chosen", () => {
        expect(nodeState(["text"], [])).toBe("off")
    })

    it("treats an EMPTY gate as off rather than always", () => {
        // Not the same as `null`: an empty gate is a node whose aspects nobody
        // grants, which computes nothing. `null` is a node nobody gates, which
        // computes everything. Collapsing the two would draw a dead step as a
        // permanently running one.
        expect(nodeState([], ["text"])).toBe("off")
    })

    it("accepts a Set as well as a list", () => {
        expect(nodeState(["text"], new Set(["text"]))).toBe("runs")
    })
})

describe("isDimmed", () => {
    it("sets aside only what is off", () => {
        expect(isDimmed("off")).toBe(true)
        expect(isDimmed("runs")).toBe(false)
        // An `always` node is not dimmed: it is running, and the point of
        // drawing it differently is that it runs whatever you choose.
        expect(isDimmed("always")).toBe(false)
    })
})

describe("summarise", () => {
    const nodes = [
        { node_id: "a", gate: null },
        { node_id: "b", gate: ["text"] },
        { node_id: "c", gate: ["figures"] },
        { node_id: "d" },
    ]

    it("counts the three states apart", () => {
        expect(summarise(nodes, ["text"])).toEqual({
            runs: 1,
            off: 1,
            always: 2,
        })
    })

    it("counts everything gated as off when nothing is chosen", () => {
        expect(summarise(nodes, [])).toEqual({ runs: 0, off: 2, always: 2 })
    })
})

describe("states", () => {
    it("keys the answer by node id", () => {
        expect(
            states(
                [
                    { node_id: "a", gate: null },
                    { node_id: "b", gate: ["text"] },
                ],
                ["text"],
            ),
        ).toEqual({ a: "always", b: "runs" })
    })
})

describe("declaredNames", () => {
    it("sorts a bare list", () => {
        expect(declaredNames(["text", "figures"])).toEqual(["figures", "text"])
    })

    it("flattens the channel-keyed form into one row", () => {
        expect(
            declaredNames({ text: ["text"], vector: ["semantic-search"] }),
        ).toEqual(["semantic-search", "text"])
    })

    it("is empty for a node that declares nothing", () => {
        expect(declaredNames(null)).toEqual([])
        expect(declaredNames(undefined)).toEqual([])
        expect(declaredNames({})).toEqual([])
    })

    it("does not repeat a name that both channels carry", () => {
        expect(declaredNames({ text: ["text"], vector: ["text"] })).toEqual([
            "text",
        ])
    })
})

describe("isInherited", () => {
    it("is true for a gated node that declares nothing itself", () => {
        // The card has to say so: the value is the graph's conclusion, and a
        // person cannot clear it here. Drawn as an annotation, clearing it would
        // appear to do nothing.
        expect(isInherited(null, ["text"])).toBe(true)
    })

    it("is false where the node declared it", () => {
        expect(isInherited(["text"], ["text"])).toBe(false)
    })

    it("is false for a node nothing gates", () => {
        expect(isInherited(null, null)).toBe(false)
    })
})

describe("shortName and ownerOf", () => {
    it("shows the bare name of a namespaced aspect", () => {
        expect(shortName("pdf/vlm-text")).toBe("vlm-text")
        expect(ownerOf("pdf/vlm-text")).toBe("pdf")
    })

    it("leaves one of the engine's own alone", () => {
        expect(shortName("text")).toBe("text")
        expect(ownerOf("text")).toBe("")
    })
})

describe("toggle", () => {
    it("adds and removes, always sorted", () => {
        expect(toggle([], "text")).toEqual(["text"])
        expect(toggle(["text"], "figures")).toEqual(["figures", "text"])
        expect(toggle(["figures", "text"], "text")).toEqual(["figures"])
    })

    it("does not mutate what it was given", () => {
        const before = ["text"]
        toggle(before, "figures")
        expect(before).toEqual(["text"])
    })
})

describe("the vector channel of a publish", () => {
    it("reads a bare list as the text channel", () => {
        expect(channelNames(["minimal"], "text")).toEqual(["minimal"])
        expect(channelNames(["minimal"], "vector")).toEqual([])
    })

    it("keeps the two halves apart when the vector is narrowed", () => {
        const both = withChannel(["minimal", "standard"], "vector", ["standard"])
        expect(both).toEqual({ text: ["minimal", "standard"], vector: ["standard"] })
        expect(channelNames(both, "vector")).toEqual(["standard"])
    })

    it("does not lose the vector half when the text half is edited", () => {
        const both = { text: ["minimal"], vector: ["standard"] }
        expect(withChannel(both, "text", ["minimal", "full"]))
            .toEqual({ text: ["minimal", "full"], vector: ["standard"] })
    })

    it("writes the plain list again once the vector follows the text", () => {
        expect(withChannel({ text: ["minimal"], vector: ["standard"] }, "vector", []))
            .toEqual(["minimal"])
    })

    it("goes back to inheriting when both halves are empty", () => {
        expect(withChannel({ vector: ["standard"] }, "vector", [])).toBeNull()
    })

    it("may narrow the vector while the text half inherits", () => {
        expect(withChannel(null, "vector", ["standard"])).toEqual({ vector: ["standard"] })
    })
})
