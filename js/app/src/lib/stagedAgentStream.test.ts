import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { reactive } from "vue";
import {
    applyPhase,
    runningSwarm,
    settleLive,
    workerElapsedMs,
    type PhaseEvent,
} from "./agentStream";
import { agentPayload, rebuildSteps } from "@/composables/useAgent";
import type {
    AgentMessage,
    CompactStep,
    ToolStep,
} from "@/composables/useAgent";
import type { StoredStep } from "@/stores/chatHistory";

/**
 * The swarm's part of the stream: the head of a swarm and the life of each
 * worker in it — step by step, taking stock, stopped with the turn, merged.
 *
 * The events are the contract with the backend (agentgraph subagents),
 * written out here verbatim so a change on either side shows up as a red line
 * in this file rather than as a swarm the reader cannot see.
 */

function freshMsg(): AgentMessage {
    return { role: "agent", id: "m1", steps: [], status: "streaming", sources: [] };
}

function feed(msg: AgentMessage, ...events: Omit<PhaseEvent, "type">[]) {
    const timer = new Map<number, number>();
    for (const ev of events) applyPhase(msg, { type: "phase", ...ev } as PhaseEvent, timer);
}

/** A delegate step with a running swarm of `n` workers (round 2). */
function swarmOf(n: number): AgentMessage {
    const msg = freshMsg();
    feed(msg,
        { node: "tool", status: "active", round: 2, tool: "delegate", args: "" },
        { node: "swarm", status: "active", round: 2, workers: n,
          worker_model: "qwen3.8-27b-int4", concurrency: 3 },
        ...Array.from({ length: n }, (_, i) => ({
            node: "subagent" as const, status: "active" as const, round: 2, index: i,
            task: `Teilfrage ${i + 1}`,
        })),
    );
    return msg;
}

const host = (msg: AgentMessage) => msg.steps.find((s) => s.kind === "tool") as ToolStep;

beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-09-25T02:00:00Z"));
});
afterEach(() => {
    vi.useRealTimers();
});

describe("no triage any more (2026-10-14)", () => {
    it("draws no row for the tier events an older backend sent", () => {
        const msg = freshMsg();
        feed(msg,
            { node: "triage", status: "active" } as unknown as Omit<PhaseEvent, "type">,
            { node: "triage", status: "done", tier: "swarm", via: "person" } as unknown as
                Omit<PhaseEvent, "type">,
            { node: "tier", status: "done", from: "simple", to: "standard" } as unknown as
                Omit<PhaseEvent, "type">);
        expect(msg.steps).toEqual([]);
    });

    it("leaves the tier rows of a chat stored before out when it reopens", () => {
        const stored = [
            { kind: "triage", tier: "swarm", reason: "Vergleich", via: "heuristic" },
            { kind: "tier", from: "simple", to: "standard", reason: "r" },
            { kind: "thinking", text: "Plan", seconds: 2 },
        ] as unknown as StoredStep[];
        const rebuilt = rebuildSteps(stored);
        expect(rebuilt.map((s) => s.kind)).toEqual(["thinking"]);
    });
});

