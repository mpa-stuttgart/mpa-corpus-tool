import { describe, expect, it, vi } from "vitest";
import type { QuoteSource } from "@/lib/quotes";
import { quoteOfSelection, startsInsideDraggable } from "./useSelectionDrag";

/**
 * What a dragged selection becomes.
 *
 * Since 2026-09-26 the drag is the one way a marked passage leaves the
 * conversation — the pill that offered the same on a click is gone — so what
 * used to be decided inside a component under a button is decided here, in a
 * function that can be read without a browser. The doubles below answer what
 * the DOM would: whether the range lies in the region and what it says.
 */

function selection(text: string, { inside = true, collapsed = false } = {}) {
    const range = { commonAncestorContainer: { inside } } as unknown as Range;
    return {
        isCollapsed: collapsed,
        rangeCount: 1,
        getRangeAt: () => range,
        toString: () => text,
    };
}

/** The region: knows a node by the flag the double above carries. */
const region = {
    contains: (node: Node | null) => Boolean((node as { inside?: boolean } | null)?.inside),
};

const AGENT: QuoteSource = { kind: "chat", label: "Antwort des Agenten" };

describe("a selection dragged out of the conversation", () => {
    it("travels as a located quote, cleaned for a model", () => {
        const quote = quoteOfSelection(
            region,
            selection("Die Zugfestigkeit   betrug\n\n\n\n480 MPa."),
            () => AGENT,
        );
        expect(quote).toEqual({
            kind: "chat",
            label: "Antwort des Agenten",
            text: "Die Zugfestigkeit betrug\n\n480 MPa.",
        });
    });

    it("asks the host where it sits, and takes no for an answer", () => {
        const resolve = vi.fn((_range: Range, _text: string): QuoteSource | null => null);
        expect(quoteOfSelection(region, selection("irgendwo"), resolve)).toBeNull();
        expect(resolve).toHaveBeenCalledWith(expect.anything(), "irgendwo");
    });

    it("leaves a selection outside the region alone", () => {
        expect(quoteOfSelection(region, selection("draußen", { inside: false }), () => AGENT))
            .toBeNull();
    });

    it("carries nothing for a collapsed or blank selection", () => {
        expect(quoteOfSelection(region, selection("x", { collapsed: true }), () => AGENT))
            .toBeNull();
        expect(quoteOfSelection(region, selection("  \n\t "), () => AGENT)).toBeNull();
    });

    it("has nothing to quote from before the region is mounted", () => {
        expect(quoteOfSelection(null, selection("x"), () => AGENT)).toBeNull();
        expect(quoteOfSelection(region, null, () => AGENT)).toBeNull();
    });
});

describe("a drag that begins on something draggable", () => {
    it("belongs to that element, not to a selection left elsewhere", () => {
        const row = { closest: (sel: string) => (sel === "[draggable='true']" ? {} : null) };
        expect(startsInsideDraggable(row as unknown as Element)).toBe(true);
    });

    it("is a selection drag everywhere else", () => {
        const text = { closest: () => null };
        expect(startsInsideDraggable(text as unknown as Element)).toBe(false);
        expect(startsInsideDraggable(null)).toBe(false);
        // A text node has no `closest` at all.
        expect(startsInsideDraggable({} as unknown as Element)).toBe(false);
    });
});
