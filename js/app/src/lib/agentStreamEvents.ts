import type {
    NoteBasis,
    NoteKind,
    SwarmFind,
    SwarmHit,
    ToolResult,
    VerifyEdit,
} from "@/composables/agentTimeline";
import type { Source } from "@/stores/sources";

/** The shapes of the `/api/agent` stream and the parsing of its frames —
 *  the vocabulary {@link ./agentStream} reduces into an `AgentMessage`. */

// --- SSE event shapes -----------------------------------------------------

/** One retrieval arm of a search: keyword (bm25) or a vector channel. */
export interface RetrievalChannel {
    id: string;
    count?: number;
    ms?: number;
    error?: boolean;
}

/** The structured record of a page retrieval — which arms ran, what the
 *  reranker did — delivered on the tool's done event so the feed can DRAW
 *  the search live instead of describing it. */
export interface RetrievalMeta {
    mode: string;
    channels: RetrievalChannel[];
    rerank?: { model: string; candidates?: number; kept?: number; s?: number; error?: boolean };
    embed_model?: string;
    /** How long embedding the question took. It runs beside the keyword arm,
     *  so no vector arm's `ms` holds it — this is its own step. */
    embed_ms?: number;
}

export interface PhaseEvent {
    type: "phase";
    node: "model" | "llm" | "thought" | "followup" | "answer" | "tool" | "subagent"
        | "progress" | "swarm" | "compact" | "verify" | "ledger";
    /** `waiting` (swarm: every live-swarm place is taken, it queues),
     *  `finishing` (swarm: the turn ends it and it merges what it has),
     *  `progress` / `stopped` (subagent: a step taken, stopped with the turn)
     *  come with the staged agent; the rest are as old as the stream.
     *  `claim` (verify: one verdict) and `folded` (subagent: it went on from
     *  its Stand) came 2026-10-13, `thought` (subagent: its own words beside
     *  its tool calls) 2026-10-15, `settle` (thought: the model started
     *  writing, its reasoning is over) 2026-11-06, `stand` / `stalled` /
     *  `ceiling` (subagent: it took stock and goes on, found nothing new and
     *  answers, reached its step ceiling and answers) 2026-11-29. */
    status?: "active" | "done" | "delta" | "discard" | "error" | "settle"
        | "mending" | "patch"
        | "waiting" | "finishing" | "progress" | "stopped"
        | "narration" | "found" | "report" | "note" | "read"
        | "outcome" | "claim" | "stand" | "stalled" | "ceiling"
        | "folded" | "thought";
    round?: number;
    model?: string;
    text?: string;
    /** `thought` done: the model's words beside the round's tool call, an
     *  intermediate message (2026-11-06). */
    said?: string;
    /** `answer` patch: the corrected answer, whole, and what changed in it;
     *  `verify` done after a correction: the verdicts as they stand now
     *  (2026-11-06). */
    edits?: VerifyEdit[];
    verdicts?: Record<string, unknown>[];
    /** Incremental token(s) on a `delta` event (thought / answer streaming). */
    delta?: string;
    tool?: string;
    args?: string;
    raw_args?: Record<string, unknown>;
    count?: number;
    duration_s?: number;
    results?: ToolResult[];
    /** URLs reached by an outside retrieval step. */
    urls?: string[];
    /** `subagent` events: which subagent (index), its task, and on done its
     *  step/source counts (or `error` on failure). */
    index?: number;
    task?: string;
    steps?: number;
    sources?: number;
    error?: string;
    /** `llm`/active only: how full the context window is, by the backend's
     *  own compaction estimate — feeds the fill bar in the composer. */
    ctx_used?: number;
    ctx_budget?: number;
    /** `llm`/active: what the ring opens onto (lib/contextFill) — whether
     *  the engine counted, the prompt's parts, the round's output budget and
     *  the fill at which the compaction starts. */
    ctx_counted?: boolean;
    ctx_parts?: { system: number; tools: number; dialog: number; results: number };
    ctx_output?: number;
    ctx_compact_at?: number;
    /** `llm`/active (2026-09-27): the most rounds the turn may take — with
     *  the round number, what the outlook knows about the remaining way. */
    round_budget?: number;
    /** `tool`/done of a page search: the channel/rerank record. */
    retrieval?: RetrievalMeta;
    /** `progress` only: the round's own line about itself — whether it has a
     *  usable trail yet (null = it did not say), what it is doing and what it
     *  will do next. */
    found?: boolean | null;
    doing?: string;
    next?: string;
    /** `progress` (2026-09-27): how near the answer is, in the model's own
     *  judgement — `start`, `middle`, `near`, or null when it did not say. */
    stage?: string | null;
    /** `subagent`/done (2026-09-27): the worker's own answer, its citations
     *  as `⟦i⟧` markers into `cites` (the finds they name, as `found` carries
     *  them), and whether it was cut to fit the event. */
    answer?: string;
    cites?: SwarmFind[];
    answer_clipped?: boolean;
    /** `subagent`/outcome (2026-09-27): what one tool call brought — its
     *  hits (finds with the passage they matched, `fresh` where this call
     *  registered them), how many finds were new, how many hits were left
     *  out, and the step that already made the same call. The tool's own
     *  hit count travels in `count`, what it read (no hits) in `text`. */
    fresh?: number;
    hits?: SwarmHit[];
    more?: number;
    repeat_of?: number | null;
    /** Why, how long (a swarm, a compaction, …), and the model a swarm's
     *  workers run on (`swarm`/active). `subagent`/stand (2026-11-29) says
     *  where the worker stands in `text` (three lines) with its finds in
     *  `sources`; `subagent`/stalled how many calls in a row were dry in
     *  `dry` (below with the ledger's). */
    reason?: string;
    ms?: number;
    worker_model?: string | null;
    /** `swarm`/note (2026-09-26): the worker that wrote the note and the
     *  worker it is for (null: every worker). `waited_s`:
     *  how long a keepalive has waited. */
    from?: string | number | null;
    to?: string | number | null;
    waited_s?: number;
    /** `swarm`/note: the note's id (the text travels in `text`, the finds
     *  it names in `finds`, the writer's step in `step`). `subagent`/read:
     *  the ids of the notes the worker took into its conversation, before
     *  its step `step`. */
    id?: string;
    notes?: string[];
    /** `swarm`: how many workers, and how many run at once; on `active` a
     *  `note` when the workers run on another model than planned (a cold
     *  worker engine hands the wave to the lead). On `waiting`: how many
     *  swarms run (`active`) against how many may (`cap`). */
    workers?: number;
    concurrency?: number;
    note?: string;
    active?: number;
    cap?: number;
    /** `subagent`/progress: the worker's step number, the detail of its
     *  current call (tool name in `tool`, its arguments structured in
     *  `raw_args` — as on a tool event — and as plain text in `detail`), and
     *  its own clock. Step 0 is the moment the pool starts the worker; a
     *  report without a tool is a model call. */
    step?: number;
    detail?: string;
    elapsed_ms?: number;
    /** `subagent`/active: the worker waits for a place in the pool (the
     *  engine runs fewer at once than the wave has) until its step 0. */
    queued?: boolean;
    /** `subagent`/narration: where the worker is heading, in the narrator's
     *  words (the sentence itself travels in `text`). */
    direction?: string;
    /** `swarm`/active: the model the narrator runs on (null: none). */
    narrator?: string | null;
    /** `swarm`/active: whether its workers reason (the swarm tier's do not by
     *  default), and then the head says so. */
    think?: boolean;
    /** `subagent`/found (2026-09-26): what the worker's last tool registered
     *  that the page had not seen — each find with its address and its key,
     *  never with the worker's number (the merge hands out another). */
    finds?: SwarmFind[];
    /** `swarm`/done: what every key told as `found` is numbered after the
     *  merge — the `[Quelle N]` the answer cites it as. */
    numbers?: Record<string, number>;
    /** `subagent`/done: the worker ran out of steps; what it found went
     *  back, its subtask is not finished. Only an eval or batch wave still
     *  has a step budget (2026-09-26). */
    exhausted?: boolean;
    /** `subagent`/report (2026-09-26): which interim report of the worker
     *  this is (the report itself travels in `text`, after step `step`),
     *  and how many older tool results its conversation trimmed for it. */
    n?: number;
    stubbed?: number;
    /** `compact`/done (2026-09-26): what the compaction did before a round —
     *  `kind` "stand": the older rounds replaced by the Stand (`text`, by
     *  `model` in `ms`, covering rounds 1..`through_round`); "stub": older
     *  tool results stubbed. `count` messages or results, and the tokens
     *  before and after. `swarm`/note (2026-10-13): what the note is
     *  (finding, contradiction, open). */
    kind?: "stand" | "stub" | NoteKind | string;
    before_tokens?: number;
    after_tokens?: number;
    through_round?: number;
    /** `swarm`/note (2026-10-13): what the note rests on — the page's own
     *  words, or the writer's conclusion; null where it says neither. */
    basis?: NoteBasis | string | null;
    /** `verify`/active (2026-10-13): how many claims the pass checks.
     *  `verify`/claim: one verdict — the sentence, the number it cites, the
     *  verdict word, the page's words (`quote`), why it stayed unchecked
     *  (`reason`), the page (`file`, `place`). `verify`/done: the counts and
     *  whether the lead was sent back for a corrected answer (`repair`). */
    claims?: number;
    sentence?: string;
    no?: number;
    verdict?: string;
    quote?: string;
    file?: string;
    place?: string | null;
    /** `verify`/claim: the citation named the report and no page, and the
     *  check found the page itself (2026-10-15). */
    located?: boolean;
    supported?: number;
    partial?: number;
    unsupported?: number;
    unchecked?: number;
    repair?: boolean;
    /** `ledger`/done (2026-10-13): whether the round moved the research
     *  (`progress`), repeats itself (`loop`), what is missing, what comes
     *  next (`next`, shared with the progress line), how many new sources
     *  and calls the round had, how many rounds in a row stood still
     *  (`dry`), whether that put a note in front of the lead (`stalled`) or
     *  forced the answer (`forced`). */
    progress?: boolean | null;
    loop?: boolean | null;
    missing?: string;
    new_sources?: number;
    calls?: number;
    dry?: number;
    stalled?: boolean;
    forced?: boolean;
    /** `subagent`/folded (2026-10-13): how many messages of the worker's
     *  log went into its Stand, and how many rounds it kept verbatim. */
    dropped?: number;
    kept?: number;
}
export interface ResultEvent {
    type: "result";
    status: "done" | "followup" | string;
    answer?: string;
    sources?: Source[];
    session_id?: string;
    question?: string;
    options?: string[];
}
export interface ErrorEvent {
    type: "error";
    detail?: string;
}
/** Emitted first on every stream: the thread id, so the client can steer the run
 *  (the "answer now" button) before the terminal result carries the session id. */
export interface SessionEvent {
    type: "session";
    session_id: string;
}
export type AgentEvent = PhaseEvent | ResultEvent | ErrorEvent | SessionEvent;

/** Parse one `data:`-framed SSE block; returns "done" on the `[DONE]` sentinel. */
export function parseBlock(block: string): AgentEvent | "done" | null {
    const payload = block
        .split("\n")
        .filter((l) => l.startsWith("data:"))
        .map((l) => l.slice(5).trim())
        .join("\n");
    if (!payload) return null;
    if (payload === "[DONE]") return "done";
    try {
        return JSON.parse(payload) as AgentEvent;
    } catch {
        return null;
    }
}

export async function readErrorDetail(res: Response): Promise<string | undefined> {
    try {
        const data = await res.json();
        return typeof data?.detail === "string" ? data.detail : undefined;
    } catch {
        return undefined;
    }
}
