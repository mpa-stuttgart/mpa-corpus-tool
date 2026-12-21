<script setup lang="ts">
import { computed, inject } from "vue";
import { useI18n } from "vue-i18n";
import { CircleAlert, CircleSlash, CircleStop, Hourglass, LoaderCircle } from "@lucide/vue";
import AgentCompactStep from "@/components/agent/AgentCompactStep.vue";
import AgentStepRow from "@/components/agent/AgentStepRow.vue";
import AgentThinking from "@/components/agent/AgentThinking.vue";
import AgentToolStep from "@/components/agent/AgentToolStep.vue";
import type { SubagentEntry, WorkerStep } from "@/composables/useAgent";
import { claimAround } from "@/lib/claim";
import { renderAnswer } from "@/lib/markdown";
import { OPENS_BESIDE } from "@/lib/opensBeside";
import { numberedSteps, rowState, workerAnswer, workerToolNote } from "@/lib/swarmWorker";
import { useViewerStore } from "@/stores/viewer";
import { useWorkbenchStore } from "@/stores/workbench";
import SwarmWorkerStand from "./SwarmWorkerStand.vue";

/**
 * One worker, drawn exactly like a turn of the chat (2026-10-15: "The
 * swarm UI needs to be aligned more with the regular UI of an agent" — "A
 * worker looks like the agent"). Its steps are the chat's step rows with
 * the chat's own components: what it said as a reasoning row
 * (AgentThinking), every tool call with the hits it brought (AgentToolStep —
 * the same rows, the same door to open one), where it took stock or why it
 * stopped searching (SwarmWorkerStand), a fold onto its Stand
 * (AgentCompactStep). Its answer reads as an answer: through the answer
 * renderer, its citations as the pills an answer carries, a click opening
 * the cited place with its sentence. Watched, not steered (2026-11-29): the
 * lead agent manages its workers.
 */
const props = defineProps<{
    w: SubagentEntry;
    /** Every find's number on this page (lib/swarmWorker). */
    numbers: ReadonlyMap<string, number>;
}>();

const { t } = useI18n();
const viewer = useViewerStore();
const beside = inject(OPENS_BESIDE, null);

const steps = computed<WorkerStep[]>(() => numberedSteps(props.w.log, props.numbers));
const state = computed(() => rowState(props.w));
const working = computed(() => state.value === "active");
/** Between two calls the worker is in a model call: the chat's "working"
 *  row stands, spinning, where no tool row spins. */
const thinking = computed(() => working.value
    && !steps.value.some((s) => s.kind === "tool" && s.active));
const tail = computed(() => thinking.value || state.value === "queued"
    || state.value === "error" || state.value === "stopped" || state.value === "interrupted"
    || state.value === "stopping" || !!props.w.exhausted);

function isLast(i: number): boolean {
    return !tail.value && i === steps.value.length - 1;
}

const answer = computed(() => workerAnswer(props.w, props.numbers));
const answerHtml = computed(() =>
    props.w.answer ? renderAnswer(answer.value.text, answer.value.sources) : "");

/** A citation pill of the answer: the place it names, with the sentence it
 *  stands behind — the answer's own door. */
function onAnswerClick(event: MouseEvent) {
    const cite = (event.target as HTMLElement).closest<HTMLElement>("button.citation");
    if (!cite) return;
    const no = Number(cite.dataset.citation);
    const source = answer.value.sources.find((s) => s.no === no);
    if (!source) return;
    const went = viewer.openCited(source, claimAround(cite));
    if (went && beside) useWorkbenchStore().keepBeside(beside);
}
</script>

<template>
    <div class="flex min-h-0 flex-col" :data-swarm-worker-view="w.index" :data-worker-status="state">
        <div class="min-h-0 flex-1 space-y-2 overflow-y-auto px-2 py-2">
            <h3 class="flex min-w-0 items-baseline gap-1.5 px-1 text-xs" data-swarm-worker-title>
                <span class="shrink-0 font-medium text-foreground">{{ t("agent.swarm.worker", { n: w.index + 1 }) }}</span>
                <span class="text-muted-foreground">·</span>
                <span class="min-w-0 break-words text-foreground/90">{{ w.task }}</span>
            </h3>

            <!-- Its steps, as the chat draws a turn's. -->
            <div v-if="steps.length || tail" data-swarm-worker-steps>
                <template v-for="(step, i) in steps" :key="step.key">
                    <AgentThinking
                        v-if="step.kind === 'thinking'"
                        :step="step"
                        :first="i === 0"
                        :last="isLast(i)"
                    />
                    <!-- With what the call brought beside its count: new,
                         nothing new, the step it repeats (in amber). -->
                    <AgentToolStep
                        v-else-if="step.kind === 'tool'"
                        :step="step"
                        :note="workerToolNote(step, t)"
                        :first="i === 0"
                        :last="isLast(i)"
                    />
                    <AgentCompactStep
                        v-else-if="step.kind === 'compact'"
                        :step="step"
                        :first="i === 0"
                        :last="isLast(i)"
                    />
                    <SwarmWorkerStand
                        v-else-if="step.kind === 'stand'"
                        :step="step"
                        :first="i === 0"
                        :last="isLast(i)"
                    />
                </template>

                <!-- Where the worker is now, or how it ended: the chat's
                     trailing row. -->
                <AgentStepRow v-if="tail" :first="steps.length === 0" :last="true">
                    <template #icon>
                        <LoaderCircle v-if="thinking || state === 'stopping'" class="size-3.5 animate-spin" />
                        <Hourglass v-else-if="state === 'queued'" class="size-3.5" />
                        <CircleAlert v-else-if="state === 'error'" class="size-3.5 text-destructive" />
                        <CircleStop v-else-if="state === 'stopped'" class="size-3.5" />
                        <CircleSlash v-else class="size-3.5" />
                    </template>
                    <p
                        class="px-1.5 py-1 text-xs"
                        :class="state === 'error' ? 'text-destructive' : 'text-muted-foreground'"
                        data-swarm-worker-tail
                        :data-tail="thinking ? 'thinking' : state"
                    >
                        <template v-if="thinking">{{ t("agent.working") }}</template>
                        <template v-else-if="state === 'queued'">{{ t("agent.swarm.column.queuedStation") }}</template>
                        <template v-else-if="state === 'error'">{{ w.error || t("agent.subagentFailed") }}</template>
                        <template v-else-if="state === 'interrupted'">{{ t("agent.swarm.interruptedHint") }}</template>
                        <template v-else-if="state === 'stopping' || state === 'stopped'">{{ t(`agent.swarm.workerStatus.${state}`) }}</template>
                        <template v-else-if="w.exhausted">{{ t("agent.swarm.exhaustedHint") }}</template>
                    </p>
                </AgentStepRow>
            </div>

            <!-- Its answer, as the chat's answers read. -->
            <div
                v-if="answerHtml"
                class="agent-md"
                data-swarm-worker-answer
                v-html="answerHtml"
                @click="onAnswerClick"
            />
            <p v-if="w.answer && w.answerClipped" class="text-xs text-muted-foreground" data-swarm-answer-clipped>
                {{ t("agent.swarm.column.answerClipped") }}
            </p>
        </div>
    </div>
</template>
