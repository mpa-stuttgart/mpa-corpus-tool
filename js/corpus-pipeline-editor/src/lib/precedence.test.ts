import { describe, expect, it } from "vitest"

import type { PipelineEdge } from "../stores/pipelines"
import { moveReading, readingOrder } from "./precedence"

/**
 *  The order a merge takes its readings in, as the inspector draws and moves
 *  it. The server decides (`work._ranked`); what matters here is that the list
 *  shows what the server will do, and that a move nobody needs leaves no
 *  precedence behind.
 */

const into = (from: string, extra: Partial<PipelineEdge> = {}): PipelineEdge => ({
    from_node: from, from_port: "out", to_node: "compose", to_port: "text", ...extra,
})

const EDGES: PipelineEdge[] = [
    into("pages_page", { from_port: "native" }),
    into("ocr_text"),
    into("ocr_page"),
    { from_node: "divide", from_port: "out", to_node: "pages_page", to_port: "in" },
]

const names = (edges: PipelineEdge[]) => readingOrder(edges, "compose").map((e) => e.from_node)

describe("readingOrder", () => {
    it("lists only the readings of the node, ties by source as the server keeps them", () => {
        expect(names(EDGES)).toEqual(["ocr_page", "ocr_text", "pages_page"])
    })

    it("puts the higher precedence first", () => {
        const ranked = EDGES.map((e) => e.from_node === "ocr_text" ? { ...e, precedence: 1 } : e)
        expect(names(ranked)[0]).toBe("ocr_text")
    })
})

describe("moveReading", () => {
    it("writes the order asked for as precedences", () => {
        const moved = moveReading(EDGES, "compose", 1, -1)
        expect(names(moved)).toEqual(["ocr_text", "ocr_page", "pages_page"])
        expect(moved.find((e) => e.from_node === "ocr_text")?.precedence).toBe(2)
        expect(moved.find((e) => e.from_node === "pages_page")?.precedence).toBeUndefined()
    })

    it("leaves no precedence where the order is the natural one again", () => {
        const back = moveReading(moveReading(EDGES, "compose", 1, -1), "compose", 0, 1)
        expect(names(back)).toEqual(names(EDGES))
        expect(back.some((e) => "precedence" in e)).toBe(false)
    })

    it("does nothing past either end and never touches other edges", () => {
        expect(moveReading(EDGES, "compose", 0, -1)).toBe(EDGES)
        expect(moveReading(EDGES, "compose", 2, 1)).toBe(EDGES)
        const moved = moveReading(EDGES, "compose", 2, -1)
        expect(moved[3]).toBe(EDGES[3])
    })
})
