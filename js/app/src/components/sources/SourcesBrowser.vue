<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { onKeyStroke, useIntersectionObserver, useMediaQuery } from "@vueuse/core";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import SourceRow from "./SourceRow.vue";
import ProjectTree from "./ProjectTree.vue";
import SourceGroup from "./SourceGroup.vue";
import SearchResultGroup from "./SearchResultGroup.vue";
import SortSelect from "./SortSelect.vue";
import { Braces, Building2, FolderOpen, X } from "@lucide/vue";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Tooltip, TooltipContent, TooltipHint, TooltipTrigger } from "@/components/ui/tooltip";
import { TooltipButton } from "@/components/ui/button";
import SearchInput from "@/components/search/SearchInput.vue";
import QueryField from "@/components/search/QueryField.vue";
import QueryNotes from "@/components/search/QueryNotes.vue";
import QueryHelp from "@/components/search/QueryHelp.vue";
import FilterBar from "@/components/filters/FilterBar.vue";
import { usePdfList, type ProjectGroup, type SearchHit } from "@/composables/usePdfList";
import { factLine } from "@/lib/facts";
import { useSearchUrl } from "@/composables/useSearchUrl";
import { toFilterState } from "@/lib/query/bridge";
import { fieldName, getField } from "@/lib/query/registry";
import { groupByProject } from "@/lib/groupHits";
import { useSourcesStore } from "@/stores/sources";
import { useToursStore } from "@/stores/tours";
import type { AgentSource, CitedGroup, SourcesMode } from "@/stores/sources";
import { useSearchStore } from "@/stores/search";
import { useAgentStore } from "@/stores/agent";
import { setDocDragData } from "@/lib/dragDoc";
import { useViewerStore } from "@/stores/viewer";
import { useAgent } from "@/composables/useAgent";
import { useProjectTree } from "@/composables/useProjectTree";
import { useProjectGroups } from "@/composables/useProjectGroups";
import { sectionsByGroup } from "./holdingsByGroup";
import { type FileNode } from "@/stores/projects";
import { useWorkbenchStore } from "@/stores/workbench";

const { t, locale } = useI18n();
const sources = useSourcesStore();
const tours = useToursStore();
const search = useSearchStore();
const agent = useAgentStore();
const viewer = useViewerStore();
const workbench = useWorkbenchStore();

/** Open a cited source — exactly as the number in the answer opens it. The
 *  agent owns the answer, and the answer holds the sentence the source stands
 *  behind; this list opened the same source without even its words, so a
 *  click here showed a bare page where a click on the number lit the claim. */
function openAgentSource(source: AgentSource) {
    useAgent().openCitation(source.no);
}

// Ctrl/Cmd+F focuses the search field when the sources column is the one in use,
// overriding the browser find. Only when the field is present (holdings mode).
const searchInput = ref<InstanceType<typeof SearchInput> | null>(null);
onKeyStroke("f", (e) => {
    if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey) return;
    if (workbench.activeColumn !== "sources") return;
    // Whichever field is on screen — the plain one or the block field.
    const field = searchInput.value ?? queryField.value;
    if (!field) return;
    e.preventDefault();
    field.focus();
});

const { hits, docTotal, docLevel, hints, loading, loadingMore, error, hasMore, load, loadMore } =
    usePdfList({
        queryParams: () => search.searchRequestParams,
        filterParams: () => search.filterParams,
        order: () => search.order,
        blocked: () => search.blocked,
    });

onMounted(load);

// --- Query mode (docs/develop/query-language.md §7, §8) ---------------------------------------------
// The same field in two shapes: a plain input in standard mode, the block field
// in query mode. The toggle sits next to the field as an icon (a row of its own
// would cost a line on every search, for a control used once); the lossy
// direction — query -> standard drops the filter clauses and the scoped terms —
// asks first, and only then takes that line.
const queryField = ref<InstanceType<typeof QueryField> | null>(null);
const helpOpen = ref(false);
const confirmSimple = ref(false);

const advanced = computed(() => search.effectiveMode === "advanced");

// The query lives in the URL (§9), so a search is shareable and bookmarkable.
useSearchUrl();

