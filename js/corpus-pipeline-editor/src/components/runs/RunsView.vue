<script setup lang="ts">
import { editorScope, scopeFromQuery, scopeQuery } from "../../lib/scope";
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { Activity, CircleQuestionMark, Cpu, Pause, Play, RefreshCw, Star } from "@lucide/vue";
import { Button, TooltipButton } from "../../ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "../../ui/popover";
import { TooltipHint } from "../../ui/tooltip";
import DataflowDialog from "./DataflowDialog.vue";
import { ScrollArea } from "../../ui/scroll-area";
import { Select, SelectContent, SelectItem, SelectTrigger } from "../../ui/select";
import { Tabs, TabsList, TabsTrigger } from "../../ui/tabs";
import { useEditorHost } from "../../host";
import { usePipelineStore } from "../../stores/pipelines";
import { useRunsStore } from "../../stores/runs";
import { provideStepTitles, useNodeLabel } from "../../lib/useNodeLabel";
import RunCanvas from "./RunCanvas.vue";
import RunStepPanel from "./RunStepPanel.vue";
import RunResultsPanel from "./RunResultsPanel.vue";
import RunResultPanel from "./RunResultPanel.vue";
import RunTimeline from "./RunTimeline.vue";
import RunList from "./RunList.vue";
import ReviewBacklog from "./ReviewBacklog.vue";
import PipelineDot from "./PipelineDot.vue";
import { useRunsStatusStore } from "../../stores/runsStatus";
import { fallbackTextNodes, parseResultItem, sliceOf, tracedGraph,
         type TraceStep } from "../../lib/runs";

/**
 * The runs page (`/runs`) — the operational view of the analysis pipelines for
 * every signed-in user.
 *
 * It is the editor's page, read-only: one pipeline at a time on a full canvas
 * that pans, zooms, arranges itself and opens a step on a click. The graph is
 * not a picture of the pipeline, it IS the pipeline — the same cards, branches
 * and edge counts, with the operating figures on them and packets running the
 * connections where the machine is working right now.
 *
 * Under it the slot strip, because the thing that is otherwise invisible is the
 * BATCHING: one step holds the slot, drains a slice, and the ranking is made
 * again. The card says what a step is doing, the strip says how the slot moved
 * between them.
 *
 * The canvas draws ONE run — the one picked in the list beside it, defaulting
 * to the version of the draft, else the adopted state, else the newest. Its
 * cards carry that version's step keys, so the numbers on them are what that
 * version computed; every step surface opened from here reads the same run.
 *
 * Steering (start/stop/resume/delete, pause) is admin-only, watching is not.
 * Polls every 5 s and stands still while the tab is hidden.
 */
const { t, locale } = useI18n();
const router = useRouter();
const route = useRoute();
const { user } = useEditorHost();
const store = useRunsStore();
// The group's own pipelines, or the default one from the admin section
// (`lib/scope`) — read before the first load, and a different list when it
// changes under the page.
scopeFromQuery(route.query.scope);
watch(() => route.query.scope, (value) => {
    const before = editorScope.value;
    scopeFromQuery(value);
    if (before !== editorScope.value) void store.load();
});
const runsStatus = useRunsStatusStore();
// The node catalogue, for the questions the graph answers per KIND — which
// steps store a text version of their own, and so which of them is a
// deliberate endpoint. Read from the catalogue rather than from a list kept
// here, so a contributed step that produces a reading is marked like any
// built-in one.
const catalogue = usePipelineStore();

const selectedId = ref<number | null>(null);
const selectedNodeId = ref<string | null>(null);

/**
 * The sidebar is a STACK, not a set of tabs: the step, its results, and one
 * result. Each is a whole page of a 384 px column and each is entered from the
 * one before, so the state is which page is on top and the arrow pops it.
 *
 * Held in the ADDRESS rather than here, like the pipeline and the step: three
 * surfaces link straight to one result (the editor's example, a vector's
 * neighbour on the projects page, a step of the trace itself), and a page
 * nothing can link to is a page that has to be found again by hand.
 */
