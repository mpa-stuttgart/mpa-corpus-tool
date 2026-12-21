import { defineStore } from "pinia";
import { computed, ref, watch, type Ref } from "vue";
import type { ItemAddress } from "@/lib/citations";
import type { HitFact } from "@/composables/usePdfList";
import { useWorkbenchStore } from "./workbench";

export type SourcesMode = "all" | "sources";

/** One document cited by the agent, carrying its citation number and metadata.
 *  `place` is absent for a document-level citation (e.g. document_info metadata). */
export interface AgentSource extends ItemAddress {
    no: number;
    file: string;
    /** Where the citation points, IN WORDS — "S. 12", "Blatt Zugversuch",
     *  "Folie 4". Rendered by the type that owns the item, on the server, and
     *  shown here unchanged: it was an integer page and every list that
     *  displayed one wrote "Seite" in front of it, which is a word only a
     *  report can wear. Absent for a document-level citation. */
    place?: string;
    title?: string;
    /** What the corpus declares identifies the report (`display="line"`),
     *  labelled and in the declared order. */
    facts?: readonly HitFact[];
    /** The citation no longer points at what it quoted: the file has been
     *  re-read since this answer was written, and the corpus keeps one
     *  generation, so the earlier bytes are gone. Set by the backend on chat
     *  load (chat_history.mark_dead_citations) — never by the frontend, which
     *  cannot know when a message was written relative to a file changing. */
    dead?: boolean;
    /** The store holding the file no longer has it at all. */
    missing?: boolean;
    /** The words that matched at this place — what the list can say about a
     *  citation beyond where it points, since the registry keeps no passage. */
    matches?: string[];
    /** A passage, where a source carried one (older chats). */
    text?: string;
}

/**
 * One document among the sources of an answer, with the places the answer
 * cites in it (2026-09-26). The list shows THIS, not one row per citation:
 * six citations in three reports are three documents, and a person reading
 * sources wants to see three, each with its places under it. A document the
 * person attached to the question is one of these too — `given` — instead
 * of a second list above; attached but never cited, it has no places.
 */
export interface CitedGroup {
    /** What the group is keyed and scrolled by: the file, or for a source
     *  without one the number. */
    key: string;
    file: string;
    title?: string;
    facts?: readonly HitFact[];
    /** Attached to a prompt by the person (`#` mention, drag&drop). */
    given: boolean;
    /** By citation number; empty for a document attached but never cited. */
    places: AgentSource[];
}

/** A report the user attached to a prompt (`#` mention / drag&drop) — the INPUT
 *  side of the sources list, shown apart from the agent's cited finds. It carries
 *  no citation number and no place (metadata is document-level). */
export interface ReferencedSource {
    file: string;
    title?: string;
    facts?: readonly HitFact[];
}

/**
 * A single `sources[]` entry from `/api/agent` — the raw citation shape as the
 * backend actually emits it: the matched terms (`matches`) drive the PDF
 * highlight, the rest is report metadata. `text`/`score` are kept optional for
 * resilience against the older documented shape.
 */
export interface Source extends ItemAddress {
    no: number;
    file: string;
    /** Where it points, in the words of the type that owns the item. Absent
     *  for a document-level citation (metadata is tied to no place in the
     *  report). */
    place?: string;
    matches?: string[];
    /** What the corpus declares identifies the report (`display="line"`),
     *  labelled and in the declared order. It was four of this archive's own —
     *  `mpa_no`, `doc_type`, `project`, `customer` — named in the registry, in
     *  the store, in the dossier and in three components. */
    facts?: readonly HitFact[] | null;
    text?: string;
    score?: number;
    title?: string | null;
    /** Marked on chat load when the cited bytes are gone or the file is; see
     *  AgentSource. Absent on a live turn, where they cannot be stale yet. */
    dead?: boolean;
    missing?: boolean;
    /** Present only for a find_figures hit: the renderable picture. The answer
     *  renderer embeds it inline when the model writes `![…](quelle:N)`.
     *  Persisted with the chat, so a reloaded conversation still resolves it.
     *
     *  `item_type` says where the bytes come from (`pictureUrl`) and is absent
     *  for a crop, which is what every stored chat from before contributed
     *  pictures holds. `bbox` likewise: a picture that IS its file has no
     *  rectangle, and four zeroes would be a box somebody draws. */
    figure?: {
        figure_id: number;
        item_type?: string;
        image_key?: string;
        kind?: "figure" | "table";
        caption?: string | null;
        ref_no?: string | null;
        bbox?: number[];
    } | null;
}

/** The address out of a wire source: what the citation points at, at the
 *  granularity its content type defines. Absent fields are left absent — a
 *  chat stored before stage 7 has no address at all. */
function address(source: ItemAddress): ItemAddress {
    return {
        ...(source.file_id != null ? { file_id: source.file_id } : {}),
        ...(source.file_version != null ? { file_version: source.file_version } : {}),
        ...(source.item_type ? { item_type: source.item_type } : {}),
        ...(source.item_id != null ? { item_id: source.item_id } : {}),
        ...(source.locator ? { locator: source.locator } : {}),
    };
}

