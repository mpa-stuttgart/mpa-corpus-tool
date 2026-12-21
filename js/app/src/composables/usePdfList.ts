import { computed, readonly, ref, toValue, type MaybeRefOrGetter } from "vue";
import { watchDebounced } from "@vueuse/core";
import { useSettingsStore } from "@/stores/settings";
import { RELEVANCE, type OrderKey } from "@/lib/order";

/**
 * One fact a hit row says about the report it came from, already labelled.
 *
 * WHICH facts is the data set's declaration (`mpa_corpus.fields`,
 * `display="line"`), so the server sends the name with the value and nothing
 * here has to look one up. It was five named fields of the MPA's — `mpa_no`,
 * `doc_type`, `project`, `year`, `customer` — typed here, selected by name in
 * eight SELECTs, and rendered by two components that each picked a different
 * two of them.
 */
export interface HitFact {
    id: string;
    /** Name per locale, from the declaration. */
    name: Record<string, string>;
    value: string;
    /** The vocabulary group its values come from, where it has one — what lets
     *  a row find the icon configured for this value. Empty otherwise. */
    vocabulary?: string;
}

/** One hit from `GET /api/search` (`hits[]`), doc- or page-level. */
export interface SearchHit {
    filename: string;
    storage_ref: string;
    path: string | null;
    /** What this report is CALLED where its file name is not what a person
     *  would call it (`display="title"`), and what identifies it
     *  (`display="line"`). Both are the data set's own declaration. */
    titles: readonly HitFact[];
    facts: readonly HitFact[];
    doc_parts: number | null;
    doc_part_type: string | null;
    snippet: string | null;
    score: number;
    /** What the hit points at (stage 7): the file, the generation, the item and
     *  the item's locator. Absent only for a corpus that has not been
     *  re-projected — every hit the search produces carries one. */
    file_id?: number;
    file_version?: number;
    item_type?: string;
    item_id?: number;
    locator?: Record<string, unknown>;
    /** The project this file belongs to, and how many files it holds. A
     *  document listing lists PROJECTS — one row per report — so the row can
     *  say that the report is not alone and open the tree below it. Absent on
     *  page-level hits, which address a file and not a project. */
    project_id?: number;
    project_name?: string;
    file_count?: number;
    /** Where the file sits INSIDE its project (`messwerte/zugversuch.csv`) —
     *  what tells two files of the same name in two projects apart. */
    path_in_project?: string;
}

/** Page-level hits grouped by FILE: one file, its matching parts. */
export interface SearchGroup {
    /** The first hit for this file — carries the report metadata. */
    doc: SearchHit;
    /** Real text matches for this file (filename-only hits excluded). */
    matches: SearchHit[];
}

/**
 * The files of one project that matched, in the order their best hit came
 * back.
 *
 * A hit used to be grouped by file name, which was right while a project was
 * a single PDF and became wrong the moment it stopped being one: five files
 * called `zugversuch.csv` in five projects collapsed into one card, and a
 * match in a manuscript claimed a place beside the report it belongs to. So
 * the unit of the list is the project, and the file is named inside it.
 */
export interface ProjectGroup {
    /** The project's identity and, where a matching file carried them, the
     *  report's metadata for the header. */
    project: SearchHit;
    files: SearchGroup[];
}

interface SearchResponse {
    query: string;
    hits: SearchHit[];
    doc_level: boolean;
    doc_total: number | null;
    hints: string[];
    order: string;
    /** Opaque token for the next page, or null when the list is exhausted. */
    next_cursor: string | null;
}

/** Page sizes per mode — the backend caps at 50 (search) / 100 (list). */
const SEARCH_LIMIT = 50;
const LIST_LIMIT = 60;

interface PdfListInput {
    /**
     * The query part of the request: `q=…` in simple mode, `ast=…` (the parsed
     * query language) in advanced mode — see stores/search `searchRequestParams`.
     * Empty → filter-only or list-all.
     */
    queryParams: MaybeRefOrGetter<Record<string, string>>;
    /** Active filters already mapped to `/api/search` params (see toSearchParams). */
    filterParams: MaybeRefOrGetter<Record<string, string>>;
    /** Sort order; relevance falls back to the data set's default when
     *  there is no query — the server decides which that is. */
    order: MaybeRefOrGetter<OrderKey>;
    /** Blocked query (an `error` diagnostic, spec §10): show nothing, ask nothing. */
    blocked?: MaybeRefOrGetter<boolean>;
}

