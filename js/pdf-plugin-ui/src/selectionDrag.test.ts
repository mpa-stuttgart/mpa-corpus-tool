import { describe, expect, it, vi } from "vitest";
import { passageOfSelection, startsInsideDraggable } from "./selectionDrag";

/**
 * What a dragged selection becomes.
 *
 * Since 2026-09-26 the drag is the one way a marked passage leaves the reader —
 * the pill that offered the same on a click is gone — so what used to be decided
 * inside a component under a button is decided here, in a function that can be
 * read without a browser. The doubles below answer what the DOM would: whether
 * the range lies in the page column and what it says.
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

/** The page column: knows a node by the flag the double above carries. */
const column = {
    contains: (node: Node | null) => Boolean((node as { inside?: boolean } | null)?.inside),
};

const PAGE_12 = { label: "1998-0421.pdf, S. 12", page: 12 };

describe("a selection dragged out of the page column", () => {
    it("travels with its page, read as one paragraph", () => {
        const passage = passageOfSelection(
            column,
            selection("Die Zug-\nfestigkeit betrug\n480 MPa."),
            () => PAGE_12,
        );
        expect(passage).toEqual({
            label: "1998-0421.pdf, S. 12",
            page: 12,
            text: "Die Zugfestigkeit betrug 480 MPa.",
        });
    });

    it("asks the reader where it sits, and takes no for an answer", () => {
        const resolve = vi.fn(() => null);
        expect(passageOfSelection(column, selection("irgendwo"), resolve)).toBeNull();
        expect(resolve).toHaveBeenCalledOnce();
    });

    it("leaves a selection outside the column alone", () => {
        expect(passageOfSelection(column, selection("draußen", { inside: false }), () => PAGE_12))
            .toBeNull();
    });

    it("carries nothing for a collapsed or blank selection", () => {
        expect(passageOfSelection(column, selection("x", { collapsed: true }), () => PAGE_12))
            .toBeNull();
        expect(passageOfSelection(column, selection("  \n\t "), () => PAGE_12)).toBeNull();
    });

    it("has nothing to quote from before the column is mounted", () => {
        expect(passageOfSelection(null, selection("x"), () => PAGE_12)).toBeNull();
        expect(passageOfSelection(column, null, () => PAGE_12)).toBeNull();
    });
});

describe("a drag that begins on something draggable", () => {
    it("belongs to that element, not to a selection left elsewhere", () => {
        const row = { closest: (sel: string) => (sel === "[draggable='true']" ? {} : null) };
        expect(startsInsideDraggable(row as unknown as Element)).toBe(true);
    });

    it("is a selection drag everywhere else", () => {
        expect(startsInsideDraggable({ closest: () => null } as unknown as Element)).toBe(false);
        expect(startsInsideDraggable(null)).toBe(false);
        // A text node has no `closest` at all.
        expect(startsInsideDraggable({} as unknown as Element)).toBe(false);
    });
});