// Mobile (§11): the text field is a desktop power-user affordance — on a narrow
// viewport the filter badges are the way in, so the mode toggle is not offered.
// An already-stored advanced preference still renders its blocks; tapping one
// opens the same value editor, which is what the spec asks for there.
const wideViewport = useMediaQuery("(min-width: 640px)");

function switchMode(next: "simple" | "advanced") {
    if (next === "simple" && search.advancedFilterCount > 0 && !confirmSimple.value) {
        confirmSimple.value = true;
        return;
    }
    confirmSimple.value = false;
    search.setMode(next);
    // The advanced search explains itself the first time somebody switches to
    // it. Here and not on a watcher over the mode: this is the gesture that
    // asked for it, and the stored preference can also arrive from a URL or
    // from the last visit, where nobody asked anything.
    if (next === "advanced") void tours.request("query");
}

/** Result count for the interpretation line — hits, or the document total. */
const resultCount = computed(() => {
    if (loading.value) return null;
    return docTotal.value ?? hits.value.length;
});

// The same count, handed to the column header — it is the one line that says
// how much this column is holding, and it belongs beside the column's name
// rather than only inside the advanced mode's interpretation line. Reported
// from HERE because the answer is what carries it (`doc_level` says at which
// level it was counted); the header has no query and no request of its own.
watch(
    [resultCount, docLevel],
    ([count, atDocLevel]) => {
        sources.setListing(count === null ? null : { count, docLevel: atDocLevel });
    },
    { immediate: true },
);
onUnmounted(() => sources.setListing(null));

/**
 * Clickable examples of the empty state (§7.7), built from the real registry and
 * spelled in the UI language — an example a user cannot type back is no example.
 */
const EXAMPLES = computed(() => {
    const name = (key: string) => {
        const field = getField(search.registry, key);
        return field ? fieldName(field, String(locale.value)) : key;
    };
    return [
        `schweißen ${name("year")}:>2010`,
        `${name("doc_type")}:Bericht ${name("standard")}:*`,
        '"ultraschall" -laser',
        `${name("title")}:zugversuch`,
        `/1\\.4\\d{3}/ ${name("year")}:2000..2010`,
    ];
});

function useExample(example: string) {
    search.query = example;
}

// Page-level results grouped by project, and inside it by file — the rule and
// the reason are in the function, with the tests that hold it to them.
const groups = computed<ProjectGroup[]>(() => groupByProject(hits.value));

function openHit(hit: SearchHit, terms: string[] = []) {
    const highlight = terms.length ? terms : undefined;
    // Same decision as for a citation, in the same place: what opens a hit is
    // the viewer that owns its kind of part.
    if (hit.item_type) viewer.openItem(hit.filename, hit, highlight);
    else viewer.openDocument(hit.filename, highlight, hit.file_id);
}
/* --- the project behind a row ------------------------------------------------
 *
 * A listing row is a PROJECT: the report, and below it whatever else the
 * project holds. The tree is fetched on the first expand and kept, because the
 * common gesture is opening two or three of them and comparing.
 */
const projectTree = useProjectTree();
// Module-level (useProjectTree): the column folds to its rail and comes back,
// and an opened project is still open.
const expanded = projectTree.expandedProjects;

/* --- the group behind a row ----------------------------------------------------
 *
 * When the projects a person sees come from more than one group, the listing
 * is divided under the group names (holdingsByGroup.ts); with one group it is
 * the plain list it always was.
 */
const projectGroups = useProjectGroups();
onMounted(() => void projectGroups.load());
const listSections = computed(() => {
    const sections = sectionsByGroup(hits.value, projectGroups.groupOf.value);
    return {
        grouped: sections !== null,
        sections: sections ?? [{ group: null, rows: hits.value.map((item, index) => ({ item, index })) }],
    };
});

function toggleProject(hit: SearchHit) {
    const id = hit.project_id;
    if (id == null) return;
    const next = new Set(expanded.value);
    if (next.has(id)) {
        next.delete(id);
    } else {
        next.add(id);
        // The way to the file the viewer shows is opened, so it is marked
        // where it sits; everything else stays closed.
        const info = viewer.docInfo;
        if (info?.project_id === id && info.ancestors?.length) {
            void projectTree.openPath(id, info.ancestors);
        } else {
            void projectTree.load(id);
        }
    }
    expanded.value = next;
}

