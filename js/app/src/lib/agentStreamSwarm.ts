import type {
    AgentMessage,
    CompactStep,
    NoteKind,
    StandStep,
    SubagentEntry,
    SwarmFind,
    SwarmHit,
    SwarmInfo,
    ThinkingStep,
    ToolBrought,
    ToolStep,
    WorkerStep,
} from "@/composables/agentTimeline";
import { NOTE_KINDS } from "@/composables/agentTimeline";
import { findRow } from "@/lib/swarmRows";
import type { PhaseEvent } from "./agentStreamEvents";
import { lastToolStep, stepKey } from "./agentStreamSteps";

/** The reading of the swarm's events: the workers of a `delegate` step,
 *  their logs, the board, the head of the swarm. The page watches; the lead
 *  manages its workers (2026-11-29). */

/** Where a swarm event lands: the `delegate` step that started it. A swarm
 *  whose delegate step never arrived (a swarm tier that plans without the
 *  tool call) still gets a row — an event with nowhere to go is a worker the
 *  reader never sees.
 *
 *  Only an event that says a swarm RUNS opens such a row (`open`). The end of
 *  a swarm this message never showed running belongs to another message — a
 *  new question after a cancelled swarm must not grow a panel of stopped,
 *  nameless workers — so it finds no host and is left out. */
function swarmHost(msg: AgentMessage, round: number, open = true): ToolStep | null {
    const host = lastToolStep(msg, "delegate");
    if (host) return host;
    if (!open) return null;
    const step: ToolStep = {
        key: stepKey("swarm", round),
        kind: "tool",
        active: true,
        tool: "delegate",
        args: "",
        swarmHost: true,
    };
    msg.steps.push(step);
    return msg.steps[msg.steps.length - 1] as ToolStep;
}

/** The row of worker `index` under `host`, created when a report outruns the
 *  announcement (the `active` event is the one that carries the task). */
function workerRow(host: ToolStep, index: number, round: number): SubagentEntry {
    if (!host.subagents) host.subagents = [];
    let entry = host.subagents.find((e) => e.index === index);
    if (!entry) {
        host.subagents.push({ index, task: "", status: "active", round,
                              startedAt: Date.now() });
        entry = host.subagents[host.subagents.length - 1];
    }
    return entry;
}

/**
 * How long worker `entry` has been at it, in ms, or null when nothing is
 * known. A running row counts on from its last report (the server's clock,
 * `elapsed_ms`) with the client's clock, so it moves between two reports
 * without inventing anything at a report; a settled row shows what it said.
 */
export function workerElapsedMs(entry: SubagentEntry, now = Date.now()): number | null {
    if (entry.status !== "active") return entry.elapsedMs ?? null;
    // Waiting for its place: no clock yet — the server's starts with the
    // worker, and a clock from the announcement would jump back at the start.
    if (entry.queued) return null;
    if (entry.elapsedMs !== undefined && entry.progressAt !== undefined) {
        return entry.elapsedMs + Math.max(0, now - entry.progressAt);
    }
    if (entry.startedAt !== undefined) return Math.max(0, now - entry.startedAt);
    return null;
}

/** Stop a row's clock where it stands (before its status leaves `active`). */
function freezeClock(entry: SubagentEntry) {
    if (entry.status !== "active") return;
    const ms = workerElapsedMs(entry);
    if (ms !== null) entry.elapsedMs = ms;
    entry.progressAt = Date.now();
}

/** Take the numbers a settling event carries onto its row. An event without a
 *  clock of its own (an older backend) leaves the row at what it showed. */
function settleWorker(entry: SubagentEntry, ev: PhaseEvent) {
    freezeClock(entry);
    if (typeof ev.steps === "number") entry.steps = ev.steps;
    if (typeof ev.sources === "number") entry.sources = ev.sources;
    if (typeof ev.elapsed_ms === "number") entry.elapsedMs = ev.elapsed_ms;
    settleCalls(entry);
    entry.stopRequested = false;
    entry.queued = false;
}

/** A note written on the swarm's board (2026-09-26): appended once by its
 *  id — a resumed stream may tell it again — with the finds it names as the
 *  event carried them, and nobody having read it yet. */
