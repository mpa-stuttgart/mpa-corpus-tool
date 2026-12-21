<script setup lang="ts">
import { computed, ref, useTemplateRef } from "vue";
import { useI18n } from "vue-i18n";
import { unrefElement, useElementBounding, useWindowSize } from "@vueuse/core";
import { Pause, SlidersHorizontal } from "@lucide/vue";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipHint, TooltipTrigger } from "@/components/ui/tooltip";
import { ScrollArea } from "@/components/ui/scroll-area";
import AspectRunsPreview from "./AspectRunsPreview.vue";
import AspectScopePicker from "./AspectScopePicker.vue";
import type { AspectRemoval } from "@/stores/projects";
import { union, type AspectLevel } from "./aspectLevels";
import { sideFor } from "./sideCard";
import { useAspectLabels } from "./useAspectLabels";

/**
 * The analysis scope as a button in a header's corner, not a row that is
 * always there. It names the level it is at, and opens the picker beside it —
 * with "what runs" as a card next to the picker, right or left, wherever there
 * is room.
 */
const props = defineProps<{
    levels: AspectLevel[];
    catalog: string[];
    own: string[] | null;
    inherited?: string[];
    variant: "project" | "folder" | "file";
    /** Where "what runs" is asked (`AspectRunsPreview.endpoint`); `null`
     *  draws no card. */
    runsAt: string | null;
    unpublished?: number;
    /** Project only: whether the regular runs pick it up. */
    analysisEnabled?: boolean;
    /** Folder and file: the project they are in is switched off. */
    projectPaused?: boolean;
    /** What a choice that takes something away would stop (see the picker). */
    check?: (names: string[] | null) => Promise<AspectRemoval | null>;
    /** File only: the scope its source set, `null` where none did. */
    sourceBase?: string[] | null;
    /** Project only: files whose scope their source set. */
    sourceScoped?: number;
    /** Offer the way to the levels dialog. */
    canEditLevels?: boolean;
    /** The asker may not change the scope here (2026-10-14: that is the
     *  project's admins'). The level is still named — it says what these
     *  files are analysed for — but nothing opens. */
    readonly?: boolean;
}>();

const emit = defineEmits<{
    (e: "update", value: string[] | null): void;
    (e: "update:analysis", value: boolean): void;
    (e: "edit-levels"): void;
}>();

/** The dialog is modal and the popover is not: closed first, so the dialog is
 *  not opened on top of a panel that closes the moment it takes the focus. */
function editLevels(): void {
    open.value = false;
    emit("edit-levels");
}

const { t } = useI18n();
const { describe } = useAspectLabels();
const open = ref(false);
/** The trigger, handed to the popover as its reference: under `<Tooltip>` the
 *  trigger anchors the tooltip (the nearest popper context wins), and a
 *  popover without an anchor is placed off-screen. */
const trigger = useTemplateRef("trigger");
const anchor = computed(() => unrefElement(trigger) ?? undefined);

/** Off is said on the button itself: a level that names what would run reads
 *  as what is running, and here nothing is. */
const paused = computed(() => (props.variant === "project" && props.analysisEnabled === false)
    // Only a project's own switch is read here: `analysisEnabled` is a boolean
    // prop, and Vue casts an absent one to `false`, so a folder or file (which
    // never passes it) read as paused on every project.
    || props.projectPaused === true);

const label = computed(() => (paused.value
    ? t("projects.analysis.paused")
    : describe(
        props.variant === "project" ? props.own : union(props.inherited ?? [], props.own),
        props.levels,
    )));

const title = computed(() => ({
    project: t("projects.scope.titleProject"),
    folder: t("projects.scope.titleFolder"),
    file: Array.isArray(props.sourceBase)
        ? t("projects.scope.titleSourceFile") : t("projects.scope.titleFile"),
})[props.variant]);

const preview = ref<{ aspects: string[]; title: string }>({ aspects: [], title: "" });

