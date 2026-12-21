<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import {
    ChevronDown, ChevronRight, CopyPlus, Play, Save, Square, Star, Trash2,
} from "@lucide/vue";

import { Button, TooltipButton } from "../../ui/button";
import { TooltipHint } from "../../ui/tooltip";
import { useEditorHost } from "../../host";
import { useRunsStore } from "../../stores/runs";
import { useNodeLabel } from "../../lib/useNodeLabel";
import RunProblemDocuments from "./RunProblemDocuments.vue";
import {
    canResume, currentRun, durationParts, historicRuns, pct, type PipelineRun,
    type RunSummary, type RunsPipeline,
} from "../../lib/runs";

/**
 * The runs of one pipeline: the current version at the top, the history under
 * it, and one of them selected.
 *
 * The two are apart because they are two different things. The CURRENT one is
 * the version of the draft — what the editor is drawing, what starting would
 * start — and it is shown even when nobody has started it, with the button
 * that does. Everything under it is a version that has been left behind: still
 * computable (resume), still choosable as a data state (adopt), and now
 * deletable, which it never was.
 *
 * Selecting a run puts ITS graph on the canvas, and the WHOLE row is that
 * gesture — the buttons on it stop the click, everything else selects. A card
 * that has to be hit on its four-word title is a card most of whose surface
 * does nothing. The numbers under it are that version's — its own step keys —
 * which is the difference between showing a run and merely naming one.
 *
 * Opening a run also opens what it is HAVING TROUBLE with. That list used to
 * sit above this one, over every run at once, under a heading that named
 * neither the pipeline nor the version it was counting — "Reports in trouble"
 * with nothing to hang the question on. Trouble belongs to a run: these are
 * that run's step keys, failing on that run's graph.
 *
 * The STAR is a different selection and a global one: which run's results every
 * research reads, one for the whole instance, whatever pipeline it came out of.
 * The same star marks it in the editor's header, on the button that points at
 * the newest run of the pipeline being drawn.
 */
const props = defineProps<{
    pipeline: RunsPipeline;
    /** Ticks when the trouble of a run is worth re-reading — a step was left,
     *  a retry ran. The lists themselves are otherwise left alone. */
    problemsVersion?: number;
}>();

const emit = defineEmits<{
    /** A step named in a run's trouble was pressed: show it, in that run. */
    (e: "step", target: { runId: number; nodeId: string }): void;
}>();

const { t, locale } = useI18n();
const { stepTitle } = useNodeLabel();
const { user } = useEditorHost();
const store = useRunsStore();

const expanded = ref(new Set<number>());
/** Two clicks for a delete, because a run is not obviously worth a dialog and
 *  very obviously worth a second thought. */
const armed = ref<number | null>(null);

const current = computed(() => currentRun(props.pipeline));
const history = computed(() => historicRuns(props.pipeline));
/** The run a save writes into — the server's rule (`runs.save_target`): the
 *  dataset when it is a version of this pipeline, else the newest run. */
const saveTarget = computed(() => {
    const listed = props.pipeline.runs ?? [];
    return listed.find((r) => r.id === store.usedRunId) ?? listed[0] ?? null;
});
/** Which run's graph is on the canvas. */
const shownId = computed(() =>
    store.chosen[props.pipeline.id] ?? props.pipeline.run_id ?? null);

const isAdmin = computed(() => !!user.value?.isAdmin);

/** The numbers of a run still computing: not in the poll, asked when its row
 *  is open and again with every poll while it stays open — counting every
 *  open run's every step was paid for rows nobody had unfolded (2026-12-18).
 *  A run that has ended carries its frozen count in the payload. */
const liveSummaries = ref<Record<number, RunSummary | null>>({});

async function readLiveSummaries(): Promise<void> {
    const open = (props.pipeline.runs ?? [])
        .filter((r) => expanded.value.has(r.id) && !r.finished_at);
    await Promise.all(open.map(async (r) => {
        const summary = await store.fetchSummary(r.id);
        liveSummaries.value = { ...liveSummaries.value, [r.id]: summary };
    }));
}
watch([expanded, () => store.polled], () => void readLiveSummaries());

