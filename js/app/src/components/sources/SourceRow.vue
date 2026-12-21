<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronDown, ChevronRight } from "@lucide/vue";
import { Tooltip, TooltipContent, TooltipHint, TooltipTrigger } from "@/components/ui/tooltip";
import { GENERIC_DOC_ICON } from "./docTypeIcon";
import { factIcon, factLine } from "@/lib/facts";
import { useFilters } from "@/composables/useFilters";
import { fitSnippet, isFilenameOnlySnippet, snippetSegments } from "@/lib/snippet";
import { usePluginsStore } from "@/stores/plugins";
import type { SearchHit } from "@/composables/usePdfList";

const props = withDefaults(
    defineProps<{
        hit: SearchHit;
        divider?: boolean;
        pageLevel?: boolean;
        selected?: boolean;
        /** Is this row's project open? Only a listing row can be. */
        expanded?: boolean;
    }>(),
    { divider: true, pageLevel: false, selected: false, expanded: false },
);
const emit = defineEmits<{
    openPdf: [];
    dragStart: [event: DragEvent];
    toggle: [];
}>();

const { t, locale } = useI18n();
const plugins = usePluginsStore();

// The row's glyph is the one configured for one of its own facts
// (`vocabulary.icon`, published by `/api/filters`), not a table of this
// archive's seven German document types mapped to lucide components here.
const { data: declared } = useFilters();
const svgIcon = computed(() => factIcon(props.hit.facts, declared.value?.fields));
const typeLabel = computed(() => factLine(props.hit.facts) || t("sources.unknownType"));

// Line 1 (ellipsed, full text on hover): what this report is CALLED. Three
// sources, in order of how much somebody meant them: whatever the data set
// declares as its title (`display="title"` — in this archive the Vorhaben from
// the order register), the project's own name where it says something the file
// name does not (a project is named after its file until a title is derived or
// a person types one), and the file name. The first was `hit.project`, one of
// this archive's columns named here.
const title = computed(() => {
    const project = props.hit.project_name;
    return (
        factLine(props.hit.titles)
        || (project && project !== props.hit.filename ? project : "")
        || props.hit.filename
    );
});

// Page-level hits carry a `>>…<<` snippet; a filename-only match is not a real
// page find and is shown as the plain subline instead.
const showSnippet = computed(
    () => props.pageLevel && !isFilenameOnlySnippet(props.hit.snippet),
);
// Fitted to the one line the row has: the matches stay on screen.
const segments = computed(() => fitSnippet(snippetSegments(props.hit.snippet)));

// Subline: where the hit sits (part-level) or the facts that identify the
// report (doc-level). The place is named by whoever owns the kind of part it
// is — by its module where that is loaded, and by the template in its manifest
// where it is not. Nothing is invented where the hit has no place at all, and
// which facts stand here is the data set's declaration and not this archive's
// `mpa_no · year`.
const place = computed(() =>
    plugins.labelFor(props.hit, locale.value) ?? "");
const subline = computed(() => {
    if (props.pageLevel && place.value) return place.value;
    return factLine(props.hit.facts) || props.hit.filename;
});

// A project holding more than the report itself can be opened. The count is
// the whole affordance: without it a chevron would sit in front of every row
// and mean nothing for most of them.
const siblings = computed(() => Math.max(0, (props.hit.file_count ?? 1) - 1));
const expandable = computed(
    () => !props.pageLevel && props.hit.project_id != null && siblings.value > 0,
);
</script>

<template>
    <div
        class="relative flex cursor-pointer items-center gap-3 px-3 py-2.5 transition-colors"
        :class="selected ? 'bg-accent' : 'hover:bg-accent/50'"
        :aria-current="selected ? 'true' : undefined"
        draggable="true"
        @click="emit('openPdf')"
        @dragstart="emit('dragStart', $event)"
    >
        <!-- Selected marker: this report is the open document -->
        <span
            v-if="selected"
            class="pointer-events-none absolute inset-y-0 left-0 w-0.5 bg-primary"
            aria-hidden="true"
        />
        <!-- The tree toggle, where there is a tree. Its own click target: a
             person opening the project has not asked to open the report. -->
        <TooltipHint v-if="expandable" :text="t('sources.tree.toggle', { n: siblings })">
            <button
                type="button"
                class="-my-1 shrink-0 rounded-sm p-1 text-muted-foreground hover:bg-accent"
                :aria-expanded="expanded"
                :aria-label="t('sources.tree.toggle', { n: siblings })"
                @click.stop="emit('toggle')"
            >
                <component :is="expanded ? ChevronDown : ChevronRight" class="size-4" />
            </button>
        </TooltipHint>
        <span v-else-if="!pageLevel" class="w-6 shrink-0" aria-hidden="true" />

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
            <!-- The title is the row's one keyboard target: the row itself
                 opens on a mouse click, but a row that is a button with a
                 button inside it (the tree toggle) is a control nested in
                 a control, which no screen reader can present. -->
            <TooltipHint :text="title">
                <button
                    type="button"
                    class="block w-full min-w-0 truncate rounded-sm text-left text-sm font-medium outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
                    @click.stop="emit('openPdf')"
                >
                    {{ title }}
                </button>
            </TooltipHint>
            <!-- Page-level: highlighted snippet; else the number · date subline -->
            <p
                v-if="showSnippet"
                class="truncate text-xs text-muted-foreground"
            >
                <span class="mr-1 text-muted-foreground/80">{{ subline }} ·</span>
                <template v-for="(seg, i) in segments" :key="i">
                    <mark
                        v-if="seg.mark"
                        class="rounded-sm bg-yellow-200/70 text-foreground dark:bg-yellow-500/30"
                        >{{ seg.text }}</mark
                    >
                    <template v-else>{{ seg.text }}</template>
                </template>
            </p>
            <p v-else class="truncate text-xs text-muted-foreground">
                {{ subline }}
                <span v-if="expandable"> · {{ t("sources.tree.more", { n: siblings }) }}</span>
            </p>
        </div>

        <!-- Inset divider (spacing to left and right) -->
        <span
            v-if="divider"
            class="pointer-events-none absolute inset-x-3 bottom-0 h-px bg-border"
        />
    </div>
</template>
