import { describe, expect, it } from "vitest";
import { reactive } from "vue";
import recording from "./stagedStreamRecording.json";
import {
    applyPhase,
    applyResult,
    parseBlock,
    runningSwarm,
    settleLive,
    verdictMarks,
} from "./agentStream";
import { agentPayload, rebuildSteps } from "@/composables/useAgent";
import type {
    AgentMessage,
    CompactStep,
    LedgerStep,
    StandStep,
    ToolStep,
    VerifyStep,
} from "@/composables/useAgent";

/**
 * The staged agent's stream AS THE BACKEND SENDS IT: every scene in
 * `stagedStreamRecording.json` was recorded off the real code (the whole graph
 * for a turn, the swarm the lead runs) by
 * `python/app/tests/test_the_page_reads_the_stream_it_is_sent.py`, which also
 * fails the moment the backend sends an event of a shape this recording does
 * not hold. Here the recording is read the way the research column reads a
 * stream — framed as the server frames it, parsed by `parseBlock`, dispatched
 * by type, settled at the end. Nobody steers the swarm (2026-11-29): the
 * page watches what the lead's workers do.
 *
 * `stagedAgentStream.test.ts` holds the reducer to the contract as written;
 * this file holds it to what is actually sent.
 */

type Raw = Record<string, unknown>;
const scenes = recording.scenes as unknown as Record<string, Raw[]>;
const THREAD = "t-seam";

/** A scene played event by event, the way `useAgent.runStream` does. */
function player(scene: string, before: Raw[] = []) {
    const events = [...before, ...scenes[scene]];
    const msg = reactive<AgentMessage>({
        role: "agent", id: "m", steps: [], status: "streaming", sources: [],
    }) as AgentMessage;
    const timer = new Map<number, number>();
    let thread: string | null = null;
    let at = 0;

    function take(raw: Raw) {
        const ev = parseBlock(`data: ${JSON.stringify(raw)}\n`);
        if (!ev || ev === "done") return;
        if (ev.type === "session") thread = ev.session_id;
        else if (ev.type === "phase") applyPhase(msg, ev, timer);
        else if (ev.type === "result") applyResult(msg, ev);
    }

    return {
        msg,
        thread: () => thread,
        /** Play up to and including the first event `hit` accepts. */
        until(hit: (raw: Raw) => boolean) {
            while (at < events.length) {
                const raw = events[at++];
                take(raw);
                if (hit(raw)) return;
            }
            throw new Error(`scene ${scene}: the event never came`);
        },
        /** Play the rest; the stream ends. */
        end() {
            while (at < events.length) take(events[at++]);
            settleLive(msg);
        },
    };
}

const is = (node: string, status?: string) => (raw: Raw) =>
    raw.node === node && (status === undefined || raw.status === status);
const delegateStep = (msg: AgentMessage) =>
    msg.steps.find((s) => s.kind === "tool" && (s as ToolStep).tool === "delegate") as ToolStep;
const nothingSpins = (msg: AgentMessage) => msg.steps.every((s) => !s.active);
/** Every step of the turn is a step the chat draws for the lead: no row of
 *  a question to the person. */
const asksNothing = (msg: AgentMessage) => msg.steps.every((s) => s.kind !== "stand"
    && (s.kind as string) !== "ask");

describe("the recording", () => {
    it("holds the scenes the backend records", () => {
        expect(Object.keys(scenes).sort()).toEqual(
            ["ceiling", "compacted", "exhausted", "finished", "folded", "ledgered", "narrated",
             "queued", "shared", "stalled", "swarm_turn", "verified"]);
    });
});