const showResults = ref(false);
/** The result being read: the stored discriminator and the item's id. */
const shownItem = ref<{ kind: string; id: number } | null>(null);
/** The steps that result passed through, as the panel fetched them — the
 *  canvas marks exactly this set, so it is not derived a second time. */
const tracedSteps = ref<TraceStep[]>([]);
/** ALL of them, uncut — the item's whole family, which is what answers "does
 *  the step just clicked have a result for this item" when somebody moves the
 *  selection while a result is open. The canvas marks `tracedSteps`; this one
 *  is never drawn. */
const traceAll = ref<TraceStep[]>([]);
/** Which of them is being read: the ringed card. */
const tracedFocus = ref<string | null>(null);
/** Ticks when the document overview should look again (pipeline switched, or a
 *  step panel was closed after a retry). */
const problemsVersion = ref(0);
let poller: ReturnType<typeof setInterval> | null = null;

/** The pipeline row out of the payload — its name, its runs, its brakes. */
const row = computed(
    () => store.pipelines.find((p) => p.id === selectedId.value) ?? null,
);
/** The same row with the graph of the run being LOOKED at, which is not always
 *  the one the payload came with. Everything that draws reads this. */
const pipeline = computed(() => (row.value ? store.shownRun(row.value) : null));
/** One name per step for the whole page: canvas, strip, list and panels
 *  (`lib/stepTitles`). This component reads the map it provides. */
const stepTitles = provideStepTitles(() => pipeline.value?.nodes ?? []);
const { stepTitle: titleOutside } = useNodeLabel();
function stepTitle(step: { node_id?: string | null; kind?: string | null;
                           label?: string | null }): string {
    return (step.node_id && stepTitles.value.get(step.node_id)) || titleOutside(step);
}
/** The "how it all comes together" dialog behind the header's ? icon. */
const dataflowOpen = ref(false);
const shownRunId = computed(() => pipeline.value?.run_id ?? null);
/** The run the page would open on with no version in the path — what the
 *  address may leave unsaid (`/runs/2` rather than `/runs/2/7`). */
const defaultRunId = computed(() => row.value?.run_id ?? null);
const selectedNode = computed(
    () => pipeline.value?.nodes.find((n) => n.node_id === selectedNodeId.value) ?? null,
);
/** The run whose graph is on the canvas, as a row of the ledger. */
const shownRun = computed(
    () => row.value?.runs.find((r) => r.id === shownRunId.value) ?? null);

/** The sub-graph the open result came out of, or null while none is open.
 *  Read from the step it belongs to: what influenced a result is what stands
 *  above the step that produced it, and reading the same item under another
 *  step moves the whole picture. */
const traced = computed(() =>
    shownItem.value && pipeline.value && tracedSteps.value.length
        ? tracedGraph(tracedSteps.value, pipeline.value.edges, selectedNodeId.value)
        : null);

function closeResult(): void {
    shownItem.value = null;
    tracedSteps.value = [];
    traceAll.value = [];
    tracedFocus.value = null;
}

/** A neighbour of one of this item's vectors, read under the step that made
 *  that vector: both the item and the step move, and the stack stays where it
 *  is. Leaving the runs view for it would lose the graph, the version and the
 *  place in the stack — and comparing two embeddings of ONE step is the whole
 *  reason anybody opened the list. */
function openNeighbour(to: { nodeId: string; id: number }): void {
    if (!shownItem.value) return;
    selectedNodeId.value = to.nodeId;
    shownItem.value = { kind: shownItem.value.kind, id: to.id };
}

/** Pick a step on the canvas or on the slot strip — AT THE DEPTH ALREADY OPEN.
 *
 *  It used to pop the stack back to the step panel, which was the wrong answer
 *  to the gesture people actually make: somebody reading page 41 under the
 *  transcription clicks the projection to see what it made of THE SAME PAGE,
 *  and got sent back to the top of a stack they then had to climb again.
 *
 *  So the depth is kept as far as the new step can carry it, and no further:
 *
 *  1. the same item under the new step, where that step has a result for it —
 *     which is asked of the item's own trace, so it is the same answer the
 *     result page would give;
 *  2. otherwise its RESULT LIST, where it has results at all;
 *  3. otherwise the step itself.
 *
 *  From the step panel nothing is stacked, so nothing changes there. */
