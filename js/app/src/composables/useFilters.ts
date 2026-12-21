import { readonly, ref } from "vue";
import type { OrderKey, SortOrder } from "@/lib/order";
import type { DeclaredField } from "@/lib/query/registry";

/** One selectable value of a filter, with its document count (`docs`). */
export interface FilterValue {
    value: string;
    /** Plain-text label for coded values (vocabulary); null when the code is shown as-is. */
    label: string | null;
    /** Inline SVG for this value, configured on its vocabulary row and
     *  sanitised by the backend before it is served (mpa_corpus.svg). Null
     *  where none is configured, which is the normal case. */
    icon?: string | null;
    docs: number;
}

/**
 * Shape of `GET /api/filters` — WHAT THIS CORPUS KNOWS about a file.
 *
 * It answered six named keys of the MPA's own (`doc_types`, `process`,
 * `material_groups`, `standards` and the two year bounds) beside a `fields`
 * list for whatever a plugin had contributed, so the endpoint whose job is to
 * say what the facts ARE asserted half of them itself. One list now: a field is
 * declared by the step that states it (`mpa_corpus.fields`), and this is what
 * the adopted data set declares — which is why the filter bar changes when the
 * data set does.
 */
export interface FiltersData {
    fields: DeclaredField[];
    /** The sort keys this data set can answer, in the order they are offered:
     *  the host's own (`name`, `length`) and one per sortable declared field.
     *  Published rather than mirrored in the client — half of it is a property
     *  of the data set, and a client deriving it would have a menu entry the
     *  server refuses on the day the two rules disagreed. */
    orders: SortOrder[];
    /** What a listing that names no order is sorted by: this state's first
     *  declared date, else its first number, else the report name. */
    default_order: OrderKey;
    /** How many files anything has stated a fact about, and how many there are
     *  — the progress line over the corpus. */
    meta_docs: number;
    total_docs: number;
}

// Module-level singleton: one fetch per data set, so the browser
// filter bar and the agent composer (step 6) share one fetch instead of each
// hitting the endpoint. `load()` is idempotent after the first success.
const data = ref<FiltersData | null>(null);
const loading = ref(false);
const error = ref(false);
let inFlight: Promise<void> | null = null;

async function fetchFilters(): Promise<void> {
    loading.value = true;
    error.value = false;
    try {
        const res = await fetch("/api/filters");
        if (!res.ok) throw new Error(String(res.status));
        data.value = (await res.json()) as FiltersData;
    } catch {
        error.value = true;
        data.value = null;
    } finally {
        loading.value = false;
        inFlight = null;
    }
}

/**
 * Available filter values and counts from `GET /api/filters`, fetched once and
 * shared across every consumer. Pass `force` to refetch after an error.
 */
export function useFilters() {
    function load(force = false): Promise<void> {
        if (data.value && !force) return Promise.resolve();
        if (inFlight) return inFlight;
        inFlight = fetchFilters();
        return inFlight;
    }

    return {
        data: readonly(data),
        loading: readonly(loading),
        error: readonly(error),
        load,
    };
}
