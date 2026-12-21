<script setup lang="ts">
import { useI18n } from "vue-i18n";
import {
    Check, CircleSlash, CircleStop, CircleX, Hourglass, LoaderCircle,
} from "@lucide/vue";
import type { SubagentEntry } from "@/composables/useAgent";
import { rowState } from "@/lib/swarmWorker";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * The workers of a swarm, one row each, in the style of the chat's step rows
 * (2026-10-15, "A worker looks like the agent"): the icon of its state
 * where a step has its icon — spinning while it works, a check once it is
 * done — then who, its task, and its state in a word. A click picks the
 * worker: in the column, its work shows below; in the chat, the column opens
 * on it. What a worker does is watched, not steered (2026-11-29).
 */
defineProps<{
    workers: readonly SubagentEntry[];
    /** The worker shown, or null. */
    selected?: number | null;
    /** What a click does, for the screen reader: show it here, or open the
     *  column on it. */
    pickAria?: string;
}>();
const emit = defineEmits<{ select: [index: number] }>();

const { t } = useI18n();
</script>

<template>
    <ul class="flex flex-col gap-0.5" :aria-label="t('agent.swarm.listAria')" data-swarm-workers>
        <li v-for="w in workers" :key="w.index">
            <button
                type="button"
                class="flex w-full min-w-0 items-center gap-2 rounded px-1.5 py-1 text-left text-xs transition-colors hover:bg-accent/60 focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
                :class="selected === w.index ? 'bg-accent' : ''"
                :aria-current="selected === w.index ? 'true' : undefined"
                :aria-label="t(pickAria ?? 'agent.swarm.column.selectAria', { n: w.index + 1 })
                    + ' · ' + t(`agent.swarm.workerStatus.${rowState(w)}`)"
                :data-swarm-worker="w.index"
                :data-worker-status="rowState(w)"
                @click="emit('select', w.index)"
            >
                <span class="flex w-3.5 shrink-0 justify-center" aria-hidden="true">
                    <LoaderCircle v-if="rowState(w) === 'active'" class="size-3.5 animate-spin text-primary" />
                    <Hourglass v-else-if="rowState(w) === 'queued'" class="size-3.5 text-muted-foreground" />
                    <LoaderCircle v-else-if="rowState(w) === 'stopping'" class="size-3.5 animate-spin text-muted-foreground" />
                    <Check v-else-if="rowState(w) === 'done'" class="size-3.5 text-emerald-600 dark:text-emerald-400" />
                    <CircleX v-else-if="rowState(w) === 'error'" class="size-3.5 text-destructive" />
                    <CircleStop v-else-if="rowState(w) === 'stopped'" class="size-3.5 text-muted-foreground" />
                    <CircleSlash v-else class="size-3.5 text-muted-foreground" />
                </span>
                <span class="shrink-0 font-medium text-foreground">{{ t("agent.swarm.worker", { n: w.index + 1 }) }}</span>
                <TooltipHint :text="w.task" overflow>
                    <span class="min-w-0 flex-1 truncate text-muted-foreground">{{ w.task }}</span>
                </TooltipHint>
                <span
                    class="shrink-0"
                    :class="rowState(w) === 'error' ? 'text-destructive' : 'text-muted-foreground'"
                    data-swarm-worker-state
                >{{ t(`agent.swarm.workerStatus.${rowState(w)}`) }}</span>
            </button>
        </li>
    </ul>
</template>
