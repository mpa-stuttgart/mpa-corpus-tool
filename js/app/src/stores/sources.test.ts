import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it } from "vitest";
import { useSourcesStore, type Source } from "./sources";
import { useWorkbenchStore } from "./workbench";

const CITATION: Source = {
    no: 1,
    file: "Bericht.pdf",
    file_id: 7,
    item_type: "mpa/page",
    item_id: 12,
    locator: { page_no: 3 },
};

beforeEach(() => setActivePinia(createPinia()));

describe("cited sources and the workbench", () => {
    /** The holdings start folded to their rail (2026-09-26); these cases
     *  are about an OPEN column, so they unfold it first — before anything
     *  else is opened, so `lastActivated` is what each case sets up. */
    function openSources() {
        const workbench = useWorkbenchStore();
        workbench.expandColumn("sources");
        return workbench;
    }

    function collapsedSources() {
        const workbench = useWorkbenchStore();
        workbench.openColumn("agent");
        workbench.collapseColumn("sources");
        expect(workbench.columns.sources.collapsed).toBe(true);
        return workbench;
    }

    // Until 2026-09-07 the first arrival folded this column away when the
    // conversation had the foreground. It was meant to keep the evidence off
    // the answer that produced it; what it did was hide the finds at the exact
    // moment there was something to see. The width is still not
    // seized — nothing EXPANDS either.
    it("leaves the open sources column open when the first live finds arrive", () => {
        const workbench = openSources();
        workbench.openColumn("agent");
        const sources = useSourcesStore();

        sources.mergeAgentSources([CITATION]);

        expect(sources.effectiveMode).toBe("sources");
        expect(workbench.columns.sources.collapsed).toBe(false);
    });

    it("leaves it open when the final list arrives first", () => {
        const workbench = openSources();
        workbench.openColumn("agent");
        const sources = useSourcesStore();

        sources.setAgentSources([CITATION]);

        expect(sources.effectiveMode).toBe("sources");
        expect(workbench.columns.sources.collapsed).toBe(false);
    });

    it("preserves a sources column that was deliberately opened", () => {
        const workbench = useWorkbenchStore();
        workbench.openColumn("agent");
        workbench.expandColumn("sources");
        const sources = useSourcesStore();

        sources.mergeAgentSources([CITATION]);

        expect(sources.effectiveMode).toBe("sources");
        expect(workbench.columns.sources.collapsed).toBe(false);
        expect(workbench.lastActivated).toBe("sources");

    });

    it("preserves an already open sources column while it has focus", () => {
        const workbench = openSources();
        workbench.openColumn("agent");
        workbench.setActiveColumn("sources");
        const sources = useSourcesStore();

        sources.setAgentSources([CITATION]);

        expect(workbench.columns.sources.collapsed).toBe(false);
        expect(workbench.lastActivated).toBe("agent");
        expect(workbench.activeColumn).toBe("sources");
    });

    it("does not touch the layout when another column was activated last", () => {
        const workbench = openSources();
        workbench.openColumn("agent");
        workbench.openColumn("document");
        workbench.setActiveColumn("agent");
        const sources = useSourcesStore();

        sources.mergeAgentSources([CITATION]);

        expect(workbench.columns.sources.collapsed).toBe(false);
        expect(workbench.lastActivated).toBe("document");
    });

    it("keeps a collapsed sources rail closed when live finds arrive", () => {
        const workbench = collapsedSources();
        const sources = useSourcesStore();

        sources.mergeAgentSources([CITATION]);

        expect(sources.effectiveMode).toBe("sources");
        expect(sources.agentSources).toHaveLength(1);
        expect(workbench.columns.sources.collapsed).toBe(true);
        expect(workbench.lastActivated).toBe("agent");
    });

    it("keeps the layout when the final citation list replaces live finds", () => {
        const workbench = collapsedSources();
        const sources = useSourcesStore();

        sources.setAgentSources([CITATION]);

        expect(sources.effectiveMode).toBe("sources");
        expect(workbench.columns.sources.collapsed).toBe(true);
        expect(workbench.lastActivated).toBe("agent");
    });

    it("expands and targets the rail after an explicit citation click", () => {
        const workbench = collapsedSources();
        const sources = useSourcesStore();
        sources.setAgentSources([CITATION]);

        sources.revealSource(1);

        expect(workbench.columns.sources.collapsed).toBe(false);
        // Revealed, not activated: the click came from the chat, and the
        // chat is what keeps its place when the window gets tight.
        expect(workbench.lastActivated).toBe("agent");
        expect(sources.scrollTarget?.no).toBe(1);
    });
});

/**
 * The list shows the sources of an answer BY DOCUMENT (2026-09-26): six
 * citations in three reports are three documents with their places under
 * them, not six rows that each name their report again. A report the person
 * attached to the question is one of the documents, marked — not a section
 * of its own above the finds — and stays even when nothing was cited in it.
 */
