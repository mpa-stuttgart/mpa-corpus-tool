import { defineStore } from "pinia";
import { ref } from "vue";
import type {
    SubagentEntry, SwarmFind, SwarmInfo, SwarmNote, ToolResult, Verdict,
} from "@/composables/useAgent";
import type { DocRef } from "@/lib/references";
import type { Source } from "./sources";
import { useAuthStore } from "./auth";

/**
 * Agent chat history — a signed-in-only feature (backed by `/api/chats/*`). The
 * agent composable persists a research thread as it runs (create on the first
 * turn, append per turn); this store owns the list/search side and the load of a
 * stored thread. Only the user prompts and the agent's answer text are kept —
 * not the reasoning or the live step tree.
 *
 * The session lives in the same HttpOnly cookie as the rest of auth, so every
 * request goes out with `credentials: "include"` and no token handling in JS.
 */

/** A compact, serialized step of the display timeline (thinking + tool rows with
 *  durations) — enough to redraw the actions/thinking of a reopened chat. */
export type StoredStep =
    // `said`: the model's words beside the round's tool call (2026-11-06).
    | { kind: "thinking"; text?: string; seconds?: number; said?: string }
    // `results`: the rows the tool returned, clickable again once reopened
    // (2026-09-28); a swarm's finds for a `delegate`. Absent in a chat
    // stored before — the step then says its rows were not kept.
    // `raw_args`: the structured arguments, so a reopened step reads as it
    // did live ("Zugversuch 6892-1", a filter by its declared name), not as
    // the truncated `k=v` line.
    // `swarm`: a `delegate` step that ran as a swarm keeps its workers
    // (2026-10-15) — each with its steps in this same shape, its finds and
    // its answer — so a reopened chat shows the swarm as it ran.
    // `brought`: a worker's call — how many finds were new, the step it
    // repeats, what it read where it brought no hits (2026-10-15).
    | { kind: "tool"; tool: string; args?: string; count?: number; seconds?: number;
        results?: ToolResult[]; raw_args?: Record<string, unknown>; swarm?: StoredSwarm;
        brought?: { fresh?: number; repeat_of?: number; text?: string } }
    | { kind: "model"; model?: string; seconds?: number }
    // The transcript condensed before a round (2026-09-26): the Stand that
    // replaced the older rounds, with its text, or the results stubbed.
    | { kind: "compact"; mode: "stand" | "stub"; count?: number; through_round?: number;
        model?: string; ms?: number; before_tokens?: number; after_tokens?: number;
        text?: string }
    // An answer checked against its pages (2026-10-13): every claim's
    // verdict, so a reopened answer keeps the marks on its citations.
    | { kind: "verify"; claims?: number; model?: string; verdicts?: Verdict[];
        supported?: number; partial?: number; unsupported?: number; unchecked?: number;
        repair?: boolean; edits?: { before: string; after: string }[] }
    // A worker's log: where it took stock, or why it stopped searching
    // (2026-11-29). A chat stored before keeps rows of kind `ask` (the
    // questions a worker put to the person until then): they are left out.
    | { kind: "stand"; what: "stand" | "stalled" | "ceiling"; step?: number;
        text?: string; sources?: number; dry?: number }
    // The lead's ledger after a round (2026-10-13).
    | { kind: "ledger"; round?: number; progress?: boolean | null; loop?: boolean | null;
        missing?: string; next?: string; new_sources?: number; calls?: number;
        model?: string; dry?: number; stalled?: boolean; forced?: boolean };

/** A swarm as a stored chat keeps it (2026-10-15): its head and its workers. */
export interface StoredSwarm {
    round?: number;
    status?: SwarmInfo["status"];
    workers?: number;
    worker_model?: string;
    sources?: number;
    numbers?: Record<string, number>;
    notes?: SwarmNote[];
    rows: StoredWorker[];
}

/** One worker of a stored swarm: its task, how it ended, what it did (its
 *  steps, stored as the chat's are), what it found and what it answered. */
export interface StoredWorker {
    index: number;
    task: string;
    status: SubagentEntry["status"];
    steps?: number;
    sources?: number;
    error?: string;
    exhausted?: boolean;
    log?: StoredStep[];
    finds?: SwarmFind[];
    answer?: string;
    cites?: SwarmFind[];
    answer_clipped?: boolean;
}

/** A chat summary for the history list. */
export interface ChatSummary {
    id: string;
    title: string;
    created_at: string;
    updated_at: string;
    /** First user prompt, truncated — a subtitle for the list row. */
    preview: string | null;
}

/** Where a forked chat came from — the origin chat's id and title, so the
 *  timeline can show a clickable "fork of …" divider. `at` is the node id of the
 *  branch-point message (the last turn inherited from the origin); the divider is
 *  drawn right after it, marking where the inherited context ends and this fork's
 *  own continuation begins. */
export interface ForkOrigin {
    id: string;
    title: string;
    at?: string;
}

/** The chat's stored frame (resume) plus, for a fork, its origin. */
export interface ChatMeta {
    lang?: string | null;
    model?: string | null;
    filters?: Record<string, string> | null;
    forkOf?: ForkOrigin | null;
}

/** One tool call of a turn — a replay spec (name + structured args), not the
 *  result. The backend re-derives the result on resume. */
