<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronRight, ExternalLink, RotateCcw, UserCheck, X } from "@lucide/vue";
import { Button, TooltipButton } from "../../ui/button";
import { TooltipHint } from "../../ui/tooltip";
import { ScrollArea } from "../../ui/scroll-area";
import ReviewDialog from "./ReviewDialog.vue";
import AttributeReviewDialog from "./AttributeReviewDialog.vue";
import { useEditorHost } from "../../host";
import { useRunsStore } from "../../stores/runs";
import {
    clockOf, doneText, etaParts, itemHangs, openFileHref, nodeState, pct,
    type PipelineRun, type RunNode, type RunSlice, type RunSlot,
    type StepErrors, type StepRetry,
} from "../../lib/runs";
import { FILE_TYPE, contentTypeName, pictureUrl } from "../../lib/contentTypes";
import { useNodeLabel } from "../../lib/useNodeLabel";

/**
 * One step, opened from the canvas.
 *
 * The card on the canvas has room for the two numbers that fit on it; this is
 * where the rest lives — every figure the payload carries for the step, its
 * place in the scheduler's ranking with the parameters that put it there, the
 * slices it last had the slot for, and what the same step reached in the runs
 * before this one. A run history that only ever shows totals cannot answer "is
 * this step slower than last time", which is the question an operator has.
 */
const props = defineProps<{
    pipelineId: number;
    /** The RUN whose graph is on screen — its step keys are the ones every
     *  fetch below has to read. Null while the pipeline has never been started
     *  and the draft is drawn. */
    runId?: number | null;
    node: RunNode;
    /** Deliberate endpoint: a text version the projection does not pick. */
    fallback?: boolean;
    runs: PipelineRun[];
    slice: RunSlice | null;
    /** Ticks when somebody asked for this step's queue directly (the review
     *  picker, or a pasted `?review=1`). A counter and not a flag: asking twice
     *  for the same step has to reopen it, and a flag that is already true says
     *  nothing the second time. */
    openReview?: number;
}>();
const emit = defineEmits<{
    (e: "close"): void;
    (e: "results"): void;
    /** Open ONE failure: the same result page a successful item gets, which is
     *  where the inputs, the picture and the message are. Straight from here
     *  and not through the result list, because that list is what the step
     *  PRODUCED and a failure is by construction not in it. */
    (e: "open", item: { kind: string; id: number }): void;
}>();

const { t, te, locale } = useI18n();
const host = useEditorHost();
const { user } = host;
const store = useRunsStore();
const { kindLabel, kindDescription, stepTitle } = useNodeLabel();

const title = computed(() => stepTitle(props.node));

/** WHAT this step works on, resolved. `input_type` is a FACET for half the
 *  catalogue — `*item`, `*described` — and naming a question rather than a
 *  thing, so this panel printed the facet verbatim as the unit and asked the
 *  trace route for an item kind called `*described`, which is not one. The
 *  server resolves it (`_artefact_of` -> `work.item_type`); the fallback is
 *  only for a payload from before it did. */
const artefact = computed(() => props.node.item_type || props.node.input_type);

// From the registry the payload ships, not from this package's catalogue: a
// type a plugin contributes has no translation here (see lib/contentTypes).
const unitLabel = computed(() =>
    contentTypeName(store.byContentType[artefact.value], locale.value,
                    artefact.value));

const state = computed(() => nodeState(props.node));

const stateText = computed(() => {
    if (props.node.blocked_by) {
        return t("runs.node.blocked", { step: props.node.blocked_by });
    }
    if (state.value === "waiting") return t("runs.node.waiting");
    if (state.value === "done") return doneText(t, props.node.errors);
    return t("runs.step.running");
});

const etaText = computed(() => {
    const p = etaParts(props.node.eta_s, locale.value);
    return p ? t(`runs.node.eta.${p.unit}`, { v: p.value }) : null;
});

