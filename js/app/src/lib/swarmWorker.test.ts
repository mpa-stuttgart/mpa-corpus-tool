import { describe, expect, it } from "vitest";
import type { SubagentEntry, SwarmFind, ToolStep } from "@/composables/useAgent";
import {
    numberedSteps,
    rowState,
    swarmCounts,
    swarmNumbering,
    swarmSources,
    workerAnswer,
    workerToolNote,
} from "./swarmWorker";

/**
 * A worker as the chat draws an agent (2026-10-15, "A worker looks like the
 * agent"): the word its row says, one numbering for every find of the
 * swarm — the merge's once there is one — its hits numbered by it, its answer
 * with the citations an answer of the chat carries, and the swarm's finds as
 * the sources list of an answer.
 */

const page = (id: number, over: Partial<SwarmFind> = {}): SwarmFind => ({
    key: `1:mpa/page:${id}`, file: "752329.pdf", place: `S. ${id}`, matches: ["Zugversuch"],
    file_id: 1, file_version: 1, item_type: "mpa/page", item_id: id, locator: { page_no: id },
    ...over,
});

const worker = (index: number, over: Partial<SubagentEntry> = {}): SubagentEntry => ({
    index, task: `Teilfrage ${index + 1}`, status: "active", ...over,
});

const search = (key: string, ...hits: SwarmFind[]): ToolStep => ({
    key, kind: "tool", active: false, tool: "search", args: "Zugversuch", count: hits.length,
    results: hits.map((h) => ({ key: h.key, file: h.file, place: h.place ?? undefined })),
});

describe("what a worker's call brought, as its tool row's note", () => {
    const words = (key: string, named?: Record<string, unknown>) =>
        `${key.split(".").at(-1)}${named ? JSON.stringify(named) : ""}`;
    const call = (over: Partial<ToolStep>): ToolStep => ({
        key: "c", kind: "tool", active: false, tool: "search", args: "", ...over,
    });

    it("says what was new after the count, or that nothing was", () => {
        expect(workerToolNote(call({ count: 5, brought: { fresh: 2 } }), words))
            .toEqual({ text: 'fresh{"count":2}' });
        expect(workerToolNote(call({ count: 5, brought: { fresh: 0 } }), words))
            .toEqual({ text: "nothingNew" });
        // No hits: nothing to be new, the count says "0 Treffer" alone.
        expect(workerToolNote(call({ count: 0, brought: { fresh: 0 } }), words)).toBeUndefined();
    });

    it("names the step a call repeats, as a warning with its hint", () => {
        expect(workerToolNote(call({ count: 3, brought: { fresh: 0, repeatOf: 12 } }), words))
            .toEqual({ text: "nothingNew", warn: 'repeat{"step":12}',
                       warnHint: 'repeatHint{"step":12}' });
    });

    it("unfolds what a read without hits brought, and counts its new finds", () => {
        expect(workerToolNote(call({ tool: "read_page",
                                     brought: { fresh: 1, text: "Seite 4: Rm" } }), words))
            .toEqual({ text: 'newFinds{"count":1}', body: "Seite 4: Rm" });
    });

    it("says nothing while the call runs, or where the stream told nothing", () => {
        expect(workerToolNote(call({ active: true, brought: { fresh: 1 } }), words)).toBeUndefined();
        expect(workerToolNote(call({ count: 4 }), words)).toBeUndefined();
    });
});

describe("the word a worker's row says", () => {
    it("is the stream's, and the page's own for a stop on its way, a queue and a question", () => {
        expect(rowState(worker(0))).toBe("active");
        expect(rowState(worker(0, { queued: true }))).toBe("queued");
        expect(rowState(worker(0, { stopRequested: true }))).toBe("stopping");
        expect(rowState(worker(0, { status: "done" }))).toBe("done");
        expect(rowState(worker(0, { status: "interrupted" }))).toBe("interrupted");
    });
});

describe("one numbering for every find of the swarm", () => {
    it("numbers in the order found while it runs, workers in their order", () => {
        const numbers = swarmNumbering([
            worker(1, { finds: [page(9)] }),
            worker(0, { finds: [page(4)], log: [search("s", page(4), page(7))] }),
        ], undefined);
        expect([...numbers]).toEqual([["1:mpa/page:4", 1], ["1:mpa/page:7", 2],
                                      ["1:mpa/page:9", 3]]);
    });

    it("takes the merge's numbers, and gives what never reached it the next free ones", () => {
        const numbers = swarmNumbering([
            worker(0, { finds: [page(4), page(7)] }),
            worker(1, { finds: [page(9)] }),
        ], { "1:mpa/page:9": 1, "1:mpa/page:4": 2 });
        expect(numbers.get("1:mpa/page:9")).toBe(1);
        expect(numbers.get("1:mpa/page:4")).toBe(2);
        expect(numbers.get("1:mpa/page:7")).toBe(3);
    });

    it("puts the numbers on a worker's hits without touching its steps", () => {
        const log = [search("s", page(4))];
        const numbers = new Map([["1:mpa/page:4", 5]]);
        const [shown] = numberedSteps(log, numbers) as ToolStep[];
        expect(shown.results?.[0].no).toBe(5);
        expect(log[0].results?.[0].no).toBeUndefined();
    });
});

describe("a worker's answer, as the chat's answers read", () => {
    it("cites in the swarm's numbering, and brings the sources its pills open", () => {
        const w = worker(0, {
            status: "done",
            answer: "Rm = 510 MPa ⟦1⟧, Härte 180 HB ⟦2⟧⟦1⟧. Ohne Fund ⟦9⟧.",
            cites: [page(4), page(7)],
        });
        const numbers = new Map([["1:mpa/page:4", 3], ["1:mpa/page:7", 1]]);
        const { text, sources } = workerAnswer(w, numbers);
        expect(text).toBe("Rm = 510 MPa [Quelle 3], Härte 180 HB [Quelle 1, Quelle 3]. Ohne Fund.");
        expect(sources.map((s) => [s.no, s.file, s.place, s.item_type, s.item_id])).toEqual([
            [3, "752329.pdf", "S. 4", "mpa/page", 4],
            [1, "752329.pdf", "S. 7", "mpa/page", 7],
        ]);
    });
});

describe("the swarm's finds, as the sources of an answer", () => {
    it("lists each find once by its number, the board's shared finds too", () => {
        const workers = [worker(0, { finds: [page(4)], cites: [page(4)] }),
                         worker(1, { finds: [page(7)] })];
        const numbers = swarmNumbering(workers, { "1:mpa/page:7": 1 });
        const sources = swarmSources(workers, numbers, [
            { id: "n", from: 1, to: null, text: "", finds: [page(12)], readBy: [], at: 0,
              kind: "finding", basis: null }]);
        expect(sources.map((s) => [s.no, s.place])).toEqual(
            [[1, "S. 7"], [2, "S. 4"]]);
        // A shared find no worker registered has no number, and no place.
        expect(sources.some((s) => s.place === "S. 12")).toBe(false);
    });

    it("counts what the workers report, and what the merge kept once done", () => {
        const workers = [worker(0, { sources: 2 }), worker(1, { sources: 3 })];
        expect(swarmCounts({ round: 1, status: "active", workers: 3, startedAt: 0 }, workers))
            .toEqual({ workers: 3, sources: 5 });
        expect(swarmCounts({ round: 1, status: "done", workers: 2, sources: 4, startedAt: 0 },
                           workers)).toEqual({ workers: 2, sources: 4 });
    });
});
