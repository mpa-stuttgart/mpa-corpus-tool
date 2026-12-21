import { readonly, ref } from "vue";

/** One entry of `GET /api/models` → `models[]` resp. `embedding_models[]`. */
export interface LlmModel {
    name: string;
    size_gb: number;
    loaded: boolean;
    /** A warning about the model (too large for VRAM, unknown service) — it
     *  puts a warning marker on the picker. */
    hint?: string | null;
    /** Neutral information (which service runs it); shown in the list only. */
    note?: string | null;
    /** What Ollama reports the model can do ("completion", "vision", …). */
    capabilities: readonly string[];
    /** Embeds text but cannot chat — the candidates for a configuration's
     *  embedding slot. Listed separately in `embeddingModels`. */
    embedding: boolean;
    /** Can read images — the candidates for the figure/table description. */
    vision: boolean;
    /** A pipeline step names this model — it is what the tool works with, not
     *  just what the store holds. Leads every picker (see {@link groupModels}). */
    in_use?: boolean;
}

/** A picker's list, cut in two: what this tool runs on, and the rest. */
export interface ModelGroup<T = LlmModel> {
    /** i18n key under `settings.llm.group`. */
    key: "inUse" | "more";
    models: T[];
}

/**
 * The catalog as a picker should show it: the models this tool actually works
 * with first — named by a pipeline step (`in_use`), currently in GPU memory
 * (`loaded`) or the chat default — then the rest of the store.
 *
 * Twenty tags in one flat list is a list to search through; four over "Weitere
 * Modelle" is a list to pick from. A single group stays unlabelled: two
 * headings over one block would be ceremony, not structure.
 */
export function groupModels<
    T extends { name: string; loaded: boolean; in_use?: boolean },
>(list: readonly T[], defaultName = ""): ModelGroup<T>[] {
    const leads = (m: T) => m.in_use || m.loaded || m.name === defaultName;
    const groups: ModelGroup<T>[] = [
        { key: "inUse", models: list.filter(leads) },
        { key: "more", models: list.filter((m) => !leads(m)) },
    ];
    return groups.filter((g) => g.models.length > 0);
}

interface ModelsResponse {
    models: LlmModel[];
    vision_models: LlmModel[];
    embedding_models: LlmModel[];
    /** In the catalogue, hidden from at least one list by the installation's
     *  offer — a step naming one is not naming a model nobody serves. */
    withheld?: string[];
    default: string;
    ollama_awake: boolean;
    source: "live" | "cache" | "asleep";
    /** Why the orchestrator refused to start Ollama (e.g. no free VRAM). Set
     *  only with source="asleep", and the difference between "it will wake on
     *  the first request" and "it will not come back on its own". */
    reason?: string;
}

/**
 * The model a picker settles on once the catalogue is in.
 *
 * Keep what is chosen while it is still on offer. Otherwise the persisted
 * default of the settings; else the backend's default; else the first model
 * listed. A model chosen by hand is never replaced while it is offered.
 */
export function resolveModel(
    current: string,
    list: readonly { name: string }[],
    opts: { persisted: string; serverDefault: string },
): string {
    const offered = (name: string) => !!name && list.some((m) => m.name === name);
    if (offered(current)) return current;
    const preferred = [opts.persisted, opts.serverDefault].find(offered);
    return preferred || list[0]?.name || "";
}

/* Module-wide state: there is ONE catalog — what the GPU orchestrator offers —
 * and every picker (composer, settings, pipeline inspector) shows the same
 * one. Shared state also keeps remounts cheap: the node inspector mounts on
 * every node selection, and without the TTL each click would hit /api/models
 * (which asks the orchestrator live). */
const models = ref<LlmModel[]>([]);
const embeddingModels = ref<LlmModel[]>([]);
const visionModels = ref<LlmModel[]>([]);
const withheld = ref<string[]>([]);
const defaultModel = ref("");
const ollamaAwake = ref(true);
const loading = ref(false);
const error = ref(false);
const reason = ref("");

const TTL_MS = 30_000;
let fetchedAt = 0;
let inflight: Promise<void> | null = null;

async function fetchModels(): Promise<void> {
    loading.value = true;
    error.value = false;
    try {
        const res = await fetch("/api/models");
        if (!res.ok) throw new Error(String(res.status));
        const data: ModelsResponse = await res.json();
        models.value = data.models ?? [];
        embeddingModels.value = data.embedding_models ?? [];
        visionModels.value = data.vision_models ?? [];
        withheld.value = data.withheld ?? [];
        defaultModel.value = data.default ?? "";
        ollamaAwake.value = data.ollama_awake ?? true;
        reason.value = data.reason ?? "";
        fetchedAt = Date.now();
    } catch {
        error.value = true;
        reason.value = "";
    } finally {
        loading.value = false;
    }
}

/** Loads the catalog unless a fresh copy is already in (TTL) or a fetch is in
 *  flight (deduped). A failed attempt does not count as fresh — the next
 *  caller retries. */
function load(force = false): Promise<void> {
    const fresh = !force && !error.value
        && (models.value.length > 0 || embeddingModels.value.length > 0)
        && Date.now() - fetchedAt < TTL_MS;
    if (fresh) return Promise.resolve();
    if (inflight) return inflight;
    inflight = fetchModels().finally(() => {
        inflight = null;
    });
    return inflight;
}

/**
 * The model catalog of the GPU orchestrator (`GET /api/models`) for the pickers.
 * `loaded` marks warm models; `hint` carries per-model warnings.
 *
 * The catalog is split by capability, not by name: `models` are the chat models
 * (answering, metadata extraction), `embeddingModels` those that only embed,
 * and `visionModels` the chat models that can read images — the three slots of
 * a model configuration need exactly these three lists. Each is narrowed by
 * the installation's offer (`ModelOffer`), so the server sends all three.
 */
export function useModels() {
    return {
        models: readonly(models),
        embeddingModels: readonly(embeddingModels),
        visionModels: readonly(visionModels),
        withheld: readonly(withheld),
        defaultModel: readonly(defaultModel),
        ollamaAwake: readonly(ollamaAwake),
        loading: readonly(loading),
        error: readonly(error),
        reason: readonly(reason),
        load,
    };
}