describe("the compaction (2026-09-26)", () => {
    const standEvent = (extra: Partial<PhaseEvent> = {}): Omit<PhaseEvent, "type"> => ({
        node: "compact", status: "done", round: 5, kind: "stand", count: 10, model: "qwen3:8b",
        ms: 2100, before_tokens: 31_000, after_tokens: 9_000, through_round: 4,
        text: "FRAGE: F\nERKENNTNISSE:\n- [Quelle 1] gilt.", ...extra,
    });

    it("settles a Stand row with its rounds, model, time, tokens and text", () => {
        const msg = freshMsg();
        feed(msg, { node: "tool", status: "active", round: 4, tool: "search", args: "x" },
             { node: "tool", status: "done", round: 4, tool: "search", count: 1 },
             standEvent(),
             { node: "compact", status: "done", round: 5, kind: "stub", count: 3,
               before_tokens: 9_000, after_tokens: 7_000 });
        expect(msg.steps.map((s) => s.kind)).toEqual(["tool", "compact", "compact"]);
        const [stand, stub] = msg.steps.slice(1) as CompactStep[];
        expect(stand).toMatchObject({
            active: false, mode: "stand", count: 10, throughRound: 4, model: "qwen3:8b",
            ms: 2100, beforeTokens: 31_000, afterTokens: 9_000, round: 5,
        });
        expect(stand.text).toContain("[Quelle 1]");
        expect(stub).toMatchObject({ active: false, mode: "stub", count: 3,
                                     beforeTokens: 9_000, afterTokens: 7_000 });
        expect(stub.text).toBeUndefined();
        expect(stub.model).toBeUndefined();
    });

    it("lands the folds of a rebuilt chat on one row, the newest numbers standing", () => {
        // A chat continued from its history is folded turn by turn before the
        // first round; every fold reports at round 0.
        const msg = freshMsg();
        feed(msg, standEvent({ round: 0, count: 2, through_round: 1, ms: 900,
                               after_tokens: 20_000, text: "FRAGE: eins" }),
             standEvent({ round: 0, count: 4, through_round: 2, ms: 1800,
                          after_tokens: 15_000, text: "FRAGE: zwei" }),
             standEvent({ round: 0, count: 7, through_round: 4, ms: 3500,
                          after_tokens: 9_000, text: "FRAGE: vier" }));
        expect(msg.steps).toHaveLength(1);
        expect(msg.steps[0]).toMatchObject({
            kind: "compact", mode: "stand", count: 7, throughRound: 4, ms: 3500,
            beforeTokens: 31_000, afterTokens: 9_000, text: "FRAGE: vier", round: 0,
        });
        // A later compaction, in a round of its own, is a row of its own.
        feed(msg, standEvent({ round: 6, through_round: 9 }));
        expect(msg.steps).toHaveLength(2);
    });

    it("survives a reopened chat with the Stand's text", () => {
        const msg = freshMsg();
        feed(msg, standEvent(),
             { node: "compact", status: "done", round: 5, kind: "stub", count: 3,
               before_tokens: 9_000, after_tokens: 7_000 });
        msg.status = "answer";
        msg.answer = "Antwort";
        const stored = agentPayload(msg)!.steps;
        expect(stored).toEqual([
            { kind: "compact", mode: "stand", count: 10, through_round: 4, model: "qwen3:8b",
              ms: 2100, before_tokens: 31_000, after_tokens: 9_000,
              text: "FRAGE: F\nERKENNTNISSE:\n- [Quelle 1] gilt." },
            { kind: "compact", mode: "stub", count: 3, before_tokens: 9_000,
              after_tokens: 7_000 },
        ]);
        const rebuilt = rebuildSteps(stored);
        expect(rebuilt[0]).toMatchObject({ kind: "compact", active: false, mode: "stand",
                                           count: 10, throughRound: 4, model: "qwen3:8b",
                                           ms: 2100, beforeTokens: 31_000, afterTokens: 9_000 });
        expect((rebuilt[0] as CompactStep).text).toContain("[Quelle 1]");
        expect(rebuilt[1]).toMatchObject({ kind: "compact", mode: "stub", count: 3 });
    });
});

/**
 * A step keeps its hits (2026-09-28: "wenn ich '5 Treffer'
 * aufklappe, sehe ich gar nicht die Treffer"). A reopened chat drew the count
 * and no rows: the rows were never stored. Now every tool step is stored with
 * them, a swarm's delegate step with what its workers found — and a step of a
 * chat stored before says so instead of unfolding onto nothing.
 */