/** One list entry per citation, ordered by citation number. */
function toSources(sources: readonly Source[]): AgentSource[] {
    return [...sources]
        .sort((a, b) => a.no - b.no)
        .map((q) => ({
            no: q.no,
            file: q.file,
            place: q.place ?? undefined,
            title: q.title ?? undefined,
            facts: q.facts ?? undefined,
            dead: q.dead === true,
            missing: q.missing === true,
            matches: q.matches?.length ? [...q.matches] : undefined,
            text: q.text || undefined,
            ...address(q),
        }));
}

/**
 * The sources of an answer by document, in the order the answer introduces
 * them (first citation first), the attached-but-uncited documents last in
 * the order they were attached. A later citation may know more about its
 * document than the first did (the facts arrive a moment after), so a group
 * takes what it lacks from every place that joins it.
 */
export function groupSources(
    cited: readonly AgentSource[],
    attached: readonly ReferencedSource[],
): CitedGroup[] {
    const out: CitedGroup[] = [];
    const byKey = new Map<string, CitedGroup>();
    for (const s of cited) {
        const key = s.file || `#${s.no}`;
        let group = byKey.get(key);
        if (!group) {
            group = {
                key,
                file: s.file,
                title: s.title,
                facts: s.facts,
                given: false,
                places: [],
            };
            byKey.set(key, group);
            out.push(group);
        } else {
            group.title ??= s.title;
            group.facts ??= s.facts;
        }
        group.places.push(s);
    }
    for (const r of attached) {
        const group = byKey.get(r.file);
        if (group) {
            group.given = true;
            group.title ??= r.title;
            group.facts ??= r.facts;
            continue;
        }
        const fresh: CitedGroup = {
            key: r.file,
            file: r.file,
            title: r.title,
            facts: r.facts,
            given: true,
            places: [],
        };
        byKey.set(r.file, fresh);
        out.push(fresh);
    }
    return out;
}

/** Which tab the sources column shows, and when an answer counts as having
 *  sources at all. */
function useSourcesMode(agentSources: Ref<AgentSource[]>, promptSources: Ref<ReferencedSource[]>) {
    /**
     * The answer has sources while the agent has produced (or been given) some
     * AND its column is open. Closing the agent drops the panel back to the
     * holdings; reopening restores the sources — they are kept, not discarded.
     */
    const agentActive = computed(
        () =>
            (agentSources.value.length > 0 || promptSources.value.length > 0) &&
            useWorkbenchStore().columns.agent.open,
    );

    /**
     * Which tab the column shows while an answer has sources: the answer's
     * sources, or the whole holdings (2026-10-30). One column with two tabs —
     * the sources of an answer used to replace the holdings outright
     * (2026-09-26, "Es muss nur Quellen dieser Antwort geben"), so a person
     * reading an answer could not look up the project beside it without
     * closing the chat. The answer's sources are what a fresh answer and a
     * citation click show; the holdings are one press away.
     */
    const mode = ref<SourcesMode>("sources");

    /** What the column shows: the chosen tab while an answer has sources,
     *  the holdings otherwise. */
    const effectiveMode = computed<SourcesMode>(() =>
        agentActive.value ? mode.value : "all",
    );

    function setMode(next: SourcesMode) {
        mode.value = next;
    }

    // An answer that starts having sources shows them first.
    watch(agentActive, (active) => {
        if (active) mode.value = "sources";
    }, { flush: "sync" });
    return { agentActive, mode, effectiveMode, setMode };
}

/**
 * Sources-browser state shared by the column header actions and the list body:
 * which list it shows and the agent's cited sources (fed by the chat, step 6) — one
 * entry per citation, which the list shows by document ({@link groupSources}).
 */