describe("a swarm the lead sent out itself, as sent", () => {
    it("reads as the lead's delegate call, the swarm and a cited answer", () => {
        const play = player("swarm_turn");
        // No plan, no "Dein Plan" (2026-11-29): the lead's first round calls
        // `delegate` with the directions it chose.
        play.until(is("tool", "active"));
        expect(play.msg.steps.map((s) => s.kind)).toEqual(["tool"]);
        expect(delegateStep(play.msg).rawArgs).toEqual(
            { tasks: ["Nur Bericht 752329: Befunde", "Nur Bericht 752466: Befunde"] });

        play.until(is("swarm", "active"));
        const swarm = delegateStep(play.msg).swarm!;
        expect(swarm).toMatchObject({ status: "active", workers: 2, concurrency: 1,
                                      workerModel: "qwen3.8-27b-int4", think: false });
        expect(runningSwarm(play.msg)).toStrictEqual(swarm);

        // One at a time on this engine: the second worker waits for its place
        // until its own start (step 0) — no clock and no spinner until then.
        play.until(is("subagent", "progress"));
        const [first, second] = delegateStep(play.msg).subagents!;
        expect(first).toMatchObject({ status: "active", steps: 0, queued: false });
        expect(second).toMatchObject({ status: "active", queued: true });

        // Its first step is a model call: no call spins yet.
        play.until((raw) => is("subagent", "progress")(raw) && (raw.step as number) >= 1);
        expect(first).toMatchObject({ status: "active", steps: 1 });
        expect(first.log ?? []).toEqual([]);
        // What it said beside its call: a reasoning row of its work
        // (2026-10-15), as the chat draws the lead's.
        play.until((raw) => is("subagent", "thought")(raw) && raw.index === 0);
        expect(first.log).toMatchObject([{ kind: "thinking", active: false,
                                           text: "Erst die Befunde suchen." }]);
        // Then its search, a spinning tool row with the arguments structured
        // for the row's labels.
        play.until((raw) => is("subagent", "progress")(raw) && !!raw.tool);
        const call = first.log!.at(-1) as ToolStep;
        expect(call).toMatchObject({ kind: "tool", active: true, tool: "search" });
        expect(call.args).toContain("752329");
        expect(String(call.rawArgs?.query)).toContain("752329");
        play.until((raw) => is("subagent", "progress")(raw) && raw.index === 1);
        expect(second.queued).toBe(false);

        // What the first worker found is on its row before the merge, keyed
        // and addressed, never numbered (2026-09-26).
        expect(first.finds).toHaveLength(1);
        expect(first.finds![0]).toMatchObject({ key: "a.pdf|S. 1", file: "a.pdf", place: "S. 1",
                                                step: 1 });
        expect("no" in first.finds![0]).toBe(false);
        // The row's count grew with the find, before the next progress said so.
        expect(first.sources).toBe(1);

        play.end();
        const msg = play.msg;
        expect(play.thread()).toBe(THREAD);
        // The merge names the number under the same key.
        expect(delegateStep(msg).swarm!.numbers).toEqual({ "a.pdf|S. 1": 1, "b.pdf|S. 1": 2 });
        // No thought before the delegate: the lead's call is its plan.
        expect(msg.steps.some((s) => s.kind === "thinking")).toBe(false);
        expect(asksNothing(msg)).toBe(true);
        const step = delegateStep(msg);
        expect(step.swarm).toMatchObject({ status: "done", workers: 2, sources: 2 });
        expect(step.subagents!.map((w) => [w.index, w.status, w.steps, w.sources]))
            .toEqual([[0, "done", 2, 1], [1, "done", 2, 1]]);
        expect(msg.status).toBe("answer");
        expect(msg.answer).toBe("Vergleich: [Quelle 1] gegen [Quelle 2].");
        expect(msg.sources.map((s) => s.file)).toEqual(["a.pdf", "b.pdf"]);
        expect(runningSwarm(msg)).toBeNull();
        expect(nothingSpins(msg)).toBe(true);
    });
});