/** The file the viewer shows, by id — opened from a tree, or cited. */
const openFileId = computed<number | null>(() => {
    if (!workbench.columns.document.open) return null;
    if (viewer.fileTarget) return viewer.fileTarget.id;
    return viewer.target ? (viewer.docInfo?.id ?? null) : null;
});

/* --- reveal in file tree -------------------------------------------------------
 *
 * The reader's "reveal in file tree" (2026-10-30): the project holding the open
 * file opens, the folders above the file open, and the list scrolls to it. A
 * project the loaded listing does not hold — another page of it, filtered out,
 * or a keyword search, whose rows are pages — is pinned above the list, with
 * its tree, until it is put away.
 */
const pinned = ref<{ projectId: number; name: string | null } | null>(null);

async function scrollToTreeFile(fileId: number) {
    // The levels arrive and nest one render after another; give the tree a
    // few frames to draw the row before giving up.
    for (let frame = 0; frame < 20; frame++) {
        await nextTick();
        const root = listScroll.value?.$el as HTMLElement | undefined;
        const row = root?.querySelector<HTMLElement>(`[data-tree-file="${fileId}"]`);
        if (row) {
            row.scrollIntoView({ block: "center", behavior: "smooth" });
            return;
        }
        await new Promise((resolve) => requestAnimationFrame(resolve));
    }
}

// Immediate, and the request is taken when handled: from the folded rail the
// list mounts only once the column unfolds, after the request was made.
watch(
    () => sources.treeReveal,
    async (target) => {
        if (!target) return;
        sources.treeReveal = null;
        const listed = docLevel.value
            && hits.value.some((hit) => hit.project_id === target.projectId);
        if (listed) {
            pinned.value = null;
            expanded.value = new Set([...expanded.value, target.projectId]);
        } else {
            pinned.value = { projectId: target.projectId, name: target.projectName };
        }
        await projectTree.openPath(target.projectId, target.ancestors);
        await scrollToTreeFile(target.fileId);
    },
    { immediate: true },
);

/** Open a file from a tree — whoever claims its type draws it, reports
 *  included.
 *
 *  This used to branch: a report went to the built-in reader and everything
 *  else to a plugin. The admin page draws the same trees and asked a different
 *  question once, so the same report opened two different ways. Now there is
 *  no question and no way to ask one — every viewer is a plugin's. */
function openTreeFile(node: FileNode) {
    viewer.openFile(node);
}

// The reference identity of a search hit, carried when the row is dragged
// into the composer. Dragging is the one way a report gets there: the
// "add" button that stood in every row said the same thing twice and was
// dropped (2026-09-26).
function docFromHit(hit: SearchHit) {
    return {
        file: hit.filename,
        title: factLine(hit.titles),
        facts: hit.facts,
    };
}
// Dragging a report row: carry its identity so a drop on the composer adds it
// as a reference (see the composer's drop handler).
function dragHitToAgent(event: DragEvent, hit: SearchHit) {
    setDocDragData(event, docFromHit(hit));
}
// The same drag off a CITED source in sources mode — a source is a report row
// too, whichever list it stands in.
function dragSourceToAgent(event: DragEvent, source: AgentSource) {
    setDocDragData(event, { file: source.file, title: source.title });
}
function dragGroupToAgent(event: DragEvent, group: CitedGroup) {
    setDocDragData(event, { file: group.file, title: group.title });
}
/** The document row of a group: open it at its first cited place, or — for a
 *  document attached to the question but never cited — at its start. */
function openGroup(group: CitedGroup) {
    const first = group.places[0];
    if (first) openAgentSource(first);
    else viewer.openDocument(group.file);
}
/**
 * Somebody reaching for the search — the trigger for the holdings tour.
 *
 * Every control in this head counts, with one exception: the hand-off button
 * stands in the row but leads OUT of this column. Pressing it is not asking how
 * to search, and the tour it used to start took the screen at the very moment
 * the press was opening the agent — which is why the agent's own tour never
 * ran from here, and only from the mark in the rail (2026-09-07).
 * `data-tour` is the marker because the button already carries it.
 */
function reachedForSearch(event: Event) {
    const from = event.target as Element | null;
    if (from?.closest?.('[data-tour="sources.handover"]')) return;
    void tours.request("sources");
}