describe("a step keeps its hits", () => {
    const page = (id: number) => ({
        key: `1:mpa/page:${id}`, file: "752329.pdf", place: `S. ${id}`, matches: ["Zugversuch"],
        file_id: 1, file_version: 1, item_type: "mpa/page", item_id: id,
        locator: { page_no: id },
    });
    const row = (no: number) => ({
        no, file: "752329.pdf", place: `S. ${no}`, matches: ["Zugversuch"], file_id: 1,
        file_version: 1, item_type: "mpa/page", item_id: no, locator: { page_no: no },
        snippet: `Stelle auf S. ${no}`,
    });
    const answered = (msg: AgentMessage): AgentMessage => {
        msg.status = "answer";
        msg.answer = "Antwort [Quelle 1]";
        return msg;
    };

    it("stores a tool's rows with the turn and reopens them clickable", () => {
        const msg = freshMsg();
        feed(msg,
            { node: "tool", status: "active", round: 1, tool: "search",
              args: "query=Zugversuch", raw_args: { query: "Zugversuch" } },
            { node: "tool", status: "done", round: 1, tool: "search", count: 2,
              results: [row(4), row(7)] });
        const [stored] = agentPayload(answered(msg))!.steps;
        expect(stored).toMatchObject({ kind: "tool", tool: "search", count: 2,
                                       raw_args: { query: "Zugversuch" } });
        const [reopened] = rebuildSteps([stored]) as ToolStep[];
        // It reads as it did live: the query, not the `k=v` line.
        expect(reopened.rawArgs).toEqual({ query: "Zugversuch" });
        expect(reopened.results?.map((r) => r.place)).toEqual(["S. 4", "S. 7"]);
        // The address travels: the row opens where it pointed.
        expect(reopened.results?.[0]).toMatchObject({ no: 4, file_id: 1, item_type: "mpa/page",
                                                      item_id: 4, locator: { page_no: 4 },
                                                      snippet: "Stelle auf S. 4" });
    });

    it("stores a step with nothing to open as that — not as a chat from before", () => {
        const msg = freshMsg();
        feed(msg,
            { node: "tool", status: "active", round: 1, tool: "memory_write", args: "Notiz" },
            { node: "tool", status: "done", round: 1, tool: "memory_write", count: 1 });
        const [stored] = agentPayload(answered(msg))!.steps;
        expect(stored).toMatchObject({ kind: "tool", results: [] });
        const [reopened] = rebuildSteps([stored]) as ToolStep[];
        expect(reopened.results).toBeUndefined();
    });

    it("stores a swarm as what it found, numbered as the answer cites it", () => {
        const msg = swarmOf(2);
        feed(msg,
            { node: "subagent", status: "progress", round: 2, index: 0, step: 1, tool: "search",
              detail: "Rm", raw_args: { query: "Rm" }, sources: 0, elapsed_ms: 1 },
            { node: "subagent", status: "found", round: 2, index: 0, step: 1, finds: [page(4)] },
            { node: "subagent", status: "outcome", round: 2, index: 0, step: 1, tool: "search",
              count: 1, fresh: 1, more: 0, repeat_of: null,
              hits: [{ ...page(4), snippet: "Rm = 510 MPa", fresh: true }] },
            { node: "subagent", status: "found", round: 2, index: 1, step: 1, finds: [page(9)] },
            { node: "subagent", status: "done", round: 2, index: 0, steps: 1, sources: 1,
              elapsed_ms: 1 },
            { node: "subagent", status: "done", round: 2, index: 1, steps: 1, sources: 1,
              elapsed_ms: 1 },
            { node: "swarm", status: "done", round: 2, workers: 2, ms: 1, sources: 2,
              numbers: { "1:mpa/page:9": 1, "1:mpa/page:4": 2 } },
            { node: "tool", status: "done", round: 2, tool: "delegate", count: 2 });
        const stored = agentPayload(answered(msg))!.steps
            .find((s) => s.kind === "tool" && s.tool === "delegate")!;
        const [reopened] = rebuildSteps([stored]) as ToolStep[];
        expect(reopened).toMatchObject({ tool: "delegate", count: 2 });
        expect(reopened.results?.map((r) => [r.no, r.place, r.snippet])).toEqual([
            [1, "S. 9", undefined], [2, "S. 4", "Rm = 510 MPa"],
        ]);
        // And the swarm itself (2026-10-15): its workers, read, not steered,
        // each with its steps as the chat's — the call with the hit it brought.
        expect(reopened.swarm).toMatchObject({ status: "done", numbers: {
            "1:mpa/page:9": 1, "1:mpa/page:4": 2 } });
        expect(reopened.subagents?.map((w) => [w.index, w.status])).toEqual([[0, "done"], [1, "done"]]);
        const [call] = reopened.subagents![0].log as ToolStep[];
        expect(call).toMatchObject({ kind: "tool", active: false, tool: "search", args: "Rm",
                                     rawArgs: { query: "Rm" }, count: 1 });
        expect(call.results?.map((r) => [r.key, r.snippet])).toEqual(
            [["1:mpa/page:4", "Rm = 510 MPa"]]);
        expect(reopened.subagents![1].finds?.map((f) => f.key)).toEqual(["1:mpa/page:9"]);
    });
});