describe("a swarm the turn ended, as sent", () => {
    it("merges what its workers have and settles every worker stopped", () => {
        // "Answer now" or a course correction ends the swarm with the turn:
        // the backend has every worker finish its step and merges.
        const play = player("finished", [{ type: "phase", node: "tool", round: 3,
                                           tool: "delegate", status: "active", args: "" }]);
        play.until(is("swarm", "active"));
        const step = delegateStep(play.msg);
        play.until((raw) => is("subagent", "active")(raw) && raw.index === 2);
        expect(step.subagents!.map((w) => [w.index, w.queued ?? false])).toEqual(
            [[0, false], [1, false], [2, true]]);

        play.until(is("swarm", "finishing"));
        expect(step.swarm!.status).toBe("finishing");
        expect(runningSwarm(play.msg)).not.toBeNull();

        play.end();
        expect(step.swarm).toMatchObject({ status: "done", workers: 3, sources: 2 });
        expect(step.subagents!.map((w) => [w.status, w.steps, w.sources])).toEqual(
            [["stopped", 1, 1], ["stopped", 1, 1], ["stopped", 0, 0]]);
        expect(runningSwarm(play.msg)).toBeNull();
        expect(asksNothing(play.msg)).toBe(true);
    });
});

describe("a worker out of steps, as sent (2026-09-26)", () => {
    it("settles done and says so, with its find told before and numbered after", () => {
        const play = player("exhausted");
        play.until(is("subagent", "found"));
        const [worker] = delegateStep(play.msg).subagents!;
        expect(worker.finds?.map((f) => f.key)).toEqual(["bericht-0.pdf|S. 1"]);
        expect(worker.status).toBe("active");

        play.end();
        expect(worker).toMatchObject({ status: "done", exhausted: true, steps: 1, sources: 1 });
        expect(delegateStep(play.msg).swarm!.numbers).toEqual({ "bericht-0.pdf|S. 1": 1 });
        expect(nothingSpins(play.msg)).toBe(true);
    });
});

describe("a worker that finds nothing new, as sent (2026-11-29)", () => {
    it("says so in its work and answers from what it has, asking nobody", () => {
        const play = player("stalled", [{ type: "phase", node: "tool", round: 6,
                                          tool: "delegate", status: "active", args: "" }]);
        play.until(is("subagent", "stalled"));
        const [worker] = delegateStep(play.msg).subagents!;
        // Three searches, one place: the last two brought nothing new.
        expect(worker.status).toBe("active");
        expect(worker.log?.some((s) => s.kind === "tool" && s.active)).toBe(false);
        const calls = (worker.log ?? []).filter((s): s is ToolStep => s.kind === "tool");
        expect(calls.map((c) => [c.tool, c.count, c.brought?.repeatOf])).toEqual(
            [["search", 1, undefined], ["search", 1, 1], ["search", 1, 1]]);
        expect(worker.log?.at(-1)).toMatchObject({ kind: "stand", what: "stalled", step: 3,
                                                   dry: 2, active: false });
        expect(runningSwarm(play.msg)).not.toBeNull();
        expect(asksNothing(play.msg)).toBe(true);

        play.end();
        expect(worker.status).toBe("done");
        expect(worker.answer).toContain("die Prüfnorm bleibt offen");
        expect(delegateStep(play.msg).swarm!.numbers).toEqual({ "bericht-0.pdf|S. 1": 1 });
        expect(nothingSpins(play.msg)).toBe(true);
    });
});

describe("a worker at its step ceiling, as sent (2026-11-29)", () => {
    it("says so in its work and answers from what it has", () => {
        const play = player("ceiling", [{ type: "phase", node: "tool", round: 7,
                                          tool: "delegate", status: "active", args: "" }]);
        play.until(is("subagent", "ceiling"));
        const [worker] = delegateStep(play.msg).subagents!;
        expect(worker.status).toBe("active");
        expect(worker.log?.at(-1)).toMatchObject({ kind: "stand", what: "ceiling", step: 1 });

        play.end();
        expect(worker).toMatchObject({ status: "done", steps: 2, sources: 1 });
        expect(worker.exhausted).toBeUndefined();
        expect(worker.answer).toContain("Befund");
        expect(asksNothing(play.msg)).toBe(true);
        // Stored and rebuilt, the row stays in the worker's work.
        const rebuilt = rebuildSteps(agentPayload({ ...play.msg, answer: "x" })!.steps);
        const log = (rebuilt.find((s) => s.kind === "tool") as ToolStep).subagents![0].log!;
        expect(log.find((s) => s.kind === "stand")).toMatchObject({ what: "ceiling", step: 1 });
    });
});

