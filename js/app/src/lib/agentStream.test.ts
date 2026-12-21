import { describe, expect, it } from "vitest";
import { applyPhase, applyResult, parseBlock, toolResultsAsSources, verdictMarks } from "./agentStream";
import type { AgentMessage, ToolStep, VerifyStep } from "@/composables/useAgent";

/**
 * The one reading of the agent stream, pinned down: both the singleton chat
 * and the comparison panels grow their messages through these reducers, so
 * what is asserted here is what BOTH surfaces show — including the pieces
 * the panel's former hand copy silently lost (subagent rows, clickable tool
 * results).
 */

function freshMsg(): AgentMessage {
    return { role: "agent", id: "m1", steps: [], status: "streaming", sources: [] };
}

describe("parseBlock", () => {
    it("reads data-framed JSON and the DONE sentinel", () => {
        expect(parseBlock('data: {"type":"session","session_id":"t1"}'))
            .toEqual({ type: "session", session_id: "t1" });
        expect(parseBlock("data: [DONE]")).toBe("done");
        expect(parseBlock("data: not json")).toBeNull();
        expect(parseBlock(": keepalive")).toBeNull();
    });
});

describe("applyPhase", () => {
    it("grows tool steps with results and closes them", () => {
        const msg = freshMsg();
        const timer = new Map<number, number>();
        const surfaced: unknown[] = [];
        applyPhase(msg, {
            type: "phase", node: "tool", status: "active", round: 0,
            tool: "search", args: "Reibschweißen", raw_args: { query: "Reibschweißen" },
        }, timer);
        applyPhase(msg, {
            type: "phase", node: "tool", status: "done", round: 0, tool: "search",
            count: 5, duration_s: 1.2,
            results: [{ no: 1, file: "a.pdf", place: "S. 3", matches: ["riss"] }],
        }, timer, { onToolResults: (found) => surfaced.push(...found) });

        const step = msg.steps[0] as ToolStep;
        expect(step.active).toBe(false);
        expect(step.count).toBe(5);
        expect(step.results).toHaveLength(1);
        expect(surfaced).toEqual([{
            no: 1, file: "a.pdf", place: "S. 3", matches: ["riss"],
            file_id: undefined, file_version: undefined,
            item_type: undefined, item_id: undefined, locator: undefined,
        }]);
    });

    it("attaches subagent rows to their delegate step", () => {
        const msg = freshMsg();
        const timer = new Map<number, number>();
        applyPhase(msg, { type: "phase", node: "tool", status: "active", round: 1,
                          tool: "delegate", args: "" }, timer);
        applyPhase(msg, { type: "phase", node: "subagent", status: "active",
                          index: 0, task: "Bericht A zusammenfassen" }, timer);
        applyPhase(msg, { type: "phase", node: "subagent", status: "done",
                          index: 0, steps: 4, sources: 3 }, timer);
        applyPhase(msg, { type: "phase", node: "subagent", status: "active",
                          index: 1, task: "Bericht B zusammenfassen" }, timer);
        applyPhase(msg, { type: "phase", node: "subagent", status: "error",
                          index: 1, error: "Budget erschöpft" }, timer);

        const host = msg.steps[0] as ToolStep;
        expect(host.subagents).toHaveLength(2);
        expect(host.subagents?.[0]).toMatchObject({ status: "done", steps: 4, sources: 3 });
        expect(host.subagents?.[1]).toMatchObject({ status: "error", error: "Budget erschöpft" });
    });

    it("streams thinking per round and settles it when the answer starts", () => {
        const msg = freshMsg();
        const timer = new Map<number, number>();
        applyPhase(msg, { type: "phase", node: "llm", status: "active", round: 0 }, timer);
        applyPhase(msg, { type: "phase", node: "thought", status: "delta",
                          round: 0, delta: "Erst suchen …" }, timer);
        applyPhase(msg, { type: "phase", node: "answer", status: "active", round: 0 }, timer);
        applyPhase(msg, { type: "phase", node: "answer", status: "delta",
                          round: 0, delta: "Es gibt drei Berichte" }, timer);

        expect(msg.steps[0]).toMatchObject({ kind: "thinking", active: false,
                                             text: "Erst suchen …" });
        expect(msg.answer).toBe("Es gibt drei Berichte");
    });

    it("drops a provisional answer on discard", () => {
        const msg = freshMsg();
        const timer = new Map<number, number>();
        applyPhase(msg, { type: "phase", node: "answer", status: "delta",
                          round: 0, delta: "Halbsatz" }, timer);
        applyPhase(msg, { type: "phase", node: "answer", status: "discard", round: 0 }, timer);
        expect(msg.answer).toBeUndefined();
    });

    it("keeps the words beside a tool call apart from the reasoning (2026-11-06)", () => {
        const msg = freshMsg();
        const timer = new Map<number, number>();
        applyPhase(msg, { type: "phase", node: "thought", status: "active", round: 1 }, timer);
        applyPhase(msg, { type: "phase", node: "thought", status: "delta",
                          round: 1, delta: "Erst suchen" }, timer);
        // The model starts writing: the reasoning row stops spinning, and
        // nothing is an answer yet.
        applyPhase(msg, { type: "phase", node: "thought", status: "settle", round: 1 }, timer);
        expect(msg.steps[0]).toMatchObject({ active: false, text: "Erst suchen" });
        expect(msg.answer).toBeUndefined();
        applyPhase(msg, { type: "phase", node: "thought", status: "done", round: 1,
                          text: "Erst suchen", said: "Ich sehe mir die Zugversuche an." }, timer);
        expect(msg.steps).toHaveLength(1);
        expect(msg.steps[0]).toMatchObject({ text: "Erst suchen",
                                             said: "Ich sehe mir die Zugversuche an." });
        expect(msg.answer).toBeUndefined();
    });

    it("corrects a sentence of the answer where it stands, never withdrawing it (2026-11-06)", () => {
        const msg = freshMsg();
        const timer = new Map<number, number>();
        const before = "Rp0,2 betrug 400 MPa [Quelle 1].";
        const after = "Rp0,2 betrug 355 MPa [Quelle 1].";
        applyPhase(msg, { type: "phase", node: "answer", status: "delta", round: 2,
                          delta: `Rm lag bei 510 MPa [Quelle 1]. ${before}` }, timer);
        applyPhase(msg, { type: "phase", node: "verify", status: "active", round: 2, claims: 2 }, timer);
        applyPhase(msg, { type: "phase", node: "verify", status: "claim", round: 2, no: 1,
                          sentence: before, verdict: "unsupported" }, timer);
        applyPhase(msg, { type: "phase", node: "verify", status: "mending", round: 2, count: 1 }, timer);
        const row = msg.steps[0] as VerifyStep;
        expect(row.mending).toBe(1);
        // The answer stands while the sentence is corrected.
        expect(msg.answer).toContain(before);
        applyPhase(msg, { type: "phase", node: "answer", status: "patch", round: 2,
                          answer: `Rm lag bei 510 MPa [Quelle 1]. ${after}`,
                          edits: [{ before, after }] }, timer);
        expect(msg.answer).toBe(`Rm lag bei 510 MPa [Quelle 1]. ${after}`);
        expect(row.edits).toEqual([{ before, after }]);
        applyPhase(msg, { type: "phase", node: "verify", status: "done", round: 2,
                          supported: 2, unsupported: 0, repair: true,
                          verdicts: [{ no: 1, sentence: "Rm lag bei 510 MPa [Quelle 1].", verdict: "supported" },
                                     { no: 1, sentence: after, verdict: "supported" }],
                          edits: [{ before, after }] }, timer);
        expect(row.active).toBe(false);
        expect(row.mending).toBeUndefined();
        expect(row.verdicts.map((v) => v.verdict)).toEqual(["supported", "supported"]);
        // The marks on the citations are the corrected answer's.
        expect(verdictMarks(msg).get(1)).toBe("supported");
    });

    it("gives every step a key of its own, even where a row was taken out", () => {
        const msg = freshMsg();
        const timer = new Map<number, number>();
        applyPhase(msg, { type: "phase", node: "tool", status: "active", round: 1,
                          tool: "search", args: "a" }, timer);
        msg.steps.splice(0, 1);
        applyPhase(msg, { type: "phase", node: "tool", status: "active", round: 1,
                          tool: "search", args: "b" }, timer);
        applyPhase(msg, { type: "phase", node: "tool", status: "active", round: 1,
                          tool: "search", args: "c" }, timer);
        const other = freshMsg();
        applyPhase(other, { type: "phase", node: "tool", status: "active", round: 1,
                            tool: "search", args: "d" }, timer);
        const keys = [...msg.steps, ...other.steps].map((s) => s.key);
        expect(new Set(keys).size).toBe(keys.length);
    });
});