const rateText = computed(() => {
    const r = props.node.rate_per_min;
    return r != null ? t("runs.node.rate", { n: r.toLocaleString(locale.value) }) : null;
});

function n(value: number): string {
    return value.toLocaleString(locale.value);
}

/* --- batching --------------------------------------------------------------- */

const sched = computed(() => props.node.sched);

/** Why this step is not in the running, in the user's words. */
const waitText = computed(() => {
    const s = sched.value;
    if (!s?.reason) return null;
    if (s.reason === "cold_below_min_batch") {
        return t("runs.wait.cold_below_min_batch", {
            n: n(s.pending),
            min: n(s.min_batch),
        });
    }
    // The panel is where a failure gets spelt out: the message the step threw
    // is the whole difference between "nothing is happening" and "a model name
    // in this step does not exist here".
    if (s.reason === "step_failing") {
        return t("runs.wait.step_failing", { error: s.error ?? "" });
    }
    // An outage: whose, since when, how often tried, and that nothing was
    // charged for it — the hold lives in the planner and nowhere else, so the
    // failure list and the database stay empty while this says it is failing.
    if (s.reason === "service_restarting" && s.since) {
        const args = {
            plugin: s.plugin ?? "",
            at: clockOf(s.since, locale.value),
            n: n(s.failures ?? 1),
            cause: s.cause ?? "",
        };
        return s.plugin
            ? t("runs.wait.plugin_down", args)
            : t("runs.wait.service_down", args);
    }
    return te(`runs.wait.${s.reason}`) ? t(`runs.wait.${s.reason}`) : s.reason;
});

function duration(secs: number): string {
    const v = Math.max(1, Math.round(secs));
    return v >= 90
        ? t("runs.timeline.durMin", { v: Math.round(v / 60) })
        : t("runs.timeline.durSec", { v });
}

function startedAgo(agoS: number): string {
    return agoS >= 5400
        ? t("runs.timeline.startedAgoH", { n: (Math.round(agoS / 360) / 10).toLocaleString(locale.value) })
        : t("runs.timeline.startedAgo", { n: Math.max(1, Math.round(agoS / 60)) });
}

/** The step's own slices, newest first — the batching as it actually ran.
 *  Asked of the run when the panel opens and again whenever this step's slice
 *  changes, which is when a new one has finished; the poll does not carry the
 *  history (2026-12-18). */
const recentSlots = ref<RunSlot[]>([]);
watch(
    [() => props.runId, () => props.node.node_id, () => props.slice?.seq ?? null],
    async ([runId, nodeId]) => {
        recentSlots.value = runId != null
            ? await store.fetchStepSlots(runId, nodeId)
            : [];
    },
    { immediate: true },
);

/** Taking far longer than this step's own pace on the one item — the answer to
 *  "where is it hanging". */
const itemStuck = computed(() =>
    Boolean(props.slice?.item
            && itemHangs(props.slice.item.since_s, props.node.rate_per_min)),
);

/* --- failed items -----------------------------------------------------------
 *
 * The list is fetched when the step is opened, not with the five-second poll:
 * it resolves documents, pages and crops, and nobody needs that until they look
 * at it. Retrying is admin (steering), reading is not.
 */
const errors = ref<StepErrors | null>(null);
const loadingErrors = ref(false);
const busy = ref(false);
const brokenThumbs = ref(new Set<number>());

/* --- human review ------------------------------------------------------------
 *
 * A review step settles every subject with a provisional answer and leaves a
 * queue of them: this panel is where the person who revises it gets in. The
 * surface itself is a working dialog; closing it re-polls so the graph's
 * counters move with what was decided.
 *
 * WHICH dialog depends on what is being reviewed, and there are two: a picture
 * (crop, every statement, one corrected text) and a file (its declared facts,
 * who says what about each, a correction per field). Which kinds those are is
 * the catalogue's answer (`revisable`) — it was tested against the name
 * `human.review` here, which is how the second kind arrived with a queue and
 * no way into it.
 */