/** A step pressed in a run's trouble (RunProblemDocuments): that run on the
 *  canvas, the step selected, its panel — and with it its error list — open.
 *  The run first, because the step keys whose failures were listed are that
 *  run's, and another version's panel would count other rows. */
async function showProblemStep(target: { runId: number; nodeId: string }): Promise<void> {
    if (selectedId.value == null) return;
    await store.chooseRun(selectedId.value, target.runId);
    selectStep(target.nodeId);
}

function selectStep(nodeId: string | null): void {
    const deep = showResults.value || shownItem.value !== null;
    const item = shownItem.value;
    selectedNodeId.value = nodeId;
    if (!nodeId || !deep) {
        showResults.value = false;
        closeResult();
        return;
    }
    // 1. The result page stays put: the panel is keyed by the ITEM, so moving
    //    the focus moves which output is open and refetches nothing.
    const hasResult = item != null
        && traceAll.value.some((s) => s.node_id === nodeId && s.status !== "open");
    if (hasResult) {
        showResults.value = true;      // what the back arrow returns to now
        return;
    }
    closeResult();
    // 2. Its results, where there are any. `done` is what the card counts and
    //    what that list draws, so the two cannot disagree.
    const node = pipeline.value?.nodes.find((n) => n.node_id === nodeId);
    showResults.value = Boolean(node?.done);
}

/** The steps in the machine, by their display names, oldest slice first,
 *  with how many slices each runs. Behind a button in the header, not in it:
 *  as a line it changed width with every slice that started or ended, and on
 *  a narrow screen the header wrapped and the canvas under it jumped
 *  (2026-12-18). The button keeps its place for as long as the run runs. */
const runningSteps = computed(() => {
    const p = pipeline.value;
    const counted = new Map<string, number>();
    for (const s of p?.slices ?? []) counted.set(s.node_id, (counted.get(s.node_id) ?? 0) + 1);
    return [...counted].map(([nodeId, count]) => {
        const node = p?.nodes.find((n) => n.node_id === nodeId);
        const slice = p?.slices?.find((s) => s.node_id === nodeId);
        return { nodeId, count, label: stepTitle(node ?? { node_id: nodeId, ...slice }) };
    });
});
const showsWorking = computed(() =>
    runningSteps.value.length > 0 || shownRun.value?.status === "running");

/** The runs view is a sibling tab of the pipeline editor; the editor itself
 *  stays admin-only, so only admins get the pair. */
function onTab(value: string | number): void {
    // The pipeline travels with the tab. Editor and runs are two views of the
    // SAME graph, so landing on a different one than the one just being looked
    // at is the switch losing the only thing it had to carry.
    if (value === "editor") {
        void router.push({
            name: "admin-pipelines",
            params: selectedId.value != null
                ? { pipeline: String(selectedId.value) }
                : {},
            query: scopeQuery(),
        });
    }
}

/**
 * `/runs/2?step=review` — where the review backlog in the header points, from
 * here and from the editor tab.
 *
 * Held as a one-shot rather than applied straight from the route, for two
 * reasons that pull the same way. The pipeline may not be loaded yet (the
 * store fills asynchronously, and a step id set against a graph that has not
 * arrived is dropped), and the query STAYS in the URL after the click — so a
 * rule that keeps reading it would yank the selection back to the chip every
 * time the five-second poll returns a new pipeline list. Consumed once, then
 * forgotten.
 */
const pendingTarget = ref<
    { pipeline: number; run: number | null; step: string | null;
      review: boolean; results: boolean;
      item: { kind: string; id: number } | null } | null>(null);
/** Bumped when the query asked for the step's review queue to be open. */
const openReview = ref(0);

