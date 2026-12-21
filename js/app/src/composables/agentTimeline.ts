import type { ItemAddress } from "@/lib/citations";
import type { HitFact } from "@/composables/usePdfList";
import type { RetrievalMeta } from "@/lib/agentStreamEvents";
import type { Source } from "@/stores/sources";
import type { DocRef } from "@/lib/references";
import type { FilterState } from "@/lib/filters";

/** The timeline of an agent chat: its messages, their steps and the swarm
 *  rows they carry — the model every reader of the agent stream grows. */

// --- Timeline model -------------------------------------------------------

export type StepKind = "model" | "thinking" | "tool" | "compact" | "verify" | "ledger" | "stand";

interface StepBase {
    /** Stable key for the v-for and for matching an `active` step to its `done`. */
    key: string;
    kind: StepKind;
    /** True while the step is running (spinner); cleared on its `done` event. */
    active: boolean;
}
/** Cold-start model load ("Loading model …"). */
export interface ModelStep extends StepBase {
    kind: "model";
    model: string;
    durationS?: number;
}
/** Model reasoning ("Thinking for N s", expandable markdown). */
export interface ThinkingStep extends StepBase {
    kind: "thinking";
    text: string;
    /** What the model WROTE beside the round's tool call — an intermediate
     *  message to the reader, shown in the open under the folded reasoning,
     *  never mistaken for the answer (2026-11-06). */
    said?: string;
    durationS?: number;
    /** The agent round this step streams for — matches delta/done events to the
     *  live step that is growing (a turn can hold several rounds). */
    round?: number;
}
/** One clickable result row of a tool step. A report hit opens the PDF at the
 *  page with the matched terms highlighted (`file` + `page`). A live display
 *  aid (not persisted). */
export interface ToolResult extends ItemAddress {
    no?: number;
    /** A worker's hit (2026-10-15): the find's key across the swarm
     *  (`SwarmFind.key`), by which the row takes its number. */
    key?: string;
    file?: string;
    /** Where the find sits, in the words of the type that owns it — absent
     *  where it sits nowhere, which is what a find that IS a report does. */
    place?: string;
    snippet?: string;
    matches?: string[];
    // find_figures rows: a renderable picture. `figure_id` is the ITEM's id and
    // `item_type` says where its bytes come from (`pictureUrl`) — absent for a
    // crop, which is what the narrow figure search returns. `bbox` only where
    // there is a rectangle: a picture that IS its file has none.
    figure_id?: number;
    image_key?: string;
    kind?: "figure" | "table";
    caption?: string;
    label?: string;
    bbox?: number[];
}
/**
 * What a worker said about where it stands, or why it stops searching
 * (2026-11-29, nobody answers it; the lead manages its workers): `stand` —
 * every few steps it takes stock in three lines (BISHER/OFFEN/WEITER,
 * readable) and goes on from that Stand; `stalled` — several calls in a row
 * brought nothing new, and it now writes its answer; `ceiling` — it reached
 * its step ceiling, and it now writes its answer. A row of its log, settled
 * on arrival: a fact about the worker, not a question.
 */
export interface StandStep extends StepBase {
    kind: "stand";
    what: "stand" | "stalled" | "ceiling";
    /** The worker's step when it said so. */
    step?: number;
    /** `stand`: its three lines. */
    text?: string;
    /** `stand`: the finds it had then. */
    sources?: number;
    /** `stalled`: calls in a row without anything new. */
    dry?: number;
}

/** One hit of a worker's tool call (2026-09-27): the find it registered,
 *  keyed as `found` keys it, with the passage it matched. */
export interface SwarmHit extends SwarmFind {
    snippet?: string;
    fresh?: boolean;
}

/**
 * One step of a worker's work, in the step model the chat draws (2026-10-15,
 * "A worker looks like the agent"): its tool calls as tool rows with the
 * hits they brought, its own words and its interim reports as reasoning rows,
 * where it took stock or why it stopped searching as stand rows, a fold onto
 * its Stand as a compaction row. The worker view draws them with the chat's
 * own components.
 */
export type WorkerStep = ThinkingStep | ToolStep | StandStep | CompactStep;

/**
 * One find a worker registered, as its `found` event told it (2026-09-26):
 * what it reads as, where it points, the terms that matched — and a KEY that
 * is the find's identity across the worker's registry and the parent's
 * (`subagents.find_key`), never the worker's own number, which the merge
 * replaces. The swarm's `done` names the final number under the same key
 * (`SwarmInfo.numbers`).
 */
