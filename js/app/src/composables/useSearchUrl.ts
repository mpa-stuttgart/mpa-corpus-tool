import { watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { watchDebounced } from "@vueuse/core";
import { useSearchStore } from "@/stores/search";
import { needsAdvanced } from "@/lib/query/bridge";

/**
 * The search query in the URL (docs/develop/query-language.md §9): one parameter, `?q=…`, holding the
 * CANONICAL serialization of the AST — not the raw input. A link therefore
 * reproduces the query the sender saw, and `parse -> serialize -> parse` keeps
 * it stable when the receiver edits it further.
 *
 * Sort order, page size and paging stay out of `q`; they are view state and the
 * list drives them through its own cursor.
 *
 * Arriving with filter clauses while the stored preference is simple opens the
 * advanced field for THIS navigation only (§8) — reading a shared link must not
 * silently rewrite someone's preference.
 */
export function useSearchUrl() {
    const route = useRoute();
    const router = useRouter();
    const search = useSearchStore();

    function adopt(raw: unknown) {
        const value = typeof raw === "string" ? raw : "";
        if (value === search.canonicalQuery) return;
        search.query = value;
        if (value && needsAdvanced(value, search.registry)) search.openAdvancedForUrl();
    }

    // A link opened in a running app (or the back button) still has to land.
    watch(() => route.query.q, adopt, { immediate: true });

    // Writing back is debounced and uses replace, so typing does not fill the
    // history with one entry per keystroke.
    watchDebounced(
        () => search.canonicalQuery,
        (value) => {
            const current = typeof route.query.q === "string" ? route.query.q : "";
            if (value === current) return;
            const query = { ...route.query };
            if (value) query.q = value;
            else delete query.q;
            void router.replace({ path: route.path, query });
        },
        { debounce: 300 },
    );
}
