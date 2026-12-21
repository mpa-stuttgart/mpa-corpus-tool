<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronRight, FolderOpen } from "@lucide/vue";
import { factLine } from "@/lib/facts";
import { Badge } from "@/components/ui/badge";
import { TooltipHint } from "@/components/ui/tooltip";
import { usePluginsStore } from "@/stores/plugins";
import { loadDocInfo } from "@/lib/reportFile";
import type { AgentSource, CitedGroup } from "@/stores/sources";

/**
 * One document among the sources of an answer, and under it the places the
 * answer cites in it.
 *
 * Until 2026-09-26 the list was flat: one row per citation, and every row
 * named its document again — title, file, type badge — so an answer with six
 * citations in three reports showed the same three reports six times over,
 * while the reports the person had attached to the question stood in a
 * section of their own above them (feedback: the list disturbs, it has to be
 * more structured). Now the document is the row and its places are lines
 * under it: the citation number, where in the document, and the words that
 * matched there. A document the person attached wears a pill saying so;
 * attached but never cited, it stands last with a line saying that.
 *
 * Folded by default (2026-09-26): ten documents with 29 places filled the
 * column with lines of matched words, and the documents — what a person scans
 * for — drowned in them (feedback: the screen is too full, the places must make
 * themselves felt quietly). The document row says how many places it holds
 * and carries a chevron; one press unfolds them. Nothing stays hidden where
 * it is asked for: a document unfolds by itself when a citation number in the
 * answer points into it (`revealNo`, before the list scrolls to
 * `data-source-nr`) and when the viewer shows one of its places
 * (`selectedNo`). A lone document starts unfolded — there is nothing to scan.
 */
const props = withDefaults(
    defineProps<{
        group: CitedGroup;
        /** Citation number of the place the viewer is showing. */
        selectedNo?: number | null;
        /** The document the viewer has open. */
        openFile?: string | null;
        divider?: boolean;
        /** Citation number a click in the answer asked to see: unfolds the
         *  document holding it so the list can scroll to the place. */
        revealNo?: number | null;
        /** Start unfolded (the only document of the answer). */
        startOpen?: boolean;
    }>(),
    { selectedNo: null, openFile: null, divider: true, revealNo: null, startOpen: false },
);
const emit = defineEmits<{
    open: [];
    openPlace: [source: AgentSource];
    dragStart: [event: DragEvent];
    dragPlace: [event: DragEvent, source: AgentSource];
}>();

const { t, locale } = useI18n();
const plugins = usePluginsStore();

const title = computed(() => props.group.title || props.group.file);
/** The file only where the title is something else: most reports have no
 *  title of their own, and the file name twice is noise. */
const fileLine = computed(() =>
    props.group.title && props.group.title !== props.group.file ? props.group.file : "");
/** Empty when the dataset knows nothing about the report (yet — the facts
 *  arrive a moment after the citation): a badge reading "Dokument" says
 *  nothing, and a column of them reads like a missing value. */
const typeLabel = computed(() => factLine(props.group.facts));
const isOpen = computed(() => !!props.openFile && props.openFile === props.group.file);

/**
 * The project the document belongs to (2026-10-30): the holdings are a list
 * of projects, and a source that does not say which one it came from cannot
 * be found there again. Looked up by the address a place carries, through
 * the same cached `/api/doc` the reader asks; a chat upload has none.
 */
const projectName = ref<string | null>(null);
watch(
    () => [props.group.file, props.group.places[0]?.file_id] as const,
    async ([file, fileId]) => {
        if (!file && fileId == null) return;
        try {
            const info = await loadDocInfo(file, fileId);
            projectName.value = info?.project_name ?? null;
        } catch {
            projectName.value = null;
        }
    },
    { immediate: true },
);
/** Not where it would repeat the title on the line above. */
const projectLine = computed(() =>
    projectName.value && projectName.value !== title.value ? projectName.value : "");

const holds = (no: number | null) =>
    no != null && props.group.places.some((source) => source.no === no);
const unfolded = ref(props.startOpen || holds(props.selectedNo) || holds(props.revealNo));
/** Asked for from outside: unfold, never fold — a person who unfolded the
 *  document keeps it so when the viewer moves on. A pre-flush watcher runs
 *  before this row re-renders, so the place is in the DOM when the list
 *  scrolls to it. */
watch(
    () => [props.selectedNo, props.revealNo] as const,
    ([selected, reveal]) => {
        if (holds(selected) || holds(reveal)) unfolded.value = true;
    },
);
const placesId = computed(() => `source-places-${props.group.key}`);

/** WHERE in the document, named by whoever owns the kind of thing it is: a
 *  page for the built-in reader, "Blatt Zugversuch" for a plugin that made
 *  sheets out of a spreadsheet; what the server rendered where the plugin's
 *  browser module has not loaded. Empty for a document-level citation. */
function place(source: AgentSource): string {
    return plugins.labelFor(source, locale.value) || source.place || "";
}
/** What the answer found there: the passage where one was kept, else the
 *  words that matched on that page. */
function words(source: AgentSource): string {
    if (source.text) return source.text;
    return (source.matches ?? []).join(" · ");
}
/** A citation that no longer points at what it quoted. `missing` is the
 *  harder case and wins the badge — the page cannot be opened at all; `dead`
 *  keeps the outline, since the report is still there and readable. */
