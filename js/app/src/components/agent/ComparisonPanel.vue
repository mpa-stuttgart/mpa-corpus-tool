<script setup lang="ts">
import { computed, nextTick, provide, ref, useTemplateRef, watch } from "vue";
import { useI18n } from "vue-i18n";
import { unrefElement, useIntervalFn, useNow } from "@vueuse/core";
import { RotateCcw, Square, Timer, X, Zap } from "@lucide/vue";
import ComparisonLevelPicker from "./ComparisonLevelPicker.vue";
import ComparisonMessage from "./ComparisonMessage.vue";
import ModelSelect from "./ModelSelect.vue";
import DictationButton from "@/components/DictationButton.vue";
import { ScrollArea, ScrollThumb } from "@/components/ui/scroll-area";
import { TooltipButton } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/components/ui/select";
import { Tooltip, TooltipContent, TooltipHint, TooltipTrigger } from "@/components/ui/tooltip";
import type { AgentPanel } from "@/composables/agentPanel";
import { runLabel, useConfigs, type RetrievalRun } from "@/composables/useConfigs";
import { appendDictation } from "@/composables/useSpeechInput";
import type { FilterState } from "@/lib/filters";
import { SWARM_CONTROL } from "@/lib/swarmControl";
import { formatElapsed, SHOW_DURATIONS } from "@/lib/turnTiming";
import type { AgentMessage } from "@/composables/useAgent";

/**
 * One column of the comparison view: a self-contained agent chat pinned to a
 * chosen model AND a chosen data state. The shared prompt at the top of
 * {@link ComparisonView} seeds the first turn; from there the panel is continued
 * on its own through the local follow-up composer — each panel keeps its own
 * session, so the conversations diverge independently.
 *
 * The chat instance comes in as the `panel` prop and lives in the comparison
 * store, NOT here: this component may be unmounted mid-run (the user opens
 * another page) and the run must not go with it.
 *
 * Three axes are selectable in the header: the answering model, the DATA STATE
 * the retrieval runs on — one completed run, with the step keys it pinned — and
 * the analysis LEVELS that state is read at (as computed, or as if it had been
 * analysed for less). That is what makes this view able to answer the
 * questions it exists for: whether a second run of the same pipeline retrieves
 * better than the first, and what a cheaper level would have cost the answer.
 * Changing any axis drops the panel's conversation, or the answers would mix
 * two setups under one thread.
 *
 * And it says how long (2026-10-04, "A comparison measures how long"): the
 * header counts while the column runs and keeps the last turn's time, every
 * step row says what it took, and every answer where its time went. Nowhere
 * else in the interface does a duration stand.
 */
const props = defineProps<{
    panel: AgentPanel;
    model: string;
    runId?: number | null;
    /** The levels the state is read at; null = as computed. */
    aspects?: string[] | null;
    filters?: FilterState;
    queued?: boolean;
    removable?: boolean;
}>();
const emit = defineEmits<{
    "update:model": [value: string];
    // The data state travels with its display name: the history freezes that
    // name so a reopened comparison still says what it compared, even after the
    // pipeline was renamed.
    "update:runId": [value: number, label: string | null];
    "update:aspects": [value: string[] | null];
    remove: [];
}>();

const { t, locale } = useI18n();
const panel = props.panel;
// A swarm in this column is drawn under its delegate row (no column here).
provide(SWARM_CONTROL, { threadId: () => panel.liveThreadId.value });
// The comparison measures time: every step row below says what it took.
provide(SHOW_DURATIONS, true);
const { runs: dataStates, usedRunId, aspectLevels } = useConfigs();

// The panel's model, surfaced as a v-model on the header ModelSelect.
const model = computed({
    get: () => props.model,
    set: (value) => emit("update:model", value),
});

// Same for the data state; the list is loaded once by the parent view. Unlike
// the composer, a column stores the concrete run id even for the adopted state:
// a comparison names what it compared, and must keep naming it after somebody
// adopts a different state elsewhere.
const runId = computed({
    get: () => String(props.runId ?? usedRunId.value ?? ""),
    set: (value) => {
        const run = dataStates.value.find((r) => String(r.run_id) === value);
        emit("update:runId", Number(value), run ? runLabel(run, t) : null);
    },
});