describe("the wait for the model", () => {
    it("stamps the message when a round is handed over", () => {
        const msg = freshMsg();
        const timer = new Map<number, number>();
        const before = Date.now();

        applyPhase(msg, { type: "phase", node: "llm", status: "active", round: 0 },
                   timer);

        expect(msg.waitingSince).toBeGreaterThanOrEqual(before);
        expect(timer.get(0)).toBe(msg.waitingSince);
    });

    it("re-stamps for every round, not only the first", () => {
        const msg = freshMsg();
        const timer = new Map<number, number>();
        applyPhase(msg, { type: "phase", node: "llm", status: "active", round: 0 },
                   timer);
        const first = msg.waitingSince;
        applyPhase(msg, { type: "phase", node: "thought", status: "active", round: 0 },
                   timer);
        applyPhase(msg, { type: "phase", node: "llm", status: "active", round: 1 },
                   timer);

        expect(msg.waitingSince).toBeGreaterThanOrEqual(first as number);
        expect(timer.get(1)).toBe(msg.waitingSince);
    });

    it("stamps the WORKING clock once, at the first round", () => {
        // Two different moments, and the difference is the point: `waitingSince`
        // restarts every round, `workingSince` is set once and stands for the
        // turn. A cold start is minutes of `model` phase before the first
        // round is handed over, and it says nothing about the research — which
        // is why the composer's patience counts from here and not from the
        // first event of the turn.
        const msg = freshMsg();
        const timer = new Map<number, number>();
        applyPhase(msg, { type: "phase", node: "model", status: "active", round: 0 },
                   timer);
        expect(msg.workingSince).toBeUndefined();

        applyPhase(msg, { type: "phase", node: "llm", status: "active", round: 0 },
                   timer);
        const started = msg.workingSince;
        expect(started).toBeGreaterThan(0);

        applyPhase(msg, { type: "phase", node: "llm", status: "active", round: 1 },
                   timer);
        expect(msg.workingSince).toBe(started);
    });

    it("is not touched by the round closing", () => {
        // `done` says the round produced its tool calls, not that the next one
        // has begun — the stamp belongs to the handover.
        const msg = freshMsg();
        const timer = new Map<number, number>();
        applyPhase(msg, { type: "phase", node: "llm", status: "active", round: 0 },
                   timer);
        const stamped = msg.waitingSince;
        applyPhase(msg, { type: "phase", node: "llm", status: "done", round: 0 },
                   timer);

        expect(msg.waitingSince).toBe(stamped);
    });
});