export interface SwarmFind {
    key: string;
    file: string;
    place?: string | null;
    /** The address, as the event carries it: every key present, null where
     *  the find has none (a report-level citation, a chat older than
     *  addresses). `swarmAddress` folds it into an {@link ItemAddress}. */
    file_id?: number | null;
    file_version?: number | null;
    item_type?: string | null;
    item_id?: number | null;
    locator?: Record<string, unknown> | null;
    matches?: string[];
    /** The step of the worker that found it. */
    step?: number;
    /** What the corpus declares identifies the report, labelled. */
    facts?: readonly HitFact[] | null;
    /** A figure: its crop, for a thumbnail. */
    figure?: { figure_id?: number; image_key?: string; kind?: string;
               caption?: string | null; item_type?: string; bbox?: number[] } | null;
}
/** The address a find points at, in the shape the viewer takes — or null
 *  where the find names no item (it then opens at its report). */
export function swarmAddress(find: SwarmFind): ItemAddress | null {
    if (!find.item_type || find.item_id == null) return null;
    return {
        file_id: find.file_id ?? undefined,
        file_version: find.file_version ?? undefined,
        item_type: find.item_type,
        item_id: find.item_id,
        locator: find.locator ?? undefined,
    };
}
/**
 * One note on the swarm's board (2026-09-26): what a worker told the others
 * while they ran. `from` is the writer's index, `to` the reader it is for
 * (null: every worker in the house). The person reads the board and does
 * not write on it (2026-11-29). The text reads as the page reads it — a worker's own
 * numbers are already report and place — and the finds it names travel like
 * a `found` event's, keyed, so the ledger and the merge agree on them.
 * `readBy` grows with the stream's `read` events: who has taken the note
 * into their conversation.
 */
export interface SwarmNote {
    id: string;
    from: number;
    to: number | null;
    text: string;
    finds: SwarmFind[];
    /** The writer's step. */
    step?: number | null;
    readBy: number[];
    /** Client clock of arrival. */
    at: number;
    /** What the note is (2026-10-13): a finding with its place, a
     *  contradiction between two places, an open question for another
     *  worker. */
    kind: NoteKind;
    /** What it rests on: the page's own words, or the writer's conclusion;
     *  null for a note that says neither. */
    basis: NoteBasis | null;
}
export type NoteKind = "finding" | "contradiction" | "open";
export type NoteBasis = "observed" | "interpreted";
export const NOTE_KINDS: readonly NoteKind[] = ["finding", "contradiction", "open"];

/** One delegated subagent under a `delegate` tool step. Streams live: `active`
 *  (spinner, with its current tool and counts as it works) → `done` (check,
 *  with its step/source counts), `stopped` (ended with the turn — "answer
 *  now" or a course correction; what it found is kept), `error` (cross) — or `interrupted` when the stream ended before
 *  it reported, which is a statement about the connection, not the worker. */
export interface SubagentEntry {
    index: number;
    task: string;
    status: "active" | "done" | "error" | "stopped" | "interrupted";
    /** The agent round of the delegate step this worker belongs to. */
    round?: number;
    steps?: number;
    sources?: number;
    error?: string;
    /** The worker's own clock (server side), as last reported. */
    elapsedMs?: number;
    /** Client clocks: when the row was announced and when `elapsedMs` last
     *  arrived — the row counts on from there between two reports. */
    startedAt?: number;
    progressAt?: number;
    /** The turn handed over ("answer now", a course correction), which ends
     *  the swarm, and the worker has not said how it ended yet. */
    stopRequested?: boolean;
    /** Announced, but waiting for a place in the pool (the engine runs fewer
     *  workers at once than the wave has); cleared by its start. */
    queued?: boolean;
    /** What it did, newest last, as the chat's steps (2026-10-15). */
    log?: WorkerStep[];
    /** What it found, in the order it was told (`found` events) — each
     *  with its address, so it can be opened while the worker goes on. */
    finds?: SwarmFind[];
    /** Settled `done` because it ran out of steps: what it found went
     *  back, but its subtask is not finished. */
    exhausted?: boolean;
    /** Its own answer, once it finished with one (2026-09-27): a worker is
     *  a search of its own, and clicking it shows what it found out. Its
     *  citations stand as `⟦i⟧` markers into `cites` — the finds they name,
     *  never the worker's own numbers. */
    answer?: string;
    cites?: SwarmFind[];
    /** The answer was longer than the event carries, and cut at a word. */
    answerClipped?: boolean;
}
/** The swarm a `delegate` step started: how many workers, on which model, how
 *  many at once — and, once merged, how long it took and what it brought.
 *  `waiting` while every live-swarm place of the backend is taken. */