describe("the swarm head", () => {
    it("sits on its delegate step with workers, model and concurrency", () => {
        const msg = swarmOf(3);
        const step = host(msg);
        expect(step.swarm).toMatchObject({ round: 2, status: "active", workers: 3,
                                           workerModel: "qwen3.8-27b-int4", concurrency: 3 });
        expect(step.subagents?.map((w) => w.task)).toEqual(["Teilfrage 1", "Teilfrage 2",
                                                            "Teilfrage 3"]);
        expect(runningSwarm(msg)).toBe(step.swarm);
    });

    it("goes through finishing to done with the merge's numbers", () => {
        const msg = swarmOf(2);
        feed(msg, { node: "swarm", status: "finishing", round: 2 });
        expect(host(msg).swarm?.status).toBe("finishing");
        expect(runningSwarm(msg)).not.toBeNull();

        feed(msg, { node: "swarm", status: "done", round: 2, workers: 2, ms: 41_500,
                    sources: 7 });
        expect(host(msg).swarm).toMatchObject({ status: "done", ms: 41_500, sources: 7 });
        expect(runningSwarm(msg)).toBeNull();
    });

    it("opens a host row of its own when no delegate step came first", () => {
        const msg = freshMsg();
        feed(msg,
            { node: "swarm", status: "active", round: 1, workers: 2, concurrency: 2 },
            { node: "subagent", status: "active", round: 1, index: 0, task: "A" },
            // Another tool finishing must not close the swarm's row.
            { node: "tool", status: "active", round: 1, tool: "search", args: "" },
            { node: "tool", status: "done", round: 1, tool: "search", count: 1 },
        );
        const swarmRow = msg.steps[0] as ToolStep;
        expect(swarmRow).toMatchObject({ tool: "delegate", swarmHost: true, active: true });
        expect((msg.steps[1] as ToolStep).active).toBe(false);

        feed(msg, { node: "swarm", status: "done", round: 1, ms: 9_000, sources: 1 });
        expect(swarmRow.active).toBe(false);
        expect(swarmRow.durationS).toBe(9);
    });

    it("leaves out the end of a swarm this message never showed running", () => {
        // A new question after a cancelled swarm: how that swarm ended belongs
        // to the message it ran in, not to a panel of nameless stopped workers
        // at the top of the new one.
        const msg = freshMsg();
        feed(msg,
            { node: "swarm", status: "finishing", round: 1 },
            { node: "subagent", status: "stopped", round: 1, index: 0, steps: 1, sources: 0 },
            { node: "subagent", status: "stopped", round: 1, index: 1, steps: 1, sources: 0 },
            { node: "swarm", status: "done", round: 1, workers: 2, ms: 900, sources: 0 },
            { node: "llm", status: "active", round: 1 },
        );
        expect(msg.steps).toEqual([]);
        expect(runningSwarm(msg)).toBeNull();
    });
});

