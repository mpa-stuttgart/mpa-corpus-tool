import { computed, ref } from "vue";
import {
    applyPhase,
    applyResult,
    openAgentStream,
    readEvents,
    settleLive,
    stepKey,
    streamBroken,
    streamEnded,
    type AgentEvent,
    type RoundTimer,
} from "@/lib/agentStream";
import type { FilterState } from "@/lib/filters";
import { toSearchParams } from "@/lib/filters";
import { useSettingsStore } from "@/stores/settings";
import {
    newId,
    type AgentMessage,
    type ChatMessage,
    type UserMessage,
} from "@/composables/useAgent";

/**
 * A self-contained agent chat, created per call (a *factory*, not a singleton).
 *
 * This backs the admin comparison view, which runs several chats at once — one
 * per model/config — side by side, each continuable on its own. The production
 * chat ({@link useAgent}) is a module-scope singleton wired into the global
 * sources / viewer / workbench stores and its own history persistence; that
 * shape cannot exist twice. So this panel deliberately keeps its own instance
 * state and NO global side effects: no sources/viewer hand-off, no edit/retry
 * branching, and no store imports of its own. The stream reading itself is
 * shared (`lib/agentStream`), so a panel shows the same run a live chat would —
 * subagents, clickable tool results, the pause states included.
 *
 * Persistence is HANDED IN, not reached for: the comparison store passes
 * {@link PanelHooks} and hears when a turn settled or the panel was dropped,
 * and writes the column itself. A panel restored from the history comes back
 * through `restore()` with the ids its column is continued under — the first
 * follow-up then rebuilds a fresh thread from the stored transcript (the same
 * resume path a reopened chat uses), and from its result on the panel is live
 * again.
 *
 * The full live controls exist per panel too: "answer now" (finalize) and the
 * interjection (steer).
 */

export interface PanelSendOptions {
    filters?: FilterState;
    model?: string | null;
    think?: boolean;
    /** Files the user referenced with `#` — folded into the turn as priority sources. */
    references?: string[];
    /**
     * Data state this panel retrieves against (pipeline_runs.id): one completed
     * run, with the figures, vectors and retrieval mode it pinned when it
     * closed. null = the adopted one. This is the second comparison axis beside
     * the answering model — and the axis that lets two runs of the SAME pipeline
     * be held against each other.
     */
    runId?: number | null;
    /**
     * That data state read AS IF its holdings had been analysed for only these
     * aspects (the backend's `as_if`) — a comparison column limited to some
     * analysis levels. null = as computed. Sent with the turns that start a
     * thread; a continuation keeps the reading its thread was opened with.
     */
    aspects?: string[] | null;
}

/** The stored column a restored panel is continued under — both ids, since a
 *  column id is unique only within its comparison. */
export interface StoredColumnRef {
    comparisonId: string;
    columnId: string;
}

/**
 * What the owner of a panel wants to hear about. Both are optional: a panel
 * without hooks behaves exactly as before (pure in-memory).
 */
export interface PanelHooks {
    /** A turn has settled (answer, error or abort — the stream loop is done),
     *  so its nodes can be written. */
    onTurn?: () => void;
    /** The panel dropped its conversation: the header's reset, or the forced
     *  reset when its model or data state changes. A stored column is cleared
     *  with it — the alternative would be a transcript claiming answers from two
     *  different setups. Not fired for a silent reset (a fresh shared start,
     *  which opens a new comparison anyway). */
    onReset?: () => void;
}

export type AgentPanel = ReturnType<typeof createAgentPanel>;

/** The reading a turn asks of its data state, as the request carries it. */
function asIf(opts: PanelSendOptions): { aspects: string[] } | undefined {
    return opts.aspects ? { aspects: [...opts.aspects] } : undefined;
}

// SSE event shapes, frame parsing and the phase/result reducers live in
// lib/agentStream.ts — ONE reading of the stream, shared with the singleton
// chat. What was a hand-copied subset here silently lost the subagent rows,
// the clickable tool results and the pause states.

