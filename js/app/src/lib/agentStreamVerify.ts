import type {
    AgentMessage,
    Verdict,
    VerifyEdit,
    VerifyStep,
} from "@/composables/agentTimeline";
import { VERDICTS } from "@/composables/agentTimeline";
import type { PhaseEvent } from "./agentStreamEvents";
import { stepKey } from "./agentStreamSteps";

/** The reading of the verifier's events: an answer checked against its pages. */

/** A verdict word as the stream spelled it; anything else is unchecked. */
export function asVerdict(value: unknown): Verdict["verdict"] {
    return typeof value === "string" && (VERDICTS as readonly string[]).includes(value)
        ? (value as Verdict["verdict"]) : "unchecked";
}

/** The verify row still at work, if any — where a patch of the answer
 *  belongs. */
export function openVerifyRow(msg: AgentMessage): VerifyStep | null {
    for (let i = msg.steps.length - 1; i >= 0; i--) {
        const s = msg.steps[i];
        if (s.kind === "verify" && s.active) return s as VerifyStep;
    }
    return null;
}

export function asEdits(raw: unknown[]): VerifyEdit[] {
    return raw.flatMap((e) => {
        const edit = e as Partial<VerifyEdit> | null;
        return edit && typeof edit.before === "string" && typeof edit.after === "string"
            ? [{ before: edit.before, after: edit.after }] : [];
    });
}
/** The verify row a `claim` or a `done` fills: the spinning one of this
 *  round, else a fresh row (a resumed stream can deliver a verdict without
 *  its `active`). */

function verifyRow(msg: AgentMessage, round: number): VerifyStep {
    for (let i = msg.steps.length - 1; i >= 0; i--) {
        const s = msg.steps[i];
        if (s.kind === "verify" && s.active) return s as VerifyStep;
    }
    const row: VerifyStep = { key: stepKey("verify", round), kind: "verify",
                              active: true, round, claims: 0, verdicts: [] };
    msg.steps.push(row);
    return msg.steps[msg.steps.length - 1] as VerifyStep;
}

/**
 * The marks on an answer's citations (2026-10-13): per number, the WORST
 * verdict any claim citing it got — unsupported over partial over supported
 * over unchecked — read off the newest verify row of the message, which
 * checked the answer that stands. A message without a check marks nothing.
 */
export function verdictMarks(msg: Pick<AgentMessage, "steps">): Map<number, Verdict["verdict"]> {
    const out = new Map<number, Verdict["verdict"]>();
    let row: VerifyStep | null = null;
    for (let i = msg.steps.length - 1; i >= 0; i--) {
        const s = msg.steps[i];
        if (s.kind === "verify") {
            row = s as VerifyStep;
            break;
        }
    }
    if (!row) return out;
    const rank: Record<Verdict["verdict"], number> = {
        unchecked: 0, supported: 1, partial: 2, unsupported: 3 };
    for (const v of row.verdicts) {
        const had = out.get(v.no);
        if (!had || rank[v.verdict] > rank[had]) out.set(v.no, v.verdict);
    }
    return out;
}


/** A verify row's verdict for one claim, as it arrives. */
function claimChecked(row: VerifyStep, ev: PhaseEvent) {
    if (typeof ev.no !== "number") return;
    row.verdicts.push({
        no: ev.no, sentence: ev.sentence ?? "", verdict: asVerdict(ev.verdict),
        quote: ev.quote || undefined, reason: ev.reason || undefined,
        file: ev.file || undefined, place: ev.place ?? undefined,
        ...(ev.located === true ? { located: true } : {}),
    });
    if (row.claims < row.verdicts.length) row.claims = row.verdicts.length;
}

/** The check is over: the verdicts as they stand, and the counts. */
function checkDone(row: VerifyStep, ev: PhaseEvent) {
    row.active = false;
    row.mending = undefined;
    if (Array.isArray(ev.verdicts)) {
        // After a correction: the verdicts of the answer as it now
        // stands, in place of those of the first pass.
        row.verdicts = ev.verdicts.flatMap((v) => (typeof v.no === "number" ? [{
            no: v.no, sentence: typeof v.sentence === "string" ? v.sentence : "",
            verdict: asVerdict(typeof v.verdict === "string" ? v.verdict : undefined),
            quote: typeof v.quote === "string" && v.quote ? v.quote : undefined,
            reason: typeof v.reason === "string" && v.reason ? v.reason : undefined,
            file: typeof v.file === "string" && v.file ? v.file : undefined,
            place: typeof v.place === "string" ? v.place : undefined,
            ...(v.located === true ? { located: true } : {}),
        }] : []));
    }
    if (Array.isArray(ev.edits)) row.edits = asEdits(ev.edits);
    row.supported = typeof ev.supported === "number" ? ev.supported : undefined;
    row.partial = typeof ev.partial === "number" ? ev.partial : undefined;
    row.unsupported = typeof ev.unsupported === "number" ? ev.unsupported : undefined;
    row.unchecked = typeof ev.unchecked === "number" ? ev.unchecked : undefined;
    row.repair = ev.repair === true;
    if (ev.model) row.model = ev.model;
}

export function applyVerify(msg: AgentMessage, ev: PhaseEvent, round: number) {
    // An answer checked against its pages (2026-10-13): a spinning
    // row while the claims are put to the verifier, one verdict
    // arriving after the other, settled with the counts. Where a
    // sentence was unsupported, the same row says it is being
    // corrected (`mending`), the answer is patched in place, the
    // corrected sentences are checked again, and `done` brings the
    // verdicts as they stand (2026-11-06). A second row only for a
    // chat that ran before: then the lead was sent back.
    if (ev.status === "active") {
        const row = verifyRow(msg, round);
        row.round = round;
        row.claims = typeof ev.claims === "number" ? ev.claims : 0;
        row.model = ev.model || undefined;
        row.verdicts = [];
        return;
    }
    const row = verifyRow(msg, round);
    if (ev.status === "mending") {
        row.mending = typeof ev.count === "number" ? ev.count : 1;
        return;
    }
    if (ev.status === "claim") claimChecked(row, ev);
    else checkDone(row, ev);
}
