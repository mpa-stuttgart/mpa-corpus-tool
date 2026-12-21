import { defineStore } from "pinia";
import { ref } from "vue";
import { i18n } from "@/i18n";
import { apiUrl } from "@/lib/apiBase";

/**
 * Admin store: document management, the internal analysis worker, and user
 * management — everything behind the `/api/admin/*` and `/api/import/*`
 * endpoints (all admin-gated on the server). The tool works without signing in;
 * these calls are only reachable for an admin session (see the route guard and
 * the sidebar gating on `auth.user?.isAdmin`). Every call sends the session
 * cookie (`credentials: "include"`), like the auth store.
 */

export interface AdminDoc {
    id: number;
    filename: string;
    storage_ref: string;
    /** What this corpus declares it knows about the file (`display="line"`),
     *  labelled and in the declared order. It was five of this archive's own,
     *  typed here and selected by name — so an admin listing of a corpus with
     *  a client and a revision was a row of empty columns. */
    facts: { id: string; name: Record<string, string>; value: string }[];
    parts: number;
    part_type: string | null;
    file_size: number | null;
    inserted_at: string | null;
    text_pages: number;
}

/** What one step of a pipeline has done to one file.
 *
 *  The general form of the three chips this page used to show — text, OCR,
 *  metadata — each of which was a named table queried a named way. A pipeline
 *  that did anything else showed nothing about it, and a step contributed by a
 *  plugin could not appear at all. */
export interface FileStep {
    node_id: string;
    label: string;
    kind: string;
    done: number;
    total: number;
}

/** One picture the analysis found in a document, with its own type — which is
 *  what says where the picture comes from (`/api/items/{type}/{id}/media`) —
 *  and the locally generated description. */
export interface AnalysisStatus {
    enabled: boolean;
    /** Capability name -> is it installed on the machine the worker runs on.
     *  A step whose kind names one that is missing (`NodeType.requires`) is
     *  held back and says so on the runs page. This used to be a single
     *  `ocr_available`, which is the shape a second such step would have
     *  broken. */
    ready: Record<string, boolean>;
    /** The primary pipeline, named. */
    pipeline: { id: number; name: string; retrieval: string };
    index: { busy: boolean; doc: string | null; pending: number; last_error: string | null };
    /** The reconciliation sweep (stage 4b): what the last pass found. `changed`
     *  is the one that matters — it counts files whose bytes had moved, whose
     *  derived data was therefore dropped, and which are being rebuilt.
     *  Optional because a backend from before the loop existed does not send
     *  it. */
    reconcile?: {
        busy: boolean;
        at: string | null;
        checked: number;
        changed: number;
        missing: number;
        unreachable: number;
        retired: number;
        last_error: string | null;
    };
    /** The one worker lane. There were two — `vlm` and `ocr` — from before the
     *  analysis was a graph; the second was never even set busy, because what
     *  runs is whichever STEP the scheduler picked. */
    worker: {
        busy: boolean;
        /** Name of the pipeline currently being worked on. */
        config: string | null;
        /** Node of the graph currently running. The scheduler picks a STEP, not
         *  a document, so this is what actually names the work in progress. */
        step?: string | null;
        /** Model the running step spends, if it has one. */
        model?: string | null;
        /** Filename of the item being worked on right now. */
        doc: string | null;
        /** Where in that file, in the words its own type renders — "S. 12",
         *  "Blatt Zugversuch". A bare page number until 2026-08-25, which
         *  every surface then had to put "Seite" in front of. */
        place: string;
        last_error: string | null;
    };
    /** How far the primary pipeline has got, over every step that completes
     *  anything — not four fixed stages, which was four node kinds named in
     *  the backend and silently wrong for a pipeline built out of others. */
    progress: { done: number; total: number };
    paused: { models: boolean };
    pending: { index: number; analysis: number };
}

export interface AdminUser {
    id: string;
    username: string;
    isAdmin: boolean;
    createdAt: string;
    /** Where it comes from and what it is (2026-11-06); absent = a local
     *  person, as every account was before. */
    source?: "local" | "directory";
    kind?: "person" | "group";
    displayName?: string;
    /** Last sign-in (a directory group: of one of its members). */
    lastSeen?: string | null;
    /** A directory group: how many of its people have signed in. */
    memberCount?: number;
}

/** Another account, as a detail panel names it. */
export interface AccountRef {
    id: string;
    username: string;
    displayName: string;
}

/** One side of what a person's last directory sign-in said (2026-11-26),
 *  and when that sign-in was. */
export interface DirectoryRelation extends AccountRef {
    seenAt: string;
}

