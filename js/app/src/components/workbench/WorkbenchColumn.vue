<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { PanelLeftClose, X } from "@lucide/vue";
import SidebarRailButton from "@/components/sidebar/SidebarRailButton.vue";
import { TooltipButton } from "@/components/ui/button";
import { TooltipHint } from "@/components/ui/tooltip";
import { COLUMN_META } from "./columns";
import { cn } from "@/lib/utils";
import { useWorkbenchStore, type ColumnId } from "@/stores/workbench";

const props = defineProps<{
    id: ColumnId;
    /** Replaces the static column title in the header (e.g. the open PDF's name). */
    titleOverride?: string;
    /**
     * The muted second line under the title: what this column is holding right
     * now — a count, a model, the place inside a document.
     *
     * Every column carries one, and that is the point. The four headers used to
     * be four different shapes — a control where one had its title, a bare word
     * on two, a title over a second line on the fourth — so across a window with
     * three columns open not one line of text sat on a shared baseline, and the
     * two chat columns said only which KIND of column they were. A header that
     * names its subject and states its state underneath is the same header four
     * times, and it is what the reader can read across.
     */
    subtitle?: string;
    /** The column is working (an answer is streaming in): its mark pulses
     *  gently, so a glance at the header — or at the collapsed rail — says
     *  which conversation is running (2026-09-01). */
    busy?: boolean;
    /** Optional count shown on the collapsed rail. The longer label is used by
     *  both tooltip and accessible name, so the badge never has to speak for
     *  itself. */
    collapsedBadge?: number;
    collapsedBadgeLabel?: string;
}>();

const { t } = useI18n();
const workbench = useWorkbenchStore();

const meta = computed(() => COLUMN_META[props.id]);
/** What KIND of column this is — the name its catalog mark stands for. The
 *  header's title may name the SUBJECT instead (a conversation's title, a
 *  file's name), and then this is the one word that still says "agent". */
const kind = computed(() => t(meta.value.titleKey));
const title = computed(() => props.titleOverride || kind.value);
const collapsed = computed(() => workbench.columns[props.id].collapsed);
const canClose = computed(() => workbench.canClose(props.id));
/** A column that cannot close — the holdings — folds to its rail from the
 *  same place instead (2026-09-28), and since 2026-10-30 says so with its
 *  icon: an X there read as closing a column that only folds away. */
const foldsInstead = computed(() => !canClose.value && workbench.canCollapse(props.id));
function onX() {
    if (canClose.value) workbench.dismissColumn(props.id);
    else workbench.collapseColumn(props.id);
}
const collapsedTooltip = computed(() => props.collapsedBadgeLabel || title.value);
const collapsedBadgeText = computed(() => {
    const count = props.collapsedBadge;
    if (count === undefined || count <= 0) return "";
    return count > 99 ? "99+" : String(count);
});

/** Mid-farewell: the store keeps the column open while it animates out
 *  (dismissColumn), and this drives the closing classes on both shapes. */
const closing = computed(() => workbench.isClosing(props.id));
</script>