export function createAgentPanel(hooks: PanelHooks = {}) {
    // --- Instance state (fresh per panel) ---------------------------------
    const messages = ref<ChatMessage[]>([]);
    const streaming = ref(false);
    const sessionId = ref<string | null>(null);
    // Set when the panel was restored from the history and has no live thread
    // yet: the next turn resumes from the stored transcript instead of starting
    // a fresh research (and clears once the new thread is live).
    const stored = ref<StoredColumnRef | null>(null);
    // The thread id of the CURRENTLY streaming turn (the stream's first
    // `session` event) — what finalize/steer resume against mid-run.
    const liveThreadId = ref<string | null>(null);
    let controller: AbortController | null = null;
    let finalizeRequested = false;
    const finalizing = ref(false);
    let steerRequest: string | null = null;
    const steering = ref(false);
    const roundStartedAt: RoundTimer = new Map();

    /** One event of the turn's stream onto `msg`. */
    function onStreamEvent(msg: AgentMessage, ev: AgentEvent) {
        if (ev.type === "session") liveThreadId.value = ev.session_id;
        else if (ev.type === "phase") applyPhase(msg, ev, roundStartedAt);
        else if (ev.type === "result") {
            applyResult(msg, ev, {
                onSession: (sid) => {
                    sessionId.value = sid;
                    // The rebuilt thread is live now; the stored
                    // transcript has done its job.
                    stored.value = null;
                },
            });
        } else if (ev.type === "error") {
            msg.status = "error";
            msg.error = ev.detail;
        }
    }

    async function runStream(body: Record<string, unknown>, msg: AgentMessage,
                             resuming: boolean) {
        controller = new AbortController();
        try {
            const events = await openAgentStream(body, msg, resuming, controller.signal);
            if (!events) return;
            await readEvents(events, (ev) => onStreamEvent(msg, ev));
            streamEnded(msg);
        } catch (err) {
            // A deliberate abort for "answer now" or a course correction keeps
            // the turn alive (the resume loop takes over); a user abort settles
            // it as aborted.
            streamBroken(msg, err, finalizeRequested || !!steerRequest);
        } finally {
            controller = null;
            // Any tool/model step still marked active never got its `done`,
            // and a swarm that never reported back is interrupted — unless
            // the abort handed over to a finalize or steer resume, which
            // reports how the swarm ended.
            settleLive(msg, finalizeRequested || !!steerRequest);
        }
    }

    /** Drive one turn, then hand over to finalize/steer resumes for as long as
     *  the user keeps interrupting — the same loop as the singleton chat. */
    async function stream(body: Record<string, unknown>, msg: AgentMessage,
                          resuming: boolean) {
        streaming.value = true;
        // How long the turn takes, as watched from here: every stretch this
        // message streams adds to it, the pauses between them do not. The comparison shows and keeps it.
        const began = performance.now();
        msg.streamingSince = Date.now();
        try {
            await runStream(body, msg, resuming);
            while ((finalizeRequested || steerRequest) && liveThreadId.value) {
                const steer = steerRequest;
                finalizeRequested = false;
                steerRequest = null;
                steering.value = false;
                msg.status = "streaming";
                // Drop any half-streamed answer from the interrupted round so
                // what comes back is rebuilt clean, not appended to a fragment.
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
            msg.elapsedMs = Math.round((msg.elapsedMs ?? 0) + performance.now() - began);
            msg.streamingSince = undefined;
            // Nothing stays "stopping" after the last resume.
            settleLive(msg);
        }
    }

    // --- Public actions ---------------------------------------------------

    const awaitingAnswer = computed(() => {
        const last = messages.value[messages.value.length - 1];
        return last?.role === "agent" && last.status === "question";
    });
    const hasMessages = computed(() => messages.value.length > 0);

    /**
     * Submit a turn: a fresh research start, or a continuation of the live
     * session (a follow-up question or an answer to a clarifying question).
     * Empty text only continues an open clarifying question.
     */
    async function send(text: string, opts: PanelSendOptions = {}) {
        if (streaming.value) return;
        const trimmed = text.trim();
        const resuming = sessionId.value !== null;
        // A column reopened from the history has a transcript but no thread: the
        // backend rebuilds one from the stored turns, then applies this text.
        const resumingStored = !resuming && stored.value !== null;
        if (!resuming && !trimmed) return;

        if (trimmed) messages.value.push({ role: "user", id: newId(), text: trimmed } as UserMessage);
        messages.value.push({ role: "agent", id: newId(), steps: [], status: "streaming", sources: [] });
        const agent = messages.value[messages.value.length - 1] as AgentMessage;
        roundStartedAt.clear();

        let body: Record<string, unknown>;
        if (resuming) {
            body = { session_id: sessionId.value, answer: trimmed,
                     stream: true };
        } else if (resumingStored) {
            body = {
                resume_comparison_id: stored.value!.comparisonId,
                resume_column_id: stored.value!.columnId,
                answer: trimmed,
                model: opts.model || null,
                think: opts.think ?? true,
                run_id: opts.runId ?? null,
                as_if: asIf(opts),
                references: opts.references?.length ? opts.references : undefined,
                stream: true,
            };
        } else {
            body = {
                question: trimmed,
                model: opts.model || null,
                filters: opts.filters ? toSearchParams(opts.filters) : null,
                think: opts.think ?? true,
                run_id: opts.runId ?? null,
                as_if: asIf(opts),
                // What the thread spends counts as the comparison's, not as
                // research (the group's usage view).
                comparison: true,
                lang: useSettingsStore().language,
                references: opts.references?.length ? opts.references : undefined,
                stream: true,
            };
        }
        await stream(body, agent, resuming || resumingStored);
        hooks.onTurn?.();
    }

    /** Whether "answer now" can steer this panel's run (same condition as the
     *  singleton: a streaming turn whose thread id is known). */
    const canFinalize = computed(() => {
        if (finalizing.value || !streaming.value || !liveThreadId.value) return false;
        const last = messages.value[messages.value.length - 1];
        return last?.role === "agent" && last.status === "streaming";
    });

    /** "Answer now": interrupt the running research and force the answer from
     *  what the thread already gathered. */
    function finalizeNow() {
        if (!canFinalize.value) return;
        finalizeRequested = true;
        finalizing.value = true;
        // A running swarm ends with the turn (see useAgent.finalizeNow).
        controller?.abort();
    }

    const canSteer = computed(() => canFinalize.value && !steering.value);

    /** Say something INTO the running research — the turn keeps its evidence
     *  and its round count and works on in the new direction. Returns false
     *  when there is no live turn to steer (the caller sends a follow-up). */
    function steerNow(text: string): boolean {
        const said = text.trim();
        if (!said || !canSteer.value) return false;
        steerRequest = said;
        steering.value = true;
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

    /** Abort the in-flight request. */
    function abort() {
        controller?.abort();
    }

    /** Drop the whole conversation and detach the session (fresh panel).
     *  `silent` skips the reset hook — used when the owner is about to start a
     *  new comparison anyway and would only clear a column it is replacing. */
    function reset(opts: { silent?: boolean } = {}) {
        abort();
        messages.value = [];
        sessionId.value = null;
        liveThreadId.value = null;
        stored.value = null;
        roundStartedAt.clear();
        if (!opts.silent) hooks.onReset?.();
    }

    /**
     * Put a stored column back into the panel: its settled turns, and the ids the
     * first follow-up resumes under. No live thread — the transcript is the state,
     * and the backend rebuilds a thread from it when the panel is continued.
     */
    function restore(msgs: ChatMessage[], ref: StoredColumnRef | null) {
        abort();
        messages.value = msgs;
        sessionId.value = null;
        liveThreadId.value = null;
        stored.value = ref;
        roundStartedAt.clear();
    }

    return {
        messages,
        streaming,
        sessionId,
        stored,
        liveThreadId,
        finalizing,
        steering,
        awaitingAnswer,
        hasMessages,
        canFinalize,
        canSteer,
        send,
        finalizeNow,
        steerNow,
        abort,
        reset,
        restore,
    };
}