/** The data-state trigger, handed to its menu as the reference (see the
 *  template: the tooltip around it takes the anchor). */
const stateTrigger = useTemplateRef("stateTrigger");
const stateAnchor = computed(() => unrefElement(stateTrigger) ?? undefined);
const selectedState = computed(() =>
    dataStates.value.find((r) => String(r.run_id) === runId.value),
);

const aspects = computed({
    get: () => props.aspects ?? null,
    set: (value) => emit("update:aspects", value),
});

// --- how long -------------------------------------------------------------------

const lastAgent = computed(() => {
    const all = panel.messages.value;
    for (let i = all.length - 1; i >= 0; i--) {
        if (all[i].role === "agent") return all[i] as AgentMessage;
    }
    return null;
});
const { now, pause, resume } = useNow({
    scheduler: (tick) => useIntervalFn(tick, 1000),
    controls: true,
});
watch(() => panel.streaming.value, (on) => (on ? resume() : pause()),
      { immediate: true });
/** While the column runs: how long its turn has been running. Settled: how
 *  long the last one took. */
const clock = computed(() => {
    const msg = lastAgent.value;
    if (!msg) return "";
    const lang = String(locale.value);
    if (panel.streaming.value && msg.streamingSince) {
        const ms = (msg.elapsedMs ?? 0) + now.value.getTime() - msg.streamingSince;
        return formatElapsed(ms, lang);
    }
    return msg.elapsedMs === undefined ? "" : formatElapsed(msg.elapsedMs, lang);
});

// A column that was never touched still ran on SOMETHING — pin the adopted
// state as this column's own as soon as it is known, so the stored comparison
// names a run instead of "whatever was adopted that day". Only while the column
// is empty: a restored one keeps what it actually ran on.
watch(
    [() => props.runId, usedRunId, dataStates],
    () => {
        if (props.runId != null || panel.hasMessages.value) return;
        const id = usedRunId.value;
        if (id == null) return;
        const run = dataStates.value.find((r) => r.run_id === id);
        emit("update:runId", id, run ? runLabel(run, t) : null);
    },
    { immediate: true },
);

function fmtDate(iso: string | null): string {
    if (!iso) return "";
    return new Date(iso).toLocaleString(locale.value, {
        dateStyle: "short", timeStyle: "short",
    });
}

/** What actually differs between two columns — shown as a tooltip on the
 *  picker. The origin pipeline leads: it says where the state came from, while
 *  the run says which pass of it. */
function stateRows(run: RetrievalRun) {
    const rows = [
        { label: t("runs.origin"), value: run.pipeline_name },
        { label: t("documents.settings.configs.embedModel"), value: run.embed_model },
    ];
    if (run.retrieval) {
        rows.push({
            label: t("documents.settings.configs.retrieval"),
            value: t(`documents.settings.configs.mode.${run.retrieval}`),
        });
    }
    if (run.finished_at) {
        rows.push({ label: t("runs.finishedLabel"), value: fmtDate(run.finished_at) });
    }
    return rows;
}

const followup = ref("");
const dictationActive = ref(false);
const dictationError = ref<string | null>(null);
const followupBox = ref<HTMLTextAreaElement | null>(null);
const scroll = ref<InstanceType<typeof ScrollArea> | null>(null);

function sendOptions() {
    return {
        model: props.model || null,
        runId: props.runId ?? null,
        aspects: props.aspects ?? null,
        filters: props.filters,
    };
}

// Switching model, data state or levels mid-conversation would mix answers from
// two setups under one thread — reset so the new one starts clean.
watch(
    () => [props.model, props.runId, (props.aspects ?? []).join("|")],
    () => {
        if (panel.hasMessages.value) panel.reset();
    },
);

async function sendFollowup() {
    if (dictationActive.value) return;
    const text = followup.value;
    // While the panel is streaming, typed text becomes an interjection into
    // the RUNNING research (same as the main composer's steer branch).
    if (panel.streaming.value) {
        if (panel.canSteer.value && text.trim() && panel.steerNow(text)) {
            followup.value = "";
        }
        return;
    }
    if (!text.trim() && !panel.awaitingAnswer.value) return;
    followup.value = "";
    await panel.send(text, sendOptions());
}