export interface ToolCallSpec {
    tool: string;
    args: Record<string, unknown>;
}

/**
 * A message node to append to a chat's tree. `id` is the client-generated node
 * id, `parent_id` the node it follows (null = a root). Sources/tools/steps only
 * for agent turns. Inserting a node makes it its parent's active child.
 */
export interface OutgoingNode {
    id: string;
    parent_id: string | null;
    role: "user" | "agent";
    content: string;
    sources?: Source[];
    tools?: ToolCallSpec[];
    steps?: StoredStep[];
    /** User turns: the reports attached to the prompt (`#` mentions). */
    references?: DocRef[];
}

/**
 * One node of a chat's tree as `/api/chats/{id}` returns it. The full node set
 * (all edit/retry versions, with parent + active-child pointers) lets the
 * frontend rebuild the version navigation. This store owns the wire shape;
 * {@link useAgent} owns the mapping to/from the live `ChatMessage` model.
 */
export interface StoredNode {
    id: string;
    parent_id: string | null;
    active_child_id: string | null;
    role: "user" | "agent";
    content: string;
    sources: Source[] | null;
    tools: ToolCallSpec[] | null;
    steps: StoredStep[] | null;
    /** User turns: the reports attached to the prompt (`#` mentions), or null. */
    references: DocRef[] | null;
}

async function apiJson<T>(path: string, init?: RequestInit): Promise<T | null> {
    try {
        const res = await fetch(path, { credentials: "include", ...init });
        if (!res.ok) return null;
        return (await res.json()) as T;
    } catch {
        return null;
    }
}

export const useChatHistoryStore = defineStore("chatHistory", () => {
    const chats = ref<ChatSummary[]>([]);
    const loading = ref(false);
    const query = ref("");

    /** Load the list, optionally filtered by the current `query`. */
    async function refresh(): Promise<void> {
        loading.value = true;
        try {
            const q = query.value.trim();
            const path = q ? `/api/chats?q=${encodeURIComponent(q)}` : "/api/chats";
            const data = await apiJson<{ chats: ChatSummary[] }>(path);
            chats.value = data?.chats ?? [];
        } finally {
            loading.value = false;
        }
    }

    /** Open a chat for the current research and return its id (null on failure —
     *  the caller then just skips persistence, the live chat is unaffected).
     *  model/filters/runId are stored as the chat's meta so a later resume keeps
     *  the same frame — including the data state the research ran on, or
     *  continuing it would quietly answer out of a different corpus (filters
     *  already in search-param shape). */
    async function createChat(
        prompt: string,
        lang: string,
        model?: string | null,
        filters?: Record<string, string> | null,
        forkOf?: ForkOrigin | null,
        runId?: number | null,
    ): Promise<ChatSummary | null> {
        const data = await apiJson<{ chat: ChatSummary }>("/api/chats", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                prompt,
                lang,
                model: model || null,
                filters: filters || null,
                fork_of: forkOf || null,
                run_id: runId ?? null,
            }),
        });
        return data?.chat ?? null;
    }

    /** Append a turn's new message nodes to a chat (incremental). Best-effort
     *  (never throws). */
    async function addNodes(chatId: string, nodes: OutgoingNode[]): Promise<void> {
        if (!nodes.length) return;
        await apiJson(`/api/chats/${chatId}/nodes`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ nodes }),
        });
    }

    /** Switch which child of a branch point is on the active path (the version
     *  switcher). `parentId` null switches the active root. Best-effort. */
    async function setActive(
        chatId: string,
        parentId: string | null,
        childId: string | null,
    ): Promise<void> {
        await apiJson(`/api/chats/${chatId}/active`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ parent_id: parentId, child_id: childId }),
        });
    }

    /** Load a stored chat: its full node set + the active root pointer + meta
     *  (frame + fork origin). */
    /**
     * A chat reads in the group it began in (2026-10-15). Opened from another
     * group — a link, a bookmark — the page moves to that group
     * (`lib/groupSwitch`) and the research view, mounted anew there, loads the
     * chat itself; this answer never comes, so nothing draws the chat over the
     * wrong group's holdings.
     */
    async function loadChat(chatId: string): Promise<{
        id: string;
        title: string;
        active_child_id: string | null;
        nodes: StoredNode[];
        meta: ChatMeta | null;
        group_id?: number | null;
    } | null> {
        const data = await apiJson<{
            id: string;
            title: string;
            active_child_id: string | null;
            nodes: StoredNode[];
            meta: ChatMeta | null;
            group_id?: number | null;
        }>(`/api/chats/${chatId}`);
        const auth = useAuthStore();
        if (data && typeof data.group_id === "number" && auth.user
            && data.group_id !== auth.user.group
            && await (await import("@/lib/groupSwitch")).enterGroup(
                data.group_id, null, { keepChat: true })) {
            return new Promise(() => {});
        }
        return data;
    }

    async function deleteChat(chatId: string): Promise<void> {
        await apiJson(`/api/chats/${chatId}`, { method: "DELETE" });
        chats.value = chats.value.filter((c) => c.id !== chatId);
    }

    return {
        chats,
        loading,
        query,
        refresh,
        createChat,
        addNodes,
        setActive,
        loadChat,
        deleteChat,
    };
});