export interface SwarmInfo {
    round: number;
    status: "waiting" | "active" | "finishing" | "done" | "interrupted";
    workers: number;
    workerModel?: string;
    concurrency?: number;
    /** Why the workers run on another model than planned (the backend's own
     *  sentence: a cold worker engine hands the wave to the lead). */
    note?: string;
    /** Whether the workers reason; false (the swarm tier's default) is said
     *  on the head. */
    think?: boolean;
    /** While `waiting`: how many swarms run, and how many may at once. */
    waitActive?: number;
    waitCap?: number;
    /** Wall time of the whole swarm (server), set on `done`. */
    ms?: number;
    /** Sources the merge kept, set on `done`. */
    sources?: number;
    /** What every find the workers told (`SwarmFind.key`) is numbered after
     *  the merge — the `[Quelle N]` the answer will cite it as. Set on
     *  `done`; a key the map lacks was found by a worker whose result did
     *  not reach the merge. */
    numbers?: Record<string, number>;
    /** Client clock of the `active` event — the header counts from here. */
    startedAt: number;
    /** The model the narrator runs on, or absent when nothing narrates. */
    narrator?: string;
    /** The narrator's latest word on the swarm as a whole. */
    narration?: { text: string; model?: string; ms?: number; at: number };
    /** The swarm's board (2026-09-26): every note written on it, in the
     *  order it was written, with who has read it. */
    notes?: SwarmNote[];
}

/** What one call of a worker brought beyond its rows (see `ToolStep.brought`). */
export interface ToolBrought {
    fresh?: number;
    repeatOf?: number;
    text?: string;
}

/** A tool call (icon + spinner while active, expandable args). */
export interface ToolStep extends StepBase {
    kind: "tool";
    tool: string;
    args: string;
    /** Structured args — persisted as a replay spec so a resumed chat can
     *  re-derive this tool's result (the display `args` is truncated). */
    rawArgs?: Record<string, unknown>;
    count?: number;
    durationS?: number;
    /** The tool's found pages/reports, shown as clickable rows in the expanded
     *  step (search/filter/read tools). Stored with the turn since 2026-09-28
     *  (feedback: "5 Treffer" unfolded to nothing in a reopened chat) — every
     *  hit a step counts is one you can open, not only the cited ones. A
     *  reopened `delegate` step carries its swarm's finds here
     *  (`swarmResultRows`). */
    results?: ToolResult[];
    /** A worker's call (`subagent`/`outcome`, 2026-09-27): how many of its
     *  finds were new (`fresh`), the step that already made the same call
     *  (`repeatOf`), and what it read where it brought no hits (`text`).
     *  Worker logs only; stored with them. */
    brought?: ToolBrought;
    /** For a `delegate` step: one row per subagent with live status. Live only. */
    subagents?: SubagentEntry[];
    /** For a `delegate` step that ran as a swarm: its head line. Live only. */
    swarm?: SwarmInfo;
    /** Opened by a swarm event that found no `delegate` step to attach to —
     *  a host row the swarm closes itself, never the target of another
     *  tool's `done`. */
    swarmHost?: boolean;
    /** For a page-search step: which retrieval arms ran (BM25 / vectors) and
     *  what the reranker did — drawn as the live channel row. Live only. */
    retrieval?: RetrievalMeta;
}
/** The transcript was condensed before a round (backend `compact_node`,
 *  2026-09-26): the older rounds replaced by the Stand a small model keeps
 *  (`mode: "stand"`, with its `text` — it is what the model remembers of the
 *  rounds it no longer sees, so a reader has to be able to open it), or
 *  their tool results stubbed down (`mode: "stub"`). Settled on arrival;
 *  the numbers say what it saved. */
