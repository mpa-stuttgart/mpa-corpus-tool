import type {
    AgentMessage,
    CompactStep,
    LedgerStep,
    ModelStep,
    OutlookStage,
    ThinkingStep,
    ToolResult,
    ToolStep,
} from "@/composables/agentTimeline";
import type { Source } from "@/stores/sources";
import {
    parseBlock,
    readErrorDetail,
    type AgentEvent,
    type PhaseEvent,
    type ResultEvent,
} from "./agentStreamEvents";
import { lastActive, stepKey } from "./agentStreamSteps";
import { applySubagent, applySwarm } from "./agentStreamSwarm";
import { applyVerify, asEdits, openVerifyRow } from "./agentStreamVerify";


/**
 * The one reading of the `/api/agent` stream — event shapes, frame parsing
 * and the phase/result reducers that grow an {@link AgentMessage}.
 *
 * Two consumers share it: the singleton chat (`useAgent`, wired into the
 * global sources/viewer stores and persistence) and the per-column panels of
 * the comparison (`agentPanel`, deliberately free of global side effects).
 * They used to carry hand-copied reducers, and the copies drifted — the
 * panels silently lost subagent rows and clickable tool results. What differs between the two is not the
 * reading but what happens AROUND it, so the differences come in as hooks
 * and everything else lives here once, testable without a DOM.
 */

export * from "./agentStreamEvents";
export { stepKey } from "./agentStreamSteps";
export { asVerdict, verdictMarks } from "./agentStreamVerify";
export {
    WORKER_LOG_CAP, asNoteKind, runningSwarm, settleLive, swarmRunning, workerElapsedMs,
} from "./agentStreamSwarm";

// --- Phase reducer --------------------------------------------------------

/** Client-side round timing → "Thinking for N s" (the stream carries no
 *  thinking duration; the round's wall-clock is the honest approximation).
 *  One map per conversation — the singleton keeps one, each panel its own. */
export type RoundTimer = Map<number, number>;

export interface PhaseHooks {
    /** Called with the citation-numbered rows of a finished tool step — the
     *  singleton feeds the Fundstellen panel live; a comparison panel is
     *  self-contained and passes nothing. */
    onToolResults?: (sources: Source[]) => void;
}


/** How near the answer is, as the stream says it — anything else unsaid. */
function asStage(value: unknown): OutlookStage | null {
    return value === "start" || value === "middle" || value === "near" ? value : null;
}


/** The reasoning step streaming for `round` (active or already settled) — used to
 *  match delta/done events to the step they grow, across multiple rounds. */
function thinkingForRound(msg: AgentMessage, round: number): ThinkingStep | null {
    for (let i = msg.steps.length - 1; i >= 0; i--) {
        const s = msg.steps[i];
        if (s.kind === "thinking" && (s as ThinkingStep).round === round) {
            return s as ThinkingStep;
        }
    }
    return null;
}

/** Open a reasoning step for `round` mid-stream (a delta arrived without a
 *  preceding `active`, e.g. after a resume). */
function pushThinking(msg: AgentMessage, round: number): ThinkingStep {
    const step: ThinkingStep = {
        key: stepKey("think", round),
        kind: "thinking",
        active: true,
        text: "",
        round,
    };
    msg.steps.push(step);
    return step;
}

/** Stop the reasoning spinner for `round` and stamp its wall-clock duration. */
function finalizeThinking(msg: AgentMessage, round: number, timer: RoundTimer) {
    const s = thinkingForRound(msg, round);
    if (!s || !s.active) return;
    s.active = false;
    const started = timer.get(round);
    if (s.durationS === undefined && started) s.durationS = secondsSince(started);
}

/** Wall time since `started`, in tenths of a second — what the comparison
 *  shows of a reasoning row, where a whole second would be a tenth it made
 *  up. */
function secondsSince(started: number): number {
    return Math.max(0.1, Math.round((Date.now() - started) / 100) / 10);
}

/** The citation-numbered rows of a tool result as source records — the payload
 *  for filling a sources panel live (see the `tool` done branch). Rows without
 *  a number or a `file` (a non-citing tool) are skipped. */
