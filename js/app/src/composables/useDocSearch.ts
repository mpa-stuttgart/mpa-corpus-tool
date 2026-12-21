import { useSettingsStore } from "@/stores/settings";
import { factLine } from "@/lib/facts";
import type { HitFact } from "@/composables/usePdfList";
import { baseLabel, type DocRef } from "@/lib/references";

/**
 * Document lookup for the composer's `#` reference menu. Reuses `GET /api/search`
 * (the same endpoint as the sources browser): a query returns page-level hits,
 * which we fold to one entry per report; an empty query lists the corpus (used
 * as the global fallback when the chat has no cited sources yet).
 *
 * Deliberately transport-only — throttling and the "prefer cited sources, else
 * global" choice live in the menu, which owns the interaction state.
 */

interface SearchHit {
    filename: string;
    /** What the corpus DECLARES about the report: what it is called
     *  (`display="title"`) and what identifies it (`display="line"`). */
    titles: readonly HitFact[];
    facts: readonly HitFact[];
}

function toDocRef(hit: SearchHit): Omit<DocRef, "label"> & { label: string } {
    // What the corpus calls the report and what identifies it — its own
    // declaration (`display`), not this archive's `project` / `mpa_no` /
    // `doc_type`.
    const title = factLine(hit.titles);
    return {
        file: hit.filename,
        label: baseLabel({ file: hit.filename, title }),
        title,
        facts: hit.facts,
    };
}

export function useDocSearch() {
    const settings = useSettingsStore();

    /**
     * Documents matching `query` (empty → a slice of the whole corpus), one
     * entry per report, capped at `limit`. Returns [] on any transport error —
     * the menu simply shows nothing rather than surfacing a failure inline.
     */
    async function search(query: string, limit = 8): Promise<DocRef[]> {
        const q = query.trim();
        const params = new URLSearchParams({
            lang: settings.language,
            // Page hits repeat a report across pages; over-fetch, then dedupe to
            // `limit` distinct documents below.
            limit: String(q ? 40 : limit),
        });
        if (q) params.set("q", q);
        try {
            const res = await fetch(`/api/search?${params.toString()}`);
            if (!res.ok) return [];
            const data = (await res.json()) as { hits?: SearchHit[] };
            const seen = new Set<string>();
            const out: DocRef[] = [];
            for (const hit of data.hits ?? []) {
                if (seen.has(hit.filename)) continue;
                seen.add(hit.filename);
                out.push(toDocRef(hit));
                if (out.length >= limit) break;
            }
            return out;
        } catch {
            return [];
        }
    }

    return { search };
}
