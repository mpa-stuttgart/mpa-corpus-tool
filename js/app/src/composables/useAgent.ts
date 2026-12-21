import { computed, ref } from "vue";
import type { FilterState } from "@/lib/filters";
import { toSearchParams } from "@/lib/filters";
import type { DocRef } from "@/lib/references";
import { useSettingsStore } from "@/stores/settings";
import { useSourcesStore } from "@/stores/sources";
import {
    applyPhase as applyPhaseShared,
    applyResult as applyResultShared,
    openAgentStream,
    readEvents,
    settleLive,
    stepKey,
    streamBroken,
    streamEnded,
    type AgentEvent,
    type PhaseEvent,
    type ResultEvent,
} from "@/lib/agentStream";
import { buildFromNodes, collectNodes } from "./agentStoredChat";
import { claimFor } from "@/lib/claim";
import { useViewerStore } from "@/stores/viewer";
import { useAuthStore } from "@/stores/auth";
import {
    useChatHistoryStore,
    type ForkOrigin,
    type OutgoingNode,
} from "@/stores/chatHistory";
import { useWorkbenchStore } from "@/stores/workbench";
import { useSwarmStore } from "@/stores/swarm";
import { nextContextFill, type ContextFill } from "@/lib/contextFill";
import { collectSnippetTerms, isFilenameOnlySnippet } from "@/lib/snippet";
import { STORAGE_KEYS } from "@/lib/storageKeys";
import {
    newId,
    type ToolResult,
    type ToolStep,
    type UserMessage,
    type AgentMessage,
    type ChatMessage,
    type SendOptions,
} from "./agentTimeline";

/**
 * The agent chat: a single conversation with the `/api/agent` endpoint, driving
 * a live step tree and a markdown answer per turn (step 6).
 *
 * State lives at module scope so the chat body (`AgentChat`) and the column
 * header (`ColumnHost` "new chat") share one instance — the same singleton
 * pattern as {@link useFilters}. The transport is `fetch` + a `ReadableStream`
 * reader (an SSE `EventSource` cannot POST); events are `data:`-framed JSON.
 *
 * The stream is a tree of `type: "phase"` events (the live steps), terminated by
 * a single `type: "result"` (the final answer / clarifying question / sources).
 * Errors mid-stream arrive as `type: "error"`; the whole stream ends on `[DONE]`.
 */


export * from "./agentTimeline";
export { agentPayload, rebuildSteps } from "./agentStoredChat";


// --- SSE event shapes: lib/agentStream.ts (shared with the comparison panels) ---

// --- Module singleton state ----------------------------------------------

const messages = ref<ChatMessage[]>([]);
const streaming = ref(false);
const sessionId = ref<string | null>(null);
/** Context-window fill of the round in flight, as the backend measures it
 *  (the same numbers its compaction trigger uses), with what it is made of
 *  and the turn's course. Null until a round opens. */
const contextFill = ref<ContextFill | null>(null);
// The thread id of the CURRENTLY streaming turn, learned from the stream's first
// `session` event — set while the run is still in flight (unlike `sessionId`,
// which the terminal result sets for follow-ups). Drives the live "answer now"
// button, which resumes this thread in finalize mode. Cleared when idle.
const liveThreadId = ref<string | null>(null);
// Set by finalizeNow(): the in-flight stream was aborted on purpose to hand over
// to a finalize (forced-answer) resume, not cancelled by the user.
let finalizeRequested = false;
// Reactive twin of finalizeRequested, kept set for the whole forced-answer
// hand-off so the "answer now" action hides itself the instant it is clicked
// (the turn stays in `streaming` status across the finalize resume).
const finalizing = ref(false);
// Set by steerNow(): what the user said into the running research. The stream is
// aborted to deliver it, and the same thread resumes with it as an interjection —
// the turn is neither ended nor restarted, which is what makes a long run
// bearable without a low round cap doing the deciding.
let steerRequest: string | null = null;
const steering = ref(false);
// The persisted chat this conversation is saved under (signed-in feature). Null
// until the first turn of a fresh chat is stored, or set when a stored chat is
// loaded from the history. A backend agent session is ephemeral; this record is
// the durable thread — so continuing a loaded chat appends to the same id.
const currentChatId = ref<string | null>(null);
// The current chat's title — kept so a fork can label its origin without a fetch.
const currentChatTitle = ref<string>("");
// Set when THIS conversation is a fork: the origin chat's id + title, surfaced as
// a clickable divider at the top of the timeline. Persisted in the chat's meta.
const forkOrigin = ref<ForkOrigin | null>(null);

