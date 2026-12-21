<script setup lang="ts">
import { computed, inject } from "vue";
import { useI18n } from "vue-i18n";
import {
    ChevronRight,
    CircleAlert,
    Cpu,
    LoaderCircle,
    Timer,
} from "@lucide/vue";
import AgentStepRow from "./AgentStepRow.vue";
import AgentThinking from "./AgentThinking.vue";
import AgentCompactStep from "./AgentCompactStep.vue";
import AgentLedgerStep from "./AgentLedgerStep.vue";
import AgentVerifyStep from "./AgentVerifyStep.vue";
import AgentToolStep from "./AgentToolStep.vue";
import StepDuration from "./StepDuration.vue";
import { renderAnswer, renderMarkdown } from "@/lib/markdown";
import { verdictMarks } from "@/lib/agentStream";
import { useViewerStore } from "@/stores/viewer";
import { claimAround, claimFor } from "@/lib/claim";
import { formatElapsed, SHOW_DURATIONS, turnTiming } from "@/lib/turnTiming";
import type { ChatMessage } from "@/composables/useAgent";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * One conversation entry of a {@link createAgentPanel} chat — a sibling of
 * {@link AgentMessage} without the singleton affairs (edit / retry / fork /
 * versions, persistence). Everything a run can DO is here: the live step tree
 * with subagents and clickable tool results, citations that open the report
 * page (as an overlay — the view watches the viewer store).
 *
 * A comparison column draws it. One thing it asks for only under
 * `SHOW_DURATIONS`: how long the turn took and where the time went, under
 * the answer.
 */
const props = defineProps<{ message: ChatMessage }>();
const emit = defineEmits<{
    pickOption: [text: string];
}>();

const { t, locale } = useI18n();
const viewer = useViewerStore();
const timed = inject(SHOW_DURATIONS, false);

const userMsg = computed(() => (props.message.role === "user" ? props.message : null));
const agentMsg = computed(() => (props.message.role === "agent" ? props.message : null));
/** The settled turn's time and its parts, where the surface measures it. A
 *  part that took nothing is left out; a model load is named only when the
 *  turn had to wait for one, since it says nothing about the research. */
const timing = computed(() => {
    const msg = agentMsg.value;
    if (!timed || !msg || msg.status === "streaming") return null;
    const of = turnTiming(msg);
    if (!of) return null;
    const lang = String(locale.value);
    const parts: string[] = [];
    if (of.load > 0) {
        parts.push(t("comparison.timing.load", { time: formatElapsed(of.load * 1000, lang) }));
    }
    if (of.thought > 0) {
        parts.push(t("comparison.timing.thought", { time: formatElapsed(of.thought * 1000, lang) }));
    }
    if (of.calls > 0) {
        parts.push(t("comparison.timing.tools",
                     { n: of.calls, time: formatElapsed(of.tools * 1000, lang) }, of.calls));
    }
    return { total: formatElapsed(of.total, lang), parts };
});

const answerHtml = computed(() =>
    agentMsg.value?.answer
        ? renderAnswer(agentMsg.value.answer, agentMsg.value.sources, [],
                       verdictMarks(agentMsg.value))
        : "",
);
const questionHtml = computed(() =>
    agentMsg.value?.question ? renderMarkdown(agentMsg.value.question) : "",
);

const working = computed(
    () =>
        agentMsg.value?.status === "streaming" &&
        !agentMsg.value.steps.some((s) => s.active) &&
        !agentMsg.value.answer,
);

function isLastStep(i: number): boolean {
    return !working.value && i === (agentMsg.value?.steps.length ?? 0) - 1;
}

/** Citation buttons in the rendered answer open the cited place — the same
 *  `[data-citation]` delegation as the chat column, through the viewer
 *  store's one door (the comparison view shows it as an overlay). A click on
 *  the number brings the sentence it stands in; a click on a source in the
 *  folded list brings the sentence around the answer's number for it, so
 *  both paint the same claim. */
function openCited(no: number, claim?: string) {
    const source = agentMsg.value?.sources.find((s) => s.no === no);
    if (!source) return;
    viewer.openCited(source, claim || claimFor(agentMsg.value?.answer ?? "", no));
}

function onAnswerClick(event: MouseEvent) {
    const target = (event.target as HTMLElement).closest("[data-citation]");
    if (!target || !agentMsg.value) return;
    const no = Number(target.getAttribute("data-citation"));
    if (Number.isFinite(no)) openCited(no, claimAround(target));
}

function openSource(no: number) {
    openCited(no);
}

</script>