export interface CompactStep extends StepBase {
    kind: "compact";
    mode: "stand" | "stub";
    /** Messages the Stand replaced, or results stubbed. */
    count: number;
    /** `stand`: the rounds the Stand covers ("Runden 1–k"), who wrote it
     *  and how long that took. */
    throughRound?: number;
    model?: string;
    ms?: number;
    beforeTokens?: number;
    afterTokens?: number;
    text?: string;
    /** The round the compaction ran before — the folds of a rebuilt chat
     *  all report at round 0 and land on one row. */
    round?: number;
}
/** One claim of an answer checked against its page (backend
 *  `agentgraph/verify.py`, 2026-10-13): the sentence, the number it cites,
 *  what the check said — supported, partial, unsupported, or unchecked with
 *  why — and the page's own words that carry the verdict. */
export interface Verdict {
    no: number;
    sentence: string;
    verdict: "supported" | "partial" | "unsupported" | "unchecked";
    quote?: string;
    reason?: string;
    file?: string;
    place?: string | null;
    /** The citation named the report and no page; the check found the
     *  page that carries the claim itself, and `place` is that page's. */
    located?: boolean;
}
/** A sentence of the answer the check had corrected where it stood
 *  (2026-11-06): what stood, and what stands now ("" = struck). */
export interface VerifyEdit {
    before: string;
    after: string;
}
export const VERDICTS: readonly Verdict["verdict"][] = [
    "supported", "partial", "unsupported", "unchecked"];
/** An answer checked against its pages (2026-10-13): spinning while the
 *  claims are put to the verifier, one verdict arriving after the other,
 *  settled with the counts — and whether the lead was sent back for a
 *  corrected answer, which a second row then checks. */
export interface VerifyStep extends StepBase {
    kind: "verify";
    round?: number;
    claims: number;
    model?: string;
    verdicts: Verdict[];
    supported?: number;
    partial?: number;
    unsupported?: number;
    unchecked?: number;
    repair?: boolean;
    /** How many sentences are being corrected right now (2026-11-06): the
     *  answer stays, and says so (AgentMessage). */
    mending?: number;
    /** What the correction changed. */
    edits?: VerifyEdit[];
}
/** The lead's progress ledger after one round of tool calls (backend
 *  `agentgraph/ledger.py`, 2026-10-13): whether the round moved the
 *  research, whether it repeats itself, what is missing, what comes next —
 *  and how many rounds in a row stood still, whether that put a note in
 *  front of the lead (`stalled`) or forced the answer (`forced`). Settled
 *  on arrival. */
export interface LedgerStep extends StepBase {
    kind: "ledger";
    round?: number;
    progress: boolean | null;
    loop: boolean | null;
    missing?: string;
    next?: string;
    newSources?: number;
    calls?: number;
    model?: string;
    dry: number;
    stalled: boolean;
    forced: boolean;
}
export type Step = ModelStep | ThinkingStep | ToolStep | CompactStep | VerifyStep | LedgerStep
    | StandStep;

export type AgentStatus =
    | "streaming" // events still arriving
    | "answer" // final markdown answer present
    | "question" // clarifying question, waiting for the user
    | "error" // stream failed
    | "expired" // resume hit an unknown/expired session (offer restart)
    | "aborted"; // user aborted the in-flight request

/**
 * One alternate version of a user turn (edit / retry). `id` is the persistent
 * node id of that version's user message; `tail` is the full slice of the
 * conversation from just *after* this user message onward, captured when the
 * version is switched away from — so flipping between versions restores an entire
 * downstream conversation (the ChatGPT `< 1/2 >` pattern), not just the prompt.
 */
export interface Branch {
    id: string;
    text: string;
    /** This version's attached reports (see {@link UserMessage.references}). */
    references?: DocRef[];
    tail: ChatMessage[];
}
export interface UserMessage {
    role: "user";
    /** Persistent node id (matches `branches[active].id` when branched). */
    id: string;
    text: string;
    /** Reports the user attached to this prompt (`#` mentions / drag&drop). Fed to
     *  the agent as priority sources; surfaced in the sources list's "referenced"
     *  section. Persisted with the node so a reopened chat keeps them. */
    references?: DocRef[];
    /** Alternate versions of this turn. Absent until the turn is first branched
     *  by an edit or retry; length > 1 drives the version switcher. */
    branches?: Branch[];
    /** Active version — an index into {@link branches}. */
    active?: number;
}
/**
 * What a running round says about itself — the backend peels this one line out
 * of the model's own output (`services/agentgraph/progress.py`) before it can
 * reach the answer.
 *
 * `found` is three-valued on purpose. `false` is the model stating that nothing
 * in the holdings carries the question yet; `null` is a round that did not
 * say, which is not the same claim.
 */