function handoffToAgent() {
    // The agent composer owns filter badges, not a query language: hand it the
    // search words plus whatever of the query its badges can hold. What cannot
    // be expressed there (negated or OR-ed filters) stays behind — the composer
    // would otherwise show a filter that means something else.
    if (!advanced.value) {
        agent.handoffFromSearch(search.query, search.filters);
        return;
    }
    const { state } = toFilterState(search.ast.root);
    agent.handoffFromSearch(search.textTerms, state);
}

// Bring a cited document into view when a chat citation is clicked. The store
// has already switched to sources mode; the document holding the place unfolds
// on `revealNo` (SourceGroup) in the same flush. Scroll its row into the
// sources-mode viewport once it has rendered.
const sourcesScroll = ref<InstanceType<typeof ScrollArea> | null>(null);
watch(
    () => sources.scrollTarget,
    async (target) => {
        if (!target) return;
        await nextTick();
        const root = sourcesScroll.value?.$el as HTMLElement | undefined;
        const el = root?.querySelector<HTMLElement>(`[data-source-nr="${target.no}"]`);
        el?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    },
);

// Infinite scroll: watch a sentinel at the end of the list within the scroll
// viewport. When it comes near, pull the next cursor page. The reka-ui viewport
// is the scroll root — resolve it reactively, since the ScrollArea only mounts
// once the first page has arrived (before that the list shows a skeleton/empty
// state), i.e. AFTER onMounted has already run.
const listScroll = ref<InstanceType<typeof ScrollArea> | null>(null);
const viewport = ref<HTMLElement | null>(null);
const sentinel = ref<HTMLElement | null>(null);
watch(
    listScroll,
    (sa) => {
        viewport.value =
            (sa?.$el as HTMLElement | undefined)?.querySelector<HTMLElement>(
                '[data-slot="scroll-area-viewport"]',
            ) ?? null;
    },
    { immediate: true },
);
useIntersectionObserver(
    sentinel,
    ([entry]) => {
        if (entry?.isIntersecting) loadMore();
    },
    { root: viewport, rootMargin: "300px" },
);

/** Whether to show the initial skeleton (first load, nothing yet). */
const showInitialSkeleton = computed(() => loading.value && hits.value.length === 0);

// ---- Selection: mirror the open document into the list -------------------
// The row for the currently open document is styled as selected. When several
// entries point at the same document, the one whose page is nearest the page in
// view wins — so scrolling the PDF moves the selection between that document's
// entries. Gated on the PDF column being open: closing the viewer clears the
// selection (the target document is remembered but nothing is on screen).
const openFile = computed(() =>
    workbench.columns.document.open ? (viewer.target?.file ?? null) : null,
);

/** Citation number (sources mode) of the entry the viewer is showing.
 *
 * By ADDRESS. It was the entry whose page number was nearest `currentPage`,
 * which meant a list of citations could only mark one into something that has
 * pages — and it compared against a number no reader had moved since the
 * reader became the PDF plugin's, so what it actually marked was the entry the
 * report was opened at. That is what it marks now, exactly and by name. */
const selectedSourceNo = computed(() => {
    const file = openFile.value;
    if (!file) return null;
    return sources.agentSources.find(
        (s) => s.file === file && viewer.showingItem(s))?.no ?? null;
});
</script>