function onKeydown(event: KeyboardEvent) {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        void sendFollowup();
    }
}

function acceptDictation(text: string) {
    followup.value = appendDictation(followup.value, text);
}
const placeholder = computed(() => {
    if (panel.streaming.value && panel.canSteer.value) return t("agent.steerPlaceholder");
    return panel.awaitingAnswer.value
        ? t("agent.answerPlaceholder")
        : t("comparison.followupPlaceholder");
});

// Follow the stream: stick to the bottom as new steps/answer arrive.
function findViewport(): HTMLElement | null {
    const el = scroll.value?.$el as HTMLElement | undefined;
    return el?.querySelector<HTMLElement>("[data-slot='scroll-area-viewport']") ?? null;
}
watch(
    () => panel.messages.value,
    () => {
        void nextTick(() => {
            const vp = findViewport();
            if (!vp) return;
            const gap = vp.scrollHeight - vp.scrollTop - vp.clientHeight;
            if (gap < 120) vp.scrollTop = vp.scrollHeight;
        });
    },
    { deep: true, flush: "post" },
);
</script>

<template>
    <div class="sheet flex h-full min-w-0 flex-col" data-column>
        <!-- Panel header: model picker + status + reset/remove. Own band, like a
             workbench column header. -->
        <header class="flex flex-wrap items-center gap-2 border-b border-seam bg-panel-header px-3 py-2">
            <ModelSelect v-model="model" />
            <Select v-if="dataStates.length" v-model="runId">
                <!-- The tooltip inside the select, its trigger around the
                     select's: a trigger anchors the NEAREST popper root, so
                     the tooltip gets the trigger and the menu gets it as its
                     `:reference`. With the tooltip outside, the menu had the
                     anchor and the tooltip none. -->
                <Tooltip>
                    <TooltipTrigger as-child>
                        <!-- The trigger shows the name only: models and dates of
                             the selection are in the dropdown and the tooltip, or
                             the second line would squeeze into the header bar. -->
                        <SelectTrigger
                            ref="stateTrigger"
                            size="sm"
                            class="max-w-44"
                            :aria-label="t('comparison.dataState')"
                        >
                            <span v-if="selectedState" class="truncate">
                                {{ runLabel(selectedState, t) }}
                            </span>
                            <span v-else class="truncate text-muted-foreground">
                                {{ t("comparison.dataState") }}
                            </span>
                        </SelectTrigger>
                    </TooltipTrigger>
                    <TooltipContent v-if="selectedState" side="bottom" align="start">
                        <dl class="grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5">
                            <template v-for="row in stateRows(selectedState)" :key="row.label">
                                <dt class="text-background/70">{{ row.label }}</dt>
                                <dd>{{ row.value }}</dd>
                            </template>
                        </dl>
                    </TooltipContent>
                </Tooltip>
                <SelectContent :reference="stateAnchor">
                    <!-- A run with no pinned data state is shown but
                         cannot be picked: there is nothing to retrieve
                         from it. -->
                    <SelectItem
                        v-for="state in dataStates"
                        :key="state.run_id"
                        :value="String(state.run_id)"
                        :disabled="!state.selectable"
                    >
                        <span class="flex flex-col">
                            <span class="flex items-center gap-1.5">
                                {{ runLabel(state, t) }}
                                <span
                                    v-if="state.used"
                                    class="rounded-[6px] bg-primary/10 px-1.5 py-px text-[10px] font-medium text-primary"
                                >{{ t("runs.used") }}</span>
                            </span>
                            <span class="text-xs text-muted-foreground">
                                <template v-if="state.selectable">
                                    {{ state.embed_model }}
                                    <template v-if="state.retrieval">
                                        · {{ t(`documents.settings.configs.mode.${state.retrieval}`) }}
                                    </template>
                                </template>
                                <template v-else>
                                    {{ t(`runs.status.${state.status}`) }}
                                </template>
                            </span>
                        </span>
                    </SelectItem>
                </SelectContent>
            </Select>
            <!-- Which levels the state is read at; only once the state is
                 known, since what can be limited is that run's to say. -->
            <ComparisonLevelPicker
                v-if="selectedState"
                v-model="aspects"
                :levels="aspectLevels"
                :served="selectedState.aspects ?? []"
                :disabled="panel.streaming.value"
            />
            <span
                v-if="panel.streaming.value"
                class="text-xs text-muted-foreground tabular-nums"
                data-column-clock
            >
                {{ clock ? t("comparison.runningFor", { time: clock }) : t("comparison.running") }}
            </span>
            <span v-else-if="queued" class="text-xs text-muted-foreground">
                {{ t("comparison.queued") }}
            </span>
            <TooltipHint v-else-if="clock" :text="t('comparison.timing.last')">
                <span
                    class="flex items-center gap-1 text-xs text-muted-foreground tabular-nums"
                    data-column-clock
                >
                    <Timer class="size-3.5 shrink-0" />{{ clock }}
                </span>
            </TooltipHint>
            <div class="flex-1" />
            <TooltipButton
                variant="ghost"
                size="icon-sm"
                :disabled="!panel.hasMessages.value || panel.streaming.value"
                :tooltip="t('comparison.resetPanel')"
                @click="panel.reset()"
            >
                <RotateCcw class="size-4" />
            </TooltipButton>
            <TooltipButton
                v-if="removable"
                variant="ghost"
                size="icon-sm"
                :disabled="panel.streaming.value"
                :tooltip="t('comparison.removePanel')"
                @click="emit('remove')"
            >
                <X class="size-4" />
            </TooltipButton>
        </header>

        <!-- Conversation -->
        <ScrollArea ref="scroll" class="min-h-0 flex-1">
            <div class="space-y-4 p-3">
                <p
                    v-if="!panel.hasMessages.value"
                    class="px-1 pt-6 text-center text-sm text-muted-foreground"
                >
                    {{ queued ? t("comparison.queuedHint") : t("comparison.panelEmpty") }}
                </p>
                <ComparisonMessage
                    v-for="(message, i) in panel.messages.value"
                    :key="i"
                    :message="message"
                    @pick-option="(text) => panel.send(text, sendOptions())"
                />
            </div>
        </ScrollArea>

        <!-- Follow-up composer (independent continuation) -->
        <div class="shrink-0 border-t p-2">
            <div
                class="flex flex-wrap items-end gap-2 rounded-xl border border-input bg-transparent px-2 py-1.5 shadow-xs transition-[color,box-shadow] focus-within:border-ring focus-within:ring-3 focus-within:ring-ring/50 dark:bg-input/30"
            >
                <div class="group/scroll relative min-w-0 basis-32 flex-1">
                    <textarea
                        ref="followupBox"
                        v-model="followup"
                        rows="1"
                        :placeholder="placeholder"
                        class="block max-h-40 min-h-8 w-full resize-none bg-transparent py-1 text-sm outline-none"
                        @keydown="onKeydown"
                    />
                    <ScrollThumb :target="followupBox" />
                </div>
                <DictationButton
                    v-model:active="dictationActive"
                    v-model:error="dictationError"
                    @text="acceptDictation"
                />
                <template v-if="panel.streaming.value">
                    <TooltipButton
                        v-if="panel.canFinalize.value"
                        variant="outline"
                        size="icon-sm"
                        :tooltip="t('agent.answerNow')"
                        @click="panel.finalizeNow()"
                    >
                        <Zap class="size-4" />
                    </TooltipButton>
                    <TooltipButton
                        variant="outline"
                        size="icon-sm"
                        :tooltip="t('agent.abort')"
                        @click="panel.abort()"
                    >
                        <Square class="size-4" />
                    </TooltipButton>
                </template>
                <!-- No send button: Enter sends and steers (see the agent
                     composer). -->
            </div>
            <p v-if="dictationError" class="mt-1 text-[11px] text-destructive">
                {{ dictationError }}
            </p>
        </div>
    </div>
</template>