describe("what a round says about itself", () => {
    it("keeps the last status line, verdict and all", () => {
        const msg = freshMsg();
        const timer = new Map<number, number>();
        applyPhase(msg, { type: "phase", node: "progress", round: 1, found: false,
                          doing: "Volltextsuche Kerbschlag",
                          next: "Bericht 2019-045 lesen" }, timer);

        expect(msg.progress).toMatchObject({
            found: false, doing: "Volltextsuche Kerbschlag",
            next: "Bericht 2019-045 lesen", round: 1,
        });

        // A live status, not a log: the newest line is the one that holds.
        applyPhase(msg, { type: "phase", node: "progress", round: 2, found: true,
                          doing: "Seite 12 prüfen", next: "antworten" }, timer);
        expect(msg.progress).toMatchObject({ found: true, round: 2 });
    });

    it("leaves the verdict unsaid when the round did not say it", () => {
        // Three-valued on purpose: only a plain `false` is the model stating
        // that nothing carries the question, and only that statement may put
        // the "ask outside the house" offer on somebody's screen.
        const msg = freshMsg();
        applyPhase(msg, { type: "phase", node: "progress", round: 1,
                          doing: "suche weiter" }, new Map());
        expect(msg.progress?.found).toBeNull();
        expect(msg.progress?.next).toBe("");
    });
});

describe("applyResult", () => {
    it("settles a done turn with answer and sources", () => {
        const msg = freshMsg();
        const sessions: string[] = [];
        applyResult(msg, {
            type: "result", status: "done", answer: "Antwort [Quelle 1]",
            session_id: "t9", sources: [{ no: 1, file: "a.pdf", place: "S. 2" }],
        }, { onSession: (sid) => sessions.push(sid) });
        expect(msg.status).toBe("answer");
        expect(msg.sources).toHaveLength(1);
        expect(sessions).toEqual(["t9"]);
    });
});

describe("toolResultsAsSources", () => {
    it("keeps only numbered rows that name a file", () => {
        expect(toolResultsAsSources([
            { no: 1, file: "a.pdf", place: "S. 3" },
            { file: "b.pdf", place: "S. 1" },
            { no: 2, file: "", place: "S. 1" },
        ])).toEqual([{ no: 1, file: "a.pdf", place: "S. 3", matches: undefined }]);
    });
});