// Research with subagents (2026-11-29): a switch in the composer, not a
// plan. On, every turn this conversation sends runs in the swarm tier and the
// lead agent itself decides whether to delegate, to how many workers, and
// whether to send another wave — as other chat assistants do. Off, a turn
// runs alone. Kept per browser, so a reload keeps the choice; a follow-up
// keeps it anyway.
function storedSubagents(): boolean {
    try {
        return localStorage.getItem(STORAGE_KEYS.subagents) === "on";
    } catch {
        return false;
    }
}
const subagents = ref(storedSubagents());

function setSubagents(on: boolean) {
    subagents.value = on;
    try {
        if (on) localStorage.setItem(STORAGE_KEYS.subagents, "on");
        else localStorage.removeItem(STORAGE_KEYS.subagents);
    } catch {
        // Storage refused (a private window): the switch holds for the page.
    }
}

let controller: AbortController | null = null;
// Client-side timing per round → "Thinking for N s" (the stream carries no
// thinking duration; the round's wall-clock is the honest approximation).
const roundStartedAt = new Map<number, number>();

// Bumped on any structural change that abandons the live backend session while a
// turn may still be streaming (switch version, fork, load, new chat). A stream
// captures this at start; if it changed by the time the stream ends, the session
// it opened no longer matches the visible branch, so it is dropped — a follow-up
// then resumes from the stored active path instead of the stale live session.
let branchGeneration = 0;

// The message-node ids already written to the current chat. persistTurn only
// sends nodes NOT in here (incremental — a turn appends its two new nodes, an
// edit its new branch). Reset when the chat is reset/loaded/forked.
let persistedIds = new Set<string>();

/** The shared phase reducer, with the singleton's side effects: finished tool
 *  results feed the global Fundstellen panel live, and every event of a
 *  swarm goes on into the swarm column's journal (after the reducer, so the
 *  journal can glance at the row the event changed). */
function applyPhase(msg: AgentMessage, ev: PhaseEvent) {
    applyPhaseShared(msg, ev, roundStartedAt, {
        onToolResults: (found) => useSourcesStore().mergeAgentSources(found),
    });
    if (ev.node === "swarm" || ev.node === "subagent") {
        useSwarmStore().observe(msg, ev, liveThreadId.value);
    }
}

/** The shared result reducer, with the singleton's side effects: the session
 *  pointer and the global sources hand-off. */
function applyResult(msg: AgentMessage, ev: ResultEvent) {
    applyResultShared(msg, ev, {
        onSession: (sid) => {
            sessionId.value = sid;
        },
        onSources: (sources) => useSourcesStore().setAgentSources(sources),
    });
}

/** Drive ONE `/api/agent` request into `msg`, returning when it ends (result,
 *  error, or abort). Shared by the initial turn and the "answer now" finalize
 *  hand-off; `stream` wraps it in the loop that ties the two together. */
/** One event of the turn's stream onto `msg` and the context gauge. */
function onStreamEvent(msg: AgentMessage, ev: AgentEvent) {
    if (ev.type === "session") liveThreadId.value = ev.session_id;
    else if (ev.type === "phase") {
        contextFill.value = nextContextFill(contextFill.value, ev);
        applyPhase(msg, ev);
    }
    else if (ev.type === "result") applyResult(msg, ev);
    else if (ev.type === "error") {
        msg.status = "error";
        msg.error = ev.detail;
    }
}

async function runStream(body: Record<string, unknown>, msg: AgentMessage, resuming: boolean) {
    controller = new AbortController();
    const startGeneration = branchGeneration;
    try {
        const events = await openAgentStream(body, msg, resuming, controller.signal);
        if (!events) return;
        await readEvents(events, (ev) => onStreamEvent(msg, ev));
        // Stream ended without a terminal result/error (e.g. dropped connection).
        streamEnded(msg);
    } catch (err) {
        // A deliberate abort for "answer now" or a course correction keeps the
        // turn alive (the resume below takes over); a user abort settles it as
        // aborted.
        streamBroken(msg, err, finalizeRequested || !!steerRequest);
    } finally {
        controller = null;
        // Any tool/model step still marked active never got its `done` — and a
        // swarm that never reported back is marked interrupted, not running.
        // Unless the abort was a hand-over ("answer now", a course
        // correction): the backend is ending the swarm, and the resume says
        // how each worker ended.
        settleLive(msg, finalizeRequested || !!steerRequest);
        // The user switched branches (or forked/loaded) mid-stream: the session
        // this turn opened belongs to a branch that is no longer the active path,
        // so drop it — a follow-up resumes from the stored active path instead.
        if (branchGeneration !== startGeneration) {
            sessionId.value = null;
            liveThreadId.value = null;
        }
    }
}

