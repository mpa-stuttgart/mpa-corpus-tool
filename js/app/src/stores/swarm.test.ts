import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { reactive } from "vue";
import { applyPhase, type PhaseEvent } from "@/lib/agentStream";
import type { AgentMessage, SwarmFind, ToolStep } from "@/composables/useAgent";
import { useSwarmStore } from "./swarm";
import { useViewerStore } from "./viewer";
import { useWorkbenchStore } from "./workbench";

/**
 * The swarm column's store (2026-09-26; its shape since 2026-10-15): it shows
 * the chat's own message, opens the column when a swarm starts (once per
 * wave, no switch to keep it shut), always shows a worker, numbers every find
 * as the answer will, lists them as an answer's sources, and opens a find
 * where it points without taking the column's place.
 */

const storage = new Map<string, string>();

beforeEach(() => {
    storage.clear();
    vi.stubGlobal("localStorage", {
        getItem: (k: string) => storage.get(k) ?? null,
        setItem: (k: string, v: string) => void storage.set(k, v),
        removeItem: (k: string) => void storage.delete(k),
    });
    setActivePinia(createPinia());
});
afterEach(() => {
    vi.unstubAllGlobals();
});

function message(id = "m1"): AgentMessage {
    return reactive({ role: "agent", id, steps: [], status: "streaming", sources: [] }) as AgentMessage;
}

/** Feed the reducer and the store the way useAgent.applyPhase does. */
function feed(msg: AgentMessage, ...events: Omit<PhaseEvent, "type">[]) {
    const store = useSwarmStore();
    const timer = new Map<number, number>();
    for (const raw of events) {
        const ev = { type: "phase", ...raw } as PhaseEvent;
        applyPhase(msg, ev, timer);
        store.observe(msg, ev, "t-swarm");
    }
}

const start = (round = 1): Omit<PhaseEvent, "type">[] => [
    { node: "tool", status: "active", round, tool: "delegate", args: "" },
    { node: "swarm", status: "active", round, workers: 2, worker_model: "m", concurrency: 2 },
    { node: "subagent", status: "active", round, index: 0, task: "A" },
    { node: "subagent", status: "active", round, index: 1, task: "B" },
];

const found = (index: number, key: string, file: string, place: string,
               address: Partial<SwarmFind> = {}): Omit<PhaseEvent, "type"> => ({
    node: "subagent", status: "found", round: 1, index, step: 1,
    finds: [{ key, file, place, matches: ["Riss"], ...address }],
});

describe("which swarm the column shows", () => {
    it("is the chat's own message, taken up when its swarm starts", () => {
        const store = useSwarmStore();
        const msg = message();
        feed(msg, ...start());
        expect(store.message).toBe(msg);
        expect(store.threadId).toBe("t-swarm");
        expect(store.swarm?.status).toBe("active");
        expect(store.workers.map((w) => w.task)).toEqual(["A", "B"]);
        expect(store.shows(store.step)).toBe(true);
        // It always shows a worker: the first, until one is picked.
        expect(store.shownWorker?.index).toBe(0);
    });

    it("ignores events of a swarm it never saw start, and is replaced by the next swarm", () => {
        const store = useSwarmStore();
        const first = message("m1");
        feed(first, ...start(), found(0, "k1", "a.pdf", "S. 1"));
        expect(store.findCount).toBe(1);

        const other = message("m2");
        feed(other, { node: "subagent", status: "progress", round: 1, index: 0, step: 1,
                      tool: "search", detail: "x" });
        expect(store.message).toBe(first);

        feed(other, ...start());
        expect(store.message).toBe(other);
        expect(store.findCount).toBe(0);
    });

    it("numbers the finds as the answer will once merged, and empties with the conversation", () => {
        const store = useSwarmStore();
        const msg = message();
        feed(msg, ...start(), found(0, "k1", "a.pdf", "S. 1"), found(1, "k2", "b.pdf", "S. 2"));
        // While it runs, in the order found.
        expect([...store.numbers.entries()]).toEqual([["k1", 1], ["k2", 2]]);
        expect(store.sources.map((s) => [s.no, s.file, s.place])).toEqual(
            [[1, "a.pdf", "S. 1"], [2, "b.pdf", "S. 2"]]);
        feed(msg, { node: "subagent", status: "done", round: 1, index: 0, steps: 1, sources: 1 },
             { node: "subagent", status: "done", round: 1, index: 1, steps: 1, sources: 1 },
             { node: "swarm", status: "done", round: 1, workers: 2, ms: 900, sources: 2,
               numbers: { k2: 1, k1: 2 } });
        expect(store.running).toBe(false);
        // Merged: the answer's numbers.
        expect(store.numbers.get("k2")).toBe(1);
        expect(store.sources.map((s) => [s.no, s.file])).toEqual([[1, "b.pdf"], [2, "a.pdf"]]);

        store.reset();
        expect(store.message).toBeNull();
        expect(store.findCount).toBe(0);
    });

    it("shows the first worker at work, and the one picked over it", () => {
        const store = useSwarmStore();
        const msg = message();
        feed(msg, ...start(), { node: "subagent", status: "done", round: 1, index: 0, steps: 2,
                                sources: 0 },
             { node: "subagent", status: "stand", round: 1, index: 1, step: 12,
               text: "BISHER: x", sources: 0 });
        expect(store.shownWorker?.index).toBe(1);
        store.select(0);
        expect(store.shownWorker?.index).toBe(0);
    });
});

