<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import {
    ArrowLeft, ChevronDown, ChevronRight, ExternalLink, LoaderCircle, Sigma,
    SquareArrowOutUpRight,
} from "@lucide/vue";
import { TooltipButton } from "../../ui/button";
import { TooltipHint } from "../../ui/tooltip";
import { ScrollArea } from "../../ui/scroll-area";
import TraceStepBody from "./TraceStepBody.vue";
import VectorNeighbors from "../items/VectorNeighbors.vue";
import { useNodeLabel } from "../../lib/useNodeLabel";
import { useRunsStore } from "../../stores/runs";
import { useEditorHost } from "../../host";
import { openFileHref, stepsAbove, type ItemTrace, type ItemVector,
         type TraceStep, type VectorInfo } from "../../lib/runs";
import { pictureUrl } from "../../lib/contentTypes";

/**
 * ONE stored result: what the corpus holds about this item, and every step
 * that had a hand in it.
 *
 * For a year this was a dialog over the canvas — which put a modal veil over
 * the one picture that says where these steps sit, exactly while somebody was
 * reading what they did. It is a sub-page of the sidebar instead: the graph
 * stays visible and marks the steps listed here, the arrow goes back to the
 * step's result list, and clicking a step here rings its card over there.
 *
 * What it shows is unchanged from the dialog: the item itself, WHAT THE CORPUS
 * HOLDS about it before how it got there, then each step's stored output in
 * full with the input it read. The rendering of one step's data lives in
 * TraceStepBody, shared with the editor's real example.
 */
const props = defineProps<{
    pipelineId: number;
    /** The RUN whose graph is on screen — its step keys are what is read. */
    runId?: number | null;
    /** The stored discriminator (see ItemTrace.target_kind) — open, because a
     *  plugin type carries its own. */
    targetKind: string;
    targetId: number;
    /** The step this result is read UNDER: the one the back arrow returns to,
     *  and the one expanded first. */
    focusNode?: string | null;
    /** The graph, for the one question this panel asks of it: which steps
     *  stand above the one the result belongs to. See `steps` below. */
    edges?: { from_node: string; to_node: string }[];
}>();
const emit = defineEmits<{
    (e: "back"): void;
    /** The steps this item passed through: the ones the canvas marks (cut down
     *  to what stands above this result), and ALL of them beside it. The page
     *  above needs the second to answer "does the step just clicked have a
     *  result for this item" without fetching the trace a second time. */
    (e: "steps", steps: TraceStep[], all: TraceStep[]): void;
    /** Which of them is being read — the ringed card. */
    (e: "focus", nodeId: string | null): void;
    /** Read this same item under ANOTHER of its steps: the result moves, the
     *  item does not. */
    (e: "under", nodeId: string): void;
    /** Read ANOTHER item — a neighbour of one of this item's vectors — under
     *  the step that made that vector. Both move. */
    (e: "neighbour", to: { nodeId: string; id: number }): void;
}>();

const { t } = useI18n();
const host = useEditorHost();
const store = useRunsStore();
const { nodeTitle } = useNodeLabel();

const trace = ref<ItemTrace | null>(null);
const loading = ref(false);

/**
 * The steps this page lists — the trace's, cut down to what stands ABOVE the
 * step the result belongs to.
 *
 * A trace answers with the item's family: a page's own rows and its file's, so
 * that the whole story of a report reads in one place. That is the right answer
 * for a page ABOUT an item and the wrong one for a page about one RESULT — the
 * file's metadata extraction, its register lookup and the picture arm all have
 * a row here and none of them had a hand in this page's text. Same question as
 * the canvas beside it, asked once and answered the same way, so a listed step
 * and a marked card are the same set.
 */
const steps = computed(() => {
    const all = trace.value?.steps ?? [];
    if (!props.edges || !props.focusNode) return all;
    const above = stepsAbove(props.edges, props.focusNode);
    return all.filter((s) => above.has(s.node_id));
});
const expanded = ref(new Set<string>());
const brokenThumb = ref(false);