<template>
    <!-- Collapsed: a fixed icon strip; the icon (and any action) expands it.
         Still a column, so it keeps the column sheet — its own edge and the
         groove around it separate it from its neighbours, no border needed.
         Closing plays a farewell before the store flips (dismissColumn): the
         strip eases shut while fading, so the neighbours slide into its width
         instead of jumping it. Width, not transform — the strip sits in the
         region's plain flex row, and the neighbours only follow the space it
         actually gives up. -->
    <div
        v-if="collapsed"
        data-rail
        :data-column="id"
        :class="cn(
            'sheet flex h-full shrink-0 flex-col items-center gap-1',
            'transition-[width,opacity,padding] duration-150 ease-in',
            closing ? 'pointer-events-none w-0 p-0 opacity-0' : 'w-12 p-1',
        )"
    >
        <SidebarRailButton :tooltip="collapsedTooltip" @click="workbench.expandColumn(id)">
            <span class="relative flex size-[18px] items-center justify-center">
                <component
                    :is="meta.icon"
                    class="size-[18px]"
                    :class="busy && 'animate-pulse motion-reduce:animate-none'"
                />
                <span
                    v-if="collapsedBadgeText"
                    aria-hidden="true"
                    class="absolute -right-2.5 -top-2 flex h-4 min-w-4 items-center justify-center
                           rounded-full bg-primary px-1 text-[9px] font-semibold leading-none
                           text-primary-foreground shadow-sm"
                >
                    {{ collapsedBadgeText }}
                </span>
            </span>
        </SidebarRailButton>
        <slot name="collapsed-actions" />
        <div class="flex-1" />
        <SidebarRailButton v-if="canClose" :tooltip="t('actions.close')" @click="workbench.dismissColumn(id)">
            <X />
        </SidebarRailButton>
    </div>

    <!-- Expanded: header (icon + title + actions) over a flexible body.
         Closing names the ROLE and nothing else (`motion-column`, motion.css):
         it holds its last frame until the store flips and the survivors ease
         into the freed width (see [data-column-reflow], index.css). -->
    <div
        v-else
        :data-column="id"
        :class="cn(
            'sheet flex h-full min-w-0 flex-col',
            closing
                ? 'motion-column-out'
                : id === 'agent' && 'motion-column-in-left',
        )"
    >
        <!-- `min-h-11` and not `h-11`: the header carries two lines now, and at
             200 % text size a fixed 44 px clips the second one — the state of
             the column, which is the half a person cannot guess. It grows
             instead, and it grows equally in every column because every column
             wears the same two lines. -->
        <header
            class="flex min-h-11 shrink-0 items-center gap-2 border-b border-seam bg-panel-header px-3 py-1"
        >
            <!-- Lead: the column's icon, its subject, and what it is holding.
                 One shape for all four columns — a control never takes this
                 place; controls go among the actions on the right.
                 The mark pulses while the column's conversation is producing,
                 so a glance at the header says which chat is running.
                 The mark says its name on hover, like the same mark does on
                 the rail and on the collapsed strip. It did not
                 (2026-09-26): on the first screen the chat is open, the rail
                 button is therefore gone, and the header beside it read
                 "Neue Recherche / Lokaler Agent" — a speech bubble with no
                 word for what it stood for, on the one icon a newcomer
                 hovers first. -->
            <TooltipHint :text="kind" side="bottom">
                <component
                    :is="meta.icon"
                    class="size-4 shrink-0"
                    :class="[
                        'text-muted-foreground',
                        busy && 'animate-pulse motion-reduce:animate-none',
                    ]"
                />
            </TooltipHint>
            <div class="flex min-w-0 flex-1 flex-col justify-center">
                <TooltipHint :text="title">
                    <p class="truncate text-sm font-medium leading-tight">
                        {{ title }}
                    </p>
                </TooltipHint>
                <p
                    v-if="subtitle"
                    class="truncate text-[11px] leading-tight text-muted-foreground tabular-nums"
                >
                    {{ subtitle }}
                </p>
            </div>
            <div class="flex shrink-0 items-center gap-1">
                <slot name="actions" />
                <!-- One button per header, never a fold icon beside an X
                     (2026-09-26: an unlabelled panel icon read as a
                     second way to close). The X closes; the holdings, which
                     cannot close, wear the fold icon in its place
                     (2026-10-30). Dragging a column too small folds it too
                     (WorkbenchColumns). -->
                <TooltipButton
                    v-if="canClose || foldsInstead"
                    variant="ghost"
                    size="icon-sm"
                    :tooltip="canClose ? t('actions.close') : t('columns.fold')"
                    side="bottom"
                    :data-column-fold="foldsInstead ? '' : undefined"
                    @click="onX"
                >
                    <X v-if="canClose" class="size-4" />
                    <PanelLeftClose v-else class="size-4" />
                </TooltipButton>
            </div>
        </header>
        <!-- The body of the column, a FLEX COLUMN and not a plain block.

             Every child of this slot fills it, and there are two ways of
             saying so: `h-full` (the sources browser, the chat, the stub) and
             `min-h-0 flex-1` (the plugin viewers, which are shaped as flex
             items because the projects page mounts them in one). A block
             parent answers only the first — `flex-1` on a child of a block is
             inert, so the viewer fell back to its content height, the reader's
             `h-full` resolved against nothing, and 103 pages stood in a box
             110000 pixels tall.

             Which is not a scrollbar's worth of difference: the box does not
             scroll because it never overflows, and `overflow: hidden` here
             still scrolls PROGRAMMATICALLY — so the reader's own jump to the
             cited page moved this element instead, and the toolbar left the
             top of the column with no way for a wheel to bring it back. -->
        <div class="flex min-h-0 flex-1 flex-col overflow-hidden">
            <slot />
        </div>
    </div>
</template>