/** 18rem, the card's `w-72`. */
const CARD_WIDTH = 288;
const panel = ref<HTMLElement | null>(null);
const bounds = useElementBounding(panel);
const { width: viewportWidth } = useWindowSize();
const side = computed(() => sideFor(
    { left: bounds.left.value, right: bounds.right.value }, viewportWidth.value, CARD_WIDTH,
));
</script>

<template>
    <TooltipHint v-if="catalog.length && readonly" :text="t('projects.scope.readonlyTooltip')">
        <span
            data-scope-readonly
            class="flex h-7 max-w-44 shrink-0 items-center gap-1.5 px-2 text-xs"
            :class="paused ? 'text-amber-700 dark:text-amber-300' : 'text-muted-foreground'"
        >
            <Pause v-if="paused" class="size-3.5 shrink-0" />
            <SlidersHorizontal v-else class="size-3.5 shrink-0" />
            <span class="truncate">{{ label }}</span>
        </span>
    </TooltipHint>
    <Popover v-else-if="catalog.length" v-model:open="open">
        <Tooltip>
            <TooltipTrigger as-child>
                <PopoverTrigger as-child>
                    <Button
                        ref="trigger"
                        variant="ghost"
                        size="sm"
                        class="h-7 max-w-44 gap-1.5 px-2 text-xs"
                        :class="paused ? 'text-amber-700 dark:text-amber-300' : 'text-muted-foreground'"
                    >
                        <Pause v-if="paused" class="size-3.5 shrink-0" />
                        <SlidersHorizontal v-else class="size-3.5 shrink-0" />
                        <span class="truncate">{{ label }}</span>
                    </Button>
                </PopoverTrigger>
            </TooltipTrigger>
            <TooltipContent v-if="!open">{{ t("projects.scope.tooltip") }}</TooltipContent>
        </Tooltip>
        <PopoverContent :reference="anchor" align="end" class="relative w-96 p-0">
            <div ref="panel">
                <ScrollArea class="max-h-[min(70vh,var(--reka-popover-content-available-height,70vh))]">
                    <div class="p-4">
                        <h3 class="mb-2 text-sm font-medium">{{ title }}</h3>
                        <AspectScopePicker
                            :levels="levels"
                            :catalog="catalog"
                            :own="own"
                            :inherited="inherited"
                            :variant="variant === 'project' ? 'project' : 'file'"
                            :unpublished="unpublished"
                            :source-base="variant === 'file' ? sourceBase : undefined"
                            :source-scoped="variant === 'project' ? sourceScoped : undefined"
                            :analysis-enabled="variant === 'project' ? analysisEnabled : undefined"
                            :project-paused="projectPaused"
                            :check="check"
                            :can-edit-levels="canEditLevels"
                            @update="emit('update', $event)"
                            @edit-levels="editLevels"
                            @update:analysis="emit('update:analysis', $event)"
                            @preview="preview = $event"
                        />
                        <!-- "What runs" is the pipeline's answer, asked of an
                             admin route: without a pipeline to ask (anybody
                             but the global admin) there is no card. -->
                        <div v-if="side === 'below' && runsAt != null" class="mt-3 border-t pt-2">
                            <AspectRunsPreview
                                :endpoint="runsAt"
                                :aspects="preview.aspects"
                                :title="preview.title"
                            />
                        </div>
                    </div>
                </ScrollArea>
            </div>
            <!-- Beside the panel, so what a level would run is on screen while
                 the pointer is on that level. Inside the content element, so a
                 click on it is not a click outside the popover. -->
            <div
                v-if="side !== 'below' && runsAt != null"
                class="bg-popover text-popover-foreground absolute top-0 w-72 rounded-md border shadow-md"
                :class="side === 'right' ? 'left-full ml-2' : 'right-full mr-2'"
            >
                <ScrollArea class="max-h-[min(70vh,var(--reka-popover-content-available-height,70vh))]">
                    <div class="p-4">
                        <AspectRunsPreview
                            :endpoint="runsAt"
                            :aspects="preview.aspects"
                            :title="preview.title"
                        />
                    </div>
                </ScrollArea>
            </div>
        </PopoverContent>
    </Popover>
</template>
