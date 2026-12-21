<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { Tooltip, TooltipContent, TooltipHint, TooltipTrigger } from "@/components/ui/tooltip";
import FileTypeIcon from "@/components/plugins/FileTypeIcon.vue";
import { GENERIC_DOC_ICON } from "./docTypeIcon";
import { factIcon, factLine } from "@/lib/facts";
import { useFilters } from "@/composables/useFilters";
import { collectSnippetTerms, fitSnippet, highlightQuery, snippetSegments } from "@/lib/snippet";
import type { ProjectGroup, SearchGroup, SearchHit } from "@/composables/usePdfList";
import { usePluginsStore } from "@/stores/plugins";
import { useViewerStore } from "@/stores/viewer";

/**
 * One PROJECT that matched, and where in it.
 *
 * The card used to be one report with its matching pages, which was the whole
 * truth while a project was a single PDF. Since a project holds a tree, the
 * same query reaches the report, the manuscript beside it and a measurement
 * series below that — one finding about one piece of work, not three competing
 * results. So the header is the project and the matches are grouped under the
 * file they were found in.
 *
 * Two folds, because a corpus of trees can produce a lot at once: matches
 * within a file (`INITIAL`/`STEP`, as before), and files within a project
 * (`FILES_SHOWN`). Both count what they hide — a fold that does not say how
 * much is behind it is indistinguishable from the end of the list.
 *
 * The file heading is dropped when the project matched in exactly one file and
 * that file is the report: the header above already names it, and repeating it
 * would cost a line on the most common result there is.
 */
const props = withDefaults(
    defineProps<{
        group: ProjectGroup;
        query: string;
        divider?: boolean;
        /** A file of this project is the one currently open in the viewer. */
        selected?: boolean;
    }>(),
    { divider: true, selected: false },
);
const emit = defineEmits<{
    open: [hit: SearchHit, terms: string[]];
    dragStart: [event: DragEvent];
}>();

const { t, locale } = useI18n();
const plugins = usePluginsStore();
const viewer = useViewerStore();

// Matches within one file, and files within one project.
const INITIAL = 3;
const STEP = 5;
const FILES_SHOWN = 2;
const shownPer = ref(new Map<string, number>());
const allFiles = ref(false);

const doc = computed(() => props.group.project);
const files = computed(() => props.group.files);
const visibleFiles = computed(() =>
    allFiles.value ? files.value : files.value.slice(0, FILES_SHOWN),
);
const hiddenFiles = computed(() => Math.max(0, files.value.length - visibleFiles.value.length));

// Same three answers as a row, out of the same declaration: the glyph is the
// one configured for one of this report's own facts, the title is what the
// data set calls it, the subline is what identifies it.
const { data: declared } = useFilters();
const svgIcon = computed(() => factIcon(doc.value.facts, declared.value?.fields));
const typeLabel = computed(() => factLine(doc.value.facts) || t("sources.unknownType"));

// Line 1: what the report is called, query terms highlighted in yellow.
const titleText = computed(
    () => factLine(doc.value.titles) || doc.value.project_name || doc.value.filename,
);
const titleSegments = computed(() => highlightQuery(titleText.value, props.query));

// Subline: the facts that identify the report, else the filename.
const subline = computed(() => factLine(doc.value.facts) || doc.value.filename);

// Every matched term of this project drives the PDF highlight when a page opens.
const terms = computed(() =>
    collectSnippetTerms(files.value.flatMap((f) => f.matches).map((h) => h.snippet)),
);

/** One file matched and it is the report the header already names — which is
 *  the case where the corpus knows something about it, so a second line
 *  repeating the header would be all this row had. */
const singleReport = computed(
    () => files.value.length === 1 && files.value[0].doc.facts.length > 0,
);

function fileKey(file: SearchGroup): string {
    return String(file.doc.file_id ?? file.doc.filename);
}

/** Where a file sits in its project — the path, because the bare name is what
 *  five `zugversuch.csv` have in common. */
function fileLabel(file: SearchGroup): string {
    return file.doc.path_in_project || file.doc.filename;
}

function shown(file: SearchGroup): number {
    return shownPer.value.get(fileKey(file)) ?? INITIAL;
}
function visibleMatches(file: SearchGroup): SearchHit[] {
    return file.matches.slice(0, shown(file));
}
function hiddenMatches(file: SearchGroup): number {
    return Math.max(0, file.matches.length - shown(file));
}
function showMore(file: SearchGroup): void {
    const next = new Map(shownPer.value);
    next.set(fileKey(file), shown(file) + STEP);
    shownPer.value = next;
}

/** Is this the match the viewer is showing?
 *
 * By ADDRESS. It was the match whose page number was nearest the viewer's
 * `currentPage` — a comparison only a find on a page can take part in, and one
 * that ran against a number no reader had moved since the reader became the
 * PDF plugin's. */
function isOpen(hit: SearchHit): boolean {
    return props.selected && viewer.showingItem(hit);
}

/** Where one match sits, named by whoever owns the kind of part it is. */
function place(hit: SearchHit): string {
    return plugins.labelFor(hit, locale.value) ?? "";
}

/** What makes a match its own row. The address, because two generations of a
 *  report have the same page numbers and a sheet has none. */
function itemKey(hit: SearchHit): string {
    return `${hit.file_id ?? ""}:${hit.item_type ?? ""}:${hit.item_id ?? ""}`;
}

/** Opening the card opens the best thing it holds: the first real match, or
 *  the report itself when the project matched by name alone. */
