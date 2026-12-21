import { scoped } from "../lib/scope";
import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { editorHost } from "../host";
import type { ContentTypeSpec } from "./pipelines";
import type {
    ExclusionChannel, FileItems, ItemTrace, ProblemDocuments, ReviewDecision, ReviewQueue,
    RunGraph, RunSlot, RunSlotHistory, RunsPipeline, RunSummary, StepErrors, StepRecompute, StepResults, StepRetry,
    VectorInfo,
} from "../lib/runs";
import { withLastCounts } from "../lib/runs";

async function detail(res: Response): Promise<string> {
    try {
        const body = await res.json();
        return typeof body?.detail === "string" ? body.detail : res.statusText;
    } catch {
        return res.statusText;
    }
}

/**
 * `?run=<id>` — WHOSE step keys an endpoint should read.
 *
 * A step surface opened under a historic run has to read that run's keys,
 * or it shows the draft's numbers under the old version's name. Left off
 * for the draft, which is what a pipeline that has never been started
 * draws.
 */
function runQuery(runId?: number | null): string {
    return runId ? `run=${runId}` : "";
}

function withRun(url: string, runId?: number | null): string {
    const q = runQuery(runId);
    if (!q) return url;
    return url + (url.includes("?") ? "&" : "?") + q;
}

/** The address of one step's route; the admin routes sit under `/api/admin`. */
function stepPath(pipelineId: number, nodeId: string, tail: string, admin = false): string {
    return `/api${admin ? "/admin" : ""}/pipelines/${pipelineId}`
        + `/steps/${encodeURIComponent(nodeId)}/${tail}`;
}

/** The request of a POST with a JSON body, as every admin action sends it. */
function postJson(body: unknown): RequestInit {
    return {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
    };
}

/**
 * The runs page data: every pipeline with its run history and per-node live
 * progress from `GET /api/pipelines/runs` (signed-in users; the server caches
 * the counting pass, so polling every few seconds is cheap). Pausing goes
 * through the admin-only endpoint and is reflected locally on success.
 */