function noteWritten(swarm: SwarmInfo, ev: PhaseEvent) {
    if (!swarm.notes) swarm.notes = [];
    if (swarm.notes.some((n) => n.id === ev.id)) return;
    const finds = Array.isArray(ev.finds)
        ? ev.finds.filter((f) => f && typeof f.key === "string").map((f) => ({ ...f }))
        : [];
    // Only a worker writes on the board (2026-11-29).
    if (typeof ev.from !== "number") return;
    swarm.notes.push({
        id: ev.id as string,
        from: ev.from,
        to: typeof ev.to === "number" ? ev.to : null,
        text: ev.text ?? "",
        finds,
        step: typeof ev.step === "number" ? ev.step : null,
        readBy: [],
        at: Date.now(),
        // What it is, and what it rests on (2026-10-13). A note from a
        // backend that said neither is a finding.
        kind: asNoteKind(ev.kind, "finding"),
        basis: ev.basis === "observed" || ev.basis === "interpreted" ? ev.basis : null,
    });
}

/** A note's kind as the stream spelled it, else `fallback`. */
export function asNoteKind(value: unknown, fallback: NoteKind): NoteKind {
    return typeof value === "string" && (NOTE_KINDS as readonly string[]).includes(value)
        ? (value as NoteKind) : fallback;
}


/** Worker `index` took these notes into its conversation. */
function notesRead(swarm: SwarmInfo, index: number, ids: string[] | undefined) {
    if (!swarm.notes || !Array.isArray(ids)) return;
    for (const note of swarm.notes) {
        if (ids.includes(note.id) && !note.readBy.includes(index)) note.readBy.push(index);
    }
}

/** How many steps a worker's log keeps (2026-10-15): the newest ones. A
 *  worker a person steers has no step budget, and a page that keeps
 *  everything a runaway worker did keeps it for the whole conversation. */
export const WORKER_LOG_CAP = 400;

let workerStepSeq = 0;

/** What a worker last said about where it stands (`stand`): the Stand a
 *  fold right after goes on from. Held beside the row, not on it. */
const lastStandText = new WeakMap<SubagentEntry, string>();

/** A step onto worker `entry`'s log, keyed for the v-for; returned as the
 *  log holds it (the reactive copy where the row is reactive). */
function logStep<T extends WorkerStep>(entry: SubagentEntry, step: Omit<T, "key">): T {
    if (!entry.log) entry.log = [];
    const log = entry.log;
    log.push({ ...step, key: `w${entry.index}-${++workerStepSeq}` } as unknown as WorkerStep);
    if (log.length > WORKER_LOG_CAP) log.splice(0, log.length - WORKER_LOG_CAP);
    return log[log.length - 1] as T;
}

/** The tool calls of a worker still spinning: a new call, a model call or
 *  the worker's end settles them, where their outcome never came. */
function settleCalls(entry: SubagentEntry) {
    for (const step of entry.log ?? []) {
        if (step.kind === "tool" && step.active) step.active = false;
    }
}

/** A worker's progress report (2026-10-15): with a tool, a call starts — a
 *  tool row of its log, spinning until its outcome; a report of the same
 *  call again (between two calls the worker repeats its step) adds nothing.
 *  Without a tool, the worker is in a model call and no call runs. */
function callStarted(entry: SubagentEntry, ev: PhaseEvent) {
    if (!ev.tool) {
        settleCalls(entry);
        return;
    }
    const log = entry.log ?? [];
    const last = log[log.length - 1];
    const detail = ev.detail || "";
    if (last?.kind === "tool" && last.active && last.tool === ev.tool
        && last.args === detail) return;
    settleCalls(entry);
    logStep<ToolStep>(entry, { kind: "tool", active: true, tool: ev.tool, args: detail,
                               ...(ev.raw_args ? { rawArgs: ev.raw_args } : {}) });
}

/** What a worker's tool call brought (`subagent`/`outcome`, 2026-09-27),
 *  onto the tool row it belongs to: the newest one of that tool still
 *  spinning — calls of one step come one after the other. Its hits are the
 *  row's results, as a search's are; how many there were, its count. */
