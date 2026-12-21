import { describe, expect, it } from "vitest";
import { reactive } from "vue";
import {
    applyPhase,
    asNoteKind,
    asVerdict,
    settleLive,
    verdictMarks,
    type PhaseEvent,
} from "./agentStream";
import { renderAnswer } from "./markdown";
import { agentPayload, rebuildSteps } from "@/composables/useAgent";
import type {
    AgentMessage,
    LedgerStep,
    SubagentEntry,
    ToolStep,
    VerifyStep,
} from "@/composables/useAgent";

/**
 * The mechanisms of 2026-10-13 that stayed, as the page reads them off the
 * stream (decision log: "An answer is checked against its pages", "The lead
 * agent keeps a progress ledger", "A note on the board says what it is", "A
 * worker carries its stand"; the held wave and the scope
 * question went with the swarm's management, 2026-11-29):
 *
 *   verify/active|claim|done   a row that fills with verdicts, then counts
 *   ledger/done                a settled row per judged round
 *   subagent/stand, folded     the worker took stock and went on from it
 *   swarm/note kind, basis     what a note is
 *
 * And what the page does with them: the marks on the citation pills, the
 * stored steps of a reopened chat.
 */

function freshMsg(): AgentMessage {
    return reactive({ role: "agent", id: "m1", steps: [], status: "streaming",
                      sources: [] }) as AgentMessage;
}

function feed(msg: AgentMessage, ...events: Omit<PhaseEvent, "type">[]) {
    const timer = new Map<number, number>();
    for (const ev of events) applyPhase(msg, { type: "phase", ...ev } as PhaseEvent, timer);
}

const claim = (no: number, verdict: string, sentence: string, extra: Partial<PhaseEvent> = {}) =>
    ({ node: "verify", status: "claim", round: 3, no, verdict, sentence,
       quote: "", reason: "", file: "752329.pdf", place: "S. 4", model: "qwen3:8b", ms: 400,
       ...extra }) as Omit<PhaseEvent, "type">;

describe("an answer checked against its pages", () => {
    it("fills a row with the verdicts as they arrive and settles it with the counts", () => {
        const msg = freshMsg();
        feed(msg, { node: "verify", status: "active", round: 3, claims: 3, model: "qwen3:8b" });
        const row = msg.steps[0] as VerifyStep;
        expect(row).toMatchObject({ kind: "verify", active: true, claims: 3, model: "qwen3:8b",
                                    verdicts: [] });
        feed(msg, claim(1, "supported", "Rm = 510 MPa [Quelle 1].", { quote: "Rm 510 MPa" }),
             claim(1, "unsupported", "Rp0,2 = 400 MPa [Quelle 1].", { quote: "Rp0,2 355 MPa" }),
             claim(2, "unchecked", "Siehe Abbildung [Quelle 2].", { reason: "figure" }));
        expect(row.verdicts.map((v) => [v.no, v.verdict])).toEqual([
            [1, "supported"], [1, "unsupported"], [2, "unchecked"]]);
        expect(row.verdicts[1].quote).toBe("Rp0,2 355 MPa");
        expect(row.verdicts[2].reason).toBe("figure");
        feed(msg, { node: "verify", status: "done", round: 3, supported: 1, partial: 0,
                    unsupported: 1, unchecked: 1, repair: true, model: "qwen3:8b" });
        expect(row).toMatchObject({ active: false, supported: 1, unsupported: 1, unchecked: 1,
                                    repair: true });
        expect(msg.steps).toHaveLength(1);
    });

    it("marks every number with the worst verdict any claim citing it got", () => {
        const msg = freshMsg();
        feed(msg, { node: "verify", status: "active", round: 3, claims: 4 },
             claim(1, "supported", "a"), claim(1, "partial", "b"),
             claim(2, "unchecked", "c", { reason: "no_address" }),
             claim(3, "supported", "d"), claim(3, "unsupported", "e"),
             { node: "verify", status: "done", round: 3 });
        const marks = verdictMarks(msg);
        expect([...marks.entries()]).toEqual([[1, "partial"], [2, "unchecked"], [3, "unsupported"]]);
        // The newest row is the one that marks: a corrected answer's.
        feed(msg, { node: "verify", status: "active", round: 5, claims: 1 },
             claim(1, "supported", "a"), { node: "verify", status: "done", round: 5 });
        expect([...verdictMarks(msg).entries()]).toEqual([[1, "supported"]]);
        // A message without a check marks nothing.
        expect(verdictMarks(freshMsg()).size).toBe(0);
    });

    it("puts the mark on the citation pill", () => {
        const html = renderAnswer("Rm = 510 MPa [Quelle 1]. Rp0,2 = 400 MPa [Quelle 2].",
                                  [{ no: 1 }, { no: 2 }], [],
                                  new Map([[1, "supported"], [2, "unsupported"]]));
        expect(html).toContain('data-citation="1" data-verdict="supported"');
        expect(html).toContain('data-citation="2" data-verdict="unsupported"');
        // Without marks, the pill is as it was.
        expect(renderAnswer("[Quelle 1]", [{ no: 1 }])).not.toContain("data-verdict");
    });

    it("survives a reopened chat with its verdicts", () => {
        const msg = freshMsg();
        feed(msg, { node: "verify", status: "active", round: 3, claims: 1, model: "qwen3:8b" },
             claim(1, "partial", "Rm ≈ 510 MPa [Quelle 1].", { quote: "Rm 512 MPa" }),
             { node: "verify", status: "done", round: 3, supported: 0, partial: 1,
               unsupported: 0, unchecked: 0, repair: false });
        msg.status = "answer";
        msg.answer = "Rm ≈ 510 MPa [Quelle 1].";
        const stored = agentPayload(msg)!.steps;
        expect(stored).toEqual([{ kind: "verify", claims: 1, model: "qwen3:8b",
                                  verdicts: [expect.objectContaining({ no: 1, verdict: "partial",
                                                                       quote: "Rm 512 MPa" })],
                                  supported: 0, partial: 1, unsupported: 0, unchecked: 0 }]);
        const [rebuilt] = rebuildSteps(stored) as VerifyStep[];
        expect(rebuilt).toMatchObject({ kind: "verify", active: false, claims: 1, partial: 1,
                                        repair: false });
        expect(verdictMarks({ steps: [rebuilt] }).get(1)).toBe("partial");
    });

    it("reads a verdict word it does not know as unchecked", () => {
        expect(asVerdict("supported")).toBe("supported");
        expect(asVerdict("maybe")).toBe("unchecked");
        expect(asVerdict(undefined)).toBe("unchecked");
    });

    it("settles a row the stream left spinning", () => {
        const msg = freshMsg();
        feed(msg, { node: "verify", status: "active", round: 3, claims: 2 });
        settleLive(msg);
        expect(msg.steps[0].active).toBe(false);
    });
});