/** A group of the tool an account is in: directly (`direct`), or a person
 *  through a directory group (`via`); `role` is the stronger of them. */
export interface AccountGroup {
    id: number;
    name: string;
    role: "member" | "admin";
    direct: "member" | "admin" | null;
    via: { id: string; username: string; role: "member" | "admin" }[];
}

/** One account as the detail panel of the users page shows it
 *  (`GET /api/admin/users/{id}`). */
export interface AdminUserDetail extends AdminUser {
    groups: AccountGroup[];
    /** A directory group: the people whose last sign-in put them in it. */
    members?: DirectoryRelation[];
    /** A directory person: the directory groups of their last sign-in. */
    directoryGroups?: DirectoryRelation[];
}

async function readDetail(res: Response): Promise<string> {
    try {
        const data = await res.json();
        return typeof data?.detail === "string" ? data.detail : String(res.status);
    } catch {
        return String(res.status);
    }
}

export const useAdminStore = defineStore("admin", () => {
    const documents = ref<AdminDoc[]>([]);
    const total = ref(0);
    const loading = ref(false);
    const error = ref<string>();

    const status = ref<AnalysisStatus>();

    /** Every file with what the stages have done to it. Deleting and uploading
     *  are the project page's business (`/api/files/*`), which places a file in
     *  a tree instead of beside one; this list is read-only and exists for the
     *  per-file status. */
    async function loadDocuments(): Promise<void> {
        loading.value = true;
        error.value = undefined;
        try {
            const res = await fetch("/api/admin/documents", { credentials: "include" });
            if (!res.ok) throw new Error(await readDetail(res));
            const data = await res.json();
            documents.value = data.documents ?? [];
            total.value = data.total ?? documents.value.length;
        } catch (e) {
            error.value = e instanceof Error ? e.message : String(e);
        } finally {
            loading.value = false;
        }
    }

    /** Load the extracted figures/tables of one document (active model). Returns
     *  an empty list on error; the caller shows its own empty/failed state. */
    async function loadStatus(): Promise<void> {
        try {
            const res = await fetch("/api/admin/analysis-status", { credentials: "include" });
            if (res.ok) status.value = await res.json();
        } catch {
            // transient — keep the previous snapshot
        }
    }

    // --- Live status (SSE) -------------------------------------------------
    // The analysis state is pushed, not polled: ONE stream per browser tab (a
    // counter across every view that is watching), throttled server-side to one
    // message per second. Every message carries the worker state AND the
    // progress of all configurations — the header of the documents page and the
    // bars in the settings dialog therefore hang off the same source.

    /** true while the event stream is up (for diagnostics/display only). */
    const streamLive = ref(false);
    let stream: EventSource | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let watchers = 0;
    const subscribers = new Set<(data: any) => void>();

    function openStream() {
        if (stream) return;
        clearTimeout(retryTimer);
        const es = new EventSource(apiUrl("/api/admin/analysis-stream"));
        stream = es;
        es.onopen = () => {
            streamLive.value = true;
        };
        es.onmessage = (ev) => {
            try {
                const data = JSON.parse(ev.data);
                if (data.status) status.value = data.status;
                // Other views hang off the same stream (the pipeline editor
                // reads the per-node progress out of it) — one connection for
                // all of them, the server counts once for everybody.
                for (const fn of subscribers) fn(data);
            } catch {
                // truncated message — the next one brings the state anyway
            }
        };
        es.onerror = () => {
            streamLive.value = false;
            // Just a break in the line: the browser reconnects by itself (the
            // server's retry field). If it has given up (CLOSED — after a 403 or
            // a gateway error, say), we have to follow up ourselves, or the
            // display would stand still forever.
            if (es.readyState !== EventSource.CLOSED) return;
            closeStream();
            if (watchers > 0) retryTimer = setTimeout(openStream, 5000);
        };
    }

    function closeStream() {
        clearTimeout(retryTimer);
        retryTimer = undefined;
        stream?.close();
        stream = null;
        streamLive.value = false;
    }

    /** Open the stream anew where it is open: the server reads the group of
     *  the asker when a stream begins, and the asker moved. */
    function reconnect(): void {
        if (!stream) return;
        closeStream();
        void loadStatus();
        openStream();
    }

    /**
     * Subscribe to the live status. Returns the unsubscribe function — the last
     * unsubscribe closes the stream. For the first render the state is fetched
     * once directly, so nothing stays empty until the first event arrives.
     */
    function watchAnalysis(onMessage?: (data: any) => void): () => void {
        if (onMessage) subscribers.add(onMessage);
        watchers += 1;
        if (watchers === 1) {
            void loadStatus();
            openStream();
        }
        let released = false;
        return () => {
            if (released) return;
            released = true;
            if (onMessage) subscribers.delete(onMessage);
            watchers -= 1;
            if (watchers <= 0) {
                watchers = 0;
                closeStream();
            }
        };
    }

    /** What the primary pipeline has done to one file, step by step. Asked
     *  for the file somebody is looking at and not for a whole list: the
     *  answer is per node, and a list of 500 would be 500 × N queries. */
    async function fileSteps(pipelineId: number, fileId: number): Promise<FileStep[]> {
        const res = await fetch(
            `/api/admin/pipelines/${pipelineId}/files/${fileId}/steps`,
            { credentials: "include" });
        if (res.ok) return (await res.json()).steps ?? [];
        error.value = await readDetail(res);
        return [];
    }

    /** The one operating switch that belongs to no pipeline: hold every step
     *  that spends a MODEL, so the GPU goes to the live chat. Everything that
     *  used to sit beside it — the models, the OCR language, a second toggle
     *  for the OCR step, buttons that re-analysed a hard-coded set of node
     *  kinds — is a property of a NODE and is set where the pipeline is. */
    async function setModelsPaused(paused: boolean): Promise<boolean> {
        const res = await fetch("/api/admin/analysis-settings", {
            method: "PUT",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ models_paused: paused }),
        });
        if (res.ok) {
            await loadStatus();
            return true;
        }
        error.value = await readDetail(res);
        return false;
    }

    /**
     * Re-analyse: drop a whole PIPELINE's stored results for named files, so
     * the worker computes them again.
     *
     * The general form of `POST /api/admin/reindex`, which knew a set of node
     * kinds by name — "vlm" meant page text plus figures — and was therefore
     * silently incomplete for a pipeline built out of any others. The route
     * walks the pipeline's own nodes instead.
     */
    async function recompute(pipelineId: number, fileIds: number[]): Promise<boolean> {
        const res = await fetch(`/api/admin/pipelines/${pipelineId}/recompute`, {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ file_ids: fileIds }),
        });
        if (res.ok) {
            await loadStatus();
            return true;
        }
        error.value = await readDetail(res);
        return false;
    }


    async function listUsers(): Promise<AdminUser[]> {
        const res = await fetch("/api/admin/users", { credentials: "include" });
        if (res.ok) return (await res.json()).users ?? [];
        error.value = await readDetail(res);
        return [];
    }

    /** One account with its groups and what the directory sign-ins said;
     *  null when it is gone (deleted in another tab). */
    async function userDetail(id: string): Promise<AdminUserDetail | null> {
        const res = await fetch(`/api/admin/users/${encodeURIComponent(id)}`, { credentials: "include" });
        if (res.ok) return ((await res.json()).user ?? null) as AdminUserDetail | null;
        if (res.status !== 404) error.value = await readDetail(res);
        return null;
    }

    /** Make an account (2026-10-14: registration is off, the global admin
     *  makes them). It joins no group; that is the groups page. The refusal
     *  comes worded in the page's language (`?lang=`). */
    async function createUser(username: string, password: string,
                              isAdmin: boolean): Promise<AdminUser | null> {
        error.value = undefined;
        try {
            const lang = encodeURIComponent(String(i18n.global.locale.value ?? "de"));
            const res = await fetch(`/api/admin/users?lang=${lang}`, {
                method: "POST",
                credentials: "include",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ username, password, isAdmin }),
            });
            if (res.ok) return ((await res.json()).user ?? null) as AdminUser | null;
            error.value = await readDetail(res);
        } catch (e) {
            error.value = e instanceof Error ? e.message : String(e);
        }
        return null;
    }

    async function setUserAdmin(id: string, isAdmin: boolean): Promise<boolean> {
        const res = await fetch(`/api/admin/users/${id}`, {
            method: "PUT",
            credentials: "include",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ isAdmin }),
        });
        if (res.ok) return true;
        error.value = await readDetail(res);
        return false;
    }

    async function deleteUser(id: string): Promise<boolean> {
        const res = await fetch(`/api/admin/users/${id}`, {
            method: "DELETE",
            credentials: "include",
        });
        if (res.ok) return true;
        error.value = await readDetail(res);
        return false;
    }

    return {
        documents,
        total,
        loading,
        error,
        status,
        reconnect,
        loadDocuments,
        loadStatus,
        streamLive,
        watchAnalysis,
        setModelsPaused,
        fileSteps,
        recompute,
        listUsers,
        createUser,
        userDetail,
        setUserAdmin,
        deleteUser,
    };
});