describe("opening the column", () => {
    it("opens when a swarm starts, once per wave", () => {
        const store = useSwarmStore();
        const wb = useWorkbenchStore();
        feed(message(), ...start());
        expect(wb.columns.swarm.open).toBe(true);
        // Closed by hand during the wave, it stays shut while the wave runs.
        wb.closeColumn("swarm");
        feed(store.message!, { node: "swarm", status: "active", round: 1, workers: 2 });
        expect(wb.columns.swarm.open).toBe(false);
        // The next wave of the same research is a swarm of its own: it opens.
        feed(store.message!, ...start(2));
        expect(wb.columns.swarm.open).toBe(true);
    });

    it("opens on a worker of any swarm of the chat, read-only unless it runs", () => {
        const store = useSwarmStore();
        const wb = useWorkbenchStore();
        const live = message("live");
        feed(live, ...start());
        // A reopened chat's swarm: no thread, the worker picked.
        const old = message("old");
        old.status = "answer";
        const host: ToolStep = { key: "h", kind: "tool", active: false, tool: "delegate", args: "",
                                 swarm: { round: 1, status: "done", workers: 1, startedAt: 0 },
                                 subagents: [{ index: 0, task: "Alt", status: "done" }] };
        old.steps.push(host);
        wb.closeColumn("swarm");
        store.show(old, host, 0);
        expect(store.message).toBe(old);
        expect(store.threadId).toBeNull();
        expect(store.shownWorker?.task).toBe("Alt");
        expect(wb.columns.swarm.open).toBe(true);
        // Back to the live one with its thread.
        store.show(live, live.steps[0] as ToolStep, 1, "t-swarm");
        expect(store.threadId).toBe("t-swarm");
        expect(store.shownWorker?.task).toBe("B");
    });

    it("has no switch that keeps it shut", () => {
        // 2026-09-26: a pin beside the X switched the column off for good,
        // and the swarm ran in the chat as if it had no window.
        const store = useSwarmStore();
        expect("setAutoOpen" in store).toBe(false);
        feed(message(), ...start());
        expect(useWorkbenchStore().columns.swarm.open).toBe(true);
    });

    it("survives a storage that throws", () => {
        vi.stubGlobal("localStorage", {
            getItem: () => { throw new Error("blocked"); },
            setItem: () => { throw new Error("blocked"); },
            removeItem: () => { throw new Error("blocked"); },
        });
        expect(() => useSwarmStore()).not.toThrow();
    });

    it("shows the work of the workers first", () => {
        expect(useSwarmStore().tab).toBe("work");
    });
});

describe("a finished worker's answer (2026-09-27)", () => {
    const cite: SwarmFind = { key: "1:mpa/page:41", file: "752329.pdf", place: "S. 4",
                              matches: [], file_id: 1, file_version: 1,
                              item_type: "mpa/page", item_id: 41, locator: { page_no: 4 } };

    it("is kept on its row, with the finds it cites", () => {
        const store = useSwarmStore();
        const msg = message();
        feed(msg, ...start(), { node: "subagent", status: "done", round: 1, index: 0, steps: 2,
                                sources: 1, answer: "**Ergebnis:** Rm ⟦1⟧.", cites: [cite] });
        const w = store.workers.find((x) => x.index === 0)!;
        expect(w.answer).toBe("**Ergebnis:** Rm ⟦1⟧.");
        expect(w.cites?.map((c) => c.key)).toEqual(["1:mpa/page:41"]);
        expect(w.answerClipped).toBeUndefined();
    });

    it("puts nothing on the board: the board is the workers'", () => {
        const store = useSwarmStore();
        feed(message(), ...start(), { node: "subagent", status: "done", round: 1, index: 0,
                                      steps: 2, sources: 1, answer: "Rm ⟦1⟧.", cites: [cite] });
        expect(store.notes).toEqual([]);
        for (const gone of ["shareAnswer", "noteDraft", "writeNote", "handOver", "dropFind",
                            "canWrite", "receivers", "focusAsk"]) {
            expect(gone in store, gone).toBe(false);
        }
    });

    it("comes up when its worker is picked from the sources or the board", () => {
        const store = useSwarmStore();
        feed(message(), ...start());
        store.tab = "sources";
        store.select(1);
        expect(store.selected).toBe(1);
        expect(store.tab).toBe("work");
        store.tab = "board";
        store.select(0);
        expect(store.tab).toBe("work");
    });
});