// The pipeline and the version stand in the PATH (`/runs/2/7`), the place in
// the page in the query: what a pasted link is ABOUT should be the part of it
// a reader sees first.
watch(() => [route.params.pipeline, route.params.run, route.query.step,
             route.query.results, route.query.item], () => {
    const wanted = Number(route.params.pipeline);
    if (!Number.isFinite(wanted) || wanted <= 0) return;
    const raw = route.query.step;
    const step = typeof raw === "string" && raw ? raw : null;
    const askedRun = Number(route.params.run);
    const run = Number.isFinite(askedRun) && askedRun > 0 ? askedRun : null;
    // Both pages are written out (see the address-keeper below), so both are
    // read back as themselves. An item used to IMPLY the list under it, on the
    // grounds that the arrow out of a result has to arrive somewhere — it
    // always does, because an item names a step and the step's own panel is
    // under it either way. What the implication cost is that a FAILURE, which
    // is opened from the step's error list and is by construction not in its
    // result list, came back with an arrow into a list it is not in.
    const item = parseResultItem(route.query.item);
    const results = route.query.results === "1";
    // Our own address-keeping (below) writing the selection back is not an
    // instruction to move — it already describes where we are. Without this
    // the two watchers hand each other the same value forever.
    if (wanted === selectedId.value && step === selectedNodeId.value
        && (run === null || run === shownRunId.value)
        && results === showResults.value
        && item?.kind === shownItem.value?.kind
        && item?.id === shownItem.value?.id) return;
    pendingTarget.value = { pipeline: wanted, run, step,
                            review: route.query.review === "1",
                            results, item };
}, { immediate: true });

/** True while a target is half-applied. The address-keeper below must stand
 *  still for exactly that long: applying one waits twice (the run's graph has
 *  to be fetched, and the pipeline switch has to flush), and each await lets
 *  the keeper run against a selection with the pipeline set and the step not
 *  yet — which it would then write down, taking the step out of the address it
 *  came from. Held in a plain flag rather than by clearing `pendingTarget`
 *  early: the ref is what the watcher reads, so clearing it first is the same
 *  gap by another name. */
let applying = false;

watch([pendingTarget, () => store.pipelines], async () => {
    const target = pendingTarget.value;
    if (applying || !target) return;
    if (!store.pipelines.some((p) => p.id === target.pipeline)) return;
    applying = true;
    try {
        const switching = selectedId.value !== target.pipeline;
        selectedId.value = target.pipeline;
        // The version first: a step id means one run's step key, and the panel
        // below reads whichever run is shown. Landing on the default run with
        // the right step id is how a full queue shows up empty.
        if (target.run !== null) await store.chooseRun(target.pipeline, target.run);
        // Changing the pipeline clears the step (see the watcher below — a step
        // of the graph just left behind means nothing on the new one). So the
        // step goes in after that has run, or it would be cleared the moment it
        // is set.
        if (switching) await nextTick();
        selectedNodeId.value = target.step;
        // The stack, after the step it hangs off — clearing the step clears it
        // (see the watcher below), so setting it first would undo this.
        await nextTick();
        showResults.value = Boolean(target.step) && target.results;
        if (target.item?.kind !== shownItem.value?.kind
            || target.item?.id !== shownItem.value?.id) {
            closeResult();
            shownItem.value = target.item;
        }
        // After the step, so the panel exists to hear it.
        if (target.review && target.step) openReview.value += 1;
    } finally {
        applying = false;
        pendingTarget.value = null;
    }
}, { immediate: true });

/**
 * Keep the address describing what is on screen.
 *
 * The query is how this view is entered — from the review picker, from the
 * editor tab, from a pasted link — and it stayed put afterwards: closing a step
 * left `?step=…` behind, and `?review=1` outlived the dialog it opened. A
 * reload then reopened a queue somebody had just closed, and the address bar
 * described a page that was no longer there.
 *
 * `replace`, not `push`: clicking through the steps of a graph is looking
 * around, not navigating, and it should not take the back button with it.
 */
