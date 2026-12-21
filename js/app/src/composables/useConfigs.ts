import { readonly, ref } from "vue";
import type { AspectLevel } from "@/components/projects/aspectLevels";

/** One entry of `GET /api/configs` — a data state a research can retrieve
 *  against: one run of a pipeline, addressed by the step keys it pinned when it
 *  was started. The pipeline is the origin badge, not the choice: two runs of
 *  the SAME pipeline are two states, and telling them apart is the point. A
 *  run still going is selectable too — its graph is frozen when it starts, so
 *  its keys do not move; what grows while it runs is how much stands under
 *  them. A run whose pin failed is listed with `selectable: false`. */
export interface RetrievalRun {
    run_id: number;
    pipeline_id: number;
    pipeline_name: string;
    /** Position in ITS pipeline's history, 1-based ("Lauf 2"). */
    number: number;
    /** `stopped` is halted by a person, part way. `superseded` was its
     *  predecessor and is gone: an edit cannot take a run's basis away any
     *  more, because the run carries the graph it computes. */
    status: "running" | "done" | "stopped";
    /** Holdings computed before the run ledger existed — no real start. */
    selectable: boolean;
    /** The adopted state: what a research retrieves against unless it says
     *  otherwise. Moves only by a deliberate act, never by a run finishing. */
    used: boolean;
    started_at: string;
    finished_at: string | null;
    embed_model: string;
    retrieval: "hybrid" | "bm25" | "dense" | "";
    /** The aspects this run's graph serves — what a comparison column can
     *  read the state as if it had been analysed for (`as_if`). */
    aspects?: readonly string[];
}

/** The pipeline behind those runs. Still offered because the comparison lab
 *  picks its arms per pipeline until its ledger learns runs — everywhere else
 *  the run is the choice. */
export interface RetrievalConfig {
    id: number;
    name: string;
    embed_model: string;
    retrieval: "hybrid" | "bm25" | "dense";
    active: boolean;
}

// Module scope (same pattern as useModels): every picker instance shares one
// list and one fetch.
const runs = ref<RetrievalRun[]>([]);
const usedRunId = ref<number | null>(null);
const configs = ref<RetrievalConfig[]>([]);
const activeId = ref<number | null>(null);
/** Every level the deployment defines, with its words, in the operator's
 *  order — which of them a run serves, the run says (`RetrievalRun.aspects`). */
const aspectLevels = ref<AspectLevel[]>([]);
const loading = ref(false);
let loadedAt = 0;

const TTL_MS = 60_000;

async function load(force = false): Promise<void> {
    if (loading.value) return;
    if (!force && runs.value.length && Date.now() - loadedAt < TTL_MS) return;
    loading.value = true;
    try {
        const res = await fetch("/api/configs");
        if (!res.ok) return;
        const data = await res.json();
        runs.value = data.runs ?? [];
        usedRunId.value = data.used_run_id ?? null;
        configs.value = data.configs ?? [];
        activeId.value = data.active_id ?? null;
        aspectLevels.value = data.aspect_levels ?? [];
        loadedAt = Date.now();
    } catch {
        // transient — the switch simply stays hidden until a load succeeds
    } finally {
        loading.value = false;
    }
}

/** "Advanced · Lauf 2" — how a data state is named wherever one is picked. */
export function runLabel(run: RetrievalRun,
                         t: (key: string, params?: Record<string, unknown>) => string): string {
    return `${run.pipeline_name} · ${t("runs.runNo", { n: run.number })}`;
}

/**
 * The data states the composer's retrieval switch and the comparison columns
 * offer. Public counterpart of the run ledger: names, models and status — no
 * parameters, no prompts (those stay on /api/admin/*).
 */
export function useConfigs() {
    return {
        runs: readonly(runs), usedRunId: readonly(usedRunId),
        configs: readonly(configs), activeId: readonly(activeId),
        aspectLevels: readonly(aspectLevels),
        load,
    };
}