<template>
    <!-- User prompt -->
    <div v-if="userMsg" class="flex flex-col items-end gap-1">
        <div
            class="max-w-[85%] rounded-2xl rounded-br-sm bg-primary px-3 py-2 text-sm whitespace-pre-wrap text-primary-foreground"
        >
            {{ userMsg.text }}
        </div>
    </div>

    <!-- Agent turn -->
    <div v-else-if="agentMsg" class="min-w-0 space-y-2">
        <!-- Live step tree -->
        <div v-if="agentMsg.steps.length || working">
            <template v-for="(step, i) in agentMsg.steps" :key="step.key">
                <AgentThinking
                    v-if="step.kind === 'thinking'"
                    :step="step"
                    :first="i === 0"
                    :last="isLastStep(i)"
                />
                <AgentToolStep
                    v-else-if="step.kind === 'tool'"
                    :step="step"
                    :first="i === 0"
                    :last="isLastStep(i)"
                    :researching="agentMsg.status === 'streaming'"
                    :message="agentMsg"
                />
                <!-- The transcript condensed before a round (2026-09-26). -->
                <AgentCompactStep
                    v-else-if="step.kind === 'compact'"
                    :step="step"
                    :first="i === 0"
                    :last="isLastStep(i)"
                />
                <!-- The answer checked, the lead's ledger (2026-10-13). -->
                <AgentVerifyStep
                    v-else-if="step.kind === 'verify'"
                    :step="step"
                    :first="i === 0"
                    :last="isLastStep(i)"
                />
                <AgentLedgerStep
                    v-else-if="step.kind === 'ledger'"
                    :step="step"
                    :first="i === 0"
                    :last="isLastStep(i)"
                />
                <AgentStepRow v-else-if="step.kind === 'model'" :first="i === 0" :last="isLastStep(i)">
                    <template #icon>
                        <LoaderCircle v-if="step.active" class="size-3.5 animate-spin" />
                        <Cpu v-else class="size-3.5" />
                    </template>
                    <div class="flex items-center gap-1.5 py-1 pr-1.5 text-xs text-muted-foreground">
                        <span class="flex-1">
                            {{
                                step.active
                                    ? t("agent.modelLoading")
                                    : t("agent.modelLoaded")
                            }}
                        </span>
                        <!-- Lined up with the times of the rows around it,
                             which keep a chevron's room after theirs. -->
                        <template v-if="timed && !step.active && step.durationS !== undefined">
                            <StepDuration :seconds="step.durationS" />
                            <span class="size-3.5 shrink-0" aria-hidden="true" />
                        </template>
                    </div>
                </AgentStepRow>
            </template>
            <AgentStepRow v-if="working" :first="agentMsg.steps.length === 0" :last="true">
                <template #icon>
                    <LoaderCircle class="size-3.5 animate-spin" />
                </template>
                <div class="py-1 text-xs text-muted-foreground">
                    {{ t("agent.working") }}
                </div>
            </AgentStepRow>
        </div>

        <!-- Answer (citations clickable — the view opens the page as an overlay) -->
        <!-- eslint-disable-next-line vue/no-v-html -- renderAnswer escapes raw HTML -->
        <div v-if="answerHtml" class="agent-md" @click="onAnswerClick" v-html="answerHtml" />

        <!-- Cited rows are one compact disclosure until the reader asks for
             them; the numbered markers in the answer remain directly usable. -->
        <details
            v-if="agentMsg.sources.length"
            class="group/source-list rounded-md border"
        >
            <summary
                class="flex cursor-pointer list-none items-center gap-1.5 px-2 py-1.5 text-xs
                       font-medium text-muted-foreground hover:text-foreground
                       [&::-webkit-details-marker]:hidden"
            >
                <ChevronRight
                    class="size-3.5 shrink-0 transition-transform
                           group-open/source-list:rotate-90"
                />
                <span>{{ t("columns.sources.cited") }}</span>
                <span class="ml-auto tabular-nums">{{ agentMsg.sources.length }}</span>
            </summary>
            <ul class="space-y-0.5 border-t px-2 py-1.5 text-xs text-muted-foreground">
                <li v-for="q in agentMsg.sources" :key="q.no">
                    <button
                        type="button"
                        class="inline-flex max-w-full items-baseline gap-1 text-left hover:text-foreground"
                        @click="openSource(q.no)"
                    >
                        <span class="tabular-nums font-medium">[{{ q.no }}]</span>
                        <span class="min-w-0 truncate">{{ q.file }}</span>
                        <span v-if="q.place" class="shrink-0">{{ q.place }}</span>
                    </button>
                </li>
            </ul>
        </details>

        <!-- Clarifying question -->
        <template v-if="agentMsg.status === 'question'">
            <div class="agent-md" v-html="questionHtml" />
            <div v-if="agentMsg.options?.length" class="flex flex-wrap gap-1.5">
                <button
                    v-for="(opt, i) in agentMsg.options"
                    :key="i"
                    type="button"
                    class="rounded-md border px-2 py-1 text-xs transition-colors hover:bg-accent hover:text-accent-foreground"
                    @click="emit('pickOption', opt)"
                >
                    {{ opt }}
                </button>
            </div>
        </template>

        <!-- Error / aborted -->
        <p
            v-else-if="agentMsg.status === 'error' || agentMsg.status === 'expired'"
            class="flex items-center gap-1.5 text-xs text-destructive"
        >
            <CircleAlert class="size-3.5 shrink-0" />
            {{
                agentMsg.error
                    || t(agentMsg.errorKind === "disconnected" ? "agent.disconnected" : "agent.error")
            }}
        </p>
        <p v-else-if="agentMsg.status === 'aborted'" class="text-xs text-muted-foreground italic">
            {{ t("agent.aborted") }}
        </p>

        <!-- How long the turn took, and where the time went — the comparison
             compares that too. -->
        <p
            v-if="timing"
            data-turn-timing
            class="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px] text-muted-foreground tabular-nums"
        >
            <Timer class="size-3 shrink-0" />
            <TooltipHint :text="t('comparison.timing.total')">
                <span class="font-medium text-foreground/80">
                    {{ timing.total }}
                </span>
            </TooltipHint>
            <span v-for="part in timing.parts" :key="part">
                <span class="pr-1.5 opacity-50" aria-hidden="true">&#183;</span>{{ part }}
            </span>
        </p>
    </div>
</template>