export function toolResultsAsSources(results: readonly ToolResult[]): Source[] {
    return results
        .filter((r): r is ToolResult & { no: number; file: string } =>
            typeof r.no === "number" && typeof r.file === "string" && !!r.file)
        // The address rides along, so the panel of a LIVE turn opens a find
        // the same way a reopened chat does. Without it the two disagree,
        // and only one of them can be right.
        .map((r) => ({ no: r.no, file: r.file, place: r.place, matches: r.matches,
                       file_id: r.file_id, file_version: r.file_version,
                       item_type: r.item_type, item_id: r.item_id, locator: r.locator }));
}

function modelPhase(msg: AgentMessage, ev: PhaseEvent, round: number) {
    if (ev.status === "active") {
        msg.steps.push({
            key: `model-${round}`,
            kind: "model",
            active: true,
            model: ev.model ?? "",
        });
    } else {
        const s = lastActive(msg, "model");
        if (s) {
            s.active = false;
            (s as ModelStep).durationS = ev.duration_s;
        }
    }
}

function roundHandedOver(msg: AgentMessage, ev: PhaseEvent, round: number, timer: RoundTimer) {
    // A round starts generating — remember when, for the thinking timer
    // AND on the message, where the trailing "working" row can count
    // from it. This event is the only signal that the model has been
    // handed the round; the next visible step waits for its first
    // token, which is a second on a resident model and minutes on one
    // being loaded into a GPU that scales to zero.
    if (ev.status === "active") {
        timer.set(round, Date.now());
        msg.waitingSince = Date.now();
        // The first round handed to the model is when the turn starts
        // WORKING — everything before it is the model being loaded, and
        // a cold start is minutes that say nothing about the research.
        // The composer counts its patience from here.
        if (msg.workingSince === undefined) msg.workingSince = Date.now();
        // Which round, and how many there may be at most: what the
        // outlook counts with (2026-09-27, lib/outlook).
        if (round >= 0) msg.roundNow = round;
        if (typeof ev.round_budget === "number" && ev.round_budget > 0) {
            msg.roundBudget = ev.round_budget;
        }
    }
}

function thoughtPhase(msg: AgentMessage, ev: PhaseEvent, round: number, timer: RoundTimer) {
    if (ev.status === "active") {
        // A reasoning stream opens — an empty, spinning step to grow into.
        msg.steps.push({
            key: stepKey("think", round),
            kind: "thinking",
            active: true,
            text: "",
            round,
        });
    } else if (ev.status === "delta") {
        const s = thinkingForRound(msg, round) ?? pushThinking(msg, round);
        s.text += ev.delta ?? "";
    } else if (ev.status === "settle") {
        // The model started writing: the reasoning is over, its row
        // stops spinning. What it writes is not known yet to be the
        // answer, so nothing else changes.
        finalizeThinking(msg, round, timer);
    } else {
        // done — finalize with the authoritative (trimmed) full text,
        // and the words the model wrote beside its tool call as what
        // it SAID (2026-11-06), apart from what it thought. No
        // streamed step means reasoning did not stream (a round that
        // only wrote beside its call): push it settled.
        finalizeThinking(msg, round, timer);
        const s = thinkingForRound(msg, round);
        const said = ev.said?.trim() || undefined;
        if (s) {
            s.text = ev.text ?? s.text;
            s.active = false;
            if (said) s.said = said;
        } else {
            const started = timer.get(round);
            msg.steps.push({
                key: stepKey("think", round),
                kind: "thinking",
                active: false,
                text: ev.text ?? "",
                round,
                durationS: started ? secondsSince(started) : undefined,
                ...(said ? { said } : {}),
            });
        }
    }
}

function answerPhase(msg: AgentMessage, ev: PhaseEvent, round: number, timer: RoundTimer) {
    if (ev.status === "active") {
        // The answer starts flowing — reasoning for this round is over.
        finalizeThinking(msg, round, timer);
        if (msg.answer === undefined) msg.answer = "";
    } else if (ev.status === "delta") {
        msg.answer = (msg.answer ?? "") + (ev.delta ?? "");
    } else if (ev.status === "discard") {
        // The streamed content was a comment beside a tool call, not the
        // answer — drop it (it reappears in the deliberation).
        msg.answer = undefined;
    } else if (ev.status === "patch") {
        // The check corrected sentences of the answer where they stood
        // (2026-11-06): the answer is the same answer, with them
        // replaced — never withdrawn and written again.
        if (typeof ev.answer === "string") msg.answer = ev.answer;
        const row = openVerifyRow(msg);
        if (row && Array.isArray(ev.edits)) row.edits = asEdits(ev.edits);
    }
    // "done" carries no payload; the result event sets the final answer.
}