watch([selectedId, selectedNodeId, shownRunId, showResults, shownItem], () => {
    if (applying || pendingTarget.value) return;
    const params: Record<string, string> = {};
    const query: Record<string, string> = scopeQuery();
    if (selectedId.value != null) params.pipeline = String(selectedId.value);
    // The version travels in the address as well, so a reload and a pasted
    // link come back to the same graph — and only when it is not the one the
    // page would open on anyway.
    if (shownRunId.value != null && shownRunId.value !== defaultRunId.value) {
        params.run = String(shownRunId.value);
    }
    if (selectedNodeId.value) query.step = selectedNodeId.value;
    // The stack, each page named. There are two ways into a result now — the
    // step's result list, and its error list — so which one is under it is a
    // fact about this stack and not something to derive from the item.
    if (selectedNodeId.value && showResults.value) query.results = "1";
    if (selectedNodeId.value && shownItem.value) {
        query.item = `${shownItem.value.kind}:${shownItem.value.id}`;
    }
    const now = route.query;
    const there = route.params;
    const same = String(there.pipeline ?? "") === (params.pipeline ?? "")
        && String(there.run ?? "") === (params.run ?? "")
        && String(now.step ?? "") === (query.step ?? "")
        && String(now.results ?? "") === (query.results ?? "")
        && String(now.item ?? "") === (query.item ?? "")
        && String(now.scope ?? "") === (query.scope ?? "")
        && now.review === undefined;
    // `review` is deliberately never written back: it is a one-shot request to
    // open a queue, not a description of the page.
    if (!same) void router.replace({ name: "runs", params, query });
});

// The primary pipeline is what the worker is computing, so that is what the
// page opens on; the payload lists it first.
watch(
    () => store.pipelines,
    (list) => {
        if (selectedId.value != null && list.some((p) => p.id === selectedId.value)) return;
        selectedId.value = list.find((p) => p.active)?.id ?? list[0]?.id ?? null;
    },
    { immediate: true },
);

// The poll draws the pipeline on screen and only it.
watch(selectedId, (id) => store.setFocus(id), { immediate: true });

// A step of the pipeline just left behind means nothing on the new one.
watch(selectedId, () => {
    selectedNodeId.value = null;
    problemsVersion.value += 1;
});

// The stack hangs off the step: with no step there is nothing for its results
// to be the results OF. `selectStep` pops it for the gestures that pick one;
// this is for the ways a step is left behind without anybody picking another —
// a pipeline switch above all.
watch(selectedNodeId, () => {
    if (!selectedNodeId.value) {
        showResults.value = false;
        closeResult();
    }
});

// Coming back from a step (where items may have been put back into the queue)
// is the moment the overview is worth re-reading.
watch(selectedNodeId, (now, before) => {
    if (before && !now) problemsVersion.value += 1;
});

function onVisibility() {
    if (!document.hidden) void store.load();
}

onMounted(() => {
    void store.load();
    void catalogue.loadNodeTypes();
    poller = setInterval(() => {
        if (!document.hidden) void store.poll();
    }, 5000);
    document.addEventListener("visibilitychange", onVisibility);
});

onUnmounted(() => {
    if (poller) clearInterval(poller);
    poller = null;
    document.removeEventListener("visibilitychange", onVisibility);
});

function fmtDate(iso: string): string {
    const d = new Date(iso);
    return Number.isNaN(d.getTime())
        ? iso
        : d.toLocaleString(locale.value, { dateStyle: "short", timeStyle: "short" });
}
</script>

