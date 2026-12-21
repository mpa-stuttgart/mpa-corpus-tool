import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CLOSE_EXIT_MS, useWorkbenchStore } from "./workbench";

/**
 * Closing a column is a farewell, not a cut.
 *
 * `dismissColumn` keeps the column in the state while its exit animation
 * plays, flips the state when the farewell ends, and opens the short reflow
 * window under which the surviving panels transition into the freed width.
 * `closeColumn` stays the immediate flip. Reopening a column mid-farewell
 * cancels the dismissal — the user changed their mind faster than the timer.
 */

beforeEach(() => {
    setActivePinia(createPinia());
    vi.useFakeTimers();
    // The store asks for reduced motion before animating; the node test
    // environment has no matchMedia, which reads as "keep still" — stub a
    // motion-friendly answer so the animated path is the one under test.
    vi.stubGlobal("matchMedia", () => ({ matches: false }));
});

afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
});

// The first screen is the question AND the holdings (2026-09-28): both stand
// where there is room, and the holdings yield to their rail where there is not.
describe("the first screen", () => {
    it("starts with the chat and the holdings side by side", () => {
        const wb = useWorkbenchStore();
        expect(wb.columns.agent.open).toBe(true);
        expect(wb.columns.sources).toEqual({ open: true, collapsed: false });
        expect(wb.expandedColumns).toEqual(["sources", "agent"]);
        expect(wb.activeColumn).toBe("agent");
    });

    it("folds the holdings, not the chat, where only one column fits", () => {
        const wb = useWorkbenchStore();
        wb.ensureFit(1);
        expect(wb.expandedColumns).toEqual(["agent"]);
        expect(wb.columns.sources).toEqual({ open: true, collapsed: true });
    });

    it("brings them back when the window grows — it is a responsive fold", () => {
        const wb = useWorkbenchStore();
        wb.ensureFit(1);
        wb.ensureFit(2);
        expect(wb.expandedColumns).toEqual(["sources", "agent"]);
    });

    it("brings the holdings back when the chat is closed", () => {
        const wb = useWorkbenchStore();
        wb.collapseColumn("sources");
        wb.closeColumn("agent");
        expect(wb.columns.sources.collapsed).toBe(false);
    });
});

// A column folds to its rail from the holdings' X or when dragged too small
// (2026-09-28) — every column, the report included.
describe("folding a column", () => {
    it("folds the holdings by hand, and a wider window does not undo it", () => {
        const wb = useWorkbenchStore();
        wb.collapseColumn("sources");
        wb.ensureFit(4);
        expect(wb.columns.sources.collapsed).toBe(true);
    });

    it("folds the report to its rail instead of closing it", () => {
        const wb = useWorkbenchStore();
        wb.openColumn("document");
        wb.collapseColumn("document");
        expect(wb.columns.document).toEqual({ open: true, collapsed: true });
    });

    it("never folds the last expanded column", () => {
        const wb = useWorkbenchStore();
        wb.collapseColumn("sources");
        wb.collapseColumn("agent");
        expect(wb.expandedColumns).toEqual(["agent"]);
    });
});

describe("column activation", () => {
    it("marks a newly opened column as active", () => {
        const wb = useWorkbenchStore();

        wb.openColumn("agent");

        expect(wb.activeColumn).toBe("agent");
    });
});

describe("dismissColumn", () => {
    it("keeps the column open through the farewell, then flips and reflows", () => {
        const wb = useWorkbenchStore();
        wb.openColumn("agent");

        wb.dismissColumn("agent");
        expect(wb.columns.agent.open).toBe(true); // still there, animating out
        expect(wb.isClosing("agent")).toBe(true);
        expect(wb.reflowing).toBe(false); // widths move after the flip, not before

        vi.advanceTimersByTime(CLOSE_EXIT_MS);
        expect(wb.columns.agent.open).toBe(false);
        expect(wb.isClosing("agent")).toBe(false);
        expect(wb.reflowing).toBe(true); // the survivors are easing in

        vi.runAllTimers();
        expect(wb.reflowing).toBe(false); // window shut — handles drag stiff again
    });

    it("is cancelled by reopening the column mid-farewell", () => {
        const wb = useWorkbenchStore();
        wb.openColumn("agent");

        wb.dismissColumn("agent");
        wb.openColumn("agent");
        expect(wb.isClosing("agent")).toBe(false);

        vi.runAllTimers(); // the farewell timer must not fire a stale close
        expect(wb.columns.agent.open).toBe(true);
    });

    it("without matchMedia (or with reduced motion) it is the plain flip", () => {
        vi.unstubAllGlobals();
        const wb = useWorkbenchStore();
        wb.openColumn("agent");

        wb.dismissColumn("agent");
        expect(wb.columns.agent.open).toBe(false); // no timer, no farewell
        expect(wb.isClosing("agent")).toBe(false);
    });

    it("refuses the holdings, which cannot close, like closeColumn does", () => {
        const wb = useWorkbenchStore();
        wb.dismissColumn("sources");
        expect(wb.isClosing("sources")).toBe(false);
        expect(wb.columns.sources.open).toBe(true);
    });
});

