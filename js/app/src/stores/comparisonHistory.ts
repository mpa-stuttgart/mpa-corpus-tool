import { defineStore } from "pinia";
import { ref } from "vue";
import type { DocRef } from "@/lib/references";
import type { Source } from "./sources";
import type { StoredStep, ToolCallSpec } from "./chatHistory";

/**
 * History of the direct comparison — a signed-in-only feature (backed by
 * `/api/comparisons/*`). Counterpart to {@link useChatHistoryStore}: the same
 * list/search/load/delete surface, for the `/compare` view instead of the agent
 * column.
 *
 * The comparison store persists a run as it goes (create on the shared start,
 * append each column's turns as they finish); this store owns the wire shapes
 * and the calls. Only what a comparison has to be able to say again is stored —
 * the question, each column's axes, its answers with their evidence, replay spec
 * and step timeline — not the model's reasoning.
 *
 * Session cookie like the rest of auth, hence `credentials: "include"`.
 */

/** A comparison summary for the history list. */
export interface ComparisonSummary {
    id: string;
    title: string;
    created_at: string;
    updated_at: string;
    /** The shared question the comparison started from, truncated. */
    preview: string | null;
    meta: ComparisonMeta | null;
}

/** The frame shared by every column of a comparison. */
export interface ComparisonMeta {
    lang?: string | null;
    filters?: Record<string, string> | null;
}

/** One column's axes as they are stored. `run_label` is that data state's
 *  display name frozen at the time — a comparison must keep naming what it
 *  compared even after the state is renamed or a different one is adopted. */
export interface ComparisonColumnIn {
    id: string;
    position: number;
    model: string;
    run_id: number | null;
    run_label?: string | null;
    /** The analysis levels the column reads that state as if it had been
     *  analysed for; null = as computed. */
    aspects?: string[] | null;
}

/** One turn of a column: the chat node payload without the tree pointers (a
 *  column has no edit/retry branching, so its turns are a linear list). */
export interface ComparisonNode {
    id: string;
    role: "user" | "agent";
    content: string;
    sources?: Source[] | null;
    tools?: ToolCallSpec[] | null;
    steps?: StoredStep[] | null;
    references?: DocRef[] | null;
    /** Agent turns: how long the turn took (ms), as the page watched it. */
    elapsed_ms?: number | null;
}

/** A column as `/api/comparisons/{id}` returns it: its axes plus its transcript. */
export interface StoredColumn extends ComparisonColumnIn {
    messages: ComparisonNode[];
}

/** A stored comparison, ready to be rebuilt into the view. */
export interface StoredComparison {
    id: string;
    title: string;
    created_at: string;
    updated_at: string;
    meta: ComparisonMeta | null;
    columns: StoredColumn[];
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

function post(path: string, body: unknown) {
    return apiJson(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
    });
}

export const useComparisonHistoryStore = defineStore("comparisonHistory", () => {
    const comparisons = ref<ComparisonSummary[]>([]);
    const loading = ref(false);
    const query = ref("");

    /** Load the list, optionally filtered by the current `query`. */
    async function refresh(): Promise<void> {
        loading.value = true;
        try {
            const q = query.value.trim();
            const path = q
                ? `/api/comparisons?q=${encodeURIComponent(q)}`
                : "/api/comparisons";
            const data = await apiJson<{ comparisons: ComparisonSummary[] }>(path);
            comparisons.value = data?.comparisons ?? [];
        } finally {
            loading.value = false;
        }
    }

    /** Open a comparison for the run that is starting, with its columns as they
     *  stand. Returns null on failure — the caller then just runs unpersisted,
     *  the live comparison is unaffected. */
    async function createComparison(
        prompt: string,
        lang: string,
        filters: Record<string, string> | null,
        columns: ComparisonColumnIn[],
    ): Promise<ComparisonSummary | null> {
        const data = await post("/api/comparisons", {
            prompt, lang, filters: filters || null, columns,
        }) as { comparison: ComparisonSummary } | null;
        return data?.comparison ?? null;
    }

    /** Add a column, or update its axes (model / data state / position). */
    async function saveColumn(id: string, column: ComparisonColumnIn): Promise<void> {
        await post(`/api/comparisons/${id}/columns`, column);
    }

    /** Remove a column and its transcript (the panel's X). */
    async function deleteColumn(id: string, columnId: string): Promise<void> {
        await apiJson(`/api/comparisons/${id}/columns/${columnId}`, { method: "DELETE" });
    }

    /** Drop a column's transcript, keeping the column: the panel's reset, and the
     *  forced reset when its model or data state changes. */
    async function clearColumn(id: string, columnId: string): Promise<void> {
        await apiJson(`/api/comparisons/${id}/columns/${columnId}/nodes`,
                      { method: "DELETE" });
    }

    /** Append a turn's new nodes to one column (incremental). Best-effort. */
    async function addNodes(id: string, columnId: string,
                            nodes: ComparisonNode[]): Promise<void> {
        if (!nodes.length) return;
        await post(`/api/comparisons/${id}/columns/${columnId}/nodes`, { nodes });
    }

    /** Load a stored comparison with its columns and their transcripts. */
    async function loadComparison(id: string): Promise<StoredComparison | null> {
        return apiJson<StoredComparison>(`/api/comparisons/${id}`);
    }

    async function deleteComparison(id: string): Promise<void> {
        await apiJson(`/api/comparisons/${id}`, { method: "DELETE" });
        comparisons.value = comparisons.value.filter((c) => c.id !== id);
    }

    return {
        comparisons,
        loading,
        query,
        refresh,
        createComparison,
        saveColumn,
        deleteColumn,
        clearColumn,
        addNodes,
        loadComparison,
        deleteComparison,
    };
});