<template>
    <div class="flex h-full min-h-0 w-full flex-col">
        <!-- Slim header, no coloured band (house style). -->
        <header class="flex min-h-11 shrink-0 flex-wrap items-center gap-2 px-3 py-1.5">
            <Activity class="size-5 text-primary" />
            <h1 class="text-sm font-semibold">{{ t("runs.title") }}</h1>
            <!-- How the pieces come together in the end — the join key, the
                 two search channels, and the LIVE counters of this run. One
                 icon, a dialog behind it; the hover only names it. -->
            <TooltipHint :text="t('runs.dataflowLabel')">
                <button
                    data-tour="runs.dataflow"
                    class="inline-flex size-6 shrink-0 items-center justify-center rounded-sm text-muted-foreground hover:text-foreground"
                    :aria-label="t('runs.dataflowLabel')"
                    @click="dataflowOpen = true"
                >
                    <CircleQuestionMark class="size-3.5" />
                </button>
            </TooltipHint>
            <DataflowDialog
                v-if="dataflowOpen"
                :pipeline="pipeline"
                @close="dataflowOpen = false"
            />

            <!-- Editor and operation view are two tabs of the same page pair;
                 the editor stays admin-only, so only admins see the pair. -->
            <Tabs v-if="user?.isAdmin" model-value="runs" @update:model-value="onTab">
                <!-- p-0.5, not p-1: the strip stays 32 px tall in the header,
                     and the pills inside reach 28 px instead of 23 — over the
                     24 px WCAG 2.5.8 asks of a touch target. -->
                <TabsList class="inline-flex h-8 items-center gap-1 rounded-full bg-muted p-0.5">
                    <TabsTrigger value="editor" class="rounded-full px-3 py-1.5 text-xs">
                        {{ t("pipeline.tabs.editor") }}
                    </TabsTrigger>
                    <TabsTrigger
                        value="runs"
                        class="flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs"
                    >
                        {{ t("pipeline.tabs.runs") }}
                        <!-- The instance as a whole, not the pipeline selected
                             here: the tab is the way TO the run view, and what
                             makes it worth pressing may be in a graph this
                             header is not naming. -->
                        <span
                            v-if="runsStatus.computing || runsStatus.reviewsPending"
                            class="relative flex size-1.5 shrink-0"
                            aria-hidden="true"
                        >
                            <span
                                v-if="runsStatus.computing"
                                class="absolute hidden h-full w-full rounded-full bg-accent-blue opacity-75 motion-safe:inline-flex motion-safe:animate-ping"
                            />
                            <span
                                class="relative inline-flex size-1.5 rounded-full"
                                :class="!runsStatus.computing && runsStatus.reviewsPending
                                    ? 'bg-accent-amber' : 'bg-accent-blue'"
                            />
                        </span>
                    </TabsTrigger>
                </TabsList>
            </Tabs>

            <Select
                v-if="store.pipelines.length"
                :model-value="String(selectedId ?? '')"
                @update:model-value="selectedId = Number($event)"
            >
                <SelectTrigger
                    size="sm"
                    class="h-8 max-w-56 min-w-40 gap-1.5"
                    :aria-label="t('pipeline.select')"
                >
                    <span class="truncate">{{ pipeline?.name ?? "—" }}</span>
                </SelectTrigger>
                <SelectContent>
                    <SelectItem v-for="p in store.pipelines" :key="p.id" :value="String(p.id)">
                        <span class="flex flex-col">
                            <span class="flex items-center gap-1.5">
                                {{ p.name }}
                                <!-- The pipeline the dataset in use came out
                                     of — the same star that marks the run
                                     itself in the list beside the canvas. -->
                                <Star
                                    v-if="p.active"
                                    class="size-3 shrink-0 fill-current text-primary"
                                    :aria-label="t('runs.datasetIs')"
                                />
                                <PipelineDot :pipeline-id="p.id" />
                            </span>
                            <span class="text-xs text-muted-foreground">
                                {{ p.node_count ?? p.nodes.length }} {{ t("pipeline.steps") }}
                            </span>
                        </span>
                    </SelectItem>
                </SelectContent>
            </Select>

            <TooltipHint v-if="row?.active" :text="t('runs.datasetIs')">
                <Star class="size-4 shrink-0 fill-current text-primary" />
            </TooltipHint>
            <span
                v-if="pipeline?.paused"
                class="rounded-[6px] bg-muted px-2 py-0.5 text-xs text-muted-foreground"
            >
                {{ t("runs.paused") }}
            </span>
            <!-- Waiting for a person, over every pipeline — not only the one
                 selected here. See ReviewBacklog. -->
            <ReviewBacklog />
            <!-- The brake that belongs to no pipeline: every step spending a
                 model is held, whatever the individual pipelines say. -->
            <span
                v-if="store.modelsPaused"
                class="rounded-[6px] bg-destructive/10 px-2 py-0.5 text-xs text-destructive"
            >
                {{ t("runs.modelsPaused") }}
            </span>

            <!-- WHICH version is on the canvas. Not "the open run": several
                 versions of a pipeline may be computing at once, and the one
                 being looked at is a choice made in the list beside it. -->
            <span v-if="shownRun" class="text-xs text-muted-foreground">
                {{ t("runs.runNo", { n: shownRun.number }) }}
                &#183; {{ t("runs.started", { date: fmtDate(shownRun.started_at) }) }}
                <template v-if="!shownRun.current">
                    &#183; {{ t("runs.historic") }}
                </template>
            </span>
            <span v-else-if="row" class="text-xs text-muted-foreground">
                {{ t("runs.notStarted") }}
            </span>

            <!-- What the worker is in right now: the canvas says WHERE, this
                 says WHICH. A button of one width and a list behind it, so the
                 header does not reflow with every slice. -->
            <Popover v-if="showsWorking">
                <PopoverTrigger as-child>
                    <Button
                        size="sm"
                        variant="ghost"
                        class="h-6 gap-1.5 px-1.5 text-xs tabular-nums text-accent-blue"
                    >
                        <span
                            class="size-1.5 rounded-full"
                            :class="runningSteps.length ? 'bg-accent-blue' : 'bg-muted-foreground/40'"
                        />
                        {{ t("runs.inMachine.label", { n: runningSteps.length }, runningSteps.length) }}
                    </Button>
                </PopoverTrigger>
                <PopoverContent side="bottom" align="start"
                                class="w-80 max-w-[calc(100vw-2rem)] p-2 text-xs">
                    <p class="px-1.5 pb-1 font-medium">{{ t("runs.inMachine.title") }}</p>
                    <p v-if="!runningSteps.length" class="px-1.5 text-muted-foreground">
                        {{ t("runs.inMachine.none") }}
                    </p>
                    <ul v-else class="grid gap-0.5">
                        <li v-for="step in runningSteps" :key="step.nodeId">
                            <TooltipHint :text="t('runs.inMachine.show')">
                                <button
                                    type="button"
                                    class="flex w-full items-baseline gap-2 rounded-sm px-1.5 py-1 text-left hover:bg-accent"
                                    @click="selectStep(step.nodeId)"
                                >
                                    <span class="min-w-0 flex-1 truncate">{{ step.label }}</span>
                                    <span v-if="step.count > 1"
                                          class="shrink-0 tabular-nums text-muted-foreground">
                                        {{ t("runs.inMachine.slices", { n: step.count }) }}
                                    </span>
                                </button>
                            </TooltipHint>
                        </li>
                    </ul>
                </PopoverContent>
            </Popover>

            <div class="ml-auto flex items-center gap-1">
                <TooltipButton
                    v-if="user?.isAdmin && pipeline"
                    size="icon-sm"
                    variant="ghost"
                    :disabled="store.pausing === pipeline.id"
                    :tooltip="pipeline.paused ? t('runs.resume') : t('runs.pause')"
                    data-tour="runs.pause"
                    @click="store.setPaused(pipeline.id, !pipeline.paused)"
                >
                    <Play v-if="pipeline.paused" />
                    <Pause v-else />
                </TooltipButton>
                <!-- The other brake, beside the first because they belong
                     together and nowhere else: this one is about the MACHINE.
                     It holds every step that spends a model, across all
                     pipelines, so the GPU can go to the live chat while text
                     extraction and everything else carries on. It used to live
                     in an analysis-settings dialog on the holdings page, with a
                     second toggle beside it for the OCR step alone. -->
                <TooltipButton
                    v-if="user?.isAdmin"
                    size="icon-sm"
                    variant="ghost"
                    :disabled="store.pausingModels"
                    :tooltip="store.modelsPaused
                        ? t('runs.releaseModels')
                        : t('runs.holdModels')"
                    data-tour="runs.models"
                    @click="store.setModelsPaused(!store.modelsPaused)"
                >
                    <Cpu :class="store.modelsPaused ? 'text-destructive' : ''" />
                </TooltipButton>
                <TooltipButton
                    size="icon-sm"
                    variant="ghost"
                    :tooltip="t('runs.refresh')"
                    @click="store.load()"
                >
                    <RefreshCw />
                </TooltipButton>
            </div>
        </header>
        <div class="sheet flex min-h-0 w-full flex-1 flex-col">

            <p v-if="store.error" class="shrink-0 border-b px-4 py-2 text-xs text-destructive">
                {{ store.error }}
            </p>

            <div class="flex min-h-0 flex-1">
                <!-- Canvas -->
                <div data-tour="runs.canvas" class="flex min-w-0 flex-1 flex-col">
                    <p
                        v-if="!store.loaded && !store.error"
                        class="px-4 py-8 text-center text-sm text-muted-foreground"
                    >
                        {{ t("runs.loading") }}
                    </p>
                    <p
                        v-else-if="!pipeline"
                        class="px-4 py-8 text-center text-sm text-muted-foreground"
                    >
                        {{ t("runs.empty") }}
                    </p>
                    <RunCanvas
                        v-else
                        :key="pipeline.id"
                        class="min-h-0 flex-1"
                        :pipeline="pipeline"
                        :selected="selectedNodeId"
                        :traced="traced"
                        :focus="tracedFocus"
                        @select="selectStep($event)"
                    />
                    <!-- How the slot moved between the steps — the batching itself. -->
                    <RunTimeline
                        v-if="pipeline"
                        data-tour="runs.strip"
                        :pipeline="pipeline"
                        :window-s="store.windowS"
                        :selected="selectedNodeId"
                        @select="selectStep($event)"
                    />
                </div>

                <!-- The step under the pointer, or the run history. -->
                <aside class="flex w-96 shrink-0 flex-col border-l bg-background">
                    <!-- The stack, deepest first: one result, the step's results,
                         the step itself. Each is entered from the one under it and
                         the arrow in its header pops back to it. -->
                    <RunResultPanel
                        v-if="selectedNode && pipeline && shownItem"
                        :key="`${shownItem.kind}:${shownItem.id}`"
                        :pipeline-id="pipeline.id"
                        :run-id="shownRunId"
                        :target-kind="shownItem.kind"
                        :target-id="shownItem.id"
                        :focus-node="selectedNode.node_id"
                        :edges="pipeline.edges"
                        @back="closeResult"
                        @steps="(marked, all) => { tracedSteps = marked; traceAll = all; }"
                        @focus="tracedFocus = $event"
                        @under="selectedNodeId = $event"
                        @neighbour="openNeighbour"
                    />
                    <RunResultsPanel
                        v-else-if="selectedNode && pipeline && showResults"
                        :pipeline-id="pipeline.id"
                        :run-id="shownRunId"
                        :node="selectedNode"
                        @back="showResults = false"
                        @open="shownItem = $event"
                    />
                    <RunStepPanel
                        v-else-if="selectedNode && pipeline"
                        :pipeline-id="pipeline.id"
                        :run-id="shownRunId"
                        :node="selectedNode"
                        :fallback="fallbackTextNodes(pipeline.nodes, pipeline.edges,
                                                     catalogue.byKind)
                            .has(selectedNode.node_id)"
                        :runs="pipeline.runs"
                        :slice="sliceOf(pipeline, selectedNode.node_id)"
                        :open-review="openReview"
                        @close="selectStep(null)"
                        @results="showResults = true"
                        @open="shownItem = $event"
                    />
                    <!-- One padded column of outlined cards, the shape the
                         editor's sidebars have. The trouble a report is giving
                         is NOT one of them: it belongs to a run, so it opens
                         inside the run it belongs to (see RunList). Above the
                         list it was a heading over nothing — "Reports in
                         trouble", of which pipeline, of which version. -->
                    <ScrollArea v-else class="min-h-0 flex-1">
                        <div class="grid gap-3 p-3">
                            <RunList
                                v-if="row"
                                :pipeline="row"
                                :problems-version="problemsVersion"
                                @step="showProblemStep"
                            />
                        </div>
                    </ScrollArea>
                </aside>
            </div>
        </div>
    </div>
</template>