describe("a worker", () => {
    it("reports its steps while it runs, its call as a spinning tool row", () => {
        const msg = swarmOf(2);
        feed(msg, { node: "subagent", status: "progress", round: 2, index: 1, step: 3,
                    tool: "search", detail: "Schweißnaht Riss", sources: 4, elapsed_ms: 12_000 });
        const w = host(msg).subagents![1];
        expect(w).toMatchObject({ status: "active", steps: 3, sources: 4, elapsedMs: 12_000 });
        expect(w.log).toMatchObject([{ kind: "tool", active: true, tool: "search",
                                       args: "Schweißnaht Riss" }]);
        // The same call reported again is the same row; a model call settles it.
        feed(msg, { node: "subagent", status: "progress", round: 2, index: 1, step: 3,
                    tool: "search", detail: "Schweißnaht Riss", sources: 4 },
             { node: "subagent", status: "progress", round: 2, index: 1, step: 4, sources: 4 });
        expect(w.log).toHaveLength(1);
        expect(w.log![0].active).toBe(false);
    });

    it("counts on between two reports and stands still once settled", () => {
        const msg = swarmOf(1);
        feed(msg, { node: "subagent", status: "progress", round: 2, index: 0, step: 1,
                    tool: "read_page", detail: "#3", sources: 1, elapsed_ms: 5_000 });
        const w = host(msg).subagents![0];
        vi.advanceTimersByTime(2_000);
        expect(workerElapsedMs(w)).toBe(7_000);

        feed(msg, { node: "subagent", status: "done", round: 2, index: 0, steps: 2,
                    sources: 3, elapsed_ms: 8_000 });
        vi.advanceTimersByTime(60_000);
        expect(w).toMatchObject({ status: "done", steps: 2, sources: 3, elapsedMs: 8_000 });
        expect(workerElapsedMs(w)).toBe(8_000);
        // A settled worker is doing nothing any more: no call spins.
        expect(w.log?.some((s) => s.active)).toBe(false);
    });

    it("keeps the row's own clock when the settling event has none", () => {
        const msg = swarmOf(1);
        vi.advanceTimersByTime(4_000);
        feed(msg, { node: "subagent", status: "done", round: 2, index: 0, steps: 1, sources: 0 });
        expect(host(msg).subagents![0].elapsedMs).toBe(4_000);
    });

    it("is stopped with the turn, with what it found", () => {
        const msg = swarmOf(2);
        const w = host(msg).subagents![0];
        w.stopRequested = true;
        feed(msg, { node: "subagent", status: "stopped", round: 2, index: 0, steps: 2,
                    sources: 1, elapsed_ms: 9_000 });
        expect(w).toMatchObject({ status: "stopped", steps: 2, sources: 1, elapsedMs: 9_000,
                                  stopRequested: false });
    });

    it("fails with its error", () => {
        const msg = swarmOf(1);
        feed(msg, { node: "subagent", status: "error", round: 2, index: 0,
                    error: "Budget erschöpft" });
        expect(host(msg).subagents![0]).toMatchObject({ status: "error",
                                                         error: "Budget erschöpft" });
    });

    it("gets a row even when its report outruns the announcement", () => {
        const msg = freshMsg();
        feed(msg,
            { node: "tool", status: "active", round: 0, tool: "delegate", args: "" },
            { node: "subagent", status: "progress", round: 0, index: 4, step: 1,
              tool: "search", detail: "x", sources: 0 },
        );
        expect(host(msg).subagents).toHaveLength(1);
        expect(host(msg).subagents![0]).toMatchObject({ index: 4, status: "active", steps: 1 });
    });

    it("keeps the old two-state rows of a backend without the swarm", () => {
        // What the stream said before the staged agent — still read the same.
        const msg = freshMsg();
        feed(msg,
            { node: "tool", status: "active", round: 1, tool: "delegate", args: "" },
            { node: "subagent", status: "active", index: 0, task: "A" },
            { node: "subagent", status: "done", index: 0, steps: 4, sources: 3 },
        );
        expect(host(msg).swarm).toBeUndefined();
        expect(host(msg).subagents![0]).toMatchObject({ status: "done", steps: 4, sources: 3 });
    });

    it("updates a reactive message the surface can see", () => {
        // The rows are drawn from the reactive copy; every write must land
        // there and not on a raw object an assignment happened to return.
        const msg = reactive(swarmOf(1)) as AgentMessage;
        feed(msg, { node: "subagent", status: "stand", round: 2, index: 0, step: 12,
                    text: "BISHER: x", sources: 0 });
        feed(msg, { node: "swarm", status: "done", round: 2, ms: 1_000, sources: 0 });
        expect(host(msg).subagents![0].log?.at(-1)).toMatchObject({ kind: "stand", what: "stand" });
        expect(host(msg).swarm?.status).toBe("done");
    });
});