<template>
    <div class="flex h-full flex-col">
        <!-- Two tabs while an answer has sources (2026-10-30): the answer's
             sources and the whole holdings, in one column. Without an answer
             there is only the holdings, and no strip. -->
        <Tabs
            v-if="sources.agentActive"
            :model-value="sources.effectiveMode"
            class="shrink-0 gap-0 border-b"
            @update:model-value="sources.setMode($event as SourcesMode)"
        >
            <div class="flex items-center px-2 py-1">
                <TabsList class="h-7" :aria-label="t('columns.sources.tabsAria')">
                    <TabsTrigger value="sources" class="h-6 px-2 text-xs" data-sources-tab-cited>
                        {{ t("columns.sources.cited") }}
                        <span class="tabular-nums text-muted-foreground">{{ sources.groups.length }}</span>
                    </TabsTrigger>
                    <TabsTrigger value="all" class="h-6 px-2 text-xs" data-sources-tab-holdings>
                        {{ t("columns.sources.title") }}
                    </TabsTrigger>
                </TabsList>
            </div>
        </Tabs>
        <!-- Controls: search + sort + filter badges — holdings mode only (spec)

             And the trigger for the holdings tour, which is a tour about
             SEARCHING: it starts when somebody reaches for one of these
             controls, not when the column opens (it is open from the first
             paint) and not on a press anywhere in the list, which is what it
             used to do. Opening a report is not asking how to search, and a
             tour that arrives on that click is answering a question nobody
             asked (2026-09-07). -->
        <div
            v-if="sources.effectiveMode === 'all'"
            class="shrink-0 space-y-2 border-b p-2"
            @focusin="reachedForSearch"
            @pointerdown="reachedForSearch"
        >
            <!-- Wrapping, and a floor under the field: at 200% text size this
                 column is narrower than the three controls need, and without
                 the wrap they slid THROUGH each other — the field ended up
                 under the mode toggle with no usable width left, which is a
                 broken search box, not a tight one. The floor is what decides
                 when to break: while the field can still hold 14rem the row
                 stays as it was. -->
            <div class="flex flex-wrap items-center gap-2">
                <SearchInput
                    v-if="!advanced"
                    ref="searchInput"
                    data-tour="sources.search"
                    v-model="search.query"
                    class="min-w-56 flex-1"
                    :placeholder="t('search.placeholder')"
                    :show-agent-button="!sources.agentActive"
                    @agent-handoff="handoffToAgent"
                />
                <QueryField
                    v-else
                    ref="queryField"
                    data-tour="sources.search"
                    v-model="search.query"
                    class="min-w-56 flex-1"
                    :ast="search.ast"
                    :registry="search.registry"
                    @help="helpOpen = true"
                />
                <!-- Mode toggle: an icon next to the field, not a row of its own.
                     The tooltip carries the wording; the pressed state says
                     which mode is on. -->
                <Tooltip v-if="wideViewport">
                    <TooltipTrigger as-child>
                        <button
                            type="button"
                            data-tour="sources.mode"
                            class="flex size-9 shrink-0 items-center justify-center rounded-md border transition-colors"
                            :class="
                                advanced
                                    ? 'border-primary/40 bg-primary/10 text-foreground'
                                    : 'text-muted-foreground hover:bg-accent hover:text-foreground'
                            "
                            :aria-pressed="advanced"
                            :aria-label="advanced ? t('search.mode.toSimple') : t('search.mode.toQuery')"
                            @click="switchMode(advanced ? 'simple' : 'advanced')"
                        >
                            <Braces class="size-4" />
                        </button>
                    </TooltipTrigger>
                    <TooltipContent side="bottom">
                        {{ advanced ? t("search.mode.toSimple") : t("search.mode.toQuery") }}
                    </TooltipContent>
                </Tooltip>
                <!-- Whether a ranking exists is the ANSWER's business, not the
                     query's: a regular expression carries no search word and is
                     ranked all the same (by finds per page), a `titel:` term
                     carries one and is not. `doc_level` says which of the two
                     came back. -->
                <SortSelect v-model="search.order" :searching="!docLevel" />
            </div>

            <!-- The lossy direction asks first — and only then takes a line (§8) -->
            <div v-if="confirmSimple" class="flex flex-wrap items-center gap-2 text-xs">
                <span class="flex items-center gap-2 text-amber-600 dark:text-amber-500">
                    {{ t("search.mode.dropWarning", { count: search.advancedFilterCount }) }}
                    <button
                        type="button"
                        class="underline underline-offset-2 hover:no-underline"
                        @click="switchMode('simple')"
                    >
                        {{ t("search.mode.dropConfirm") }}
                    </button>
                    <button
                        type="button"
                        class="text-muted-foreground underline underline-offset-2 hover:no-underline"
                        @click="confirmSimple = false"
                    >
                        {{ t("search.mode.dropCancel") }}
                    </button>
                </span>
            </div>

            <!-- Simple mode keeps the filter badges; in advanced mode the same
                 filters are blocks in the field (they were folded in on the
                 switch), so a second control for them would be a second truth. -->
            <FilterBar
                v-if="!advanced"
                v-model="search.filters"
                data-tour="sources.filters"
                menu-placement="bottom"
            />

            <!-- Interpretation line + diagnostics (§7.6) -->
            <QueryNotes
                v-if="advanced && search.query.trim()"
                data-tour="query.notes"
                :ast="search.ast"
                :source="search.query"
                :registry="search.registry"
                :count="resultCount"
                @apply-fix="search.query = $event"
            />

            <!-- Empty state: a few real queries to start from (§7.7) -->
            <div
                v-if="advanced && !search.query.trim()"
                data-tour="query.examples"
                class="flex flex-wrap gap-1 text-xs"
            >
                <button
                    v-for="example in EXAMPLES"
                    :key="example"
                    type="button"
                    class="rounded-full border px-2 py-0.5 font-mono text-muted-foreground hover:bg-accent hover:text-foreground"
                    @click="useExample(example)"
                >
                    {{ example }}
                </button>
            </div>

            <!-- Search notes / "did you mean" suggestions (hints) -->
            <ul
                v-if="search.query.trim() && hints.length"
                class="space-y-0.5 text-xs text-muted-foreground"
            >
                <TooltipHint v-for="(h, i) in hints" :key="i" :text="h">
                    <li class="truncate">{{ h }}</li>
                </TooltipHint>
            </ul>

            <QueryHelp v-model:open="helpOpen" :registry="search.registry" />
        </div>

        <!-- Sources mode: the documents of the answer, each with the places
             the answer cites in it (SourceGroup). A report the person attached
             to the question is one of them, wearing a pill — not a second
             list above the finds (2026-09-26). -->
        <ScrollArea v-if="sources.effectiveMode === 'sources'" ref="sourcesScroll" class="min-h-0 flex-1">
            <SourceGroup
                v-for="(group, index) in sources.groups"
                :key="group.key"
                :group="group"
                :selected-no="selectedSourceNo"
                :open-file="openFile"
                :divider="index < sources.groups.length - 1"
                :reveal-no="sources.scrollTarget?.no ?? null"
                :start-open="sources.groups.length === 1"
                @open="openGroup(group)"
                @open-place="openAgentSource"
                @drag-start="dragGroupToAgent($event, group)"
                @drag-place="dragSourceToAgent"
            />
        </ScrollArea>

        <!-- Holdings mode: one scroll area, cursor-driven infinite scroll -->
        <template v-else>
            <p v-if="error" class="p-4 text-sm text-destructive">{{ t("sources.error") }}</p>
            <p
                v-else-if="!loading && hits.length === 0 && !pinned"
                class="p-4 text-sm text-muted-foreground"
            >
                <!-- A listing row is a project; a search lists files. -->
                {{ t(docLevel ? "sources.emptyProjects" : "sources.empty") }}
            </p>
            <ScrollArea v-else ref="listScroll" class="min-h-0 flex-1">
                <!-- A project revealed from the reader that the listing does
                     not hold: pinned above it with its tree, until put away. -->
                <section v-if="pinned" class="relative border-b pb-1.5" data-tree-pinned>
                    <div class="flex items-center gap-2 px-3 pb-1 pt-2.5">
                        <FolderOpen class="size-4 shrink-0 text-muted-foreground" />
                        <p class="min-w-0 flex-1 truncate text-sm font-medium">
                            {{ pinned.name ?? t("sources.tree.project") }}
                        </p>
                        <TooltipButton
                            variant="ghost"
                            size="icon-sm"
                            :tooltip="t('sources.tree.unpin')"
                            side="bottom"
                            @click="pinned = null"
                        >
                            <X class="size-4" />
                        </TooltipButton>
                    </div>
                    <p
                        v-if="projectTree.entry(pinned.projectId)?.loading"
                        class="py-1 pl-10 pr-3 text-xs text-muted-foreground"
                    >
                        {{ t("sources.tree.loading") }}
                    </p>
                    <p
                        v-else-if="projectTree.entry(pinned.projectId)?.error"
                        class="py-1 pl-10 pr-3 text-xs text-destructive"
                    >
                        {{ t("sources.tree.failed") }}
                    </p>
                    <ProjectTree
                        v-else
                        :project-id="pinned.projectId"
                        :open-id="openFileId"
                        @open="openTreeFile"
                    />
                </section>
                <!-- Initial load: ghost placeholders -->
                <div v-if="showInitialSkeleton" class="py-1">
                    <div
                        v-for="n in 8"
                        :key="n"
                        class="flex flex-col gap-2 border-b px-3 py-3 last:border-b-0"
                    >
                        <Skeleton class="h-4 w-2/3" />
                        <Skeleton class="h-3 w-1/3" />
                    </div>
                </div>

                <template v-else>
                    <!-- Keyword search: page hits grouped by report -->
                    <div v-if="!docLevel" class="py-1">
                        <SearchResultGroup
                            v-for="(group, index) in groups"
                            :key="group.project.project_id ?? group.project.filename"
                            :data-tour="index === 0 ? 'sources.hit' : undefined"
                            :group="group"
                            :query="search.textTerms"
                            :selected="group.files.some((f) => f.doc.filename === openFile)"

                            :divider="index < groups.length - 1 || hasMore"
                            @open="openHit"
                            @drag-start="dragHitToAgent($event, group.project)"
                        />
                    </div>
                    <!-- Document listing (filter-only / list-all): one row per report -->
                    <div v-else class="py-1" :data-grouped="listSections.grouped ? '' : undefined">
                        <template
                            v-for="section in listSections.sections"
                            :key="section.group?.id ?? 'none'"
                        >
                        <!-- The group the projects below belong to — only when
                             the person sees more than one. -->
                        <h3
                            v-if="listSections.grouped"
                            data-holdings-group
                            class="sticky top-0 z-10 flex items-center gap-1.5 border-b bg-background/95 px-3 py-1.5 text-xs font-medium text-muted-foreground backdrop-blur-sm"
                        >
                            <Building2 class="size-3.5 shrink-0" />
                            <span class="min-w-0 flex-1 truncate">{{ section.group?.name ?? t("groups.none") }}</span>
                            <span class="shrink-0 tabular-nums">{{ section.rows.length }}</span>
                        </h3>
                        <template v-for="{ item, index } in section.rows" :key="`${item.filename}-${item.item_type ?? ''}-${item.item_id ?? ''}`">
                            <SourceRow
                                :data-tour="index === 0 ? 'sources.hit' : undefined"
                                :hit="item"
                                :page-level="false"
                                :selected="item.filename === openFile"
                                :expanded="
                                    item.project_id != null && expanded.has(item.project_id)
                                "
                                :divider="
                                    !(item.project_id != null && expanded.has(item.project_id))
                                        && (index < hits.length - 1 || hasMore)
                                "
                                @open-pdf="openHit(item)"
                                @toggle="toggleProject(item)"
                                @drag-start="dragHitToAgent($event, item)"
                            />
                            <!-- What else the project holds. Indented under the
                                 report it belongs to, with its own divider, so
                                 the list still reads as a list of projects. -->
                            <div
                                v-if="item.project_id != null && expanded.has(item.project_id)"
                                class="relative pb-1.5"
                            >
                                <p
                                    v-if="projectTree.entry(item.project_id)?.loading"
                                    class="py-1 pl-10 pr-3 text-xs text-muted-foreground"
                                >
                                    {{ t("sources.tree.loading") }}
                                </p>
                                <p
                                    v-else-if="projectTree.entry(item.project_id)?.error"
                                    class="py-1 pl-10 pr-3 text-xs text-destructive"
                                >
                                    {{ t("sources.tree.failed") }}
                                </p>
                                <ProjectTree
                                    v-else
                                    :project-id="item.project_id"
                                    :primary-id="item.file_id ?? null"
                                    :open-id="openFileId"
                                    @open="openTreeFile"
                                />
                                <span
                                    v-if="index < hits.length - 1 || hasMore"
                                    class="pointer-events-none absolute inset-x-3 bottom-0 h-px bg-border"
                                />
                            </div>
                        </template>
                        </template>
                    </div>

                    <!-- Load-more sentinel + ghost placeholders while appending.
                         Keep a real height so the IntersectionObserver reliably
                         reports it (a 0px box may never intersect). -->
                    <div v-if="hasMore" ref="sentinel" aria-hidden="true" class="min-h-4">
                        <template v-if="loadingMore">
                            <div
                                v-for="n in 4"
                                :key="n"
                                class="flex flex-col gap-2 border-b px-3 py-3 last:border-b-0"
                            >
                                <Skeleton class="h-4 w-2/3" />
                                <Skeleton class="h-3 w-1/3" />
                            </div>
                        </template>
                    </div>
                </template>
            </ScrollArea>
        </template>
    </div>
</template>