describe("a swarm with a board, as sent (2026-09-26)", () => {
    it("keeps the worker's note on the head, who read it, and its find numbered after the merge", () => {
        const play = player("shared", [{ type: "phase", node: "tool", round: 5,
                                         tool: "delegate", status: "active", args: "" }]);
        // Worker 1 writes for worker 2: the text as the page reads it, the
        // find keyed like its `found`. Only a worker writes (2026-11-29).
        play.until(is("swarm", "note"));
        const swarm = delegateStep(play.msg).swarm!;
        expect(swarm.notes).toHaveLength(1);
        expect(swarm.notes![0]).toMatchObject({ from: 0, to: 1, step: 2, readBy: [],
                                                text: "Die Tabelle steht auf (bericht-0.pdf, S. 1)." });
        expect(swarm.notes![0].finds.map((f) => f.key)).toEqual(["bericht-0.pdf|S. 1"]);
        expect("no" in swarm.notes![0].finds[0]).toBe(false);

        play.until((raw) => is("subagent", "read")(raw) && raw.index === 1);
        expect(swarm.notes![0].readBy).toEqual([1]);

        play.end();
        expect(swarm.numbers).toEqual({ "bericht-0.pdf|S. 1": 1, "bericht-1.pdf|S. 1": 2 });
        expect(swarm.status).toBe("done");
        expect(nothingSpins(play.msg)).toBe(true);
    });
});

describe("a queued swarm, as sent", () => {
    it("waits with its numbers and ends merged", () => {
        // No delegate step before it: the swarm opens a host row of its own.
        const play = player("queued");
        play.until(is("swarm", "waiting"));
        const host = play.msg.steps[0] as ToolStep;
        expect(host).toMatchObject({ swarmHost: true, active: true });
        expect(host.swarm).toMatchObject({ status: "waiting", waitActive: 1, waitCap: 1 });
        expect(runningSwarm(play.msg)).not.toBeNull();

        play.end();
        expect(host.swarm).toMatchObject({ status: "done", workers: 2, sources: 0 });
        expect(host.subagents!.map((w) => w.status)).toEqual(["stopped", "stopped"]);
        expect(host.active).toBe(false);
    });
});

describe("a compacted research, as sent (2026-09-26)", () => {
    it("reads the Stand and the stubs as rows between the rounds, and the Stand's text", () => {
        const play = player("compacted");
        // Three rounds go by without a row: the window has room.
        play.until((raw) => is("llm", "active")(raw) && raw.round === 3);
        expect(play.msg.steps.filter((s) => s.kind === "compact")).toHaveLength(0);

        // Before round 4 the transcript is condensed: the Stand for round 1,
        // then round 2's result stubbed — two settled rows, in that order.
        play.until(is("compact", "done"));
        play.until(is("compact", "done"));
        const rows = play.msg.steps.filter((s): s is CompactStep => s.kind === "compact");
        expect(rows.map((r) => [r.mode, r.count, r.throughRound, r.round]))
            .toEqual([["stand", 2, 1, 3], ["stub", 1, undefined, 3]]);
        const [stand, stub] = rows;
        expect(stand).toMatchObject({ active: false, model: "qwen3:8b", ms: 1200 });
        expect(stand.text).toContain("FRAGE: Welche Bewertungsgruppe");
        expect(stand.text).toContain("[Quelle 1]");
        expect(stand.beforeTokens!).toBeGreaterThan(stand.afterTokens!);
        expect(stub.beforeTokens).toBe(stand.afterTokens);
        expect(stub.afterTokens!).toBeLessThan(stub.beforeTokens!);
        expect(stub.text).toBeUndefined();
        // The rows sit after round 3's tool step — and round 4 follows them.
        const kinds = play.msg.steps.map((s) => s.kind);
        const at = kinds.indexOf("compact");
        expect(kinds.slice(at - 1)).toEqual(["tool", "compact", "compact"]);
        play.until((raw) => is("tool", "done")(raw) && raw.round === 4);
        expect(play.msg.steps.map((s) => s.kind).slice(at + 2)).toEqual(["thinking", "tool"]);

        play.end();
        expect(play.msg.status).toBe("answer");
        expect(play.msg.answer).toBe("Gruppe B [Quelle 1].");
        expect(play.msg.sources).toHaveLength(4);
        expect(nothingSpins(play.msg)).toBe(true);
    });
});