describe("the sources of an answer stand by document", () => {
    const cite = (no: number, file: string, place: string, extra: Partial<Source> = {}): Source =>
        ({ no, file, place, ...extra });

    it("groups the citations by file, in the order the answer introduces them", () => {
        const sources = useSourcesStore();
        sources.setAgentSources([
            cite(1, "UP.pdf", "S. 3", { title: "Schweißnaht UP" }),
            cite(2, "DN200.pdf", "S. 12"),
            cite(3, "DN200.pdf", "S. 14"),
            cite(4, "UP.pdf", "S. 7"),
        ]);

        expect(sources.groups.map((g) => g.file)).toEqual(["UP.pdf", "DN200.pdf"]);
        expect(sources.groups[0].places.map((p) => p.no)).toEqual([1, 4]);
        expect(sources.groups[1].places.map((p) => p.no)).toEqual([2, 3]);
        expect(sources.groups[0].title).toBe("Schweißnaht UP");
        expect(sources.groups.every((g) => !g.given)).toBe(true);
    });

    it("marks a document the person attached, and keeps one that was never cited", () => {
        const sources = useSourcesStore();
        sources.setAgentSources([cite(1, "UP.pdf", "S. 3"), cite(2, "DN200.pdf", "S. 12")]);
        sources.setPromptSources([
            { file: "DN200.pdf", title: "Rohrleitung DN200" },
            { file: "Flansch.pdf" },
        ]);

        const [up, dn, flansch] = sources.groups;
        expect(up.given).toBe(false);
        expect(dn.given).toBe(true);
        // The attachment knew the title the citation did not carry.
        expect(dn.title).toBe("Rohrleitung DN200");
        expect(flansch.given).toBe(true);
        expect(flansch.places).toEqual([]);
        // Last: what was cited comes first, in citation order.
        expect(sources.groups.map((g) => g.file)).toEqual(["UP.pdf", "DN200.pdf", "Flansch.pdf"]);
    });

    it("carries the matched words of a place, live and final", () => {
        const sources = useSourcesStore();
        sources.mergeAgentSources([cite(1, "UP.pdf", "S. 3", { matches: ["Unterpulver", "Naht"] })]);
        expect(sources.groups[0].places[0].matches).toEqual(["Unterpulver", "Naht"]);

        // A fuller final record keeps what the live one knew.
        sources.mergeAgentSources([cite(1, "UP.pdf", "S. 3", { title: "Schweißnaht UP" })]);
        expect(sources.groups[0].places[0].matches).toEqual(["Unterpulver", "Naht"]);
        expect(sources.groups[0].title).toBe("Schweißnaht UP");
    });
});

// Until 2026-09-26 a header button switched the column back to the whole
// holdings; from then until 2026-10-30 an answer's sources replaced them
// outright. Since then both are tabs of one column, and the column only folds.
describe("the answer's sources and the holdings are two tabs", () => {
    it("shows the answer's sources first, and the holdings on request", () => {
        const workbench = useWorkbenchStore();
        const sources = useSourcesStore();
        expect(sources.effectiveMode).toBe("all");

        workbench.openColumn("agent");
        sources.mergeAgentSources([CITATION]);
        expect(sources.effectiveMode).toBe("sources");

        sources.setMode("all");
        expect(sources.effectiveMode).toBe("all");

        // A citation click goes back to the answer's sources.
        sources.revealSource(1);
        expect(sources.effectiveMode).toBe("sources");

        workbench.closeColumn("agent");
        expect(sources.effectiveMode).toBe("all");

        workbench.openColumn("agent");
        expect(sources.effectiveMode).toBe("sources");

        sources.clearAgentSources();
        expect(sources.effectiveMode).toBe("all");
    });

    it("starts a new answer on its sources, whatever tab the last one ended on", () => {
        const workbench = useWorkbenchStore();
        const sources = useSourcesStore();
        workbench.openColumn("agent");
        sources.setPromptSources([{ file: "Anlage.pdf" }]);
        sources.mergeAgentSources([CITATION]);
        sources.setMode("all");

        sources.resetAgentSources();
        sources.mergeAgentSources([CITATION]);
        expect(sources.effectiveMode).toBe("sources");
    });
});

describe("the column folds, it never closes", () => {
    it("cannot close the column, with or without an answer", () => {
        const workbench = useWorkbenchStore();
        const sources = useSourcesStore();
        expect(workbench.canClose("sources")).toBe(false);

        workbench.openColumn("agent");
        sources.mergeAgentSources([CITATION]);
        expect(workbench.canClose("sources")).toBe(false);

        workbench.closeColumn("sources");
        expect(workbench.columns.sources.open).toBe(true);
    });

    it("unfolds on a citation click", () => {
        const workbench = useWorkbenchStore();
        const sources = useSourcesStore();
        workbench.openColumn("agent");
        sources.mergeAgentSources([CITATION]);
        workbench.collapseColumn("sources");

        sources.revealSource(1);
        expect(workbench.columns.sources.collapsed).toBe(false);
    });
});

describe("reveal in file tree", () => {
    it("shows the holdings, unfolded, and asks the list to reveal the file", () => {
        const workbench = useWorkbenchStore();
        const sources = useSourcesStore();
        workbench.openColumn("agent");
        sources.mergeAgentSources([CITATION]);
        workbench.collapseColumn("sources");

        sources.revealInTree({ fileId: 7, projectId: 3, projectName: "Alpha", ancestors: [11, 12] });
        expect(sources.effectiveMode).toBe("all");
        expect(workbench.columns.sources.collapsed).toBe(false);
        expect(sources.treeReveal).toMatchObject({
            fileId: 7, projectId: 3, projectName: "Alpha", ancestors: [11, 12] });

        // Asked twice, it is a new request.
        const first = sources.treeReveal?.nonce;
        sources.revealInTree({ fileId: 7, projectId: 3 });
        expect(sources.treeReveal?.nonce).not.toBe(first);
    });
});