describe("the end of a stream", () => {
    it("leaves nothing spinning and calls an unfinished swarm interrupted", () => {
        const msg = swarmOf(2);
        feed(msg, { node: "subagent", status: "done", round: 2, index: 0, steps: 1,
                    sources: 1, elapsed_ms: 1_000 });
        vi.advanceTimersByTime(3_000);
        settleLive(msg);

        const step = host(msg);
        expect(step.active).toBe(false);
        expect(step.swarm?.status).toBe("interrupted");
        // The head keeps how long it ran until then.
        expect(step.swarm?.ms).toBe(3_000);
        expect(step.subagents![0].status).toBe("done");
        expect(step.subagents![1]).toMatchObject({ status: "interrupted", elapsedMs: 3_000 });
        expect(runningSwarm(msg)).toBeNull();
    });

    it("lets a resumed stream take an interrupted worker back", () => {
        const msg = swarmOf(1);
        settleLive(msg);
        feed(msg, { node: "subagent", status: "progress", round: 2, index: 0, step: 2,
                    tool: "search", detail: "y", sources: 1, elapsed_ms: 2_000 });
        expect(host(msg).subagents![0].status).toBe("active");
        feed(msg, { node: "swarm", status: "done", round: 2, ms: 3_000, sources: 1 });
        expect(host(msg).swarm?.status).toBe("done");
    });

    it("leaves a finished swarm finished", () => {
        const msg = swarmOf(1);
        feed(msg,
            { node: "subagent", status: "done", round: 2, index: 0, steps: 1, sources: 0 },
            { node: "swarm", status: "done", round: 2, ms: 500, sources: 0 },
        );
        settleLive(msg);
        expect(host(msg).swarm?.status).toBe("done");
    });

    it("hands a swarm over as merging, not as a broken connection", () => {
        // "Answer now" during a swarm: the page aborts the stream on purpose,
        // the backend ends every worker after its current step and the resume
        // reports how each ended. Until then the rows said "interrupted — the
        // connection ended" at the moment a person steered.
        const msg = swarmOf(2);
        feed(msg, { node: "subagent", status: "progress", round: 2, index: 0, step: 1,
                    tool: "search", detail: "Riss", sources: 1, elapsed_ms: 2_000 });
        settleLive(msg, true);
        const step = host(msg);
        expect(step.active).toBe(false);
        expect(step.swarm?.status).toBe("finishing");
        expect(step.subagents!.map((w) => [w.status, w.stopRequested])).toEqual([
            ["active", true], ["active", true]]);
        // The clocks go on — the workers are still ending their step.
        vi.advanceTimersByTime(3_000);
        expect(workerElapsedMs(step.subagents![0])).toBe(5_000);

        // The resume reports: finishing, then each end, then the merge.
        feed(msg,
            { node: "swarm", status: "finishing", round: 2 },
            { node: "subagent", status: "stopped", round: 2, index: 0, steps: 1,
              sources: 1, elapsed_ms: 6_000 },
            { node: "subagent", status: "stopped", round: 2, index: 1, steps: 0,
              sources: 0, elapsed_ms: 5_000 },
            { node: "swarm", status: "done", round: 2, workers: 2, ms: 7_000, sources: 1 },
        );
        expect(step.subagents!.map((w) => [w.status, w.stopRequested])).toEqual([
            ["stopped", false], ["stopped", false]]);
        expect(step.swarm?.status).toBe("done");
    });

    it("settles a hand-over the resume never reported on at the very end", () => {
        const msg = swarmOf(1);
        settleLive(msg, true);
        settleLive(msg);
        expect(host(msg).swarm?.status).toBe("interrupted");
        expect(host(msg).subagents![0].status).toBe("interrupted");
    });
});