function outcomeArrived(entry: SubagentEntry, ev: PhaseEvent) {
    const log = entry.log ?? [];
    let row: ToolStep | null = null;
    for (let i = log.length - 1; i >= 0; i--) {
        const step = log[i];
        if (step.kind !== "tool" || !step.active) continue;
        if (ev.tool && step.tool !== ev.tool) continue;
        row = step as ToolStep;
        break;
    }
    if (!row) return;
    const hits = Array.isArray(ev.hits)
        ? ev.hits.filter((h): h is SwarmHit =>
            !!h && typeof h.key === "string" && typeof h.file === "string")
        : [];
    row.active = false;
    const more = typeof ev.more === "number" ? ev.more : 0;
    row.count = typeof ev.count === "number" ? ev.count
        : hits.length ? hits.length + more : undefined;
    if (hits.length) row.results = hits.map((hit) => findRow(hit, undefined, hit.snippet));
    // What else the call brought (2026-09-27): what was new, the step it
    // repeats, what it read without hits — the worker row's note.
    const said = typeof ev.text === "string" ? ev.text.trim() : "";
    const brought: ToolBrought = {
        ...(typeof ev.fresh === "number" ? { fresh: ev.fresh } : {}),
        ...(typeof ev.repeat_of === "number" ? { repeatOf: ev.repeat_of } : {}),
        ...(said && !hits.length ? { text: said } : {}),
    };
    if (Object.keys(brought).length) row.brought = brought;
}

/** Words of the worker in its log: what it said beside its tool calls
 *  (`thought`, 2026-10-15) or its interim report — a reasoning row, as the
 *  chat draws the lead's. */
function wordsArrived(entry: SubagentEntry, text: string | undefined) {
    const said = (text ?? "").trim();
    if (!said) return;
    logStep<ThinkingStep>(entry, { kind: "thinking", active: false, text: said });
}

/** The finds a worker's answer cites, as the stream carries them: each needs
 *  a key and a file to open; anything else is dropped. */
function asCites(value: unknown): SwarmFind[] {
    if (!Array.isArray(value)) return [];
    return value.filter((f): f is SwarmFind =>
        !!f && typeof f === "object" && typeof (f as SwarmFind).key === "string"
        && typeof (f as SwarmFind).file === "string");
}

/** Whether a swarm head still runs: queued for a place, working, or merging
 *  what it has. */
export function swarmRunning(swarm: SwarmInfo): boolean {
    return swarm.status === "waiting" || swarm.status === "active"
        || swarm.status === "finishing";
}

/** The swarm still running in `msg`, if any — the one a course correction
 *  or "answer now" ends as well. */
export function runningSwarm(msg: AgentMessage): SwarmInfo | null {
    for (let i = msg.steps.length - 1; i >= 0; i--) {
        const s = msg.steps[i];
        if (s.kind !== "tool") continue;
        const swarm = (s as ToolStep).swarm;
        if (swarm && swarmRunning(swarm)) return swarm;
    }
    return null;
}

/**
 * The stream of a turn ended (answer, error, abort, a hand-over to a
 * finalize or steer resume): nothing may keep spinning that no event will
 * ever settle. Steps lose their spinner, as before; a swarm that never said
 * `done` and its workers that never reported are marked INTERRUPTED — not
 * stopped, not failed, because neither is known. A resumed stream that does
 * report on them overwrites the mark.
 *
 * Except at a HAND-OVER (`handOver`: the page aborted the stream on purpose,
 * for "answer now" or a course correction). Then something IS known: the
 * backend ends the swarm — every worker finishes its current step, which can
 * take a minute — and the resumed stream reports how each one ended. So the
 * swarm reads "merging" and its running workers "stopping", with their clocks
 * going on, instead of "the connection ended" at the moment a person steered.
 * Whatever the resume never reports on is settled by the next call without
 * `handOver`.
 */
export function settleLive(msg: AgentMessage, handOver = false) {
    for (const s of msg.steps) {
        s.active = false;
        if (s.kind !== "tool") continue;
        const step = s as ToolStep;
        const running = !!step.swarm && swarmRunning(step.swarm);
        if (handOver) {
            if (running) step.swarm!.status = "finishing";
            for (const entry of step.subagents ?? []) {
                if (entry.status === "active") entry.stopRequested = true;
            }
            continue;
        }
        if (running) {
            step.swarm!.status = "interrupted";
            // How long it ran until then — the head keeps its time.
            if (step.swarm!.ms === undefined) step.swarm!.ms = Date.now() - step.swarm!.startedAt;
        }
        for (const entry of step.subagents ?? []) {
            if (entry.status !== "active") continue;
            freezeClock(entry);
            entry.status = "interrupted";
            settleCalls(entry);
            entry.stopRequested = false;
            entry.queued = false;
        }
    }
}