describe("the board (2026-09-26)", () => {
    const noteEv = (id: string, from: number | null, to: number | null,
                    text = "x"): Omit<PhaseEvent, "type"> =>
        ({ node: "swarm", status: "note", round: 1, id, from, to, text, finds: [], step: 1 });

    it("holds every note a worker wrote, and who read it", () => {
        const store = useSwarmStore();
        const msg = message();
        feed(msg, ...start(), noteEv("a", 0, 1, "Sieh S. 4"), noteEv("b", 1, null, "Alle"),
             { node: "subagent", status: "read", round: 1, index: 1, notes: ["a"], step: 2 },
             { node: "subagent", status: "read", round: 1, index: 0, notes: ["b"], step: 2 });
        expect(store.notes.map((n) => [n.id, n.from, n.to, n.readBy])).toEqual(
            [["a", 0, 1, [1]], ["b", 1, null, [0]]]);
    });

    it("keeps no note without a worker as its writer", () => {
        const store = useSwarmStore();
        feed(message(), ...start(), noteEv("p", null, null, "Von der Person"));
        expect(store.notes).toEqual([]);
    });

    it("empties with the conversation", () => {
        const store = useSwarmStore();
        feed(message(), ...start(), noteEv("a", 0, null));
        expect(store.notes).toHaveLength(1);
        store.reset();
        expect(store.notes).toEqual([]);
    });
});

describe("a find", () => {
    it("opens where it points, and the column keeps its place beside the report", () => {
        const store = useSwarmStore();
        const viewer = useViewerStore();
        const wb = useWorkbenchStore();
        wb.openColumn("agent");
        feed(message(), ...start(),
             found(0, "1:mpa/page:41", "752329.pdf", "S. 4",
                   { file_id: 1, file_version: 2, item_type: "mpa/page", item_id: 41,
                     locator: { page_no: 4 } }));
        const find = store.workers[0].finds![0];
        store.openFind(find);
        expect(viewer.target).toMatchObject({ file: "752329.pdf", file_id: 1, hl: ["Riss"] });
        expect(viewer.target?.item).toMatchObject({ item_type: "mpa/page", item_id: 41 });
        expect(wb.columns.document.open).toBe(true);
        expect(wb.companion).toBe("swarm");
        expect(store.isShowing(find)).toBe(true);
        expect(store.lastOpened).toBe("1:mpa/page:41");
    });

    it("opens a find without an address at its report, and rings it while that report is open", () => {
        const store = useSwarmStore();
        const viewer = useViewerStore();
        feed(message(), ...start(), found(0, "alt.pdf|S. 2", "alt.pdf", "S. 2"));
        const find = store.workers[0].finds![0];
        store.openFind(find);
        expect(viewer.target).toMatchObject({ file: "alt.pdf", hl: ["Riss"] });
        expect(viewer.target?.item).toBeUndefined();
        expect(store.isShowing(find)).toBe(true);
        viewer.openDocument("other.pdf");
        expect(store.isShowing(find)).toBe(false);
    });

    it("opens a source of the list the same way, and the column stays", () => {
        const store = useSwarmStore();
        const viewer = useViewerStore();
        const wb = useWorkbenchStore();
        wb.openColumn("agent");
        feed(message(), ...start(),
             found(0, "1:mpa/page:41", "752329.pdf", "S. 4",
                   { file_id: 1, file_version: 2, item_type: "mpa/page", item_id: 41,
                     locator: { page_no: 4 } }));
        store.openCited(store.sources[0]);
        expect(viewer.target?.item).toMatchObject({ item_type: "mpa/page", item_id: 41 });
        expect(wb.companion).toBe("swarm");
    });
});