async function stream(body: Record<string, unknown>, msg: AgentMessage, resuming: boolean) {
    streaming.value = true;
    contextFill.value = null;
    // A fresh research turn restarts the backend's citation registry at 1, so any
    // sources still shown from a previous turn (e.g. after an edit/retry) would
    // collide with the new finds streaming in. Clear them first; a resume keeps
    // its cumulative set. The referenced inputs stay put.
    if (!resuming) useSourcesStore().resetAgentSources();
    const startGeneration = branchGeneration;
    try {
        await runStream(body, msg, resuming);
        // The user interrupted the run — to force an answer ("answer now") or to
        // correct its course. Either way the same thread resumes, as long as the
        // visible branch has not moved on in the meantime. A loop, not an if: a
        // steered turn keeps running and can be steered again, or finalized.
        while (
            (finalizeRequested || steerRequest) &&
            liveThreadId.value &&
            branchGeneration === startGeneration
        ) {
            const steer = steerRequest;
            finalizeRequested = false;
            steerRequest = null;
            // The hand-off is done: the turn is running again and can take
            // another correction. Only "answer now" stays latched — that one
            // ends the turn, so offering it twice would be offering nothing.
            steering.value = false;
            msg.status = "streaming";
            // Drop any half-streamed answer from the interrupted round so what
            // comes back is rebuilt clean, not appended to a fragment.
            msg.answer = undefined;
            await runStream(
                steer
                    ? { session_id: liveThreadId.value, answer: steer,
                        steer: true, stream: true }
                    : { session_id: liveThreadId.value, finalize: true,
                        stream: true },
                msg,
                true,
            );
        }
    } finally {
        finalizeRequested = false;
        steerRequest = null;
        finalizing.value = false;
        steering.value = false;
        streaming.value = false;
        // A hand-over whose resume never came (or never reported) leaves
        // nothing "stopping" for ever.
        settleLive(msg);
    }
}

/** The text of the first user message of the conversation (title basis). */
function firstUserPrompt(): string {
    const first = messages.value.find((m): m is UserMessage => m.role === "user");
    return first?.text ?? "";
}

/**
 * Persist the turn's new nodes to the chat history (signed-in feature). The first
 * call for a fresh/forked chat creates the chat (title generated backend-side
 * from the first prompt); every call appends only the nodes not yet stored —
 * incremental, no rewrite of earlier turns. Best-effort: a failure never disturbs
 * the live conversation.
 */
async function persistTurn(opts: SendOptions = {}) {
    const auth = useAuthStore();
    if (!auth.isAuthenticated) return;

    const all: OutgoingNode[] = [];
    collectNodes(messages.value, null, all);
    // Send only new, content-bearing nodes whose parent is already stored (or in
    // this batch). Skipping a node whose parent is missing — e.g. an errored turn
    // with no answer node — keeps the stored tree free of orphaned children.
    const fresh: OutgoingNode[] = [];
    const available = new Set(persistedIds);
    for (const n of all) {
        if (persistedIds.has(n.id)) continue;
        if (!n.content.trim()) continue;
        if (n.parent_id !== null && !available.has(n.parent_id)) continue;
        fresh.push(n);
        available.add(n.id);
    }
    if (!fresh.length) return; // nothing new to store

    const history = useChatHistoryStore();
    try {
        // Usually the chat already exists — created up front so its id shows in the
        // URL while the agent is still thinking (see ensureChatEarly). This is the
        // fallback for the rare case that early creation was skipped/failed.
        if (currentChatId.value === null && !(await ensureChatEarly(opts))) return;
        if (!currentChatId.value) return;
        await history.addNodes(currentChatId.value, fresh);
        for (const n of fresh) persistedIds.add(n.id);
    } catch {
        // best-effort: never break the live chat on a persistence hiccup
    }
}

/**
 * Create the persisted chat for a fresh start up front — before the answer — so
 * its id lands in the URL (via the `chatId` computed) while the agent is still
 * thinking, not only once it responds. No-op when signed out, when a chat already
 * exists, or when there is no prompt yet. Best-effort: a failure just leaves the
 * live conversation unsaved for now (persistTurn retries). Returns whether a chat
 * id is now set.
 */
async function ensureChatEarly(opts: SendOptions = {}): Promise<boolean> {
    if (currentChatId.value) return true;
    if (!useAuthStore().isAuthenticated) return false;
    const prompt = firstUserPrompt();
    if (!prompt) return false;
    const summary = await useChatHistoryStore().createChat(
        prompt,
        useSettingsStore().language,
        opts.model ?? null,
        opts.filters ? toSearchParams(opts.filters) : null,
        forkOrigin.value,
        opts.runId ?? null,
    );
    if (!summary) return false; // create failed — skip for now, live chat is fine
    currentChatId.value = summary.id; // the URL updates now, mid-stream
    currentChatTitle.value = summary.title;
    return true;
}

