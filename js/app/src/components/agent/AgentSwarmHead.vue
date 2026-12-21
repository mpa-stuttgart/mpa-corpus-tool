<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { TooltipHint } from "@/components/ui/tooltip";
import type { SwarmView } from "@/composables/useSwarmView";

/**
 * The head of a swarm (2026-10-15): the question it works on, how many
 * workers, how many sources so far, its state. Under it, what the swarm has
 * to say about itself: where it stands in the narrator's words, a queue,
 * another worker model. No controls (2026-11-29): the lead agent manages its
 * workers, the person watches them.
 *
 * One head for the swarm column and the inline swarm of a comparison; it
 * reads the view its surface computed (`useSwarmView`).
 */
defineProps<{
    view: SwarmView;
    /** The question the swarm answers, where the surface knows it. */
    question?: string;
}>();

const { t } = useI18n();

const HEAD_TONE: Record<string, string> = {
    waiting: "bg-muted text-foreground/80",
    active: "bg-primary/10 text-primary",
    finishing: "bg-accent-blue/15 text-accent-blue-ink",
    done: "bg-emerald-600/10 text-emerald-700 dark:text-emerald-400",
    interrupted: "border border-border text-muted-foreground",
};
</script>

<template>
    <div v-if="view.swarm.value" class="text-xs" data-swarm-head>
        <!-- The question it works on: a line of its own. -->
        <TooltipHint v-if="question" :text="question">
            <p class="truncate px-2 pt-1.5 font-medium text-foreground" data-swarm-question>
                „{{ question }}“
            </p>
        </TooltipHint>
        <div class="flex flex-wrap items-center gap-x-2 gap-y-1 px-2 py-1.5">
            <span
                class="inline-flex shrink-0 items-center rounded-[6px] px-1.5 py-px text-[10px] font-medium"
                :class="HEAD_TONE[view.swarm.value.status]"
                data-swarm-head-status
            >{{ t(`agent.swarm.status.${view.swarm.value.status}`) }}</span>
            <!-- Queued: nothing is announced yet, so no counts that read as
                 "zero workers". -->
            <span
                v-if="view.swarm.value.status !== 'waiting'"
                class="min-w-0 tabular-nums text-muted-foreground"
                data-swarm-numbers
            >
                {{ t("agent.swarm.workers", { count: view.counts.value.workers }, view.counts.value.workers) }}
                · {{ t("agent.swarm.sources", { count: view.counts.value.sources }, view.counts.value.sources) }}
                <template v-if="view.swarm.value.workerModel">
                    · <span translate="no">{{ view.swarm.value.workerModel }}</span>
                </template>
            </span>
            <!-- The workers run without reasoning (the swarm tier's default):
                 the answer is built on results nobody thought through. -->
            <TooltipHint v-if="view.swarm.value.think === false" :text="t('agent.swarm.noThinkHint')">
                <span class="shrink-0 text-[11px] text-muted-foreground" data-swarm-no-think>
                    {{ t("agent.swarm.noThink") }}
                </span>
            </TooltipHint>
        </div>

        <!-- Where the swarm as a whole stands, in the narrator's words: a
             reading of the workers' steps, and it says whose. -->
        <p
            v-if="view.overview.value"
            class="px-2 pb-1 leading-snug text-muted-foreground"
            aria-live="polite"
            aria-atomic="true"
            data-swarm-overview
            :data-swarm-overview-ended="view.overviewEnded.value || undefined"
        >
            <span class="font-medium">{{
                t(view.overviewEnded.value ? "agent.swarm.overviewLast" : "agent.swarm.overview")
            }}:</span>
            <span class="ml-1">{{ view.overview.value.text }}</span>
            <TooltipHint
                v-if="view.overviewMeta.value"
                :text="t('agent.swarm.narratorHint', { model: view.overviewMeta.value })"
            >
                <span class="ml-1 whitespace-nowrap text-[10px]">{{ view.overviewMeta.value }}</span>
            </TooltipHint>
        </p>
        <!-- Queued: every live-swarm place of the backend is taken. Said with
             its numbers, so the wait is a queue and not a hang. -->
        <p
            v-if="view.swarm.value.status === 'waiting'"
            class="px-2 pb-1 text-muted-foreground"
            role="status"
            data-swarm-waiting
        >
            <template v-if="view.swarm.value.waitCap !== undefined">
                {{ t("agent.swarm.waiting", { active: view.swarm.value.waitActive ?? view.swarm.value.waitCap, cap: view.swarm.value.waitCap }) }}
            </template>
            <template v-else>{{ t("agent.swarm.waitingPlain") }}</template>
        </p>
        <!-- The workers run on another model than planned: the backend's own
             sentence, since it knows which engine was cold. -->
        <p v-if="view.swarm.value.note" class="px-2 pb-1 break-words text-muted-foreground" data-swarm-note>
            <span class="font-medium">{{ t("agent.swarm.noteLabel") }}:</span> {{ view.swarm.value.note }}
        </p>
    </div>
</template>
