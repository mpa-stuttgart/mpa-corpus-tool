import { defineStore } from "pinia";
import { computed, ref, watch, type ComputedRef, type Ref } from "vue";
import { useStorage } from "@vueuse/core";
import { i18n } from "@/i18n";
import {
    activeFilterCount,
    emptyFilterState,
    hasActiveFilters,
    toSearchParams,
    type FilterState,
} from "@/lib/filters";
import { RELEVANCE, type OrderKey } from "@/lib/order";
import { useFilters } from "@/composables/useFilters";
import {
    MODE_STORAGE_KEY,
    droppedBySimple,
    hasBlockingError,
    parseIn,
    registryFor,
    searchParams,
    toAdvanced,
    toSimple,
    urlQuery,
    type SearchMode,
} from "@/lib/query/bridge";

/**
 * What the query string reads as in the given mode: the AST every reader
 * shares and what is derived from it for the request, the URL and the hit
 * highlighting.
 */
function useParsedQuery(query: Ref<string>, effectiveMode: ComputedRef<SearchMode>,
                        registry: ComputedRef<ReturnType<typeof registryFor>>,
                        locale: ComputedRef<string>) {
    /** The parsed query — the one contract the UI and the backend read (§5). */
    const ast = computed(() =>
        parseIn(effectiveMode.value, query.value, registry.value, locale.value),
    );

    /** An `error` diagnostic (too many clauses, too deep) blocks execution (§10). */
    const blocked = computed(() => hasBlockingError(ast.value));

    /** `/api/search` parameters for the query part (filters ride along in advanced). */
    const searchRequestParams = computed(() =>
        searchParams(effectiveMode.value, query.value, ast.value),
    );

    /** The plain search words of the query — what the hit highlighting needs. */
    const textTerms = computed(() => toSimple(ast.value));

    /** The canonical query for the URL (`?q=`), serialized from the AST (§9). */
    const canonicalQuery = computed(() =>
        urlQuery(effectiveMode.value, query.value, ast.value, registry.value, locale.value),
    );

    /** How many filter clauses a switch to simple mode would drop (§8). */
    const advancedFilterCount = computed(() =>
        effectiveMode.value === "advanced" ? droppedBySimple(ast.value) : 0,
    );

    return { ast, blocked, searchRequestParams, textTerms, canonicalQuery, advancedFilterCount };
}

/**
 * The sources-browser search state: the query text, the filter selection and the
 * search mode. This is the store slice shared with the PDF list (step 3, which
 * reads {@link searchRequestParams}) and read by the agent hand-off (step 6,
 * which copies {@link query} and {@link filters} into the agent composer).
 *
 * Two modes behind ONE query string (docs/develop/query-language.md §0, §8):
 *
 * - `simple` — everything typed is full text; the filter badges do the filtering.
 * - `advanced` — the same string is parsed with the query grammar and rendered
 *   as blocks; the filter badges are folded into it on the switch.
 *
 * Both produce the same AST shape, so the interpretation line, the URL and the
 * backend see one contract either way. The mode is remembered per browser
 * (localStorage) — there is no server-side preference store (docs/develop/query-language.md §8).
 *
 * The agent composer keeps its *own* filter state — the hand-off clones this
 * one rather than sharing it — so the two can diverge after the hand-off.
 */
export const useSearchStore = defineStore("search", () => {
    const query = ref("");
    const filters = ref<FilterState>(emptyFilterState());
    /** Sort order for the sources list. Relevance while a keyword query is
     * present; without one it falls back to what the data set publishes as its
     * default (`/api/filters`, `default_order`) — see lib/order + usePdfList. */
    const order = ref<OrderKey>(RELEVANCE);

    // Default simple for a user with no stored preference (§8).
    const mode = useStorage<SearchMode>(MODE_STORAGE_KEY, "simple");
    /** A URL with filter clauses opens advanced for that visit only (§8). */
    const modeOverride = ref<SearchMode | null>(null);
    const effectiveMode = computed<SearchMode>(() => modeOverride.value ?? mode.value);

    // The filter vocabulary drives the registry's option lists, so the value
    // editors and the `unknown_enum_value` diagnostic know the real corpus.
    // It is fetched HERE and not only by the filter bar: that bar is hidden in
    // advanced mode, so a session that starts there never loaded a single
    // option — `typ:` then suggested nothing and every enum value counted as
    // unknown. One shared, idempotent fetch (see useFilters).
    const { data: filterData, load: loadFilterValues } = useFilters();
    void loadFilterValues();
    // One list, straight from the endpoint. It used to be four named option
    // lists spliced into four static entries plus a `year` bound plus whatever
    // a plugin had declared appended after them — the MPA's filter bar written
    // into the store of every deployment. Which fields exist, what they are
    // called, which values they hold and what their bounds are is one answer
    // now, and it moves when the adopted data set does.
    const registry = computed(() => registryFor(filterData.value?.fields ?? []));

    // The UI language decides how the query is WRITTEN — `jahr:` or `year:`,
    // `ODER` or `OR`. What it is parsed from is language-independent: every
    // spelling stays acceptable, so a shared link never breaks on a language.
    const locale = computed(() => String(i18n.global.locale.value));
    const parsed = useParsedQuery(query, effectiveMode, registry, locale);
    const { ast } = parsed;

    const activeCount = computed(() => activeFilterCount(filters.value));
    const hasFilters = computed(() => hasActiveFilters(filters.value));

    /** Filter selection mapped to `/api/search` params (simple mode only). */
    const filterParams = computed(() =>
        effectiveMode.value === "advanced" ? {} : toSearchParams(filters.value),
    );

    /** Clears the filter selection; leaves the query untouched (step 3 "Reset filters"). */
    function resetFilters() {
        filters.value = emptyFilterState();
    }

    /**
     * Switch the mode, carrying the query across (§8). simple -> advanced is
     * lossless and also folds the active badges into the query; the lossy
     * direction is the caller's decision — it must confirm first, because
     * filters are dropped.
     */
    function setMode(next: SearchMode) {
        if (next === effectiveMode.value) return;
        if (next === "advanced") {
            query.value = toAdvanced(query.value, filters.value, registry.value, locale.value);
            resetFilters();
        } else {
            query.value = toSimple(ast.value);
        }
        modeOverride.value = null;
        mode.value = next;
    }

    /**
     * Open advanced for THIS navigation without touching the stored preference —
     * used when a shared URL carries filter clauses (§8, last rule).
     */
    function openAdvancedForUrl() {
        if (mode.value === "advanced") return;
        modeOverride.value = "advanced";
    }

    // Editing the query by hand in the temporary advanced mode makes it the
    // user's own choice; leaving it empty drops back to the stored preference.
    watch(query, (value) => {
        if (modeOverride.value && !value.trim()) modeOverride.value = null;
    });

    return {
        query, filters, order, mode, effectiveMode, registry, locale, ...parsed,
        activeCount, hasFilters, filterParams, resetFilters, setMode, openAdvancedForUrl,
    };
});