describe("the lead's ledger", () => {
    const entry = (extra: Partial<PhaseEvent> = {}): Omit<PhaseEvent, "type"> => ({
        node: "ledger", status: "done", round: 4, progress: false, loop: true,
        missing: "die Prüfnorm", next: "anders suchen", new_sources: 0, calls: 2,
        model: "qwen3:8b", ms: 900, dry: 2, stalled: true, forced: false, ...extra });

    it("settles a row per judged round, and keeps it in a reopened chat", () => {
        const msg = freshMsg();
        feed(msg, entry({ round: 3, progress: true, loop: false, dry: 0, stalled: false }),
             entry());
        const rows = msg.steps as LedgerStep[];
        expect(rows.map((r) => [r.kind, r.active, r.progress, r.loop, r.dry, r.stalled])).toEqual([
            ["ledger", false, true, false, 0, false], ["ledger", false, false, true, 2, true]]);
        expect(rows[1]).toMatchObject({ missing: "die Prüfnorm", next: "anders suchen",
                                        newSources: 0, calls: 2, model: "qwen3:8b", round: 4 });
        // A ledger that said nothing is unsaid, not false.
        feed(msg, entry({ progress: null, loop: null, missing: "", dry: 2, stalled: false }));
        expect(rows[2]).toMatchObject({ progress: null, loop: null, missing: undefined });
        msg.status = "answer";
        msg.answer = "Antwort";
        const stored = agentPayload(msg)!.steps;
        expect(stored[1]).toEqual({ kind: "ledger", progress: false, loop: true, dry: 2,
                                    stalled: true, forced: false, round: 4,
                                    missing: "die Prüfnorm", next: "anders suchen",
                                    new_sources: 0, calls: 2, model: "qwen3:8b" });
        const rebuilt = rebuildSteps(stored) as LedgerStep[];
        expect(rebuilt[1]).toMatchObject({ kind: "ledger", active: false, loop: true, dry: 2,
                                           stalled: true, newSources: 0 });
        expect(rebuilt[2]).toMatchObject({ progress: null, loop: null });
    });
});

function swarmOf(n: number, round = 2): AgentMessage {
    const msg = freshMsg();
    feed(msg, { node: "tool", status: "active", round, tool: "delegate", args: "" },
         { node: "swarm", status: "active", round, workers: n });
    for (let i = 0; i < n; i++) {
        feed(msg, { node: "subagent", status: "active", round, index: i, task: `T${i}` });
    }
    return msg;
}
const stepOf = (msg: AgentMessage) => msg.steps.find((s) => s.kind === "tool") as ToolStep;

describe("a worker that goes on from its Stand", () => {
    it("takes stock in its work, and the fold shows the Stand it went on from", () => {
        const msg = swarmOf(1);
        const [w] = stepOf(msg).subagents!;
        feed(msg, { node: "subagent", status: "stand", round: 2, index: 0, step: 12,
                    text: "BISHER: x\nOFFEN: y", sources: 2 },
             { node: "subagent", status: "folded", round: 2, index: 0, step: 12, dropped: 6,
               kept: 2 });
        expect(w.log?.map((s) => s.kind)).toEqual(["stand", "compact"]);
        expect(w.log?.at(-1)).toMatchObject({ kind: "compact", mode: "stand", count: 6,
                                              throughRound: 12, text: "BISHER: x\nOFFEN: y" });
        expect(w.status).toBe("active");
    });
});

describe("a note that says what it is", () => {
    it("keeps kind and basis on the head's note, with the default of old streams", () => {
        const msg = swarmOf(2);
        feed(msg, { node: "swarm", status: "note", round: 2, id: "n1", from: 0, to: 1,
                    text: "S. 1 gegen S. 3", finds: [], step: 2, kind: "contradiction",
                    basis: "interpreted" },
             { node: "swarm", status: "note", round: 2, id: "n3", from: 1, to: null,
               text: "ohne Art", finds: [], step: 3 });
        const notes = stepOf(msg).swarm!.notes!;
        expect(notes.map((n) => [n.id, n.kind, n.basis])).toEqual([
            ["n1", "contradiction", "interpreted"], ["n3", "finding", null]]);
        expect(asNoteKind("open", "finding")).toBe("open");
        expect(asNoteKind("hint", "finding")).toBe("finding");
        expect(asNoteKind("rumour", "finding")).toBe("finding");
    });

});

/** Unused-import guard: the worker type is part of the contract above. */
void (null as unknown as SubagentEntry);