describe("a worker waiting for its place", () => {
    it("says queued, without a clock, until its start", () => {
        const msg = freshMsg();
        feed(msg,
            { node: "tool", status: "active", round: 1, tool: "delegate", args: "" },
            { node: "swarm", status: "active", round: 1, workers: 2, concurrency: 1 },
            { node: "subagent", status: "active", round: 1, index: 0, task: "A" },
            { node: "subagent", status: "active", round: 1, index: 1, task: "B", queued: true },
            { node: "subagent", status: "progress", round: 1, index: 0, step: 0, tool: "",
              detail: "", sources: 0, elapsed_ms: 0 },
        );
        const [first, second] = host(msg).subagents!;
        expect(first.queued).toBeFalsy();
        expect(second).toMatchObject({ status: "active", queued: true });
        vi.advanceTimersByTime(240_000);
        // Four minutes in the queue are not four minutes of work.
        expect(workerElapsedMs(second)).toBeNull();

        feed(msg, { node: "subagent", status: "progress", round: 1, index: 1, step: 0,
                    tool: "", detail: "", sources: 0, elapsed_ms: 0 });
        expect(second.queued).toBe(false);
        vi.advanceTimersByTime(20_000);
        // Counting from its start — and no jump back at its first report.
        expect(workerElapsedMs(second)).toBe(20_000);
        feed(msg, { node: "subagent", status: "progress", round: 1, index: 1, step: 1,
                    tool: "search", detail: "B", sources: 0, elapsed_ms: 20_000 });
        expect(workerElapsedMs(second)).toBe(20_000);
    });
});

/**
 * What the backend says beyond the written contract, each for a reason the
 * backend states (agentgraph/subagents.py): a swarm that queues for one of
 * MPA_SWARM_MAX_ACTIVE places, and the sentence why its workers run on
 * another model. None of it may be swallowed, and none of it may end a swarm.
 */
describe("beyond the contract", () => {
    it("shows a swarm queued for a place, and never as merged", () => {
        const msg = freshMsg();
        feed(msg,
            { node: "tool", status: "active", round: 1, tool: "delegate", args: "" },
            { node: "swarm", status: "waiting", round: 1, active: 2, cap: 2 },
        );
        const step = host(msg);
        expect(step.swarm).toMatchObject({ status: "waiting", waitActive: 2, waitCap: 2 });
        expect(step.active).toBe(true);
        expect(runningSwarm(msg)).toBe(step.swarm);

        feed(msg, { node: "swarm", status: "active", round: 1, workers: 2,
                    worker_model: "w", concurrency: 2 });
        expect(step.swarm).toMatchObject({ status: "active", workers: 2, workerModel: "w" });
    });

    it("keeps a synthetic host row open while its swarm waits", () => {
        const msg = freshMsg();
        feed(msg, { node: "swarm", status: "waiting", round: 1, active: 2, cap: 2 });
        const row = msg.steps[0] as ToolStep;
        expect(row).toMatchObject({ swarmHost: true, active: true });
        expect(row.swarm?.status).toBe("waiting");
    });

    it("does not end a swarm on a status it does not know", () => {
        const msg = swarmOf(1);
        feed(msg, { node: "swarm", status: "rebalancing" as PhaseEvent["status"], round: 2 });
        expect(host(msg).swarm?.status).toBe("active");
        expect(host(msg).active).toBe(true);
    });

    it("says why the workers run on the lead instead", () => {
        const msg = freshMsg();
        feed(msg,
            { node: "tool", status: "active", round: 1, tool: "delegate", args: "" },
            { node: "swarm", status: "active", round: 1, workers: 2, worker_model: "lead",
              concurrency: 1, note: "worker schläft, lead übernimmt" },
        );
        expect(host(msg).swarm?.note).toBe("worker schläft, lead übernimmt");
    });

    it("marks an unfinished queued swarm interrupted at the end of the stream", () => {
        const msg = freshMsg();
        feed(msg,
            { node: "tool", status: "active", round: 1, tool: "delegate", args: "" },
            { node: "swarm", status: "waiting", round: 1, active: 2, cap: 2 },
        );
        settleLive(msg);
        expect(host(msg).swarm?.status).toBe("interrupted");
        expect(runningSwarm(msg)).toBeNull();
    });
});