const reviewOpen = ref(false);
const revisable = computed(() => props.node.revisable ?? false);
const reviewsFile = computed(() => props.node.item_type === FILE_TYPE);

// Arriving with the queue already open is the whole point of the picker: it
// asked which queue, so landing on the panel and making a person find the
// button again is one click too many. Guarded on the declaration — the request
// rides a route, and a route can name a step that is not a review step.
watch(() => props.openReview, (n) => {
    if (n && revisable.value) reviewOpen.value = true;
}, { immediate: true });

function closeReview(): void {
    reviewOpen.value = false;
    void store.load();
}

/** The two lists, in the order they matter. */
const blocks = computed(() => [
    { key: "failed", title: t("runs.errors.items"), final: true,
      items: errors.value?.items ?? [] },
    { key: "retrying", title: t("runs.errors.retryingItems"), final: false,
      items: errors.value?.retrying ?? [] },
]);

async function loadErrors(): Promise<void> {
    errors.value = null;
    if (!props.node.errors && !props.node.retrying) return;
    loadingErrors.value = true;
    try {
        errors.value = (await store.loadErrors(props.pipelineId, props.node.node_id,
                                               props.runId)) ?? null;
    } finally {
        loadingErrors.value = false;
    }
}

// The run too: another version of the same step writes under other keys, and
// a list kept from the last one beside the same count is the wrong list.
watch(() => [props.pipelineId, props.runId, props.node.node_id, props.node.errors].join("|"),
      () => void loadErrors(), { immediate: true });

async function retry(what: StepRetry): Promise<void> {
    busy.value = true;
    try {
        const result = await store.retry(props.pipelineId, props.node.node_id, what,
                                         props.runId);
        if (result) await loadErrors();
    } finally {
        busy.value = false;
    }
}

function itemLabel(item: { filename?: string | null; place?: string | null }): string {
    if (!item.filename) return t("runs.errors.unknownItem");
    // `place` is already rendered by the type that owns the address — this
    // surface neither reads a locator nor decides what a part is called.
    return item.place
        ? t("runs.errors.at", { file: item.filename, place: item.place })
        : item.filename;
}


/** What this step reached in each closed run — only the runs that recorded it. */
const inRuns = computed(() =>
    props.runs
        .filter((r) => r.status !== "running")
        .map((r) => ({
            run: r,
            node: r.summary?.nodes?.find((s) => s.node_id === props.node.node_id) ?? null,
        }))
        .filter((row) => row.node !== null),
);

/* --- results ------------------------------------------------------------------
 *
 * The numbers above say how much the step did; WHAT it did is a page of its
 * own (RunResultsPanel), reached from here. It used to expand in place — a
 * search field, a paged list and a dialog over the canvas — which put three
 * surfaces into a 384 px column and a veil over the graph they are about.
 */
const hasResults = computed(() =>
    props.node.trackable && !revisable.value);
</script>