function summaryOf(run: PipelineRun): RunSummary | null {
    return run.summary ?? liveSummaries.value[run.id] ?? null;
}

/** Asked and not answered yet: a row that just opened. */
function summaryPending(run: PipelineRun): boolean {
    return !run.summary && !run.finished_at && !(run.id in liveSummaries.value);
}

function toggle(id: number): void {
    const next = new Set(expanded.value);
    if (!next.delete(id)) next.add(id);
    expanded.value = next;
}

function fmtDate(iso: string): string {
    const d = new Date(iso);
    return Number.isNaN(d.getTime())
        ? iso
        : d.toLocaleString(locale.value, { dateStyle: "short", timeStyle: "short" });
}

function duration(run: PipelineRun): string | null {
    const p = durationParts(run.started_at, run.finished_at, locale.value);
    return p ? t(`runs.duration.${p.unit}`, { v: p.value }) : null;
}

function busyWith(id: number): boolean {
    return store.lifecycle === id;
}

/** What resuming would do, in the number it would do it on — the count is the
 *  answer to "is this button for anything", so it says it rather than making a
 *  promise about files that may not have arrived. */
function resumeHint(run: PipelineRun): string {
    return run.owed ? t("runs.resumeOpen", { n: run.owed }) : t("runs.resumeHint");
}

/** Blue means the machine is moving on this version, and it means that
 *  everywhere on this page — the canvas, the rail's dot, this chip. */
function statusClass(run: PipelineRun): string {
    if (run.status === "running") return "bg-accent-blue/10 text-accent-blue-ink";
    return run.status === "done" ? "bg-primary/10 text-primary" : "bg-muted";
}

async function remove(id: number): Promise<void> {
    if (armed.value !== id) {
        armed.value = id;
        return;
    }
    armed.value = null;
    await store.runAction(id, "delete");
}
</script>