/** Persist a version switch (a single active-pointer flip). Best-effort. */
async function persistActive(parentId: string | null, childId: string) {
    const auth = useAuthStore();
    if (!auth.isAuthenticated || !currentChatId.value) return;
    try {
        await useChatHistoryStore().setActive(currentChatId.value, parentId, childId);
    } catch {
        // best-effort
    }
}

/**
 * Rehydrate a stored chat into the column, rebuilding its version tree. The live
 * agent session is gone, so `sessionId` is cleared — a follow-up starts fresh
 * research but keeps appending to the same stored thread (currentChatId).
 */
async function loadStoredConversation(chatId: string): Promise<boolean> {
    const data = await useChatHistoryStore().loadChat(chatId);
    if (!data) return false;
    controller?.abort();
    messages.value = buildFromNodes(data.nodes, data.active_child_id);
    persistedIds = new Set(data.nodes.map((n) => n.id));
    sessionId.value = null;
    liveThreadId.value = null;
    currentChatId.value = chatId;
    currentChatTitle.value = data.title;
    forkOrigin.value = data.meta?.forkOf ?? null;
    branchGeneration++; // any in-flight stream now belongs to a stale branch
    roundStartedAt.clear();
    // A stored chat keeps no journal (stage 2): the column empties with the
    // conversation it showed.
    useSwarmStore().reset();

    const workbench = useWorkbenchStore();
    workbench.openColumn("agent");
    syncAgentSources();
    syncPromptSources();
    return true;
}

// --- Branching (edit / retry / fork) --------------------------------------

/** Push a fresh streaming agent turn and return its reactive proxy. */
function pushAgentMessage(): AgentMessage {
    messages.value.push({ role: "agent", id: newId(), steps: [], status: "streaming", sources: [] });
    return messages.value[messages.value.length - 1] as AgentMessage;
}

/** Request body for a fresh research run (no session / stored-chat reuse). */
function freshBody(question: string, opts: SendOptions): Record<string, unknown> {
    return {
        question,
        model: opts.model || null,
        filters: opts.filters ? toSearchParams(opts.filters) : null,
        // Always on. It was a switch in the composer and a stored preference
        // behind it; what it bought was a faster lane for a question that
        // needs no planning, and what it cost was a chat whose thinking steps
        // — half of what makes a run readable — could be off without anything
        // on the answer saying so. The eval lab still varies it, which is
        // where comparing the two belongs.
        think: true,
        references: opts.references ?? null,
        run_id: opts.runId ?? null,
        lang: useSettingsStore().language,
        subagents: subagents.value,
        stream: true,
    };
}

/** Point the sources panel at the last agent turn of the visible path. */
function syncAgentSources() {
    const store = useSourcesStore();
    for (let i = messages.value.length - 1; i >= 0; i--) {
        const m = messages.value[i];
        if (m.role === "agent" && m.sources.length) {
            store.setAgentSources(m.sources);
            return;
        }
    }
    store.clearAgentSources();
}

/** Feed the "referenced" section: the union of every user turn's attached reports
 *  along the visible path (first occurrence wins the ordering; deduped by file in
 *  the store). Kept separate from {@link syncAgentSources} so the two sections
 *  track independently. */
function syncPromptSources() {
    const refs: DocRef[] = [];
    for (const m of messages.value) {
        if (m.role === "user" && m.references) refs.push(...m.references);
    }
    useSourcesStore().setPromptSources(
        refs.map((r) => ({ file: r.file, title: r.title ?? undefined, facts: r.facts })),
    );
}

/**
 * Re-run the conversation from the user turn at `index`, with `newText` as its
 * prompt. Everything after that turn is dropped; the version being replaced is
 * kept as a switchable branch on the turn. The re-run is a fresh research (the
 * live backend session is not reused) but stays in the SAME stored chat — the
 * new version is just another branch of it, so the URL/chat id is unchanged and
 * a reopened chat keeps the version navigation. Used for both edit (new text)
 * and retry (unchanged text).
 */
async function rerunFrom(index: number, newText: string, opts: SendOptions) {
    if (streaming.value) return;
    const target = messages.value[index];
    if (!target || target.role !== "user") return;
    const text = newText.trim();
    if (!text) return;

    // Preserve the current version (prompt + full downstream) as a branch, then
    // add the new version (a fresh user node id) and make it active. The prior
    // downstream is captured now, before the truncation below drops it.
    if (!target.branches) {
        target.branches = [
            { id: target.id, text: target.text, references: target.references,
              tail: [] },
        ];
        target.active = 0;
    }
    const active = target.active ?? 0;
    target.branches[active] = { id: target.id, text: target.text,
        references: target.references,
        tail: messages.value.slice(index + 1) };
    const newUserId = newId();
    const newRefs = opts.referenceDocs?.length ? opts.referenceDocs : undefined;
    target.branches.push({ id: newUserId, text, references: newRefs, tail: [] });
    target.active = target.branches.length - 1;

    // Truncate to this turn and swap in the new prompt + node id. The chat id is
    // kept: an edit is a new branch of the same chat, not a new chat. The backend
    // session is dropped though (fresh research), so a follow-up resumes from the
    // stored active path.
    target.id = newUserId;
    target.text = text;
    target.references = newRefs;
    messages.value.splice(index + 1);
    sessionId.value = null;
    syncPromptSources();
    roundStartedAt.clear();

    const agent = pushAgentMessage();
    await stream(freshBody(text, opts), agent, false);
    await persistTurn(opts);
}