function toolPhase(msg: AgentMessage, ev: PhaseEvent, round: number, _timer: RoundTimer, hooks: PhaseHooks) {
    if (ev.status === "active") {
        msg.steps.push({
            key: stepKey("tool", round),
            kind: "tool",
            active: true,
            tool: ev.tool ?? "",
            args: ev.args ?? "",
            rawArgs: ev.raw_args,
        });
    } else {
        const s = lastActive(msg, "tool");
        if (s) {
            s.active = false;
            (s as ToolStep).count = ev.count;
            (s as ToolStep).durationS = ev.duration_s;
            if (ev.retrieval) (s as ToolStep).retrieval = ev.retrieval;
            if (ev.results?.length) {
                (s as ToolStep).results = ev.results;
                // Surface the found pages as soon as the search returns —
                // no waiting for the final answer. The terminal `result`
                // later replaces this with the full, metadata-complete
                // set (same citation numbers).
                if (hooks.onToolResults) {
                    const found = toolResultsAsSources(ev.results);
                    if (found.length) hooks.onToolResults(found);
                }
            }
        }
    }
}

function compactPhase(msg: AgentMessage, ev: PhaseEvent, round: number) {
    // The transcript was condensed before this round: the older
    // rounds as the Stand a small model keeps — then the text IS
    // what the model remembers, and the row lets a person read it —
    // or their tool results stubbed. A settled row where it
    // happened. A chat rebuilt from its history is folded turn by
    // turn before the first round and reports every fold at round
    // 0: those land on ONE row, the newest numbers standing.
    const mode: CompactStep["mode"] = ev.kind === "stand" ? "stand" : "stub";
    const existing = mode === "stand"
        ? msg.steps.find((s): s is CompactStep =>
            s.kind === "compact" && s.mode === "stand" && s.round === round)
        : undefined;
    const row: CompactStep = existing ?? {
        key: stepKey("compact", round), kind: "compact",
        active: false, mode, count: 0, round,
    };
    row.count = ev.count ?? 0;
    row.throughRound = typeof ev.through_round === "number" ? ev.through_round : undefined;
    row.model = ev.model || undefined;
    row.ms = typeof ev.ms === "number" ? ev.ms : undefined;
    row.beforeTokens = typeof ev.before_tokens === "number" ? ev.before_tokens : undefined;
    row.afterTokens = typeof ev.after_tokens === "number" ? ev.after_tokens : undefined;
    row.text = ev.text || undefined;
    if (!existing) msg.steps.push(row);
}

function ledgerPhase(msg: AgentMessage, ev: PhaseEvent, round: number) {
    // The lead's ledger after a round (2026-10-13): a settled row
    // where it was judged, so the timeline reads in the order the
    // research was judged in.
    msg.steps.push({
        key: stepKey("ledger", round),
        kind: "ledger",
        active: false,
        round,
        progress: typeof ev.progress === "boolean" ? ev.progress : null,
        loop: typeof ev.loop === "boolean" ? ev.loop : null,
        missing: ev.missing || undefined,
        next: ev.next || undefined,
        newSources: typeof ev.new_sources === "number" ? ev.new_sources : undefined,
        calls: typeof ev.calls === "number" ? ev.calls : undefined,
        model: ev.model || undefined,
        dry: typeof ev.dry === "number" ? ev.dry : 0,
        stalled: ev.stalled === true,
        forced: ev.forced === true,
    } satisfies LedgerStep);
}

function progressPhase(msg: AgentMessage, ev: PhaseEvent, round: number) {
    // What the round says about itself (backend agentgraph/progress.py).
    // One per turn, overwritten as the rounds go: this is a live
    // status, not a log — the last thing said is the thing that holds.
    msg.progress = {
        found: ev.found ?? null,
        doing: ev.doing ?? "",
        next: ev.next ?? "",
        // How near the answer is, as the model judges it (2026-09-27).
        stage: asStage(ev.stage),
        round,
        at: Date.now(),
    };
}