/**
 * Continuous, debounced driver for the "all PDFs" list with cursor-based
 * infinite scroll. Reacts to the shared query, filter selection, sort order and
 * UI language and calls `GET /api/search`:
 *
 * - non-empty query → page-level hits (with `>>…<<` snippets);
 * - empty query + active filters → document-level listing;
 * - empty query + no filters → the whole corpus (the backend lists all now).
 *
 * Pagination is driven by the opaque `next_cursor` the backend returns. The
 * cursor carries the resolved query (incl. the computed synonym/variant terms),
 * the filters and the order, so {@link loadMore} appends the exact next page.
 * {@link load} starts a fresh result set (page 1) whenever an input changes.
 */
export function usePdfList(input: PdfListInput) {
    const settings = useSettingsStore();
    const hits = ref<SearchHit[]>([]);
    const docTotal = ref<number | null>(null);
    const docLevel = ref(true);
    const hints = ref<string[]>([]);
    const loading = ref(false); // first page (replaces the list)
    const loadingMore = ref(false); // appending a further page
    const error = ref(false);
    const nextCursor = ref<string | null>(null);
    const hasMore = computed(() => nextCursor.value !== null);

    // Guards against an out-of-order response overwriting a newer one when the
    // user keeps typing/filtering while a request is still in flight. loadMore
    // ties itself to the same seq so a fresh load supersedes a pending append.
    let requestSeq = 0;

    function freshParams(): URLSearchParams {
        const queryPart = toValue(input.queryParams);
        const filters = toValue(input.filterParams);
        const order = toValue(input.order);
        const params = new URLSearchParams({ ...filters, ...queryPart });
        // `q` is a keyword search; `ast` may be one too, but a query that holds
        // only filter clauses lists documents — the backend decides that from
        // the compiled text, so page-level limits apply whenever either is set.
        const searching = Boolean(queryPart.q || queryPart.ast);
        params.set("limit", String(searching ? SEARCH_LIMIT : LIST_LIMIT));
        // A listing has no score, so `relevance` means this data set's own
        // default — its first declared date, else its first number, else the
        // report name (it was the constant `date`, which meant the year). Which
        // one that is, the SERVER knows without being told, so the parameter is
        // left off rather than filled in from `/api/filters`: that answer may
        // not have arrived yet when the first list loads, and a first page
        // sorted by name that reshuffles a moment later is worse than no
        // parameter at all.
        if (searching || order !== RELEVANCE) params.set("order", order);
        params.set("lang", settings.language);
        return params;
    }

    async function load() {
        const seq = ++requestSeq;
        if (toValue(input.blocked ?? false)) {
            // The query cannot be executed (caps of §10). Clear the list and let
            // the diagnostics under the field do the talking — no request, no
            // error banner.
            hits.value = [];
            docTotal.value = null;
            hints.value = [];
            nextCursor.value = null;
            loading.value = false;
            return;
        }
        loading.value = true;
        error.value = false;
        try {
            const res = await fetch(`/api/search?${freshParams().toString()}`);
            if (!res.ok) throw new Error(String(res.status));
            const data: SearchResponse = await res.json();
            if (seq !== requestSeq) return; // superseded by a newer request
            hits.value = data.hits ?? [];
            docTotal.value = data.doc_total ?? null;
            docLevel.value = data.doc_level;
            hints.value = data.hints ?? [];
            nextCursor.value = data.next_cursor ?? null;
        } catch {
            if (seq !== requestSeq) return;
            error.value = true;
            hits.value = [];
            docTotal.value = null;
            hints.value = [];
            nextCursor.value = null;
        } finally {
            if (seq === requestSeq) loading.value = false;
        }
    }

    async function loadMore() {
        if (loadingMore.value || loading.value || nextCursor.value === null) return;
        const seq = requestSeq; // tie to the current result set
        const cursor = nextCursor.value;
        loadingMore.value = true;
        try {
            const res = await fetch(`/api/search?cursor=${encodeURIComponent(cursor)}`);
            if (!res.ok) throw new Error(String(res.status));
            const data: SearchResponse = await res.json();
            if (seq !== requestSeq) return; // a fresh load replaced the list
            hits.value = [...hits.value, ...(data.hits ?? [])];
            nextCursor.value = data.next_cursor ?? null;
        } catch {
            // Keep what we have; the next scroll near the end retries.
        } finally {
            if (seq === requestSeq) loadingMore.value = false;
        }
    }

    // Continuous search: react to query/filter/order/language changes, debounced
    // and rate-limited (maxWait) so fast typing does not flood the backend.
    watchDebounced(
        () => [
            toValue(input.queryParams),
            toValue(input.filterParams),
            toValue(input.order),
            toValue(input.blocked ?? false),
            settings.language,
        ],
        load,
        { debounce: 250, maxWait: 1000, deep: true },
    );

    return {
        hits: readonly(hits),
        docTotal: readonly(docTotal),
        docLevel: readonly(docLevel),
        hints: readonly(hints),
        loading: readonly(loading),
        loadingMore: readonly(loadingMore),
        error: readonly(error),
        hasMore,
        load,
        loadMore,
    };
}
