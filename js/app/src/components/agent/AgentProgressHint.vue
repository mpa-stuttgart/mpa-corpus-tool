<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from "vue";
import { useResizeObserver } from "@vueuse/core";
import { useI18n } from "vue-i18n";
import { CornerDownRight } from "@lucide/vue";
import { useAgent, type AgentMessage } from "@/composables/useAgent";
import { outlookOf, showsCeiling, STAGE_FILL } from "@/lib/outlook";
import { chatOverlayHeight } from "@/composables/useChatOverlay";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * What the running research is doing, over the composer.
 *
 * On top, since 2026-09-27, the OUTLOOK: how near the answer is, as a word
 * and a three-step meter — "Das dauert noch", "Mittendrin", "Gleich fertig"
 * — and beside it where that comes from (the model being loaded, three of
 * five directions done, the model's own judgement, the last round). The
 * people using it asked whether there is time for a coffee; the answer is a
 * stage, never minutes (lib/outlook).
 *
 * Under it, the STATUS the round gave when it was asked where it stands —
 * what it is doing and what it will do next, in a few words. The backend puts
 * that question to the model itself, beside the round it is about
 * (`agentgraph/progress.py`), because nothing outside the model can answer it.
 * It stands over the composer, where the eye already is when somebody is
 * waiting, and it holds still for as long as the state holds.
 */

const { t } = useI18n();
const agent = useAgent();

/** The turn at the bottom of the conversation, while it is running. */
const live = computed<AgentMessage | null>(() => {
    if (!agent.streaming.value) return null;
    const last = agent.messages.value.at(-1);
    return last?.role === "agent" && last.status === "streaming" ? last : null;
});

const progress = computed(() => live.value?.progress ?? null);

const showStatus = computed(
    () => !!live.value && !!(progress.value?.doing || progress.value?.next),
);

/** How near the answer is — a stage, never a clock (lib/outlook). */
const outlook = computed(() => outlookOf(live.value, { finalizing: agent.finalizing.value }));
const showOutlook = computed(() => !!outlook.value);
const outlookFill = computed(() => (outlook.value ? STAGE_FILL[outlook.value.stage] : 0));
/** Where the stage comes from, in words; empty where the word says it all. */
const outlookWhy = computed(() => {
    const o = outlook.value;
    if (!o) return "";
    if (o.why === "swarm") return t("agent.outlook.why.swarm", { done: o.done ?? 0, total: o.total ?? 0 });
    if (o.why === "model" || o.why === "rounds") {
        if (o.round === undefined) return "";
        return showsCeiling(o)
            ? t("agent.outlook.why.roundCeiling", { round: o.round, budget: o.budget ?? o.round })
            : t("agent.outlook.why.round", { round: o.round });
    }
    return t(`agent.outlook.why.${o.why}`);
});

/*
 * A swarm asks the person nothing (2026-11-29): the lead manages its workers,
 * and what a worker does stands in its work in the swarm column — no line
 * here.
 */

/**
 * Once the answer is being written the caption steps back: what the research
 * is doing is now in plain sight, and the caption hangs over the very lines
 * being read. It comes back if the answer is withdrawn (a discard, a steer).
 */
const answering = computed(() => !!live.value?.answer);

// The caption covers the bottom of the conversation; the timeline keeps that
// much room under its last line so nothing is read through it.
const stack = ref<HTMLElement | null>(null);
useResizeObserver(stack, ([entry]) => {
    chatOverlayHeight.value = Math.round(entry.contentRect.height);
});
onBeforeUnmount(() => (chatOverlayHeight.value = 0));

</script>

<template>
    <!-- Over the composer, not in it: the box below keeps its size and the
         timeline above scrolls on underneath. `pointer-events-none` on the
         stack so only the cards themselves catch a click — the conversation
         behind them stays readable and clickable.
         `chat-measure` inside the column's `px-2`: the same box the composer
         and the transcript stand in, so the caption's left edge is theirs.
         Spanning the whole column instead, it hung at the column's edge while
         everything around it stood centred on the measure
         (2026-09-26: "nach links verschoben"). -->
    <div class="pointer-events-none absolute inset-x-0 bottom-full z-20 px-2 pb-2">
        <div
            ref="stack"
            data-agent-caption-measure
            class="chat-measure flex flex-col items-start gap-1.5"
        >
            <Transition name="motion-hint">
                <!-- One caption box: what it is doing. Muted and small: this is
                     a caption on work in progress, and it must not read as an
                     answer. -->
                <div
                    v-if="(showStatus || showOutlook) && !answering"
                    data-agent-caption
                    class="pointer-events-auto grid max-w-full gap-y-1 rounded-md border
                           bg-background/95 px-2.5 py-1.5 text-xs shadow-xs backdrop-blur-sm"
                >
                    <!-- How near the answer is: a meter of three that fills
                         as the research goes, and the word for it. It holds
                         still — no loop, no clock: what moves is a segment
                         taking its colour when the stage changes. One hint for
                         the row: where the model judged the stage itself, it
                         says so instead of the general one. -->
                    <TooltipHint
                        v-if="showOutlook && outlook"
                        :text="outlook.why === 'model' ? t('agent.outlook.modelHint') : t('agent.outlook.hint')"
                    >
                        <div
                            data-agent-outlook
                            :data-outlook-stage="outlook.stage"
                            :data-outlook-why="outlook.why"
                            class="flex max-w-full flex-wrap items-center gap-x-2 gap-y-1"
                        >
                            <span class="flex shrink-0 items-center gap-0.5" aria-hidden="true" data-outlook-meter>
                                <span
                                    v-for="segment in 3"
                                    :key="segment"
                                    class="h-1 w-3 rounded-full transition-colors duration-500"
                                    :class="segment <= outlookFill
                                        ? (outlook.stage === 'near' ? 'bg-emerald-600 dark:bg-emerald-500' : 'bg-accent-blue')
                                        : 'bg-muted-foreground/25'"
                                />
                            </span>
                            <span class="font-medium text-foreground">{{ t(`agent.outlook.stage.${outlook.stage}`) }}</span>
                            <span v-if="outlookWhy" class="min-w-0 text-muted-foreground">{{ outlookWhy }}</span>
                        </div>
                    </TooltipHint>
                    <div
                        v-if="showStatus"
                        data-agent-progress
                        class="flex max-w-full flex-wrap items-center gap-x-2 gap-y-1"
                    >
                        <!-- No mark and deliberately NOT a spinner. The step tree
                             above is already spinning for the whole turn, and a
                             second turning thing on the same screen reads as a
                             second thing happening. This line is not a progress
                             indicator: it is a sentence about the research, and it
                             holds still. What moves here is the text, when the
                             next round reports. -->
                        <span class="min-w-0 text-foreground">
                            <span class="sr-only">{{ t("agent.progress.now") }}: </span>
                            {{ progress?.doing }}
                        </span>
                        <!-- The arrow is what says "and then"; the word is there
                             for a reader who gets no icon. -->
                        <span
                            v-if="progress?.next"
                            class="flex min-w-0 items-center gap-1 text-muted-foreground"
                        >
                            <CornerDownRight class="size-3 shrink-0" />
                            <span class="sr-only">{{ t("agent.progress.next") }}: </span>
                            {{ progress.next }}
                        </span>
                    </div>
                </div>
            </Transition>
        </div>
    </div>
</template>