/* What a vector is NEAR, on demand — the same list the division of a file
 * offers, because it answers the same question and this is where somebody is
 * already standing when they ask it. Whether an embedding landed where it
 * should is not readable off a result on its own; what says it is the nearest
 * others in the same set.
 *
 * From here a neighbour leads to its OWN result under the step that made the
 * vector, not out to the projects page: the reason to look is to compare two
 * embeddings of one step, and leaving the run view to do it loses the graph,
 * the version and the place in the stack. */
const near = ref<Record<string, VectorInfo | null>>({});

function vectorKey(v: ItemVector): string {
    return `${v.channel}:${v.step_key}`;
}

async function openNear(v: ItemVector): Promise<void> {
    const key = vectorKey(v);
    if (key in near.value) {
        const { [key]: _gone, ...rest } = near.value;
        near.value = rest;
        return;
    }
    if (!v.pipeline_id || !v.node_id) return;
    near.value = { ...near.value, [key]: null };
    // Of the version that MADE the vector: a node id means a different step
    // under a different graph.
    const info = await store.loadVector(v.pipeline_id, v.node_id,
                                        props.targetId, false,
                                        v.run_id ?? props.runId ?? null);
    near.value = { ...near.value, [key]: info ?? null };
}

// A vector whose step no graph knows any more names no node, and then there is
// nothing to open — the same rule as everywhere else on this page.
function neighbourOpenable(v: ItemVector): boolean {
    return Boolean(v.pipeline_id && v.node_id);
}

watch(() => [props.pipelineId, props.runId, props.targetKind,
             props.targetId].join("|"), async () => {
    loading.value = true;
    trace.value = null;
    near.value = {};
    try {
        trace.value = (await store.loadTrace(
            props.pipelineId, props.targetKind, props.targetId,
            props.runId)) ?? null;
        const first = props.focusNode
            && steps.value.some((s) => s.node_id === props.focusNode)
            ? props.focusNode
            : (steps.value[0]?.node_id ?? null);
        expanded.value = new Set(first ? [first] : []);
        emit("focus", first);
    } finally {
        loading.value = false;
    }
}, { immediate: true });

// The canvas marks what this list shows, so it is told from the list itself
// rather than from each place the list changes: it moves when a trace arrives,
// when one is cleared for the next fetch, AND when the step that owns the page
// moves, because another step has another above.
watch(steps, (list) => emit("steps", list, trace.value?.steps ?? []),
      { immediate: true });

// Reading the same item under ANOTHER of its steps: the trace does not move,
// so nothing is fetched again — the step that owns the page does, and with it
// which output is open and which card wears the ring.
watch(() => props.focusNode, (nodeId) => {
    if (!nodeId || loading.value) return;
    if (!steps.value.some((s) => s.node_id === nodeId)) return;
    expanded.value = new Set([...expanded.value, nodeId]);
    emit("focus", nodeId);
});

function toggle(nodeId: string): void {
    const next = new Set(expanded.value);
    if (next.has(nodeId)) next.delete(nodeId);
    else next.add(nodeId);
    expanded.value = next;
    // Opening a step is what says "this one" — the card that gets the ring.
    // Closing the last one leaves the sub-graph marked and nothing ringed.
    emit("focus", next.has(nodeId) ? nodeId
        : ([...next][next.size - 1] ?? null));
}

function statusLabel(step: TraceStep): string {
    return t(`runs.trace.status.${step.status}`);
}

const title = computed(() => {
    const tr = trace.value;
    if (!tr) return t("runs.trace.title");
    return tr.place
        ? t("runs.errors.at", { file: tr.filename ?? "?", place: tr.place })
        : (tr.filename ?? t("runs.trace.title"));
});
</script>