// --- Subagent and swarm events ---------------------------------------------

/** What a worker event acts on. */
interface WorkerEventContext {
    msg: AgentMessage;
    host: ToolStep;
    entry: SubagentEntry;
    ev: PhaseEvent;
    idx: number;
    round: number;
}

/** The statuses that say a worker runs: only they open a host row. */
const WORKER_RUNNING = new Set([
    "active", "progress", "found", "report", "read", "outcome",
    "stand", "stalled", "ceiling", "folded", "thought", "narration",
]);

/** A worker announced (`active`): a new row, or the one a resumed stream
 *  tells again. */
function workerAnnounced(host: ToolStep, ev: PhaseEvent, idx: number,
                         existing: SubagentEntry | undefined, round: number) {
    if (existing) {
        // Announced again (a resumed stream): the row stays, its
        // clock with it.
        existing.status = "active";
        if (ev.task) existing.task = ev.task;
        return;
    }
    if (!host.subagents) host.subagents = [];
    // A worker the pool cannot start yet is `queued` until its
    // start (progress, step 0) — no clock until then.
    host.subagents.push({ index: idx, task: ev.task ?? "", status: "active",
                          round, startedAt: Date.now(),
                          queued: ev.queued === true || undefined });
}

function workerProgressed(c: WorkerEventContext) {
    const { entry, ev } = c;
    // A report from a running worker — which also revives a row
    // an earlier stream end marked as interrupted, and starts
    // the clock of one that waited for its place (step 0).
    entry.status = "active";
    entry.queued = false;
    if (typeof ev.step === "number") entry.steps = ev.step;
    if (typeof ev.sources === "number") entry.sources = ev.sources;
    if (typeof ev.elapsed_ms === "number") {
        entry.elapsedMs = ev.elapsed_ms;
        entry.progressAt = Date.now();
    }
    callStarted(entry, ev);
}

function findsArrived(c: WorkerEventContext) {
    const { entry, ev } = c;
    // What its last tool registered: kept in the order it
    // was told, each find stamped with the step that found
    // it — the address is what opens it while the worker
    // goes on. Through `entry`, so a reactive row repaints.
    if (Array.isArray(ev.finds) && ev.finds.length) {
        if (!entry.finds) entry.finds = [];
        let added = 0;
        for (const find of ev.finds) {
            if (!find || typeof find.key !== "string") continue;
            entry.finds.push({ ...find, step: ev.step ?? find.step });
            added++;
        }
        // Exactly what the worker's registry grew by: `found`
        // carries only new entries, so the row's count is
        // right now and not at its next progress report.
        entry.sources = (entry.sources ?? 0) + added;
    }
}

function workerSaid(c: WorkerEventContext) {
    const { entry, ev } = c;
    // Its own words beside its calls, or its interim report
    // to the main session: a reasoning row of its log. A
    // running worker's state stays as it is.
    wordsArrived(entry, ev.text);
}

function workerReadNotes(c: WorkerEventContext) {
    const { host, ev, idx } = c;
    // It took notes off the board into its conversation
    // (2026-09-26): the notes say who has read them.
    if (host.swarm) notesRead(host.swarm, idx, ev.notes);
}

function workerCallBrought(c: WorkerEventContext) {
    const { entry, ev } = c;
    // What a tool call brought (2026-09-27): onto its row.
    // Said about a call, so the worker's state stays.
    outcomeArrived(entry, ev);
}

/** A row of the worker's log that says where it stands or why it stops
 *  searching (2026-11-29): settled on arrival, nobody answers it. */
function standArrived(entry: SubagentEntry, ev: PhaseEvent, what: StandStep["what"]) {
    settleCalls(entry);
    const step = typeof ev.step === "number" ? ev.step : entry.steps;
    const text = what === "stand" ? (ev.text ?? "").trim() : "";
    logStep<StandStep>(entry, {
        kind: "stand", active: false, what,
        ...(step !== undefined ? { step } : {}),
        ...(text ? { text } : {}),
        ...(what === "stand" && typeof ev.sources === "number" ? { sources: ev.sources } : {}),
        ...(what === "stalled" && typeof ev.dry === "number" ? { dry: ev.dry } : {}),
    });
    // Where it stood: what a fold right after shows.
    if (text) lastStandText.set(entry, text);
}

