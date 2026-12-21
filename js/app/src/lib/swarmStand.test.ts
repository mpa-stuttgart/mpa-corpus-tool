import { describe, expect, it } from "vitest";
import { reactive } from "vue";
import type { AgentMessage, StandStep, SubagentEntry } from "@/composables/useAgent";
import { applyPhase, type PhaseEvent } from "./agentStream";
import { standFields } from "./swarmStand";

/**
 * Where a worker stands (2026-11-29: the lead manages its workers, nobody
 * answers them). The backend's worker takes stock every few steps and goes
 * on from that Stand; it stops searching when several calls brought nothing
 * new, or at its step ceiling, and then writes its answer:
 *
 *   subagent/stand    {step, text, sources}   it goes on from its Stand
 *   subagent/folded   {step, dropped, kept}   its log went into the Stand
 *   subagent/stalled  {step, dry}             it answers now
 *   subagent/ceiling  {step}                  it answers now
 *
 * What the page makes of it: rows of the worker's own work, settled on
 * arrival, the three lines read under the page's own labels — and nothing
 * in the chat's timeline, since nothing waits for the person.
 */

const STAND_TEXT = [
    "BISHER: Rm = 510 MPa für Probe 1 (Bericht 752329, S. 4).",
    "OFFEN: Streckgrenze für Probe 2.",
    "WEITER: Die Berichte von 2019 durchsuchen, weil dort Probe 2 geprüft wurde.",
].join("\n");

function phase(ev: Omit<PhaseEvent, "type">): PhaseEvent {
    return { type: "phase", ...ev } as PhaseEvent;
}

function running(): { msg: AgentMessage; feed: (...evs: Omit<PhaseEvent, "type">[]) => void } {
    const msg = reactive({ role: "agent", id: "m", steps: [], status: "streaming",
                           sources: [] }) as AgentMessage;
    const timer = new Map<number, number>();
    const feed = (...evs: Omit<PhaseEvent, "type">[]) => {
        for (const ev of evs) applyPhase(msg, phase(ev), timer);
    };
    feed({ node: "tool", status: "active", round: 1, tool: "delegate", args: "" },
         { node: "swarm", status: "active", round: 1, workers: 2 },
         { node: "subagent", status: "active", round: 1, index: 0, task: "Zugfestigkeit" },
         { node: "subagent", status: "active", round: 1, index: 1, task: "Härte" },
         { node: "subagent", status: "progress", round: 1, index: 0, step: 6, tool: "search",
           detail: "Zugversuch", raw_args: { query: "Zugversuch" }, sources: 3, elapsed_ms: 1 });
    return { msg, feed };
}

function workersOf(msg: AgentMessage): SubagentEntry[] {
    const step = msg.steps.find((s) => s.kind === "tool") as { subagents?: SubagentEntry[] };
    return step.subagents ?? [];
}

const STAND = { node: "subagent", status: "stand", round: 1, index: 0, step: 12,
                text: STAND_TEXT, sources: 7 } as Omit<PhaseEvent, "type">;

describe("the three lines", () => {
    it("reads BISHER, OFFEN and WEITER, with a line that runs on", () => {
        expect(standFields(STAND_TEXT)).toEqual({
            have: "Rm = 510 MPa für Probe 1 (Bericht 752329, S. 4).",
            open: "Streckgrenze für Probe 2.",
            next: "Die Berichte von 2019 durchsuchen, weil dort Probe 2 geprüft wurde.",
        });
        expect(standFields("BISHER: a\nweiter oben\nOFFEN: b")?.have).toBe("a weiter oben");
    });

    it("takes the labels in bold, in any case, and leaves out what is missing", () => {
        expect(standFields("**Bisher:** eins\n**Weiter:** nichts")).toEqual({
            have: "eins", open: "", next: "nichts",
        });
    });

    it("is null where the worker did not keep to its lines", () => {
        expect(standFields("Ich habe drei Berichte gelesen.")).toBeNull();
        expect(standFields("")).toBeNull();
    });
});

describe("a worker that takes stock", () => {
    it("is a settled row of its work, and the worker searches on", () => {
        const { msg, feed } = running();
        feed(STAND);
        const [w] = workersOf(msg);
        expect(w.status).toBe("active");
        // The call that ran before is over; nothing spins for the Stand.
        expect(w.log?.some((s) => s.kind === "tool" && s.active)).toBe(false);
        expect(w.log?.at(-1)).toMatchObject({ kind: "stand", active: false, what: "stand",
                                              step: 12, text: STAND_TEXT, sources: 7 });
        // Nothing in the chat asks the person anything.
        expect(msg.steps.every((s) => s.kind === "tool")).toBe(true);
    });

    it("folds onto the Stand it went on from, as a compaction row", () => {
        const { msg, feed } = running();
        feed(STAND, { node: "subagent", status: "folded", round: 1, index: 0, step: 12,
                      dropped: 9, kept: 2 } as Omit<PhaseEvent, "type">);
        const [w] = workersOf(msg);
        expect(w.log?.at(-1)).toMatchObject({ kind: "compact", mode: "stand", count: 9,
                                              throughRound: 12, text: STAND_TEXT });
    });

    it("does not read a stand as the worker having finished", () => {
        const { msg, feed } = running();
        feed(STAND, { node: "subagent", status: "progress", round: 1, index: 0, step: 13,
                      tool: "read_page", detail: "752329.pdf S. 5", elapsed_ms: 2 });
        const [w] = workersOf(msg);
        expect(w.status).toBe("active");
        expect(w.log?.at(-1)).toMatchObject({ kind: "tool", active: true, tool: "read_page" });
    });
});

describe("a worker that stops searching", () => {
    it("says it found nothing new, with how many calls, and answers", () => {
        const { msg, feed } = running();
        feed({ node: "subagent", status: "stalled", round: 1, index: 0, step: 9, dry: 4 },
             { node: "subagent", status: "done", round: 1, index: 0, steps: 10, sources: 3,
               elapsed_ms: 5, answer: "Rm = 510 MPa." } as Omit<PhaseEvent, "type">);
        const [w] = workersOf(msg);
        const row = w.log?.find((s) => s.kind === "stand") as StandStep;
        expect(row).toMatchObject({ what: "stalled", step: 9, dry: 4, active: false });
        expect(row.text).toBeUndefined();
        expect(w.status).toBe("done");
        expect(w.answer).toBe("Rm = 510 MPa.");
    });

    it("says it reached its step ceiling, and answers", () => {
        const { msg, feed } = running();
        feed({ node: "subagent", status: "ceiling", round: 1, index: 0, step: 60 });
        const [w] = workersOf(msg);
        expect(w.status).toBe("active");
        expect(w.log?.at(-1)).toMatchObject({ kind: "stand", what: "ceiling", step: 60 });
    });

    it("opens a host row for a worker whose delegate row never arrived", () => {
        const msg = reactive({ role: "agent", id: "m", steps: [], status: "streaming",
                               sources: [] }) as AgentMessage;
        applyPhase(msg, phase({ node: "subagent", status: "stalled", round: 2, index: 0,
                                step: 4, dry: 4 }), new Map());
        expect(workersOf(msg)[0].log?.at(-1)).toMatchObject({ kind: "stand", what: "stalled" });
    });
});