function openBest() {
    const first = files.value.find((f) => f.matches.length);
    emit("open", first?.matches[0] ?? doc.value, terms.value);
}
function open(hit: SearchHit) {
    emit("open", hit, terms.value);
}
</script>

<template>
    <div class="relative px-1 py-2">
        <!-- Selected marker: a file of this project is the open document -->
        <span
            v-if="selected"
            class="pointer-events-none absolute inset-y-1 left-0 w-0.5 bg-primary"
            aria-hidden="true"
        />
        <!-- Project header -->
        <div
            class="flex cursor-pointer items-center gap-3 rounded px-2 py-1.5 transition-colors"
            :class="selected ? 'bg-accent' : 'hover:bg-accent/50'"
            :aria-current="selected ? 'true' : undefined"
            draggable="true"
            @click="openBest"
            @dragstart="emit('dragStart', $event)"
        >
            <Tooltip>
                <TooltipTrigger as-child>
                    <span class="shrink-0 text-muted-foreground">
                        <span
                            v-if="svgIcon"
                            class="inline-flex size-5 items-center justify-center [&>svg]:h-full [&>svg]:w-full"
                            v-html="svgIcon"
                        />
                        <component v-else :is="GENERIC_DOC_ICON" class="size-5" />
                    </span>
                </TooltipTrigger>
                <TooltipContent side="right" align="center">{{ typeLabel }}</TooltipContent>
            </Tooltip>

            <div class="min-w-0 flex-1">
                <!-- The title is the header's one keyboard target — see
                     SourceRow: a row that is a button with buttons inside
                     it is a control nested in a control. -->
                <TooltipHint :text="titleText">
                    <button
                        type="button"
                        class="block w-full min-w-0 truncate rounded-sm text-left text-sm font-medium outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
                        @click.stop="openBest"
                    >
                        <template v-for="(seg, i) in titleSegments" :key="i">
                            <mark
                                v-if="seg.mark"
                                class="rounded-sm bg-yellow-200/70 text-foreground dark:bg-yellow-500/30"
                                >{{ seg.text }}</mark
                            >
                            <template v-else>{{ seg.text }}</template>
                        </template>
                    </button>
                </TooltipHint>
                <p class="truncate text-xs text-muted-foreground">{{ subline }}</p>
            </div>
        </div>

        <!-- The files that matched, each with its own finds. -->
        <div v-for="file in visibleFiles" :key="fileKey(file)" class="mt-0.5 pl-8">
            <!-- Named unless the project matched in the report alone, which the
                 header above has already said. -->
            <button
                v-if="!singleReport"
                type="button"
                class="flex w-full items-center gap-1.5 rounded px-2 py-0.5 text-left text-xs text-muted-foreground transition-colors hover:bg-accent/50"
                @click="open(file.matches[0] ?? file.doc)"
            >
                <FileTypeIcon
                    :content-type="file.doc.item_type === 'mpa/page' ? 'application/pdf' : null"
                    :name="file.doc.filename"
                    class="size-3.5 shrink-0"
                />
                <span class="min-w-0 flex-1 truncate font-medium">{{ fileLabel(file) }}</span>
                <span v-if="!file.matches.length" class="shrink-0">
                    {{ t("sources.nameMatch") }}
                </span>
            </button>

            <ul v-if="file.matches.length" class="space-y-0.5" :class="singleReport ? '' : 'pl-4'">
                <li v-for="hit in visibleMatches(file)" :key="itemKey(hit)">
                    <button
                        type="button"
                        class="flex w-full items-baseline gap-2 rounded px-2 py-1 text-left text-xs transition-colors"
                        :class="isOpen(hit) ? 'bg-accent font-medium' : 'hover:bg-accent/50'"
                        :aria-current="isOpen(hit) ? 'true' : undefined"
                        @click="open(hit)"
                    >
                        <span
                            v-if="place(hit)"
                            class="shrink-0 font-medium text-muted-foreground/80"
                        >
                            {{ place(hit) }}
                        </span>
                        <span class="min-w-0 flex-1 truncate text-muted-foreground">
                            <template v-for="(seg, i) in fitSnippet(snippetSegments(hit.snippet))" :key="i">
                                <mark
                                    v-if="seg.mark"
                                    class="rounded-sm bg-yellow-200/70 text-foreground dark:bg-yellow-500/30"
                                    >{{ seg.text }}</mark
                                >
                                <template v-else>{{ seg.text }}</template>
                            </template>
                        </span>
                    </button>
                </li>
                <li v-if="hiddenMatches(file) > 0">
                    <button
                        type="button"
                        class="rounded px-2 py-1 text-xs font-medium text-primary transition-colors hover:bg-accent/50"
                        @click="showMore(file)"
                    >
                        {{ t("sources.moreMatches", { count: hiddenMatches(file) }) }}
                    </button>
                </li>
            </ul>
        </div>

        <!-- The rest of the project's matching files, behind one line. -->
        <button
            v-if="hiddenFiles > 0"
            type="button"
            class="ml-8 rounded px-2 py-1 text-xs font-medium text-primary transition-colors hover:bg-accent/50"
            @click="allFiles = true"
        >
            {{ t("sources.moreFiles", { count: hiddenFiles }) }}
        </button>

        <!-- Divider only between projects -->
        <span
            v-if="divider"
            class="pointer-events-none absolute inset-x-3 bottom-0 h-px bg-border"
        />
    </div>
</template>