export const useSourcesStore = defineStore("sources", () => {
    const agentSources = ref<AgentSource[]>([]);
    // Reports the user attached to prompts across the visible conversation (deduped
    // by file). The "referenced" section of sources mode — inputs, not finds.
    const promptSources = ref<ReferencedSource[]>([]);

    /**
     * What the holdings list is currently showing — the count and at which
     * level it was counted (projects while listing, hits once a query ranks
     * pages). The header of the column reads it; the LIST owns it, because the
     * count is a property of the answer that came back, not of the query that
     * was asked. `null` while nothing has come back yet.
     */
    const listing = ref<{ count: number; docLevel: boolean } | null>(null);

    function setListing(next: { count: number; docLevel: boolean } | null) {
        listing.value = next;
    }

    // A citation to scroll into view (set by a citation click). The nonce makes
    // repeated clicks on the same citation re-trigger the scroll watcher.
    const scrollTarget = ref<{ no: number; nonce: number } | null>(null);
    let scrollNonce = 0;

    const { agentActive, mode, effectiveMode, setMode } = useSourcesMode(agentSources, promptSources);

    /**
     * A file the reader asked to find in the holdings' tree ("reveal in file
     * tree"): its project, the folders above it, and a nonce so the same file
     * asked twice scrolls twice. The list opens the way and scrolls to it.
     */
    const treeReveal = ref<{
        fileId: number;
        projectId: number;
        projectName: string | null;
        ancestors: number[];
        nonce: number;
    } | null>(null);

    /** Show the holdings tab, unfolded, and ask the list to reveal a file in
     *  its project's tree. */
    function revealInTree(target: {
        fileId: number;
        projectId: number;
        projectName?: string | null;
        ancestors?: readonly number[];
    }) {
        mode.value = "all";
        useWorkbenchStore().revealColumn("sources");
        treeReveal.value = {
            fileId: target.fileId,
            projectId: target.projectId,
            projectName: target.projectName ?? null,
            ancestors: [...(target.ancestors ?? [])],
            nonce: ++scrollNonce,
        };
    }

    /** What the list shows: the documents, each with its places. */
    const groups = computed<CitedGroup[]>(() =>
        groupSources(agentSources.value, promptSources.value));

    /** Replace the agent's cited sources (called by the chat when `sources` arrive). */
    function setAgentSources(sources: readonly Source[]) {
        // The list follows by itself (effectiveMode) and nothing more. Until
        // 2026-09-07 the first arrival also COLLAPSED this column when the
        // conversation had the foreground — the reasoning being that new
        // evidence must not cover the conversation that produced it. It read
        // as the opposite: the moment the agent found its first source, the
        // place that shows what it found folded itself away. What the
        // reasoning was really protecting is the width, and that is preserved
        // by not EXPANDING — which is still the rule; expanding is reserved for
        // an explicit citation click (revealSource).
        agentSources.value = toSources(sources);
    }

    /**
     * Fold freshly found sources into the panel mid-stream: a turn's tool results
     * stream in as the agent searches, before the final answer, so the Fundstellen
     * fill live instead of all appearing at once at the end. Merged by citation
     * number (the number is stable across the turn via the backend registry; a
     * fuller later record keeps its fields).
     */
    function mergeAgentSources(sources: readonly Source[]) {
        if (!sources.length) return;
        // The first finds of an answer are shown as they come.
        if (!agentSources.value.length) mode.value = "sources";
        const byNo = new Map<number, AgentSource>();
        for (const s of agentSources.value) byNo.set(s.no, s);
        for (const s of toSources(sources)) {
            const prev = byNo.get(s.no);
            byNo.set(s.no, {
                no: s.no,
                file: s.file || prev?.file || "",
                place: s.place ?? prev?.place,
                title: s.title ?? prev?.title,
                facts: s.facts ?? prev?.facts,
                matches: s.matches ?? prev?.matches,
                text: s.text ?? prev?.text,
                ...address({ ...prev, ...address(s) }),
            });
        }
        agentSources.value = [...byNo.values()].sort((a, b) => a.no - b.no);
    }

    /** Replace the referenced (user-attached) reports. Quiet — unlike a citation
     *  click it does not seize the layout: it fills the "referenced" section of
     *  the answer's sources without popping the panel open on every prompt. */
    function setPromptSources(refs: readonly ReferencedSource[]) {
        // Dedupe by file (a report referenced across several turns lists once).
        const seen = new Set<string>();
        const out: ReferencedSource[] = [];
        for (const r of refs) {
            if (seen.has(r.file)) continue;
            seen.add(r.file);
            out.push(r);
        }
        promptSources.value = out;
    }

    function clearAgentSources() {
        agentSources.value = [];
        promptSources.value = [];
        scrollTarget.value = null;
    }

    /** Drop only the found sources (keep the referenced inputs) — called when a
     *  fresh research turn starts, whose citation numbering restarts at 1, so the
     *  live {@link mergeAgentSources} does not stack new finds onto the previous
     *  turn's now-stale numbers. A resume (cumulative registry) leaves them. */
    function resetAgentSources() {
        agentSources.value = [];
        scrollTarget.value = null;
    }

    /**
     * Bring a cited source into view (a citation was clicked): reveal the column
     * and ask the list to scroll the entry with this citation number into view.
     */
    function revealSource(no: number) {
        if (!agentSources.value.some((s) => s.no === no)) return;
        // Revealed, not activated: the click came from the chat and opened a
        // report, and those two are what must stay on screen when the window
        // has no room for a third column (see revealColumn).
        useWorkbenchStore().revealColumn("sources");
        mode.value = "sources";
        scrollTarget.value = { no, nonce: ++scrollNonce };
    }

    return {
        agentSources,
        promptSources,
        groups,
        agentActive,
        mode,
        effectiveMode,
        setMode,
        scrollTarget,
        treeReveal,
        revealInTree,
        listing,
        setListing,
        setAgentSources,
        mergeAgentSources,
        resetAgentSources,
        setPromptSources,
        clearAgentSources,
        revealSource,
    };
});