function workerTookStock(c: WorkerEventContext) {
    standArrived(c.entry, c.ev, "stand");
}

function workerStalled(c: WorkerEventContext) {
    standArrived(c.entry, c.ev, "stalled");
}

function workerAtCeiling(c: WorkerEventContext) {
    standArrived(c.entry, c.ev, "ceiling");
}

function workerFolded(c: WorkerEventContext) {
    const { entry, ev } = c;
    // It went on from its Stand (2026-10-13): a compaction
    // row of its log, the Stand it went on from to unfold.
    logStep<CompactStep>(entry, {
        kind: "compact", active: false, mode: "stand",
        count: typeof ev.dropped === "number" ? ev.dropped : 0,
        throughRound: typeof ev.step === "number" ? ev.step : entry.steps,
        text: lastStandText.get(entry) || undefined,
    });
}

function workerStopped(c: WorkerEventContext) {
    const { entry, ev } = c;
    settleWorker(entry, ev);
    entry.status = "stopped";
}

function workerFailed(c: WorkerEventContext) {
    const { entry, ev } = c;
    freezeClock(entry);
    settleCalls(entry);
    entry.status = "error";
    entry.error = ev.error;
    entry.stopRequested = false;
    entry.queued = false;
}

function workerDone(c: WorkerEventContext) {
    const { entry, ev } = c;
    // `done` — and any settling word this client does not
    // know yet reads as the worker having finished.
    settleWorker(entry, ev);
    entry.status = "done";
    entry.error = ev.error;
    // Done for want of steps: the row may say so.
    entry.exhausted = ev.exhausted === true || undefined;
    // Its own answer (2026-09-27): a worker is a search of
    // its own, and a click on it shows what it found out.
    if (typeof ev.answer === "string" && ev.answer.trim()) {
        entry.answer = ev.answer;
        entry.cites = asCites(ev.cites);
        entry.answerClipped = ev.answer_clipped === true || undefined;
    }
}

/** A worker event by its status; any other settling word reads as `done`. */
const WORKER_EVENTS = new Map<string, (c: WorkerEventContext) => void>([
    ["progress", workerProgressed],
    ["found", findsArrived],
    ["thought", workerSaid],
    ["report", workerSaid],
    ["read", workerReadNotes],
    ["outcome", workerCallBrought],
    ["stand", workerTookStock],
    ["stalled", workerStalled],
    ["ceiling", workerAtCeiling],
    ["folded", workerFolded],
    ["stopped", workerStopped],
    ["error", workerFailed],
    // Said about the worker by the narrator, not by it: the
    // worker's own steps say what it does (2026-10-15).
    ["narration", () => {}],
]);

export function applySubagent(msg: AgentMessage, ev: PhaseEvent, round: number) {
    // A subagent of the currently running `delegate` step: announced
    // `active` up front, then reporting each step (`progress`), what
    // a call brought (`outcome`), what it said (`thought`, `report`),
    // where it stands (`stand`) or why it stops searching (`stalled`,
    // `ceiling`), and settling as `done`, `stopped` or `error`. What it does goes onto its log as the chat's steps
    // (2026-10-15).
    const host = swarmHost(msg, round, WORKER_RUNNING.has(ev.status ?? ""));
    if (!host) return;
    const idx = ev.index ?? host.subagents?.length ?? 0;
    const existing = host.subagents?.find((e: SubagentEntry) => e.index === idx);
    if (ev.status === "active") {
        workerAnnounced(host, ev, idx, existing, round);
        return;
    }
    const entry = existing ?? workerRow(host, idx, round);
    if (ev.task && !entry.task) entry.task = ev.task;
    const handle = WORKER_EVENTS.get(ev.status ?? "") ?? workerDone;
    handle({ msg, host, entry, ev, idx, round });
}

/** What a swarm head event acts on. */
interface SwarmEventContext {
    msg: AgentMessage;
    host: ToolStep;
    swarm: SwarmInfo | undefined;
    ev: PhaseEvent;
    round: number;
}