function warning(source: AgentSource) {
    if (source.missing) {
        return { label: t("sources.missing"), hint: t("sources.missingHint"),
                 variant: "destructive" as const };
    }
    if (source.dead) {
        return { label: t("sources.dead"), hint: t("sources.deadHint"),
                 variant: "outline" as const };
    }
    return null;
}
</script>

<template>
    <section class="relative" :data-source-group="group.key">
        <!-- Marker: this is the open document -->
        <span
            v-if="isOpen"
            class="pointer-events-none absolute inset-y-0 left-0 w-0.5 bg-primary"
            aria-hidden="true"
        />
        <!-- The document. Draggable like every other report row: pulled into
             the composer it becomes a `#` reference. -->
        <div
            class="flex cursor-pointer items-start gap-2 px-3 pt-2.5 transition-colors hover:bg-accent/50"
            :class="group.places.length && unfolded ? 'pb-1' : 'pb-2.5'"
            role="button"
            :aria-current="isOpen ? 'true' : undefined"
            draggable="true"
            @click="emit('open')"
            @dragstart="emit('dragStart', $event)"
        >
            <div class="min-w-0 flex-1">
                <div class="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
                    <TooltipHint :text="title">
                        <p
                            class="truncate text-sm font-medium"
                            :class="group.places.length ? undefined : 'text-muted-foreground'"
                        >
                            {{ title }}
                        </p>
                    </TooltipHint>
                    <Badge v-if="typeLabel" variant="secondary" class="shrink-0">{{
                        typeLabel
                    }}</Badge>
                    <!-- Attached to the question by the person: the input
                         side, said on the document instead of in a list of
                         its own. -->
                    <TooltipHint v-if="group.given" :text="t('sources.group.givenHint')">
                        <span
                            class="inline-flex shrink-0 items-center rounded-[6px] bg-accent-blue/12 px-1.5 py-px text-[11px] font-medium text-accent-blue-ink"
                            data-source-given
                        >{{ t("sources.group.given") }}</span>
                    </TooltipHint>
                </div>
                <p
                    v-if="projectLine"
                    class="flex min-w-0 items-center gap-1 text-xs text-muted-foreground"
                    data-source-project
                >
                    <FolderOpen class="size-3 shrink-0" aria-hidden="true" />
                    <TooltipHint :text="t('sources.group.project', { name: projectLine })">
                        <span class="truncate">{{ projectLine }}</span>
                    </TooltipHint>
                </p>
                <p v-if="fileLine && unfolded" class="truncate text-xs text-muted-foreground">
                    {{ fileLine }}
                </p>
            </div>
            <!-- How many places, and that they unfold: quiet on purpose, the
                 title is what the eye scans. A button of its own, since the
                 row itself opens the document. -->
            <button
                v-if="group.places.length"
                type="button"
                class="-mr-1 inline-flex shrink-0 items-center gap-0.5 rounded-[6px] px-1.5 py-0.5 text-xs tabular-nums text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                :aria-expanded="unfolded"
                :aria-controls="placesId"
                data-source-toggle
                @click.stop="unfolded = !unfolded"
            >
                {{ t("columns.sources.places", { n: group.places.length }, group.places.length) }}
                <ChevronRight
                    class="size-3.5 transition-transform"
                    :class="unfolded ? 'rotate-90' : undefined"
                    aria-hidden="true"
                />
            </button>
            <!-- Attached, never cited: said, so a document without places
                 does not read as a list still loading. -->
            <span
                v-else
                class="shrink-0 py-0.5 text-xs text-muted-foreground"
                data-source-none
                >{{ t("sources.group.noPlace") }}</span
            >
        </div>

        <!-- Its places: number, where, what matched. Each one opens the
             document at that place — the same as the `[n]` in the answer. -->
        <ul v-if="group.places.length && unfolded" :id="placesId" class="px-2 pb-2">
            <li
                v-for="source in group.places"
                :key="source.no"
                :data-source-nr="source.no"
                class="flex cursor-pointer items-baseline gap-2.5 rounded-md px-1.5 py-1 text-[13px] transition-colors"
                :class="source.no === selectedNo ? 'bg-accent' : 'hover:bg-accent/50'"
                role="button"
                :aria-current="source.no === selectedNo ? 'true' : undefined"
                draggable="true"
                @click.stop="emit('openPlace', source)"
                @dragstart.stop="emit('dragPlace', $event, source)"
            >
                <span
                    class="w-7 shrink-0 font-semibold tabular-nums text-primary"
                    aria-hidden="true"
                    >[{{ source.no }}]</span
                >
                <span
                    v-if="place(source)"
                    class="min-w-11 shrink-0 tabular-nums text-muted-foreground"
                    >{{ place(source) }}</span
                >
                <span
                    class="min-w-0 flex-1 truncate"
                    :class="warning(source) ? 'text-muted-foreground' : undefined"
                    >{{ words(source) }}</span
                >
                <TooltipHint v-if="warning(source)" :text="warning(source)?.hint ?? ''">
                    <Badge :variant="warning(source)?.variant ?? 'outline'" class="shrink-0">{{
                        warning(source)?.label
                    }}</Badge>
                </TooltipHint>
            </li>
        </ul>

        <!-- Inset divider (spacing to left and right) -->
        <span
            v-if="divider"
            class="pointer-events-none absolute inset-x-3 bottom-0 h-px bg-border"
        />
    </section>
</template>
