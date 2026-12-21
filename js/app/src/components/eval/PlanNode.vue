<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { Handle, Position } from "@vue-flow/core";
import {
    AlertTriangle, ClipboardCheck, Cpu, FileQuestion,
    Lightbulb, Scale,
} from "@lucide/vue";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * One station of the comparison-run plan. Same card vocabulary as the
 * pipeline editor's StepNode — header with icon and title, quiet body lines,
 * the model as a primary-tinted badge — so the planner reads as a sibling of
 * the graph pages, not as a third style.
 *
 * What differs is the topology: the plan graph is fixed (catalog feeds every
 * column, columns feed the judge, the judge the result), so the handles are
 * anchors for derived edges, never connection targets for the user.
 */
const props = defineProps<{
    id: string;
    data: {
        kind: "catalog" | "column" | "judge" | "result";
        title: string;
        /** Quiet detail lines under the header (already localized). */
        lines: string[];
        /** The model badge (columns and the judge). */
        model?: string | null;
        /** Capability badges: key into evalLab.plan.badge. */
        badges: { key: string }[];
        /** Incomplete configuration — the inspector says what is missing. */
        warn?: boolean;
        selected: boolean;
    };
}>();

const ICONS = {
    catalog: FileQuestion,
    column: Cpu,
    judge: Scale,
    result: ClipboardCheck,
} as const;

const BADGE_ICONS: Record<string, unknown> = {
    think: Lightbulb,
    noThink: Lightbulb,
    guidance: ClipboardCheck,
};

const { t } = useI18n();
</script>

<template>
    <div
        class="w-64 rounded-[10px] border bg-card text-card-foreground"
        :class="data.selected ? 'border-accent-blue ring-1 ring-accent-blue' : 'border-border'"
    >
        <Handle
            v-if="data.kind !== 'catalog'"
            type="target"
            :position="Position.Left"
            :style="{ pointerEvents: 'none' }"
        />
        <Handle
            v-if="data.kind !== 'result'"
            type="source"
            :position="Position.Right"
            :style="{ pointerEvents: 'none' }"
        />

        <header class="flex items-center gap-1.5 border-b px-2.5 py-1.5">
            <component
                :is="ICONS[props.data.kind]"
                class="size-4 shrink-0 text-muted-foreground"
            />
            <span class="min-w-0 flex-1 truncate text-xs font-semibold">{{ data.title }}</span>
            <!-- An incomplete card waits for a person to finish it, so it wears
                 --accent-amber. -->
            <AlertTriangle
                v-if="data.warn"
                class="size-3.5 shrink-0 text-accent-amber-ink"
            />
        </header>

        <div class="grid gap-1 px-2.5 py-1.5">
            <TooltipHint v-if="data.model" :text="data.model" overflow>
                <div
                    class="truncate rounded-[6px] bg-primary/10 px-1.5 py-0.5 text-[11px] font-medium text-primary"
                >
                    {{ data.model }}
                </div>
            </TooltipHint>

            <TooltipHint v-for="(line, i) in data.lines" :key="i" :text="line" overflow>
                <div class="truncate text-[11px] text-muted-foreground">
                    {{ line }}
                </div>
            </TooltipHint>

            <div v-if="data.badges.length" class="flex flex-wrap gap-1 pt-0.5">
                <span
                    v-for="badge in data.badges"
                    :key="badge.key"
                    class="inline-flex items-center gap-1 rounded-[6px] bg-muted px-1.5 py-px text-[10px] text-foreground/70"
                >
                    <component :is="BADGE_ICONS[badge.key]" class="size-3" />
                    {{ t(`evalLab.plan.badge.${badge.key}`) }}
                </span>
            </div>
        </div>
    </div>
</template>