/** Switch the user turn at `index` to a different stored version, restoring that
 *  version's whole downstream conversation. Stays in the same stored chat (the
 *  versions are branches of it); the new active path is persisted so a reload
 *  reopens on the chosen version. Allowed mid-stream: the running turn keeps
 *  generating into its (now background) branch while the user reads another. */
function switchVersion(index: number, version: number) {
    const target = messages.value[index];
    if (!target || target.role !== "user" || !target.branches) return;
    const active = target.active ?? 0;
    if (version === active || version < 0 || version >= target.branches.length) return;

    // Save the currently shown downstream back into the active branch (this
    // captures a still-streaming turn into its branch), then restore the chosen
    // one — its id/text/downstream — in its place.
    target.branches[active] = { id: target.id, text: target.text,
        references: target.references,
        tail: messages.value.slice(index + 1) };
    const chosen = target.branches[version];
    target.id = chosen.id;
    target.text = chosen.text;
    target.references = chosen.references;
    target.active = version;
    messages.value.splice(index + 1, messages.value.length, ...chosen.tail);

    // The live backend session (if any) is for the branch we just left; drop the
    // association and mark the generation change so an in-flight stream abandons
    // its session too. A follow-up resumes from the stored active path.
    sessionId.value = null;
    branchGeneration++;
    roundStartedAt.clear();
    syncAgentSources();
    syncPromptSources();
    // Persist the pointer flip: the branch point's parent is the node before this
    // turn on the active path (null when this is the first turn / a root version).
    const parentId = index > 0 ? messages.value[index - 1].id : null;
    void persistActive(parentId, chosen.id);
}

/** Fork the conversation at the agent turn `index`: drop everything after it and
 *  continue from here as a NEW, separate stored chat (unlike edit/retry, which
 *  branch within the same chat). Unlike before, the fork becomes its own stored
 *  chat right away — its id lands in the URL and the kept prefix is re-posted under
 *  it — instead of detaching to the home page until the next turn. The new chat
 *  records its origin (id + title) so the timeline shows a clickable "fork of …"
 *  divider. Signed out (no persistence), it degrades to a plain in-memory detach. */
async function newChatFrom(index: number) {
    if (streaming.value) return;
    const target = messages.value[index];
    if (!target || target.role !== "agent") return;

    // `at` = the branch-point turn's node id (kept as the last inherited message),
    // so the divider is drawn after it, not above the whole conversation.
    const from: ForkOrigin | null = currentChatId.value
        ? { id: currentChatId.value, title: currentChatTitle.value, at: target.id }
        : null;

    // Signed out, or nothing to fork from: keep the plain in-memory detach — drop
    // the turns after here and continue as a fresh (unsaved) chat, back on `/`.
    if (!useAuthStore().isAuthenticated || !from) {
        messages.value.splice(index + 1);
        sessionId.value = null;
        currentChatId.value = null;
        currentChatTitle.value = "";
        forkOrigin.value = from;
        persistedIds = new Set();
        branchGeneration++;
        roundStartedAt.clear();
        syncAgentSources();
        syncPromptSources();
        return;
    }

    // Create the fork as its own chat FIRST (before truncating / detaching), so the
    // origin stays intact and addressable while its title is generated — no flash
    // to `/`, and a follow-up sent during creation still lands on the origin. The
    // new chat records its origin so its timeline shows a "fork of …" divider. The
    // first prompt (title basis) is messages[0], which the truncation never drops.
    const history = useChatHistoryStore();
    const summary = await history.createChat(
        firstUserPrompt(),
        useSettingsStore().language,
        null,
        null,
        from,
    );
    if (!summary) return; // create failed: leave the origin chat untouched

    // Switch over atomically: drop the tail, adopt the new chat id (→ URL updates),
    // record the origin, and re-post the kept prefix under the new id (node ids are
    // reused per chat id).
    messages.value.splice(index + 1);
    sessionId.value = null;
    branchGeneration++;
    roundStartedAt.clear();
    currentChatId.value = summary.id;
    currentChatTitle.value = summary.title;
    forkOrigin.value = from;
    const nodes: OutgoingNode[] = [];
    collectNodes(messages.value, null, nodes);
    const fresh = nodes.filter((n) => n.content.trim());
    persistedIds = new Set(fresh.map((n) => n.id));
    try {
        await history.addNodes(summary.id, fresh);
    } catch {
        // best-effort: the live fork is intact even if the first save slips; the
        // next turn's persistTurn re-sends the not-yet-stored prefix nodes.
        persistedIds = new Set();
    }
    syncAgentSources();
    syncPromptSources();
}