/**
 * A citation click opens the cited report and reveals the source in the
 * holdings. Before 2026-09-25 the reveal claimed `lastActivated`, so on a
 * window with room for two columns the chat the click came from folded to its
 * rail, and with room for one the report that had just opened was closed again.
 */
describe("a citation click keeps the chat and the report", () => {
    function citationClick(wb: ReturnType<typeof useWorkbenchStore>, fit: number) {
        wb.openColumn("agent");
        wb.ensureFit(fit);
        // What useAgent.openCitation does: the report, then the source.
        wb.openColumn("document");
        wb.revealColumn("sources");
        wb.ensureFit(fit);
    }

    it("with room for two, the holdings yield, not the chat", () => {
        const wb = useWorkbenchStore();
        citationClick(wb, 2);

        expect(wb.expandedColumns).toEqual(["agent", "document"]);
        expect(wb.columns.sources.collapsed).toBe(true);
    });

    it("with room for one, the report stays open", () => {
        const wb = useWorkbenchStore();
        citationClick(wb, 1);

        expect(wb.columns.document.open).toBe(true);
        expect(wb.expandedColumns).toEqual(["document"]);
    });

    it("with room for three, all three stand", () => {
        const wb = useWorkbenchStore();
        citationClick(wb, 3);

        expect(wb.expandedColumns).toEqual(["sources", "agent", "document"]);
    });

    it("the revealed holdings come back once the report is closed", () => {
        const wb = useWorkbenchStore();
        citationClick(wb, 2);

        wb.closeColumn("document");
        wb.ensureFit(2);

        expect(wb.expandedColumns).toEqual(["sources", "agent"]);
    });
});

/**
 * The swarm column (2026-09-26) sits beside the chat, and a find clicked in
 * it opens the report. The document claims `lastActivated`; with room for
 * two columns the second place went by preference to the chat, which folded
 * the column the click came from. The column that opens something may say
 * so (`keepBeside`), and it then survives with what it opened.
 */
describe("a find clicked in the swarm column", () => {
    function swarmBesideChat(wb: ReturnType<typeof useWorkbenchStore>, fit: number) {
        wb.openColumn("agent");
        // The swarm starts: its column opens by itself (stores/swarm).
        wb.openColumn("swarm");
        wb.ensureFit(fit);
    }
    function findClick(wb: ReturnType<typeof useWorkbenchStore>, fit: number) {
        // What stores/swarm.openFind does: the report, then the origin.
        wb.openColumn("document");
        wb.keepBeside("swarm");
        wb.ensureFit(fit);
    }

    it("puts the swarm beside the chat, and the holdings on their rail, with room for two", () => {
        const wb = useWorkbenchStore();
        swarmBesideChat(wb, 2);
        expect(wb.expandedColumns).toEqual(["agent", "swarm"]);
        expect(wb.columns.sources.collapsed).toBe(true);
    });

    it("with room for two, folds the CHAT and keeps the swarm beside the report", () => {
        const wb = useWorkbenchStore();
        swarmBesideChat(wb, 2);
        findClick(wb, 2);

        expect(wb.expandedColumns).toEqual(["swarm", "document"]);
        expect(wb.columns.agent.collapsed).toBe(true);
        expect(wb.columns.swarm.collapsed).toBe(false);
    });

    it("with room for three, all three stand", () => {
        const wb = useWorkbenchStore();
        swarmBesideChat(wb, 3);
        findClick(wb, 3);

        expect(wb.expandedColumns).toEqual(["agent", "swarm", "document"]);
    });

    it("with room for one, the report stays open", () => {
        const wb = useWorkbenchStore();
        swarmBesideChat(wb, 1);
        findClick(wb, 1);

        expect(wb.columns.document.open).toBe(true);
        expect(wb.expandedColumns).toEqual(["document"]);
    });

    it("brings the chat back before the holdings once the report is closed", () => {
        const wb = useWorkbenchStore();
        swarmBesideChat(wb, 2);
        findClick(wb, 2);

        wb.closeColumn("document");
        wb.ensureFit(2);

        expect(wb.expandedColumns).toEqual(["agent", "swarm"]);
    });

    it("forgets the origin at the next activation", () => {
        const wb = useWorkbenchStore();
        swarmBesideChat(wb, 2);
        findClick(wb, 2);
        expect(wb.companion).toBe("swarm");

        wb.expandColumn("agent");
        expect(wb.companion).toBeNull();
        wb.ensureFit(2);
        expect(wb.expandedColumns).toEqual(["agent", "document"]);
    });

    it("names no origin that is not on screen", () => {
        const wb = useWorkbenchStore();
        wb.keepBeside("swarm");
        expect(wb.companion).toBeNull();
    });
});