<template>
    <div class="flex h-full min-h-0 flex-col">
        <header class="flex shrink-0 items-center gap-2 border-b px-3 py-2">
            <div class="min-w-0 flex-1">
                <h2 class="truncate text-sm font-semibold">{{ title }}</h2>
                <!-- The kind under an authored label; under the kind's own
                     name it would be the same line twice. -->
                <p v-if="node.label" class="truncate text-xs text-muted-foreground">
                    {{ kindLabel(node.kind) }}
                </p>
            </div>
            <TooltipButton
                size="icon-sm"
                variant="ghost"
                :tooltip="t('runs.step.close')"
                @click="emit('close')"
            >
                <X />
            </TooltipButton>
        </header>

        <!-- One bordered card per block, on a padded column — the same shape
             the editor's palette and inspector use. Full-bleed rows separated
             by hairlines read as one endless list on a panel this narrow; a
             card says where a block begins and ends without a heading having
             to carry that on its own. -->
        <ScrollArea class="min-h-0 flex-1">
            <div class="grid auto-rows-min gap-3 p-3">
                <!-- What this step does, before its numbers: the counters only
                     make sense against the mechanism. -->
                <p
                    v-if="kindDescription(node.kind)"
                    class="rounded-[10px] border bg-muted/30 p-2.5 text-[11px] leading-relaxed text-muted-foreground"
                >
                    {{ kindDescription(node.kind) }}
                </p>

                <!-- The branch ends here ON PURPOSE — said in full where a person
                     reads the details, not only as a badge on the card. -->
                <div v-if="fallback" class="rounded-[10px] border bg-muted/30 p-2.5">
                    <p class="text-[11px] font-medium">
                        {{ t("pipeline.fallbackBadge") }}
                    </p>
                    <p class="text-[11px] leading-relaxed text-muted-foreground">
                        {{ t("pipeline.fallbackHint") }}
                    </p>
                </div>

                <!-- The human step: its queue IS the step, so the way in comes
                     first. Looking is for everyone, deciding stays admin — the
                     dialog gates its own buttons. -->
                <section
                    v-if="revisable"
                    class="overflow-hidden rounded-[10px] border border-primary/30 bg-primary/5"
                >
                    <header class="flex flex-wrap items-center gap-2 px-3 py-2">
                        <UserCheck class="size-4 shrink-0 text-primary" />
                        <h3 class="text-xs font-medium">
                            {{ t("runs.review.title", { n: n(node.pending) }) }}
                        </h3>
                        <Button
                            size="sm"
                            variant="outline"
                            class="ml-auto h-7"
                            @click="reviewOpen = true"
                        >
                            {{ t("runs.review.open") }}
                        </Button>
                    </header>
                    <p class="px-3 pb-2 text-[11px] leading-relaxed text-muted-foreground">
                        {{ t("runs.review.hint") }}
                    </p>
                </section>

                <!-- Failed items first: when a step has them, they are why this
                     panel was opened. Reading is for everyone, putting an item back
                     into the queue is steering and stays admin. -->
                <section
                    v-if="node.errors || node.retrying"
                    class="overflow-hidden rounded-[10px] border border-destructive/30 bg-destructive/5"
                >
                    <header class="flex flex-wrap items-center gap-2 px-3 py-2">
                        <h3 v-if="node.errors" class="text-xs font-medium text-destructive">
                            {{ t("runs.errors.title", { n: n(node.errors) }) }}
                        </h3>
                        <h3 v-else class="text-xs font-medium">
                            {{ t("runs.errors.retryingTitle", { n: n(node.retrying) }) }}
                        </h3>
                        <Button
                            v-if="user?.isAdmin && node.errors"
                            size="sm"
                            variant="outline"
                            class="ml-auto h-7"
                            :disabled="busy"
                            @click="retry({ everything: true })"
                        >
                            <RotateCcw class="size-3.5" />
                            {{ t("runs.errors.retryAll") }}
                        </Button>
                    </header>

                    <p v-if="loadingErrors" class="px-3 pb-2 text-xs text-muted-foreground">
                        {{ t("runs.errors.loading") }}
                    </p>

                    <template v-else-if="errors">
                        <p v-if="errors.sampled" class="px-3 pb-1 text-[11px] text-muted-foreground">
                            {{ t("runs.errors.sampled", { n: n(errors.items.length) }) }}
                        </p>

                        <!-- The error picture: one outage is one line, not sixty. -->
                        <ul class="divide-y border-t">
                            <li
                                v-for="g in errors.groups"
                                :key="g.group"
                                class="flex items-start gap-2 px-3 py-1.5 text-xs"
                            >
                                <span class="w-10 shrink-0 tabular-nums text-destructive">
                                    {{ n(g.count) }}&#215;
                                </span>
                                <TooltipHint :text="g.message">
                                    <span class="min-w-0 flex-1 break-words">
                                        {{ g.message || t("runs.errors.noMessage") }}
                                    </span>
                                </TooltipHint>
                                <TooltipButton
                                    v-if="user?.isAdmin"
                                    size="icon-sm"
                                    variant="ghost"
                                    class="shrink-0"
                                    :disabled="busy"
                                    :tooltip="t('runs.errors.retryGroup')"
                                    @click="retry({ group: g.group })"
                                >
                                    <RotateCcw />
                                </TooltipButton>
                            </li>
                        </ul>

                        <!-- And the items themselves: the crop that failed, the
                             report page it sits on, one press to try it again.
                             Two blocks, because they need different things: the
                             final ones a person, the stumbling ones only a look. -->
                        <template v-for="block in blocks" :key="block.key">
                        <h4
                            v-if="block.items.length"
                            class="border-t px-3 py-1.5 text-[11px] font-medium text-muted-foreground"
                        >
                            {{ block.title }}
                        </h4>
                        <ul v-if="block.items.length" class="divide-y border-t">
                            <li
                                v-for="item in block.items"
                                :key="`${item.target_kind}-${item.target_id}`"
                                class="flex items-start gap-2 px-3 py-1.5"
                            >
                                <img
                                    v-if="item.figure_id && item.item_type && !brokenThumbs.has(item.figure_id)"
                                    :src="`${pictureUrl(item.figure_id, item.item_type, 72)}`"
                                    class="mt-0.5 size-9 shrink-0 rounded-[4px] border object-cover"
                                    :alt="itemLabel(item)"
                                    loading="lazy"
                                    @error="brokenThumbs = new Set(brokenThumbs).add(item.figure_id!)"
                                />
                                <!-- The row IS the way in. A failure had no
                                     page at all: the only thing to press was
                                     the link out to the PDF, which shows the
                                     report and nothing about the step — not
                                     what it was given, not what it answered,
                                     not why it stopped. -->
                                <TooltipHint :text="t('runs.errors.openResult')">
                                    <button
                                        type="button"
                                        class="min-w-0 flex-1 cursor-pointer text-left"
                                        @click="emit('open', { kind: item.target_kind,
                                                               id: item.target_id })"
                                    >
                                        <!-- The page number must survive a long report
                                             name: it is what makes the item findable. -->
                                        <p class="flex items-baseline gap-1 text-xs">
                                            <span class="min-w-0 truncate">
                                                {{ item.filename || t("runs.errors.unknownItem") }}
                                            </span>
                                            <span v-if="item.place" class="shrink-0 tabular-nums text-muted-foreground">
                                                {{ item.place }}
                                            </span>
                                        </p>
                                        <p class="truncate text-[11px] text-muted-foreground">
                                            <!-- A stumble the guard refused to CHARGE
                                                 carries no count: it was attributed to
                                                 the model, not to the item, so the
                                                 budget is untouched. "0 attempts" would
                                                 read as a contradiction. -->
                                            <span v-if="item.attempts">
                                                {{ t("runs.errors.attempts", { n: item.attempts }) }}
                                            </span>
                                            <span v-else>{{ t("runs.errors.uncounted") }}</span>
                                            <template v-if="item.error">&#183; {{ item.error }}</template>
                                        </p>
                                    </button>
                                </TooltipHint>
                                <TooltipHint
                                    v-if="item.doc_id != null"
                                    :text="t('runs.errors.open')"
                                >
                                    <a
                                        :href="openFileHref(host, item.doc_id, item.project_id) ?? undefined"
                                        target="_blank"
                                        rel="noopener"
                                        class="mt-0.5 shrink-0 rounded-[6px] p-1 text-muted-foreground hover:text-accent-blue"
                                        :aria-label="t('runs.errors.open')"
                                    >
                                        <ExternalLink class="size-3.5" />
                                    </a>
                                </TooltipHint>
                                <TooltipButton
                                    v-if="user?.isAdmin"
                                    size="icon-sm"
                                    variant="ghost"
                                    class="shrink-0"
                                    :disabled="busy"
                                    :tooltip="block.final ? t('runs.errors.retryOne') : t('runs.errors.resetOne')"
                                    @click="retry({ target_ids: [item.target_id] })"
                                >
                                    <RotateCcw />
                                </TooltipButton>
                            </li>
                        </ul>
                        </template>
                    </template>
                </section>

                <dl class="divide-y overflow-hidden rounded-[10px] border text-sm">
                    <div class="flex items-center justify-between gap-3 px-3 py-2">
                        <dt class="text-muted-foreground">{{ t("runs.step.state") }}</dt>
                        <dd class="rounded-[6px] bg-primary/10 px-2 py-0.5 text-xs text-primary">
                            {{ stateText }}
                        </dd>
                    </div>
                    <div v-if="node.model" class="flex items-center justify-between gap-3 px-3 py-2">
                        <dt class="text-muted-foreground">{{ t("runs.step.model") }}</dt>
                        <dd class="min-w-0 truncate font-mono text-xs">{{ node.model }}</dd>
                    </div>
                    <div class="flex items-center justify-between gap-3 px-3 py-2">
                        <dt class="text-muted-foreground">{{ t("runs.step.unit") }}</dt>
                        <dd class="text-xs">{{ unitLabel }}</dd>
                    </div>

                    <template v-if="node.trackable">
                        <div class="px-3 py-2">
                            <div class="flex items-center justify-between gap-3">
                                <dt class="text-muted-foreground">{{ t("runs.step.progress") }}</dt>
                                <dd class="tabular-nums">
                                    {{ t("runs.node.counts", { done: n(node.done), total: n(node.total) }) }}
                                </dd>
                            </div>
                            <span class="mt-1.5 block h-1 overflow-hidden rounded-full bg-muted">
                                <span
                                    class="block h-full rounded-full bg-primary/70"
                                    :style="{ width: pct(node.done, node.total) + '%' }"
                                />
                            </span>
                        </div>
                        <div class="flex items-center justify-between gap-3 px-3 py-2">
                            <dt class="text-muted-foreground">{{ t("runs.step.pending") }}</dt>
                            <dd class="tabular-nums">{{ n(node.pending) }}</dd>
                        </div>
                        <div class="flex items-center justify-between gap-3 px-3 py-2">
                            <dt class="text-muted-foreground">{{ t("runs.step.rate") }}</dt>
                            <dd class="tabular-nums">{{ rateText ?? "—" }}</dd>
                        </div>
                        <div class="flex items-center justify-between gap-3 px-3 py-2">
                            <dt class="text-muted-foreground">{{ t("runs.step.eta") }}</dt>
                            <dd class="tabular-nums">{{ etaText ?? "—" }}</dd>
                        </div>
                        <div class="flex items-center justify-between gap-3 px-3 py-2">
                            <dt class="text-muted-foreground">{{ t("runs.step.errors") }}</dt>
                            <dd class="tabular-nums" :class="node.errors ? 'text-destructive' : ''">
                                {{ n(node.errors) }}
                            </dd>
                        </div>
                    </template>
                    <div v-else class="px-3 py-2 text-xs text-muted-foreground">
                        {{ t("runs.step.notTracked") }}
                    </div>
                </dl>

                <!-- Results: what the step actually produced, item by
                     item. A way in and not a fold-out — the list, its search
                     and one item's whole trace are a page each, and this
                     column is 384 px wide. -->
                <button
                    v-if="hasResults"
                    class="flex items-center gap-2 rounded-[10px] border px-3 py-2 text-left hover:bg-muted/40"
                    @click="emit('results')"
                >
                    <span class="min-w-0 flex-1 text-xs font-medium">
                        {{ t("runs.results.title") }}
                        <span class="tabular-nums text-muted-foreground">
                            ({{ n(node.done) }})
                        </span>
                    </span>
                    <ChevronRight class="size-3.5 shrink-0 text-muted-foreground/70" />
                </button>

                <!-- Batching: what the scheduler does with this step. -->
                <section class="overflow-hidden rounded-[10px] border">
                    <h3 class="px-3 py-2 text-xs font-medium text-muted-foreground">
                        {{ t("runs.step.batching") }}
                    </h3>
                    <div v-if="slice" class="border-t px-3 py-2">
                        <div class="flex items-baseline justify-between gap-2 text-xs">
                            <span class="text-accent-blue">
                                {{ t("runs.node.slice", { done: n(slice.done), size: n(slice.size) }) }}
                                <template v-if="(slice.count ?? 1) > 1">
                                    &#183; {{ t("runs.timeline.slices", { n: n(slice.count ?? 1) }, slice.count ?? 1) }}
                                </template>
                            </span>
                            <span class="tabular-nums text-muted-foreground">
                                {{ t("runs.step.sliceSince", { v: duration(slice.started_ago_s) }) }}
                            </span>
                        </div>
                        <span class="mt-1.5 block h-1 overflow-hidden rounded-full bg-accent-blue/20">
                            <span
                                class="block h-full rounded-full bg-accent-blue"
                                :style="{ width: pct(slice.done, slice.size) + '%' }"
                            />
                        </span>

                        <!-- The item on the table this second, with the crop and a
                             way into the report. This is the answer to "what is it
                             chewing on" — and, when it takes far longer than the
                             step's own pace, to "what is it hanging on". -->
                        <div v-if="slice.item?.filename" class="mt-2 flex items-start gap-2">
                            <img
                                v-if="slice.item.figure_id && slice.item.item_type
                                    && !brokenThumbs.has(slice.item.figure_id)"
                                :src="`${pictureUrl(slice.item.figure_id, slice.item.item_type, 72)}`"
                                class="mt-0.5 size-9 shrink-0 rounded-[4px] border object-cover"
                                :alt="slice.item.filename"
                                @error="brokenThumbs = new Set(brokenThumbs).add(slice.item!.figure_id!)"
                            />
                            <div class="min-w-0 flex-1">
                                <p class="text-[11px] text-muted-foreground">
                                    {{ t("runs.item.title") }}
                                </p>
                                <TooltipHint :text="slice.item.filename" align="start">
                                    <p class="truncate text-xs">
                                        {{ slice.item.place
                                            ? t("runs.item.at", { file: slice.item.filename, place: slice.item.place })
                                            : slice.item.filename }}
                                    </p>
                                </TooltipHint>
                                <p
                                    class="text-[11px] tabular-nums"
                                    :class="itemStuck ? 'text-destructive' : 'text-muted-foreground'"
                                >
                                    {{ itemStuck
                                        ? t("runs.item.hanging", { v: duration(slice.item.since_s) })
                                        : t("runs.step.sliceSince", { v: duration(slice.item.since_s) }) }}
                                </p>
                            </div>
                            <TooltipHint :text="t('runs.item.open')">
                                <a
                                    :href="openFileHref(host, slice.item.doc_id) ?? undefined"
                                    target="_blank"
                                    rel="noopener"
                                    class="mt-0.5 shrink-0 rounded-[6px] p-1 text-muted-foreground hover:text-accent-blue"
                                    :aria-label="t('runs.item.open')"
                                >
                                    <ExternalLink class="size-3.5" />
                                </a>
                            </TooltipHint>
                        </div>
                    </div>
                    <dl v-if="sched" class="divide-y border-t text-sm">
                        <div class="flex items-center justify-between gap-3 px-3 py-2">
                            <dt class="text-muted-foreground">{{ t("runs.step.slot") }}</dt>
                            <dd v-if="waitText" class="line-clamp-3 min-w-0 break-words text-right text-xs">
                                {{ waitText }}
                            </dd>
                            <dd v-else class="text-xs tabular-nums">
                                {{ t("runs.step.rank", { n: sched.rank ?? 1 }) }}
                            </dd>
                        </div>
                        <div class="flex items-center justify-between gap-3 px-3 py-2">
                            <dt class="text-muted-foreground">{{ t("runs.step.batch") }}</dt>
                            <dd class="text-xs tabular-nums">
                                {{ t("runs.step.batchValue", {
                                    batch: n(sched.batch),
                                    min: n(sched.min_batch),
                                }) }}
                            </dd>
                        </div>
                        <div v-if="sched.model" class="flex items-center justify-between gap-3 px-3 py-2">
                            <dt class="text-muted-foreground">{{ t("runs.step.warm") }}</dt>
                            <dd class="text-xs">
                                {{ sched.warm ? t("runs.step.warmYes") : t("runs.step.warmNo") }}
                            </dd>
                        </div>
                        <div class="flex items-center justify-between gap-3 px-3 py-2">
                            <dt class="text-muted-foreground">{{ t("runs.step.attempts") }}</dt>
                            <dd class="text-xs tabular-nums">{{ n(sched.max_attempts) }}</dd>
                        </div>
                        <div v-if="sched.score != null" class="flex items-center justify-between gap-3 px-3 py-2">
                            <dt class="text-muted-foreground">{{ t("runs.step.score") }}</dt>
                            <TooltipHint :text="t('runs.step.scoreHint')" align="end">
                                <dd class="text-xs tabular-nums">
                                    {{ Math.round(sched.score).toLocaleString(locale) }}
                                </dd>
                            </TooltipHint>
                        </div>
                    </dl>
                    <p v-else class="px-3 pb-3 text-xs text-muted-foreground">
                        {{ t("runs.step.noSchedule") }}
                    </p>

                    <template v-if="recentSlots.length">
                        <h3 class="border-t px-3 py-2 text-xs font-medium text-muted-foreground">
                            {{ t("runs.step.lastSlices") }}
                        </h3>
                        <ul class="divide-y border-t">
                            <li
                                v-for="(s, i) in recentSlots"
                                :key="i"
                                class="flex items-center justify-between gap-3 px-3 py-1.5 text-xs"
                            >
                                <span class="text-muted-foreground">
                                    {{ startedAgo(s.started_ago_s) }}
                                </span>
                                <span class="tabular-nums" :class="s.error ? 'text-destructive' : ''">
                                    {{ t("runs.timeline.items", { done: n(s.done), items: n(s.items) }) }}
                                    <template v-if="(s.slices ?? 1) > 1">
                                        &#183; {{ t("runs.timeline.slices", { n: n(s.slices) }, s.slices) }}
                                    </template>
                                    &#183; {{ duration(s.dur_s) }}
                                </span>
                            </li>
                        </ul>
                    </template>
                </section>

                <section class="overflow-hidden rounded-[10px] border">
                    <h3 class="px-3 py-2 text-xs font-medium text-muted-foreground">
                        {{ t("runs.step.inRuns") }}
                    </h3>
                    <p v-if="!inRuns.length" class="px-3 pb-3 text-xs text-muted-foreground">
                        {{ t("runs.step.noRuns") }}
                    </p>
                    <ul v-else class="divide-y border-t">
                        <li
                            v-for="row in inRuns"
                            :key="row.run.id"
                            class="flex items-center justify-between gap-3 px-3 py-2 text-xs"
                        >
                            <span class="text-muted-foreground">
                                {{ t("runs.runNo", { n: row.run.number }) }}
                            </span>
                            <span class="tabular-nums">
                                {{ t("runs.node.counts", {
                                    done: n(row.node!.done),
                                    total: n(row.node!.total),
                                }) }}
                            </span>
                        </li>
                    </ul>
                </section>
            </div>
        </ScrollArea>

        <AttributeReviewDialog
            v-if="reviewOpen && reviewsFile"
            :pipeline-id="pipelineId"
            :run-id="runId"
            :node="node"
            @close="closeReview"
        />
        <ReviewDialog
            v-else-if="reviewOpen"
            :pipeline-id="pipelineId"
            :run-id="runId"
            :node="node"
            @close="closeReview"
        />
    </div>
</template>