/** Empty the column: no messages, no session, no sources. Shared by "new chat"
 *  and by a fork that has nothing to keep. */
function resetConversation() {
    controller?.abort();
    finalizeRequested = false;
    finalizing.value = false;
    messages.value = [];
    sessionId.value = null;
    liveThreadId.value = null;
    currentChatId.value = null;
    currentChatTitle.value = "";
    forkOrigin.value = null;
    persistedIds = new Set();
    branchGeneration++;
    roundStartedAt.clear();
    useSourcesStore().clearAgentSources();
    // The swarm column shows a swarm of this conversation, and it is gone.
    useSwarmStore().reset();
}

// --- Public API -----------------------------------------------------------

/** What a view reads of the conversation: its messages and the states
 *  derived from them, fresh computeds per caller over the singleton. */
function useConversationState() {
    /** The last turn is a clarifying question waiting for the user's answer. */
    const awaitingAnswer = computed(() => {
        const last = messages.value[messages.value.length - 1];
        return last?.role === "agent" && last.status === "question";
    });

    const hasMessages = computed(() => messages.value.length > 0);

    /** Whether "answer now" is available: a turn is streaming and its thread id is
     *  known (the stream's `session` event arrived), so a finalize resume can steer
     *  this thread. Available already during the first thinking round — the user
     *  can cut it short and force an answer from whatever is gathered so far (even
     *  nothing yet); the finalize round then answers straight, without more tools
     *  or reasoning. `liveThreadId` is only set once the agent node is running (it
     *  follows the `session` event, which precedes the first checkpoint commit), so
     *  there is always a checkpoint to resume from. */
    const canFinalize = computed(() => {
        if (finalizing.value || !streaming.value || !liveThreadId.value) return false;
        const last = messages.value[messages.value.length - 1];
        return last?.role === "agent" && last.status === "streaming";
    });

    /** Whether the running turn can be steered — the same condition as "answer
     *  now": a live turn whose thread id is known, so there is a checkpoint to
     *  resume from. */
    const canSteer = computed(() => canFinalize.value && !steering.value);

    /** The persisted chat this conversation is saved under, or null for a fresh /
     *  unsaved one. Drives the `/chat/:id` URL (routing syncs both ways). */
    const chatId = computed(() => currentChatId.value);

    /** When this conversation is a fork, the origin chat (id + title) for the
     *  timeline's clickable "fork of …" divider; null otherwise. */
    const forkOf = computed(() => forkOrigin.value);

    /** What this conversation is called — the title the backend generates from
     *  the first question, empty for a fresh or unsaved one. The column header
     *  names the conversation with it: "Agent" says which column this is, which
     *  the icon beside it already said. */
    const chatTitle = computed(() => currentChatTitle.value);

    /** The thread of the live turn (the stream's `session` event) — the id
     *  "answer now" and a course correction resume. */
    const threadId = computed(() => liveThreadId.value);

    return {
        messages,
        streaming,
        threadId,
        contextFill,
        awaitingAnswer,
        hasMessages,
        canFinalize,
        /** "Answer now" was pressed and the forced answer is on its way —
         *  read by the outlook (2026-09-27). */
        finalizing: computed(() => finalizing.value),
        canSteer,
        steering,
        chatId,
        chatTitle,
        forkOf,
        /** Research with subagents: the composer's switch, sent with every
         *  turn (`subagents`). */
        subagents: computed(() => subagents.value),
    };
}