type PhaseHandler = (
    msg: AgentMessage, ev: PhaseEvent, round: number, timer: RoundTimer, hooks: PhaseHooks,
) => void;

/** The reducer of each node; the "followup" boundary carries no payload —
 *  the following `result` event delivers the question. */
const PHASES = new Map<string, PhaseHandler>([
    ["model", modelPhase],
    ["llm", roundHandedOver],
    ["thought", thoughtPhase],
    ["answer", answerPhase],
    ["tool", toolPhase],
    ["subagent", applySubagent],
    ["swarm", applySwarm],
    ["compact", compactPhase],
    ["verify", applyVerify],
    ["ledger", ledgerPhase],
    ["progress", progressPhase],
]);

export function applyPhase(
    msg: AgentMessage, ev: PhaseEvent, timer: RoundTimer, hooks: PhaseHooks = {},
) {
    PHASES.get(ev.node)?.(msg, ev, ev.round ?? -1, timer, hooks);
}


// --- Reading a turn's stream ----------------------------------------------

/** POST a turn to `/api/agent` and return its event stream. A refusal is said
 *  on `msg` and gives null: resuming an unknown or expired session is a clean
 *  404 (raised before the first event), which offers "restart research". */
export async function openAgentStream(
    body: Record<string, unknown>, msg: AgentMessage, resuming: boolean, signal: AbortSignal,
): Promise<ReadableStream<Uint8Array> | null> {
    const res = await fetch("/api/agent", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        signal,
    });
    if (res.ok && res.body) return res.body;
    if (res.status === 404 && resuming) {
        msg.status = "expired";
    } else {
        msg.status = "error";
        msg.error = await readErrorDetail(res);
    }
    return null;
}

/** Hand every `data:`-framed event of `body` to `onEvent`, until the
 *  `[DONE]` sentinel or the end of the stream. */
export async function readEvents(
    body: ReadableStream<Uint8Array>, onEvent: (ev: AgentEvent) => void,
): Promise<void> {
    const reader = body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
        const chunk = await reader.read();
        if (chunk.done) return;
        buffer += decoder.decode(chunk.value, { stream: true });
        let sep: number;
        while ((sep = buffer.indexOf("\n\n")) >= 0) {
            const ev = parseBlock(buffer.slice(0, sep));
            buffer = buffer.slice(sep + 2);
            if (ev === "done") return;
            if (ev) onEvent(ev);
        }
    }
}

/** The stream ended without a terminal result or error (e.g. a dropped
 *  connection): the turn failed. */
export function streamEnded(msg: AgentMessage) {
    if (msg.status === "streaming") {
        msg.status = "error";
        msg.errorKind = "disconnected";
    }
}

/** The stream broke off with `err`. A deliberate abort for "answer now" or a
 *  course correction (`handOver`) keeps the turn alive — the resume takes
 *  over; a user abort settles it as aborted; anything else is a dropped
 *  connection. */
export function streamBroken(msg: AgentMessage, err: unknown, handOver: boolean) {
    if ((err as DOMException)?.name === "AbortError") {
        msg.status = handOver ? "streaming" : "aborted";
    } else {
        msg.status = "error";
        msg.errorKind = "disconnected";
    }
}

// --- Result reducer -------------------------------------------------------

export interface ResultHooks {
    /** The session/thread id of the turn (also arrives via the earlier
     *  `session` event; the result repeats it for the non-live paths). */
    onSession?: (sessionId: string) => void;
    /** The turn's final citation set — the singleton hands it to the global
     *  sources store. */
    onSources?: (sources: Source[]) => void;
}

export function applyResult(msg: AgentMessage, ev: ResultEvent, hooks: ResultHooks = {}) {
    if (ev.session_id && hooks.onSession) hooks.onSession(ev.session_id);
    const sources = ev.sources ?? [];
    msg.sources = sources;
    if (sources.length && hooks.onSources) hooks.onSources(sources);

    if (ev.status === "followup") {
        msg.status = "question";
        msg.question = ev.question ?? "";
        msg.options = ev.options ?? [];
        // A text follow-up streamed as a provisional answer; the question below
        // carries the same text — drop the duplicate.
        msg.answer = undefined;
    } else {
        msg.status = "answer";
        msg.answer = ev.answer ?? "";
    }
}