describe("a narrated swarm, as sent (2026-09-25)", () => {
    it("reads the narrator's word on the whole swarm off the wire", () => {
        const play = player("narrated", [{ type: "phase", node: "tool", round: 3,
                                           tool: "delegate", status: "active", args: "" }]);
        play.until(is("swarm", "active"));
        const swarm = delegateStep(play.msg).swarm!;
        expect(swarm).toMatchObject({ status: "active", narrator: "qwen3:8b" });
        expect("workerCap" in swarm).toBe(false);

        play.end();
        const step = delegateStep(play.msg);
        expect(step.swarm!.status).toBe("done");
        expect(step.swarm!.narration).toMatchObject({
            text: "Zwei Richtungen laufen, eine hat schon Funde.", model: "qwen3:8b" });
        // The narrator speaks of the swarm, not for the worker: its own
        // steps say what it does (2026-10-15).
        for (const w of step.subagents!) {
            expect((w.log ?? []).filter((s): s is ToolStep => s.kind === "tool")
                .map((s) => s.tool)).toEqual(["search"]);
            expect(w.status).toBe("done");
        }
        expect(runningSwarm(play.msg)).toBeNull();
        expect(nothingSpins(play.msg)).toBe(true);
    });
});

describe("an answer checked against its pages, as sent (2026-10-13)", () => {
    it("marks the wrong group and corrects the sentence where it stands (2026-11-06)", () => {
        const play = player("verified");
        play.until(is("verify", "active"));
        const row = play.msg.steps.find((s) => s.kind === "verify") as VerifyStep;
        expect(row).toMatchObject({ active: true, claims: 1, model: "qwen3:8b", verdicts: [] });
        // The answer being checked stands on the page meanwhile.
        expect(play.msg.answer).toContain("Gruppe C");

        play.until(is("verify", "claim"));
        expect(row.verdicts).toEqual([expect.objectContaining({
            no: 1, verdict: "unsupported", file: "bericht-752329.pdf", place: "S. 1",
            quote: "Bewertungsgruppe B nach DIN EN ISO 5817" })]);
        expect(row.verdicts[0].sentence).toContain("Gruppe C");
        // Its mark on the citation: the worst verdict of the number.
        expect(verdictMarks(play.msg).get(1)).toBe("unsupported");

        // The sentence is being corrected: the answer stays, and says so.
        play.until(is("verify", "mending"));
        expect(row.mending).toBe(1);
        expect(play.msg.answer).toContain("Gruppe C");

        // Corrected where it stood: never withdrawn.
        play.until(is("answer", "patch"));
        expect(play.msg.answer).toBe("Bericht 752329 ist in Gruppe B eingestuft [Quelle 1].");
        expect(row.edits).toEqual([{ before: "Bericht 752329 ist in Gruppe C eingestuft [Quelle 1].",
                                     after: "Bericht 752329 ist in Gruppe B eingestuft [Quelle 1]." }]);

        play.end();
        const rows = play.msg.steps.filter((s): s is VerifyStep => s.kind === "verify");
        expect(rows).toHaveLength(1);
        expect(rows[0]).toMatchObject({ active: false, supported: 1, unsupported: 0, repair: true });
        expect(rows[0].mending).toBeUndefined();
        expect(verdictMarks(play.msg).get(1)).toBe("supported");
        expect(play.msg.answer).toContain("Gruppe B");
        expect(play.msg.status).toBe("answer");
        expect(nothingSpins(play.msg)).toBe(true);
        // Stored and rebuilt, the marks and the edits survive.
        const stored = agentPayload(play.msg)!.steps;
        const rebuilt = rebuildSteps(stored);
        expect(verdictMarks({ steps: rebuilt }).get(1)).toBe("supported");
        expect((rebuilt.find((s) => s.kind === "verify") as VerifyStep).edits).toHaveLength(1);
    });
});