export function useAgent() {
    const state = useConversationState();
    /**
     * Submit the composer: start a run, resume a clarifying question or continue
     * the conversation, depending on whether a session already exists. An empty
     * prompt only starts a run when resuming (the backend rejects an empty
     * `question`); the composer guards the start case.
     */
    /** Instant keyword hits, before the agent's first round — the fast rung
     *  of the ladder, visible the moment the index answers. The agent's own
     *  hybrid (semantic) search follows in the stream right below, which is
     *  what makes the STAGING visible instead of a silent wait. Fire-and-
     *  forget: a failure removes the row and never touches the run. */
    function quickSearch(msg: AgentMessage, query: string, filters?: FilterState) {
        msg.steps.push({
            key: `quick-${newId()}`,
            kind: "tool",
            active: true,
            tool: "quick_search",
            args: query.length > 80 ? `${query.slice(0, 80)}…` : query,
        });
        // Written through the REACTIVE copy, read back out of the array. The
        // literal pushed above is the raw object behind it, and a write to
        // that repaints nothing: the row kept spinning over its hits whenever
        // the stream's first event arrived before the index answered.
        const step = msg.steps[msg.steps.length - 1] as ToolStep;
        void (async () => {
            try {
                // The composer's filters apply here too: an instant hit outside
                // the filtered corpus would be one the real research never sees.
                const params = new URLSearchParams(
                    filters ? toSearchParams(filters) : undefined,
                );
                params.set("q", query);
                params.set("limit", "6");
                const res = await fetch(`/api/search?${params}`, {
                    credentials: "same-origin",
                });
                if (!res.ok) throw new Error(String(res.status));
                const data = await res.json();
                const hits: Array<Record<string, unknown>> = data.hits ?? [];
                step.results = hits.map((h) => {
                    const snippet = h.snippet as string | undefined;
                    const terms = collectSnippetTerms([snippet]);
                    return {
                        file: h.filename as string,
                        item_type: h.item_type as string,
                        item_id: h.item_id as number,
                        file_id: h.file_id as number,
                        file_version: h.file_version as number,
                        locator: h.locator as Record<string, unknown>,
                        // A filename-only pseudo-snippet is not a page-text find;
                        // the row shows the file and its place, nothing invented.
                        snippet: isFilenameOnlySnippet(snippet) ? undefined : snippet,
                        // The marked terms, so opening a hit highlights them in
                        // the viewer — same as a hit from the agent's own search.
                        matches: terms.length ? terms : undefined,
                    };
                }) as ToolResult[];
                step.count = hits.length;
            } catch {
                const at = msg.steps.indexOf(step);
                if (at >= 0) msg.steps.splice(at, 1);
            } finally {
                step.active = false;
            }
        })();
    }

    async function send(text: string, opts: SendOptions = {}) {
        if (streaming.value) return;
        const trimmed = text.trim();
        // Three modes: live continuation (a backend session is open), resume of a
        // loaded-from-history chat (no live session, but a persisted chat id — the
        // backend rebuilds the session from stored context), or a fresh start.
        const resuming = sessionId.value !== null;
        const resumingStored = !resuming && currentChatId.value !== null;
        if (!resuming && !trimmed) return;

        if (trimmed)
            messages.value.push({
                role: "user",
                id: newId(),
                text: trimmed,
                references: opts.referenceDocs?.length ? opts.referenceDocs : undefined,
            });
        messages.value.push({ role: "agent", id: newId(), steps: [], status: "streaming", sources: [] });
        // Mutate the reactive proxy stored in the array, not the raw object, so
        // the streamed step/answer updates are tracked and the UI follows live.
        const agent = messages.value[messages.value.length - 1] as AgentMessage;
        // Surface the just-attached reports in the "referenced" section right away.
        syncPromptSources();
        // The fast rung: keyword hits appear while the model is still loading.
        if (trimmed) quickSearch(agent, trimmed, opts.filters);
        roundStartedAt.clear();

        // The language is fixed when a research starts; the backend session
        // keeps it, so continuations do not resend it. A resumed chat carries its
        // language/model/filters in the stored meta (server-side).
        // References apply to any turn (start, live continuation, resumed chat) —
        // the backend folds them into the turn's task as priority sources.
        const references = opts.references ?? null;
        let body: Record<string, unknown>;
        if (resuming) {
            body = {
                session_id: sessionId.value,
                answer: trimmed,
                references,
                subagents: subagents.value,
                stream: true,
            };
        } else if (resumingStored) {
            body = {
                resume_chat_id: currentChatId.value,
                answer: trimmed,
                references,
                model: opts.model || null,
                think: true,
                run_id: opts.runId ?? null,
                subagents: subagents.value,
                stream: true,
            };
        } else {
            body = freshBody(trimmed, opts);
        }

        // Fresh start: create the persisted chat up front so its id shows in the
        // URL while the agent is thinking. Runs concurrently with the stream and is
        // awaited before the nodes are persisted.
        const early =
            !resuming && !resumingStored ? ensureChatEarly(opts) : Promise.resolve(false);
        await stream(body, agent, resuming || resumingStored);
        await early;
        await persistTurn(opts);
    }

    /** Abort the in-flight request (the composer's abort button). */
    function abort() {
        controller?.abort();
    }

    /** "Answer now": interrupt the running research and force the agent to answer
     *  from whatever it has gathered so far. Aborts the live stream, which hands
     *  over to a finalize resume on the same thread (see {@link stream}). Sets the
     *  reactive `finalizing` flag so the action hides itself immediately on click. */
    function finalizeNow() {
        if (!state.canFinalize.value) return;
        finalizeRequested = true;
        finalizing.value = true;
        // A swarm running under this turn ends with it: the backend has every
        // worker finish its step and answers from what they have.
        controller?.abort();
    }

    /** Say something INTO the running research. The live stream is aborted to
     *  deliver it and the same thread resumes with the text as an interjection:
     *  the agent keeps its evidence and its round count and works on in the new
     *  direction. Returns false when there is no live turn to steer — the caller
     *  then sends it as an ordinary follow-up question instead. */
    function steerNow(text: string): boolean {
        const said = text.trim();
        if (!said || !state.canSteer.value) return false;
        steerRequest = said;
        steering.value = true;
        // Put it in the step tree straight away. What the user said is part of
        // the derivation — and without a mark on screen an interjection into a
        // long run looks like it was swallowed.
        const last = messages.value[messages.value.length - 1];
        if (last?.role === "agent") {
            last.steps.push({
                key: stepKey("steer", undefined), kind: "tool", active: false,
                tool: "steer", args: said.slice(0, 160), rawArgs: { note: said },
            });
        }
        controller?.abort();
        return true;
    }

    /** Start a fresh conversation (header "new chat"); drops the session + sources. */
    function newChat() {
        resetConversation();
    }

    /** Edit the user turn at `index` and re-run from there (drops later turns,
     *  keeps the replaced version as a switchable branch). */
    async function editMessage(index: number, text: string, opts: SendOptions = {}) {
        await rerunFrom(index, text, opts);
    }

    /** Retry the turn owning `index`: re-run the nearest user turn at or before
     *  it with its unchanged prompt. Works from a user message or its answer. */
    async function retryTurn(index: number, opts: SendOptions = {}) {
        let i = messages.value[index]?.role === "user" ? index : index - 1;
        while (i >= 0 && messages.value[i]?.role !== "user") i--;
        if (i < 0) return;
        await rerunFrom(i, (messages.value[i] as UserMessage).text, opts);
    }

    /** Open a stored chat from the history dialog (signed-in feature). */
    async function loadChat(chatId: string): Promise<boolean> {
        return loadStoredConversation(chatId);
    }

    /** After an expired session: re-run the original question from scratch. */
    async function restart() {
        const first = messages.value.find((m): m is UserMessage => m.role === "user");
        const question = first?.text ?? "";
        newChat();
        if (question) await send(question);
    }

    /** A citation was clicked: open the PDF at the page and reveal the source.
     *  `claim` is the sentence of the answer the number stands behind; with it
     *  the cited item's sentences that carry the claim are looked up and
     *  painted instead of the search words (lib/evidence, 2026-09-26). */
    function openCitation(no: number, claim?: string) {
        // A streaming answer shows its numbers as pills before its own
        // `sources` exist; they count in the live registry, and there an
        // earlier turn's same number must not win.
        const live = streaming.value
            ? useSourcesStore().agentSources.find((q) => q.no === no)
            : undefined;
        const source = live ?? currentAgentWithSource(no)?.sources.find((q) => q.no === no)
            ?? useSourcesStore().agentSources.find((q) => q.no === no);
        if (!source) return;
        // Where the citation POINTS and what it paints is the viewer store's
        // decision — the one door the sources list, the gallery, the tool
        // step, the comparison and the swarm go through too. The claim is the
        // sentence the click came from; a click that names the source from
        // elsewhere (the list, the gallery) gets the sentence around the
        // answer's own number, so both paint the same place.
        useViewerStore().openCited(source, claim || claimCiting(no));
        useSourcesStore().revealSource(no);
    }

    return {
        ...state,
        send,
        setSubagents,
        abort,
        finalizeNow,
        steerNow,
        newChat,
        loadChat,
        restart,
        openCitation,
        editMessage,
        retryTurn,
        switchVersion,
        newChatFrom,
    };
}

/** The agent turn that owns a given citation number (search from the newest). */
function currentAgentWithSource(no: number): AgentMessage | null {
    for (let i = messages.value.length - 1; i >= 0; i--) {
        const m = messages.value[i];
        if (m.role === "agent" && m.sources.some((q) => q.no === no)) return m;
    }
    return null;
}

/**
 * The sentence the newest answer citing source `no` rests on — for a click
 * that names the source without coming from a number in the answer. Newest
 * first: while an answer streams, its partial text is where the number stands
 * now; an older turn citing the same number (numbers run on through a thread)
 * is the fallback, not the first choice.
 */
function claimCiting(no: number): string {
    for (let i = messages.value.length - 1; i >= 0; i--) {
        const m = messages.value[i];
        if (m.role !== "agent" || !m.answer) continue;
        const claim = claimFor(m.answer, no);
        if (claim) return claim;
    }
    return "";
}