<template>
    <!-- Two outlined cards, like the editor's palette blocks and its inspector
         sections: the runs sidebar is a column of the same shape, and a block
         that only announces itself with a hairline reads as more of the list
         above it. -->
    <div class="grid gap-3">
        <!-- The version of the draft. Shown even unstarted: a graph somebody
             has edited and not started is a state with a button on it, and it
             used to be no state at all because saving started it. -->
        <section class="overflow-hidden rounded-[10px] border">
            <header class="border-b px-3 py-2">
                <h3 class="text-xs font-medium">{{ t("runs.current.title") }}</h3>
                <p class="text-[11px] text-muted-foreground">{{ t("runs.current.hint") }}</p>
            </header>

            <div
                v-if="current"
                class="cursor-pointer px-3 py-2 text-xs transition-colors"
                :class="shownId === current.id ? 'bg-accent/40' : 'hover:bg-accent/20'"
                @click="store.chooseRun(pipeline.id, current.id)"
            >
                <div class="flex flex-wrap items-center gap-2">
                    <!-- The version that is actually computing is the one an
                         operator watches, and it was the single row here that
                         could not be opened — a run only got its summary at
                         the moment it closed. It is read live now. -->
                    <TooltipHint :text="t('runs.details')">
                        <button
                            class="inline-flex size-6 shrink-0 items-center justify-center rounded-sm text-muted-foreground hover:text-foreground"
                            :aria-label="t('runs.details')"
                            :aria-expanded="expanded.has(current.id)"
                            @click.stop="toggle(current.id)"
                        >
                            <component
                                :is="expanded.has(current.id) ? ChevronDown : ChevronRight"
                                class="size-3"
                            />
                        </button>
                    </TooltipHint>
                    <!-- The run's name is the row's keyboard target. The row
                         itself answers a mouse click, but a row that is a
                         button with the toggle, the star and the stop box
                         inside it is a control nested in a control. Its
                         visible name is its accessible name (WCAG 2.5.3:
                         a voice user says what they see); what a press does
                         is the tooltip. -->
                    <TooltipHint :text="t('runs.showHint')">
                        <button
                            type="button"
                            class="rounded-sm font-medium outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
                            :class="shownId === current.id ? 'text-primary' : ''"
                            :aria-pressed="shownId === current.id"
                            @click.stop="store.chooseRun(pipeline.id, current.id)"
                        >
                            {{ t("runs.runNo", { n: current.number }) }}
                        </button>
                    </TooltipHint>
                    <span class="rounded-[6px] px-1.5 py-px" :class="statusClass(current)">
                        {{ t(`runs.status.${current.status}`) }}
                    </span>
                    <TooltipButton
                        v-if="current.selectable"
                        size="icon-sm"
                        variant="ghost"
                        class="ml-auto size-6"
                        :disabled="current.id === store.usedRunId
                            || store.adopting === current.id"
                        :tooltip="current.id === store.usedRunId
                            ? t('runs.datasetIs') : t('runs.datasetUse')"
                        @click.stop="store.adopt(current.id)"
                    >
                        <Star
                            class="size-3.5"
                            :class="current.id === store.usedRunId
                                ? 'fill-current text-primary'
                                : 'text-muted-foreground'"
                        />
                    </TooltipButton>
                    <span class="w-full text-muted-foreground">
                        {{ t("runs.started", { date: fmtDate(current.started_at) }) }}
                        <template v-if="duration(current)">
                            &#183; {{ duration(current) }}
                        </template>
                    </span>
                </div>
                <div
                    v-if="isAdmin && ((current.status === 'running'
                        && current.id !== store.usedRunId) || canResume(current))"
                    class="mt-1.5 flex flex-wrap items-center gap-1"
                >
                    <!-- Not on the dataset: it keeps itself up to date, and the
                         server refuses the stop (the brake is the pause). -->
                    <Button
                        v-if="current.status === 'running'"
                        size="sm"
                        variant="ghost"
                        class="h-6 px-1.5 text-xs"
                        :disabled="busyWith(current.id)"
                        @click.stop="store.runAction(current.id, 'stop')"
                    >
                        <Square class="size-3" />
                        {{ t("runs.stop") }}
                    </Button>
                    <TooltipHint v-else-if="canResume(current)" :text="resumeHint(current)">
                        <Button
                            size="sm"
                            variant="ghost"
                            class="h-6 px-1.5 text-xs"
                            :disabled="busyWith(current.id)"
                            @click.stop="store.runAction(current.id, 'resume')"
                        >
                            <Play class="size-3" />
                            {{ t("runs.resumeRun") }}
                        </Button>
                    </TooltipHint>
                </div>

                <ul
                    v-if="expanded.has(current.id) && summaryOf(current)?.nodes?.length"
                    class="mt-1.5 grid gap-1.5 pl-5"
                >
                    <li v-for="s in summaryOf(current)!.nodes" :key="s.node_id">
                        <div class="flex items-baseline justify-between gap-2">
                            <span class="truncate text-muted-foreground">
                                {{ stepTitle(s) }}
                            </span>
                            <span class="shrink-0 tabular-nums">
                                {{ t("runs.node.counts", {
                                    done: s.done.toLocaleString(locale),
                                    total: s.total.toLocaleString(locale),
                                }) }}
                            </span>
                        </div>
                        <span class="mt-0.5 block h-1 overflow-hidden rounded-full bg-muted">
                            <span
                                class="block h-full rounded-full bg-primary/70"
                                :style="{ width: pct(s.done, s.total) + '%' }"
                            />
                        </span>
                    </li>
                </ul>
                <p
                    v-else-if="expanded.has(current.id)"
                    class="mt-1.5 pl-5 text-muted-foreground"
                >
                    {{ summaryPending(current) ? t("runs.summaryPending") : t("runs.noSummary") }}
                </p>

                <!-- What this version is having trouble with, in the row it is
                     the trouble of. `click.stop` because the row selects the
                     run: retrying a report is not a request to redraw the
                     canvas. -->
                <RunProblemDocuments
                    v-if="expanded.has(current.id)"
                    class="mt-2 ml-5"
                    :pipeline-id="pipeline.id"
                    :run-id="current.id"
                    :version="problemsVersion ?? 0"
                    @click.stop
                    @step="emit('step', { runId: current.id, nodeId: $event })"
                />
            </div>

            <!-- Never started, or started and then edited: either way the draft
                 is not any run's version, and this is the only place that says
                 so. -->
            <div v-else class="px-3 py-2.5 text-xs">
                <p class="font-medium">{{ t("runs.notStarted") }}</p>
                <p class="mt-0.5 leading-relaxed text-muted-foreground">
                    {{ t("runs.notStartedHint") }}
                </p>
                <!-- The same two answers as the editor's header: into the run
                     (the dataset, else the newest), or beside it. -->
                <div v-if="isAdmin" class="mt-2 flex flex-wrap gap-1.5">
                    <TooltipHint
                        v-if="saveTarget"
                        :text="t(saveTarget.id === store.usedRunId
                            ? 'runs.saveHintDataset' : 'runs.saveHint',
                                 { n: saveTarget.number })"
                    >
                        <Button
                            size="sm"
                            class="h-7 text-xs"
                            :disabled="store.lifecycle === pipeline.id"
                            @click="store.saveRun(pipeline.id)"
                        >
                            <Save class="size-3" />
                            {{ t("runs.save", { n: saveTarget.number }) }}
                        </Button>
                    </TooltipHint>
                    <TooltipHint :text="t('runs.newRunHint')">
                        <Button
                            size="sm"
                            :variant="saveTarget ? 'outline' : 'default'"
                            class="h-7 text-xs"
                            :disabled="store.lifecycle === pipeline.id"
                            @click="store.startRun(pipeline.id)"
                        >
                            <component :is="saveTarget ? CopyPlus : Play" class="size-3" />
                            {{ saveTarget ? t("runs.newRun") : t("runs.start") }}
                        </Button>
                    </TooltipHint>
                </div>
            </div>
        </section>

        <section class="overflow-hidden rounded-[10px] border">
            <header class="border-b px-3 py-2">
                <h3 class="text-xs font-medium">{{ t("runs.history") }}</h3>
                <p class="text-[11px] text-muted-foreground">{{ t("runs.historyHint") }}</p>
            </header>
            <p
                v-if="!history.length"
                class="px-3 py-3 text-center text-xs text-muted-foreground"
            >
                {{ t("runs.noHistory") }}
            </p>
            <ul v-else class="divide-y">
                <li
                    v-for="r in history"
                    :key="r.id"
                    class="cursor-pointer px-3 py-2 text-xs transition-colors"
                    :class="shownId === r.id ? 'bg-accent/40' : 'hover:bg-accent/20'"
                    @click="store.chooseRun(pipeline.id, r.id)"
                >
                    <div class="flex flex-wrap items-center gap-2">
                        <TooltipHint :text="t('runs.details')">
                            <button
                                class="inline-flex size-6 shrink-0 items-center justify-center rounded-sm text-muted-foreground hover:text-foreground"
                                :aria-label="t('runs.details')"
                                :aria-expanded="expanded.has(r.id)"
                                @click.stop="toggle(r.id)"
                            >
                                <component
                                    :is="expanded.has(r.id) ? ChevronDown : ChevronRight"
                                    class="size-3"
                                />
                            </button>
                        </TooltipHint>
                        <TooltipHint :text="t('runs.showHint')">
                            <button
                                type="button"
                                class="rounded-sm font-medium outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
                                :class="shownId === r.id ? 'text-primary' : ''"
                                :aria-pressed="shownId === r.id"
                                @click.stop="store.chooseRun(pipeline.id, r.id)"
                            >
                                {{ t("runs.runNo", { n: r.number }) }}
                            </button>
                        </TooltipHint>
                        <span
                            class="rounded-[6px] px-1.5 py-px"
                            :class="statusClass(r)"
                        >
                            {{ t(`runs.status.${r.status}`) }}
                        </span>
                        <TooltipButton
                            v-if="r.selectable"
                            size="icon-sm"
                            variant="ghost"
                            class="ml-auto size-6"
                            :disabled="r.id === store.usedRunId || store.adopting === r.id"
                            :tooltip="r.id === store.usedRunId
                                ? t('runs.datasetIs') : t('runs.datasetUse')"
                            @click.stop="store.adopt(r.id)"
                        >
                            <Star
                                class="size-3.5"
                                :class="r.id === store.usedRunId
                                    ? 'fill-current text-primary'
                                    : 'text-muted-foreground'"
                            />
                        </TooltipButton>
                        <span class="w-full text-muted-foreground">
                            {{ t("runs.started", { date: fmtDate(r.started_at) }) }}
                            <template v-if="duration(r)">&#183; {{ duration(r) }}</template>
                        </span>
                    </div>

                    <div v-if="isAdmin" class="mt-1 flex flex-wrap items-center gap-1">
                        <!-- Resume is the other half of a run carrying its
                             graph: the same version, meeting a bigger corpus. -->
                        <Button
                            v-if="r.status === 'running' && r.id !== store.usedRunId"
                            size="sm"
                            variant="ghost"
                            class="h-6 px-1.5 text-xs"
                            :disabled="busyWith(r.id)"
                            @click.stop="store.runAction(r.id, 'stop')"
                        >
                            <Square class="size-3" />
                            {{ t("runs.stop") }}
                        </Button>
                        <TooltipHint
                            v-else-if="r.status !== 'running' && canResume(r)"
                            :text="resumeHint(r)"
                        >
                            <Button
                                size="sm"
                                variant="ghost"
                                class="h-6 px-1.5 text-xs"
                                :disabled="busyWith(r.id)"
                                @click.stop="store.runAction(r.id, 'resume')"
                            >
                                <Play class="size-3" />
                                {{ t("runs.resumeRun") }}
                            </Button>
                        </TooltipHint>
                        <!-- Not for the adopted state: the server refuses it,
                             and a button that only ever answers with an error
                             is worse than none. -->
                        <TooltipButton
                            v-if="r.id !== store.usedRunId"
                            size="icon-sm"
                            variant="ghost"
                            class="ml-auto size-6"
                            :disabled="busyWith(r.id)"
                            :tooltip="armed === r.id ? t('runs.deleteConfirm') : t('runs.delete')"
                            @click.stop="remove(r.id)"
                        >
                            <Trash2 class="size-3" :class="armed === r.id ? 'text-destructive' : ''" />
                        </TooltipButton>
                    </div>

                    <ul
                        v-if="expanded.has(r.id) && summaryOf(r)?.nodes?.length"
                        class="mt-1.5 grid gap-1.5 pl-5"
                    >
                        <li v-for="s in summaryOf(r)!.nodes" :key="s.node_id">
                            <div class="flex items-baseline justify-between gap-2">
                                <span class="truncate text-muted-foreground">
                                    {{ stepTitle(s) }}
                                </span>
                                <span class="shrink-0 tabular-nums">
                                    {{ t("runs.node.counts", {
                                        done: s.done.toLocaleString(locale),
                                        total: s.total.toLocaleString(locale),
                                    }) }}
                                </span>
                            </div>
                            <span class="mt-0.5 block h-1 overflow-hidden rounded-full bg-muted">
                                <span
                                    class="block h-full rounded-full bg-primary/70"
                                    :style="{ width: pct(s.done, s.total) + '%' }"
                                />
                            </span>
                        </li>
                    </ul>
                    <p
                        v-else-if="expanded.has(r.id)"
                        class="mt-1.5 pl-5 text-muted-foreground"
                    >
                        {{ summaryPending(r) ? t("runs.summaryPending") : t("runs.noSummary") }}
                    </p>

                    <RunProblemDocuments
                        v-if="expanded.has(r.id)"
                        class="mt-2 ml-5"
                        :pipeline-id="pipeline.id"
                        :run-id="r.id"
                        :version="problemsVersion ?? 0"
                        @click.stop
                        @step="emit('step', { runId: r.id, nodeId: $event })"
                    />
                </li>
            </ul>
        </section>
    </div>
</template>