describe("the lead's ledger, as sent (2026-10-13)", () => {
    it("reads one row per round, the third stalled", () => {
        const play = player("ledgered");
        play.end();
        const rows = play.msg.steps.filter((s): s is LedgerStep => s.kind === "ledger");
        // The second and third rounds found no new source: settled without
        // the ledger model (2026-12-04), so they say nothing about a loop.
        expect(rows.map((r) => [r.progress, r.loop, r.dry, r.stalled, r.forced])).toEqual([
            [true, false, 0, false, false],
            [false, null, 1, false, false],
            [false, null, 2, true, false]]);
        expect(rows[0]).toMatchObject({ missing: "die Prüfnorm", next: "S. 2 lesen",
                                        model: "qwen3:8b", calls: 1 });
        expect(rows[2]).toMatchObject({ newSources: 0, calls: 1 });
        expect(rows.every((r) => !r.active)).toBe(true);
        expect(play.msg.answer).toContain("Gruppe B");
        const rebuilt = rebuildSteps(agentPayload(play.msg)!.steps);
        expect(rebuilt.filter((s) => s.kind === "ledger")).toHaveLength(3);
        expect(rebuilt.find((s) => s.kind === "ledger")).toMatchObject({ dry: 0, stalled: false });
    });
});

describe("a worker that goes on from its Stand, as sent (2026-10-13)", () => {
    it("takes stock, says how much of its log went, and searches on", () => {
        const play = player("folded", [{ type: "phase", node: "tool", round: 9,
                                         tool: "delegate", status: "active", args: "" }]);
        play.until(is("subagent", "stand"));
        const [worker] = delegateStep(play.msg).subagents!;
        const stand = worker.log!.at(-1) as StandStep;
        expect(stand).toMatchObject({ kind: "stand", what: "stand", step: 3, sources: 1,
                                      active: false });
        // Its lines read as the page reads them: the place, never its number.
        expect(stand.text).toBe(
            "BISHER: Befund (bericht-0.pdf, S. 1)\nOFFEN: die Prüfnorm\nWEITER: nichts");
        expect(asksNothing(play.msg)).toBe(true);

        play.until(is("subagent", "folded"));
        const fold = worker.log!.at(-1) as CompactStep;
        expect(fold).toMatchObject({ kind: "compact", mode: "stand", throughRound: 3, count: 4 });
        expect(fold.text).toBe(stand.text);
        expect(worker.status).toBe("active");

        play.end();
        expect(worker.status).toBe("done");
        expect(worker.answer).toBe("Befund ⟦1⟧");
        expect(nothingSpins(play.msg)).toBe(true);
    });
});

describe("a note that says what it is, as sent (2026-10-13)", () => {
    it("reads the worker's contradiction off the board", () => {
        const play = player("shared", [{ type: "phase", node: "tool", round: 5,
                                         tool: "delegate", status: "active", args: "" }]);
        play.end();
        const notes = delegateStep(play.msg).swarm!.notes!;
        expect(notes).toHaveLength(1);
        expect(notes[0]).toMatchObject({ from: 0, kind: "contradiction", basis: "interpreted",
                                         to: 1 });
    });
});