<template>
    <div class="flex h-full min-h-0 flex-col">
        <header class="flex shrink-0 items-center gap-2 border-b px-3 py-2">
            <TooltipButton
                size="icon-sm"
                variant="ghost"
                class="-ml-1 shrink-0"
                :tooltip="t('runs.trace.back')"
                @click="emit('back')"
            >
                <ArrowLeft />
            </TooltipButton>
            <div class="min-w-0 flex-1">
                <h2 class="truncate text-sm font-semibold">{{ title }}</h2>
                <p class="truncate text-xs text-muted-foreground">
                    {{ t("runs.trace.subtitle") }}
                </p>
            </div>
            <TooltipHint v-if="trace?.filename" :text="t('runs.item.open')">
                <a
                    :href="openFileHref(host, trace.doc_id, trace.project_id) ?? undefined"
                    target="_blank"
                    rel="noopener"
                    class="shrink-0 rounded-[6px] p-1 text-muted-foreground hover:text-accent-blue"
                    :aria-label="t('runs.item.open')"
                >
                    <ExternalLink class="size-3.5" />
                </a>
            </TooltipHint>
        </header>

        <div v-if="loading" class="flex flex-1 items-center justify-center">
            <LoaderCircle class="size-5 animate-spin text-muted-foreground" />
        </div>

        <ScrollArea v-else-if="trace" class="min-h-0 flex-1">
            <!-- The item itself: crop and caption for a figure. -->
            <div
                v-if="trace.figure"
                class="flex items-start gap-3 border-b px-3 py-3"
            >
                <img
                    v-if="trace.figure.item_type && !brokenThumb"
                    :src="`${pictureUrl(trace.figure.figure_id, trace.figure.item_type)}`"
                    class="max-h-40 max-w-40 shrink-0 rounded-[6px] border object-contain"
                    :alt="trace.figure.caption ?? ''"
                    @error="brokenThumb = true"
                />
                <div class="min-w-0 text-xs text-muted-foreground">
                    <p v-if="trace.figure.caption" class="text-foreground">
                        {{ trace.figure.caption }}
                    </p>
                    <p>{{ t(`runs.review.kind.${trace.figure.figure_kind === "table" ? "table" : "figure"}`) }}</p>
                </div>
            </div>

            <!-- WHAT THE CORPUS HOLDS about this item, before how it got there.
                 The steps below answer "how", which is the longer question and
                 was the only one this view answered — so checking a result
                 meant reading six step outputs to find out what the corpus
                 actually says. -->
            <section v-if="trace.published" class="border-b px-3 py-3">
                <h3 class="text-[11px] font-medium text-muted-foreground">
                    {{ t("runs.trace.published") }}
                </h3>
                <p
                    v-if="trace.published.label"
                    class="mt-1 text-xs text-muted-foreground"
                >
                    {{ trace.published.label }}
                </p>
                <p
                    v-if="trace.published.text"
                    class="mt-1 max-h-40 overflow-auto whitespace-pre-wrap rounded-[6px] bg-muted/60 px-2 py-1.5 text-xs leading-relaxed"
                >{{ trace.published.text }}</p>
                <!-- Not indexed is a PROPERTY and not a failure: a layout block
                     is real, addressable and deliberately not a search hit. -->
                <p v-else class="mt-1 text-xs text-muted-foreground">
                    {{ trace.published.indexed
                        ? t("items.noText") : t("items.notIndexed") }}
                </p>
                <!-- A vector is a MARK and never numbers, and it opens on
                     what it is NEAR — the one thing that says whether the
                     embedding landed where it should. -->
                <div
                    v-for="v in trace.published.vectors"
                    :key="vectorKey(v)"
                    class="mt-1.5 rounded-[6px] bg-muted/60"
                >
                    <button
                        class="flex w-full min-w-0 items-center gap-1.5 px-2 py-1.5 text-left text-[11px] disabled:opacity-50"
                        :disabled="!neighbourOpenable(v)"
                        :aria-expanded="vectorKey(v) in near"
                        @click="openNear(v)"
                    >
                        <component
                            :is="vectorKey(v) in near ? ChevronDown : ChevronRight"
                            class="size-3 shrink-0 text-muted-foreground"
                        />
                        <Sigma
                            class="size-3 shrink-0"
                            :class="v.excluded
                                ? 'text-muted-foreground'
                                : v.channel === 'visual'
                                  ? 'text-accent-amber-ink' : 'text-accent-blue'"
                        />
                        <span class="min-w-0 truncate" :class="v.excluded ? 'opacity-60' : ''">
                            {{ t(`items.vector.${v.channel}`, {
                                model: v.model || "?", dim: v.dim,
                                step: v.step_label || v.step_key.slice(0, 8),
                            }) }}
                        </span>
                    </button>
                    <div
                        v-if="vectorKey(v) in near"
                        class="border-border/60 border-t px-2 py-1.5 text-xs"
                    >
                        <VectorNeighbors
                            :info="near[vectorKey(v)] ?? null"
                            :can-open="() => neighbourOpenable(v)"
                            :open-hint="t('runs.trace.openNeighbour')"
                            @open="emit('neighbour',
                                        { nodeId: v.node_id!, id: $event.target_id })"
                        />
                    </div>
                </div>
                <p
                    v-if="!trace.published.vectors.length"
                    class="mt-1.5 text-[11px] text-muted-foreground"
                >
                    {{ t("runs.trace.noVector") }}
                </p>
            </section>

            <!-- The steps, in execution order — the same set the canvas marks.
                 Opening one rings its card; the arrow beside it reads this same
                 item under THAT step instead, which is what moves the page the
                 back arrow returns to (and with it this list, because another
                 step has another above). -->
            <section
                v-for="step in steps"
                :key="step.node_id"
                class="border-b"
            >
                <div class="flex items-center gap-1 pr-1.5">
                    <button
                        class="flex min-w-0 flex-1 items-center gap-2 py-2 pl-3 text-left"
                        :aria-expanded="expanded.has(step.node_id)"
                        @click="toggle(step.node_id)"
                    >
                        <component
                            :is="expanded.has(step.node_id) ? ChevronDown : ChevronRight"
                            class="size-3.5 shrink-0 text-muted-foreground"
                        />
                        <span class="min-w-0 flex-1 truncate text-xs font-medium">
                            {{ nodeTitle(step) }}
                        </span>
                        <span
                            class="shrink-0 rounded-[6px] px-1.5 py-px text-[10px]"
                            :class="step.status === 'done'
                                ? 'bg-primary/10 text-primary'
                                : step.status === 'error'
                                    ? 'bg-destructive/10 text-destructive'
                                    : step.status === 'retrying'
                                        ? 'bg-accent-amber/10 text-accent-amber-ink'
                                        : 'bg-muted text-foreground/70'"
                        >
                            {{ statusLabel(step) }}
                        </span>
                    </button>
                    <TooltipButton
                        v-if="step.node_id !== focusNode"
                        size="icon-sm"
                        variant="ghost"
                        class="shrink-0"
                        :tooltip="t('runs.trace.openUnder')"
                        @click="emit('under', step.node_id)"
                    >
                        <SquareArrowOutUpRight />
                    </TooltipButton>
                </div>

                <div v-if="expanded.has(step.node_id)" class="px-3 pb-3 pl-8">
                    <!-- Keyed on step AND item, so walking to a neighbour item
                         does not carry the previous item's vector or broken-
                         image flags along. -->
                    <TraceStepBody
                        :key="`${step.node_id}:${step.target_id}`"
                        :pipeline-id="pipelineId"
                        :run-id="runId"
                        :step="step"
                    />
                </div>
            </section>
        </ScrollArea>

        <p v-else class="p-6 text-center text-sm text-muted-foreground">
            {{ store.error ?? t("runs.trace.loadFailed") }}
        </p>
    </div>
</template>