/** How near a running research is to its answer (2026-09-27): the search
 *  has just begun, it is reading and checking, or the answer is close. A
 *  stage, never a clock — see lib/outlook. */
export type OutlookStage = "start" | "middle" | "near";

export interface AgentProgress {
    /** A usable trail in the holdings? null = the round did not say. */
    found: boolean | null;
    /** What it is doing, in a few words. */
    doing: string;
    /** What it will do next, in a few words. */
    next: string;
    /** How near the answer is, in the model's own judgement; null or absent
     *  when it did not say (2026-09-27). */
    stage?: OutlookStage | null;
    /** The round that said it, and when — the strip fades a stale line out. */
    round: number;
    at: number;
}

export interface AgentMessage {
    role: "agent";
    /** Persistent node id. */
    id: string;
    steps: Step[];
    status: AgentStatus;
    answer?: string;
    question?: string;
    options?: string[];
    /** The live status line of the running turn (see {@link AgentProgress}).
     *  Not persisted: a reopened chat is doing nothing. */
    progress?: AgentProgress;
    /** The round the model was last handed, and the most rounds the turn
     *  may take (`llm`/active, 2026-09-27) — what the outlook counts with.
     *  Not persisted. */
    roundNow?: number;
    roundBudget?: number;
    sources: Source[];
    error?: string;
    /** Set when `status === "error"` without a server error event: the stream
     *  died (backend restart, network drop) rather than the research failing —
     *  the components pick a message that says so and invites a retry. */
    errorKind?: "disconnected";
    /** When the model was last handed a round (`llm` active), as a wall clock.
     *
     *  Nothing else in the tree marks this moment. A round opens with `llm`
     *  active and the next visible step — reasoning, a tool call, the answer —
     *  arrives only once the model has produced its first token, so between
     *  the two the tree holds no active step and the trailing spinner is all
     *  there is. That wait is a second when the model is resident and minutes
     *  when it has to be loaded into a GPU that scales to zero, and the
     *  spinner looks the same either way: the one report of this was "seems
     *  stuck", about a turn that was working. The components count from here
     *  so the wait says how long it has been. Not persisted — a reopened chat
     *  is waiting for nothing. */
    waitingSince?: number;
    /** When the turn started WORKING, as a wall clock: the first round handed
     *  to the model, which is after any cold start of the model service.
     *
     *  Not the same moment as {@link waitingSince}, which restarts every round.
     *  This one is set once and stands for the whole turn, because it answers a
     *  question about the turn and not about a round: how long somebody has
     *  been watching a research that has not said anything yet. Loading a model
     *  into a GPU that scales to zero is minutes of that wait and says nothing
     *  about the research, so it is deliberately outside the count.
     *  Not persisted. */
    workingSince?: number;
    /** How long the turn took, wall clock as the page watched it (ms) — the
     *  sum of the stretches it streamed, the pauses between them left out.
     *  Only the comparison shows it, where the time is one of the things
     *  compared ("A comparison measures how long"); kept with a stored
     *  comparison column. */
    elapsedMs?: number;
    /** While a stretch streams: when it began (wall clock), so the comparison
     *  can count from it. */
    streamingSince?: number;
}
export type ChatMessage = UserMessage | AgentMessage;

/** A fresh node id. Node ids are unique per chat (a fork reuses them under a new
 *  chat id), so a plain uuid is enough. Falls back to a Math.random uuid when
 *  `crypto.randomUUID` is missing (a non-secure context — e.g. plain-http dev). */
export function newId(): string {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
        return crypto.randomUUID();
    }
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
        const r = (Math.random() * 16) | 0;
        return (c === "x" ? r : (r & 0x3) | 0x8).toString(16);
    });
}

export interface SendOptions {
    filters?: FilterState;
    model?: string | null;
    /** Documents the user referenced with `#` — filenames, passed to the agent
     *  so it treats them as priority sources (see backend agent.py). */
    references?: string[];
    /** The same references as full doc records (file + title + type) — kept on the
     *  user message for the sources list's "referenced" section and persistence.
     *  The backend still receives only the filenames via {@link references}. */
    referenceDocs?: DocRef[];
    /** Data state the retrieval runs on (pipeline_runs.id): one completed run,
     *  with the figures and vectors it pinned when it closed. null = the
     *  adopted one. Applies when a thread starts (fresh or from a stored chat);
     *  a live continuation keeps the thread's data state. */
    runId?: number | null;
}