function swarmWaiting(c: SwarmEventContext) {
    const { host, swarm, ev, round } = c;
    // The server's clock of the swarm starts before the wait, and
    // so does this one: the `done` time includes the queue.
    if (swarm && swarm.round === round) {
        swarm.status = "waiting";
    } else {
        host.swarm = { round, status: "waiting",
                       workers: host.subagents?.length ?? 0, startedAt: Date.now() };
    }
    const head = host.swarm!;
    if (typeof ev.active === "number") head.waitActive = ev.active;
    if (typeof ev.cap === "number") head.waitCap = ev.cap;
}

function swarmStarted(c: SwarmEventContext) {
    const { host, swarm, ev, round } = c;
    if (swarm && swarm.round === round) {
        swarm.status = "active";
        if (typeof ev.workers === "number") swarm.workers = ev.workers;
        if (ev.worker_model) swarm.workerModel = ev.worker_model;
        if (typeof ev.concurrency === "number") swarm.concurrency = ev.concurrency;
        if (ev.note) swarm.note = ev.note;
        if (typeof ev.think === "boolean") swarm.think = ev.think;
        if (ev.narrator) swarm.narrator = ev.narrator;
        return;
    }
    host.swarm = {
        round,
        status: "active",
        workers: ev.workers ?? host.subagents?.length ?? 0,
        workerModel: ev.worker_model ?? undefined,
        concurrency: ev.concurrency,
        note: ev.note || undefined,
        think: typeof ev.think === "boolean" ? ev.think : undefined,
        narrator: ev.narrator || undefined,
        startedAt: Date.now(),
    };
}

function swarmNarrated(c: SwarmEventContext) {
    const { swarm, ev } = c;
    // The narrator's word on the whole swarm. Not a state: a
    // swarm this message never showed has nothing to say it on.
    if (swarm && ev.text) {
        swarm.narration = { text: ev.text, model: ev.model, ms: ev.ms,
                            at: Date.now() };
    }
}

function boardNoteArrived(c: SwarmEventContext) {
    const { swarm, ev } = c;
    // A note on the board (2026-09-26): kept on the head, once by
    // id, for the tree to fly and the column to list. A swarm
    // this message never showed has no board to put it on.
    if (swarm && typeof ev.id === "string") noteWritten(swarm, ev);
}

function swarmFinishing(c: SwarmEventContext) {
    const { host, swarm, round } = c;
    if (swarm) {
        swarm.status = "finishing";
    } else {
        host.swarm = { round, status: "finishing",
                       workers: host.subagents?.length ?? 0, startedAt: Date.now() };
    }
}

function swarmDone(c: SwarmEventContext) {
    const { host, swarm, ev, round } = c;
    // Only `done` ends a swarm: a status this client does not know
    // yet says something about a swarm that is still running.
    if (!swarm) {
        host.swarm = { round, status: "done",
                       workers: host.subagents?.length ?? 0, startedAt: Date.now() };
    }
    // Read back through the host: the reactive copy, not the literal.
    const head = host.swarm!;
    head.status = "done";
    if (typeof ev.workers === "number") head.workers = ev.workers;
    if (typeof ev.ms === "number") head.ms = ev.ms;
    if (typeof ev.sources === "number") head.sources = ev.sources;
    // What each find is numbered now: the ledger reads it by
    // the key the `found` events carried.
    if (ev.numbers && typeof ev.numbers === "object") {
        head.numbers = { ...ev.numbers };
    }
    if (host.swarmHost) {
        host.active = false;
        if (typeof ev.ms === "number") host.durationS = Math.round(ev.ms / 100) / 10;
    }
}

/** A swarm head event by its status; an unknown one changes nothing. */
const SWARM_EVENTS = new Map<string, (c: SwarmEventContext) => void>([
    ["waiting", swarmWaiting],
    ["active", swarmStarted],
    ["narration", swarmNarrated],
    ["note", boardNoteArrived],
    ["finishing", swarmFinishing],
    ["done", swarmDone],
]);

export function applySwarm(msg: AgentMessage, ev: PhaseEvent, round: number) {
    // The head of a swarm: `waiting` while every live-swarm place is
    // taken, then how many, on what, how many at once — `finishing`
    // when the turn ends it ("answer now"), and `done` with the wall time
    // and what the merge kept.
    const host = swarmHost(msg, round,
                           ev.status === "waiting" || ev.status === "active");
    if (!host) return;
    SWARM_EVENTS.get(ev.status ?? "")?.({ msg, host, swarm: host.swarm, ev, round });
}