export const useRunsStore = defineStore("runs", () => {
    const pipelines = ref<RunsPipeline[]>([]);
    /** The content-type registry, shipped with the payload — the runs page is
     *  signed-in, not admin, so it cannot reach the node-types route. Kept on a
     *  miss rather than emptied: a payload without it must not blank the names. */
    const contentTypes = ref<ContentTypeSpec[]>([]);
    const error = ref<string | undefined>();
    const loaded = ref(false);
    const pausing = ref<number | null>(null);
    /** Both master brakes on: no ranking is being made at all. */
    /** The one brake that belongs to no pipeline: every step that spends a
     *  MODEL is held, so the GPU goes to the live chat while everything else
     *  carries on. It was two switches, and the second named one node kind. */
    const modelsPaused = ref(false);
    const pausingModels = ref(false);
    /** How far back the slot strip reaches, from the server (seconds). */
    const windowS = ref(3600);
    /** The adopted data state: the run every research retrieves against unless
     *  it names another. Moves only through `adopt`, never by a run finishing. */
    const usedRunId = ref<number | null>(null);
    const adopting = ref<number | null>(null);
    /** The run somebody picked out of the history, per pipeline. Empty means
     *  "the one the payload opens on" — the draft's version, else the adopted
     *  state, else the newest. Kept here rather than in the view so that
     *  switching tabs and coming back does not silently jump back to the
     *  current run. */
    const chosen = ref<Record<number, number>>({});
    /** The graph of a chosen run, fetched on demand: its cards carry ITS step
     *  keys, so the numbers on them are that version's and not the draft's. */
    const views = ref<Record<number, RunGraph>>({});
    const lifecycle = ref<number | null>(null);
    /** The pipeline on screen. The poll draws it and only it (`?pipeline=`):
     *  every graph of a group with its counters, every five seconds, was paid
     *  for pictures nobody was looking at (2026-12-18). */
    const focus = ref<number | null>(null);
    /** Counts the polls that arrived, for what a component reads beside the
     *  poll (a run's summary, a step's slices) to follow it. */
    const polled = ref(0);

    const byContentType = computed(() => {
        const map: Record<string, ContentTypeSpec> = {};
        for (const t of contentTypes.value) map[t.id] = t;
        return map;
    });

    async function load(): Promise<void> {
        try {
            const asked = focus.value != null ? `?pipeline=${focus.value}` : "";
            const res = await fetch(scoped(`/api/pipelines/runs${asked}`), {
                credentials: "include",
            });
            if (!res.ok) {
                error.value = await detail(res);
                return;
            }
            const body = await res.json();
            const before = new Map(pipelines.value.map((p) => [p.id, p]));
            pipelines.value = ((body.pipelines ?? []) as RunsPipeline[])
                .map((p) => {
                    const last = before.get(p.id);
                    // A pipeline the poll did not draw keeps the picture it had,
                    // with the picker's facts brought up to date: switching
                    // back shows it at once, and the next poll draws it anew.
                    if (p.drawn === false) {
                        return last?.drawn !== false && last
                            ? { ...last, name: p.name, paused: p.paused,
                                active: p.active, node_count: p.node_count }
                            : p;
                    }
                    return withLastCounts(p, last);
                });
            contentTypes.value = body.content_types ?? contentTypes.value;
            modelsPaused.value = !!body.models_paused;
            windowS.value = body.window_s || 3600;
            usedRunId.value = body.used_run_id ?? null;
            error.value = undefined;
            loaded.value = true;
            polled.value += 1;
            void refreshChosen();
        } catch (e) {
            error.value = String(e);
        }
    }

    /** A chosen run that is not the payload's default moves with the same
     *  poll: its cards were fetched once and then stood still while the
     *  header around them went on updating. */
    async function refreshChosen(): Promise<void> {
        const wanted = pipelines.value
            .map((p) => chosen.value[p.id])
            .filter((id): id is number => id != null && id in views.value)
            .filter((id) => !pipelines.value.some((p) => p.run_id === id));
        await Promise.all(wanted.map(async (id) => {
            const view = await fetchJson<RunGraph>(`/api/pipelines/runs/view/${id}`);
            if (view) {
                views.value = { ...views.value,
                                [id]: withLastCounts(view, views.value[id]) };
            }
        }));
    }

    /** Put this pipeline on screen; it is drawn by the next poll, asked for at
     *  once when the payload does not draw it yet. */
    function setFocus(id: number | null): void {
        if (focus.value === id) return;
        focus.value = id;
        if (id != null && pipelines.value.find((p) => p.id === id)?.drawn === false) {
            void poll();
        }
    }

    /** The strip's history of one run, over `windowS`, in `buckets` columns. */
    function fetchSlots(runId: number, windowS: number,
                        buckets: number): Promise<RunSlotHistory | undefined> {
        return fetchJson(`/api/pipelines/runs/${runId}/slots`
            + `?window_s=${Math.round(windowS)}&buckets=${buckets}`);
    }

    /** One step's own last slices in a run, newest first, as they ran. */
    async function fetchStepSlots(runId: number, nodeId: string): Promise<RunSlot[]> {
        const body = await fetchJson<{ slots: RunSlot[] }>(
            `/api/pipelines/runs/${runId}/slots?node=${encodeURIComponent(nodeId)}`);
        return body?.slots ?? [];
    }

    /** A run's per-step numbers — asked when its row is opened. */
    async function fetchSummary(runId: number): Promise<RunSummary | null> {
        const body = await fetchJson<{ summary: RunSummary | null }>(
            `/api/pipelines/runs/${runId}/summary`);
        return body?.summary ?? null;
    }

    let polling = false;

    /** The page's interval: a poll still out when the next one is due is
     *  not joined by a second. */
    async function poll(): Promise<void> {
        if (polling) return;
        polling = true;
        try {
            await load();
        } finally {
            polling = false;
        }
    }

    /**
     * Start the pipeline's draft: snapshot the graph and set it computing.
     *
     * The act the save button used to perform without saying so. Editing the
     * graph changes what the NEXT start would snapshot and nothing else.
     */
    function startRun(pipelineId: number): Promise<number | null> {
        return draftAction(pipelineId, "run");
    }

    /**
     * Save the pipeline's draft INTO its run (the data state in use, else the
     * newest one) instead of starting a new one beside it: the run recomputes
     * what changed and drops what only its old graph held.
     */
    function saveRun(pipelineId: number): Promise<number | null> {
        return draftAction(pipelineId, "save");
    }

    /** The two answers to a draft differ only in the route's last word. */
    async function draftAction(pipelineId: number,
                               verb: "run" | "save"): Promise<number | null> {
        lifecycle.value = pipelineId;
        try {
            const res = await fetch(`/api/admin/pipelines/${pipelineId}/${verb}`, {
                method: "POST",
                credentials: "include",
            });
            if (!res.ok) {
                error.value = await detail(res);
                return null;
            }
            const body = await res.json();
            error.value = undefined;
            chosen.value = { ...chosen.value, [pipelineId]: body.run_id };
            await load();
            return body.run_id ?? null;
        } catch (e) {
            error.value = String(e);
            return null;
        } finally {
            lifecycle.value = null;
        }
    }

    /** `resume` puts a finished or halted run back to work (on what it never
     *  did, and on the files that have appeared since); `stop` halts one where
     *  it stands; `delete` forgets it. One shape, because the three differ only
     *  in the verb and in what the answer is called. */
    async function runAction(runId: number,
                             what: "resume" | "stop" | "delete"): Promise<boolean> {
        lifecycle.value = runId;
        try {
            const res = await fetch(
                what === "delete"
                    ? `/api/admin/runs/${runId}`
                    : `/api/admin/runs/${runId}/${what}`,
                { method: what === "delete" ? "DELETE" : "POST",
                  credentials: "include" },
            );
            if (!res.ok) {
                error.value = await detail(res);
                return false;
            }
            error.value = undefined;
            if (what === "delete") {
                const { [runId]: _gone, ...rest } = views.value;
                views.value = rest;
                chosen.value = Object.fromEntries(
                    Object.entries(chosen.value)
                        .filter(([, id]) => id !== runId)
                        .map(([k, v]) => [Number(k), v]));
            }
            await load();
            return true;
        } catch (e) {
            error.value = String(e);
            return false;
        } finally {
            lifecycle.value = null;
        }
    }

    /** Show this run's graph. The payload's default needs no fetch — it is
     *  already drawn with the numbers on it. */
    async function chooseRun(pipelineId: number, runId: number): Promise<void> {
        chosen.value = { ...chosen.value, [pipelineId]: runId };
        const p = pipelines.value.find((x) => x.id === pipelineId);
        if (p?.run_id === runId) return;
        const view = await fetchJson<RunGraph>(`/api/pipelines/runs/view/${runId}`);
        if (view) {
            views.value = { ...views.value,
                            [runId]: withLastCounts(view, views.value[runId]) };
        }
    }

    /** The graph on screen for a pipeline: the chosen run's if one is chosen
     *  and fetched, else what the payload came with. */
    function shownRun(p: RunsPipeline): RunsPipeline {
        const want = chosen.value[p.id];
        if (want == null || want === p.run_id) return p;
        const view = views.value[want];
        return view ? { ...p, ...view } : p;
    }

    /** Hold, or release, every step that spends a model — across all
     *  pipelines. A property of the machine and not of a graph, which is why
     *  it is one switch here and not a parameter on a node. */
    async function setModelsPaused(paused: boolean): Promise<boolean> {
        pausingModels.value = true;
        try {
            const res = await fetch("/api/admin/analysis-settings", {
                method: "PUT",
                credentials: "include",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ models_paused: paused }),
            });
            if (!res.ok) {
                error.value = await detail(res);
                return false;
            }
            modelsPaused.value = paused;
            return true;
        } finally {
            pausingModels.value = false;
        }
    }

    async function setPaused(id: number, paused: boolean): Promise<boolean> {
        pausing.value = id;
        try {
            const res = await fetch(`/api/admin/pipelines/${id}/pause`, {
                method: "POST",
                credentials: "include",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ paused }),
            });
            if (!res.ok) {
                error.value = await detail(res);
                return false;
            }
            const body = await res.json();
            const p = pipelines.value.find((x) => x.id === id);
            if (p) p.paused = !!body.paused;
            error.value = undefined;
            return true;
        } catch (e) {
            error.value = String(e);
            return false;
        } finally {
            pausing.value = null;
        }
    }

    /**
     * Adopt a completed run as the data state every research retrieves against
     * from now on. Deliberate by design — nothing here happens when a run
     * merely finishes; which state is the better one is read off a comparison.
     * The composer's picker holds its own cached list, so it is refreshed too:
     * the "in use" marker must move everywhere at once. `reload: false` is
     * for a caller that is not the runs page and reloads its own payload.
     */
    async function adopt(runId: number,
                         { reload = true }: { reload?: boolean } = {}): Promise<boolean> {
        adopting.value = runId;
        try {
            const res = await fetch(`/api/admin/runs/${runId}/activate`, {
                method: "POST",
                credentials: "include",
            });
            if (!res.ok) {
                error.value = await detail(res);
                return false;
            }
            const body = await res.json();
            usedRunId.value = body.used_run_id ?? runId;
            error.value = undefined;
            if (reload) await load();
            // The host's own view of the data states is now stale — it
            // decides what to do about that.
            editorHost()?.onDataStateChanged?.();
            return true;
        } catch (e) {
            error.value = String(e);
            return false;
        } finally {
            adopting.value = null;
        }
    }

    /**
     * The items a step gave up on — fetched per step, not with the poll: this
     * is what somebody opens deliberately, and the list resolves documents,
     * pages and crops for it.
     */
    function loadErrors(pipelineId: number, nodeId: string,
                        runId?: number | null): Promise<StepErrors | undefined> {
        return fetchJson(withRun(stepPath(pipelineId, nodeId, "errors"), runId));
    }

    /**
     * Put failed items back into the queue (admin). The server answers with how
     * many rows went and the step's new pending count; the next poll shows it
     * on the graph, so nothing is patched locally here.
     */
    async function retry(
        pipelineId: number,
        nodeId: string,
        what: StepRetry,
        runId?: number | null,
    ): Promise<{ retried: number; pending: number } | undefined> {
        const body = await fetchJson<{ retried: number; pending: number }>(
            withRun(stepPath(pipelineId, nodeId, "retry", true), runId), postJson(what));
        if (body) await load();       // the counters move, and they move now
        return body;
    }

    /**
     * The human-review queue of one step — fetched when the review surface is
     * opened, not with the poll: it resolves figures, statements and crops.
     */
    function loadReview(pipelineId: number, nodeId: string,
                        runId?: number | null): Promise<ReviewQueue | undefined> {
        return fetchJson(withRun(stepPath(pipelineId, nodeId, "review"), runId));
    }

    /**
     * Decide one queued figure, or with `all_open` every open one at once
     * (admin). The outcome routes the item(s) out of the step; the server
     * answers with the queue's new pending count — and for the wholesale pass
     * with how many items were decided and how many had no statement to adopt.
     * The graph counters move on the next poll — nothing is patched locally.
     */
    function decideReview(
        pipelineId: number,
        nodeId: string,
        what: ReviewDecision,
        runId?: number | null,
    ): Promise<{
        figure_id: number | null;
        outcome: string | null;
        pending: number;
        decided?: number;
        skipped?: number;
    } | undefined> {
        return fetchJson(
            withRun(stepPath(pipelineId, nodeId, "review", true), runId), postJson(what));
    }

    /**
     * The trouble of a pipeline seen from the corpus: which reports are stuck,
     * in which steps. Fetched on demand like the per-step list — it joins three
     * item kinds to their documents and nobody needs that with every poll.
     */
    function loadProblems(pipelineId: number,
                          runId?: number | null): Promise<ProblemDocuments | undefined> {
        return fetchJson(withRun(`/api/pipelines/${pipelineId}/documents/problems`, runId));
    }

    /** A generic on-demand request, a GET unless `init` says otherwise — the
     *  traceability endpoints all read the same way, and none of them belongs
     *  in the poll. */
    async function fetchJson<T>(url: string, init: RequestInit = {}): Promise<T | undefined> {
        try {
            const res = await fetch(url, { ...init, credentials: "include" });
            if (!res.ok) {
                error.value = await detail(res);
                return undefined;
            }
            error.value = undefined;
            return await res.json();
        } catch (e) {
            error.value = String(e);
            return undefined;
        }
    }

    /** What a step actually produced, item by item (paged, filterable). */
    function loadResults(pipelineId: number, nodeId: string, offset = 0,
                         q = "",
                         runId?: number | null): Promise<StepResults | undefined> {
        const params = new URLSearchParams({ offset: String(offset) });
        if (q.trim()) params.set("q", q.trim());
        if (runId) params.set("run", String(runId));
        return fetchJson(stepPath(pipelineId, nodeId, `results?${params}`));
    }

    /** How a file was divided, and what the corpus holds about each piece.
     *
     *  Not a pipeline question and asked here anyway: this store already owns
     *  the trace and the vector a row expands into, and a second fetcher for
     *  the tree above them would be a second place for the data state to be
     *  resolved. */
    function loadFileItems(fileId: number,
                           runId?: number | null): Promise<FileItems | undefined> {
        return fetchJson(withRun(`/api/files/${fileId}/hierarchy`, runId));
    }

    /** One item's way through the pipeline — every step's stored result in
     *  full, plus the input the step read. */
    function loadTrace(pipelineId: number, kind: string, targetId: number,
                       runId?: number | null): Promise<ItemTrace | undefined> {
        return fetchJson(withRun(
            `/api/pipelines/${pipelineId}/items/${kind}/${targetId}/trace`, runId));
    }

    /** One stored vector, opened: components, norm, the embedded text and the
     *  nearest neighbours in the same set. */
    function loadVector(pipelineId: number, nodeId: string, itemId: number,
                        full = false,
                        runId?: number | null): Promise<VectorInfo | undefined> {
        return fetchJson(withRun(stepPath(
            pipelineId, nodeId, `vector?item_id=${itemId}${full ? "&full=1" : ""}`), runId));
    }

    /**
     * ONE reading in full — what a step published about one item.
     *
     * The division of a file carries a preview of each reading and not the
     * text: a 400-page report is five hundred pieces, several readings apiece,
     * and sending every one of them whole is the page that takes a minute to
     * draw. So the whole thing is fetched for the one somebody opens.
     */
    function loadItemText(itemType: string, itemId: number, stepKey: string):
            Promise<{ text: string; chars: number } | undefined> {
        // The item type is a path segment with a slash in it (`mpa/page`), as
        // in `loadTrace` — the route declares `:path` and the browser must not
        // spell it a second way.
        return fetchJson(
            `/api/items/${itemType}/${itemId}/text`
            + `?step_key=${encodeURIComponent(stepKey)}`);
    }

    /**
     * Throw a step's stored results away so the scheduler computes them again
     * (admin). The route for results that are DONE but wrong — the counters
     * move on the next poll.
     */
    async function recompute(
        pipelineId: number,
        nodeId: string,
        what: StepRecompute,
        runId?: number | null,
    ): Promise<{ reset: number; pending: number } | undefined> {
        const body = await fetchJson<{ reset: number; pending: number }>(
            withRun(stepPath(pipelineId, nodeId, "recompute", true), runId), postJson(what));
        if (body) await load();       // the counters move, and they move now
        return body;
    }

    /**
     * Switch an item's answer off, or back on (admin) — one step's, by channel.
     *
     * Not a delete: the row stays and stays addressable — the division of its
     * file goes on drawing it, which is how a person sees what they switched
     * off and switches it back. Per publishing STEP, so the other pipeline's
     * reading of the same item is untouched.
     *
     * Several channels in one call because a reading and the vector made of it
     * are one thing to switch — one step's work under one key. A channel with
     * no row is skipped by the route, not refused.
     */
    async function setItemExcluded(itemType: string, itemId: number,
                                   stepKey: string,
                                   channels: ExclusionChannel[],
                                   excluded: boolean): Promise<boolean> {
        try {
            const res = await fetch(
                `/api/admin/items/${itemType}/${itemId}/exclusion`,
                {
                    method: "POST",
                    credentials: "include",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ step_key: stepKey, channels,
                                           excluded }),
                },
            );
            if (!res.ok) {
                error.value = await detail(res);
                return false;
            }
            error.value = undefined;
            return true;
        } catch (e) {
            error.value = String(e);
            return false;
        }
    }

    return { pipelines, contentTypes, byContentType, error, loaded, pausing,
             focus, polled, setFocus, fetchSlots, fetchStepSlots, fetchSummary,
             chosen, views, lifecycle, startRun, saveRun, runAction, chooseRun, shownRun,
             modelsPaused, pausingModels, setModelsPaused, windowS, usedRunId, adopting, load, poll, setPaused, adopt, loadErrors, loadProblems, retry,
             loadReview, decideReview, loadResults, loadFileItems, loadTrace,
             loadVector, loadItemText, setItemExcluded,
             recompute };
});
