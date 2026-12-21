<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ExternalLink, LoaderCircle, RotateCcw, UserCheck } from "@lucide/vue";
import { Button } from "../../ui/button";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
} from "../../ui/dialog";
import { ScrollArea, ScrollThumb } from "../../ui/scroll-area";
import { Textarea } from "../../ui/textarea";
import { useEditorHost } from "../../host";
import { useRunsStore } from "../../stores/runs";
import { useNodeLabel } from "../../lib/useNodeLabel";
import { TooltipHint } from "../../ui/tooltip";
import {
    fileHref, reviewPrefill,
    type ReviewItem, type ReviewQueue, type RunNode,
} from "../../lib/runs";
import { pictureUrl } from "../../lib/contentTypes";

/**
 * The human-review queue, opened from the step panel of a `human.review` node.
 *
 * This is the last stage of the pipeline the graph draws — the one step the
 * worker never runs. Everything the machines could not settle waits here: the
 * crop, every stored statement about it (first interpretation, quality
 * analysis, the cross-check with the comparison sentence that raised the
 * conflict), and the way into the report page. The person picks a statement,
 * writes a corrected one, or rejects them all; the decision routes the item
 * out of the step through the matching port, exactly like any machine outcome.
 *
 * Reading is for every signed-in user; the decision buttons are admin, like
 * every other steering control on this page. A decision moves the item
 * locally and advances to the next open one — the graph's own counters follow
 * with the next poll.
 */
const props = defineProps<{
    pipelineId: number;
    /** The RUN whose graph is on screen — its step keys are the ones every
     *  fetch below has to read. Null while the pipeline has never been started
     *  and the draft is drawn. */
    runId?: number | null;
    node: RunNode;
}>();
const emit = defineEmits<{ (e: "close"): void }>();

const { t, te, locale } = useI18n();
const { user } = useEditorHost();
const store = useRunsStore();
const { nodeTitle, stepTitle } = useNodeLabel();

const queue = ref<ReviewQueue | null>(null);
const loading = ref(false);
const busy = ref(false);
const tab = ref<"open" | "decided">("open");
const selectedId = ref<number | null>(null);
const draft = ref("");
/** The correction box draws its own scrollbar: a textarea scrolls itself, so
 *  the OS bar is hidden app-wide and this puts the app's own one over it. */
const draftBox = ref<{ $el?: HTMLElement } | null>(null);
const draftEl = computed(() => draftBox.value?.$el ?? null);
const brokenThumbs = ref(new Set<number>());
/** Result line of the last wholesale pass ("n übernommen, k übersprungen"). */
const bulkNotice = ref<string | null>(null);

const items = computed<ReviewItem[]>(() =>
    (tab.value === "open" ? queue.value?.open : queue.value?.decided) ?? [],
);
const current = computed<ReviewItem | null>(
    () => items.value.find((i) => i.figure_id === selectedId.value) ?? null,
);
const isAdmin = computed(() => Boolean(user.value?.isAdmin));

async function load(): Promise<void> {
    loading.value = true;
    try {
        queue.value = (await store.loadReview(props.pipelineId, props.node.node_id,
                                              props.runId)) ?? null;
        const list = tab.value === "open" ? queue.value?.open : queue.value?.decided;
        selectedId.value = list?.[0]?.figure_id ?? null;
    } finally {
        loading.value = false;
    }
}

onMounted(() => void load());

// Switching the list re-anchors the selection; an id that only exists in the
// other list would otherwise show an empty detail pane.
watch(tab, () => {
    selectedId.value = items.value[0]?.figure_id ?? null;
});

// The correction editor starts from the most refined statement the pipeline
// produced — editing beats typing from scratch.
watch(current, (item) => {
    draft.value = item ? reviewPrefill(item) : "";
}, { immediate: true });

function portLabel(port: string): string {
    const key = `pipeline.port.${port}`;
    return te(key) ? t(key) : port;
}

function figureKindLabel(item: ReviewItem): string {
    return item.figure_kind === "table"
        ? t("runs.review.kind.table")
        : t("runs.review.kind.figure");
}

function fmtDate(iso: string): string {
    const d = new Date(iso);
    return Number.isNaN(d.getTime())
        ? iso
        : d.toLocaleString(locale.value, { dateStyle: "short", timeStyle: "short" });
}

/** Mirror a decision into the queue on the page: the item moves from open to
 *  decided, and the decided text becomes the step's own statement about it. */
function recordDecision(
    q: ReviewQueue,
    item: ReviewItem,
    decision: "accepted" | "corrected" | "rejected",
    text?: string,
): void {
    q.open = q.open.filter((i) => i.figure_id !== item.figure_id);
    // The decided text becomes the step's own statement about the figure —
    // mirror that locally so the decided view tells the truth right away.
    const statements = item.statements.filter((s) => s.role !== "human");
    if (text) {
        statements.push({
            node_id: props.node.node_id,
            label: props.node.label,
            kind: props.node.kind,
            role: "human",
            text,
            verdict: decision,
            comparison: null,
            at: new Date().toISOString(),
        });
    }
    q.decided = [
        {
            ...item,
            statements,
            decision: {
                outcome: decision,
                decided_by: user.value?.username ?? null,
                at: new Date().toISOString(),
            },
        },
        ...q.decided,
    ];
    q.counts[decision] = (q.counts[decision] ?? 0) + 1;
    q.decided_total += 1;
}

async function decide(
    decision: "accepted" | "corrected" | "rejected",
    text?: string,
): Promise<void> {
    const item = current.value;
    const q = queue.value;
    if (!item || !q || busy.value) return;
    busy.value = true;
    try {
        const res = await store.decideReview(props.pipelineId, props.node.node_id, {
            figure_id: item.figure_id,
            decision,
            ...(text ? { text } : {}),
        }, props.runId);
        if (!res) return;
        q.pending_total = res.pending;
        recordDecision(q, item, decision, text);
        if (tab.value === "open") {
            selectedId.value = q.open[0]?.figure_id ?? null;
            // The page held the first slice of a larger queue: refill it.
            if (!q.open.length && q.pending_total > 0) await load();
        }
    } finally {
        busy.value = false;
    }
}

/**
 * The wholesale pass: every open item adopts its most refined statement, so
 * the corpus is complete FIRST and the review becomes rework on decided
 * items — each one individually reopenable, all of them marked "pauschal".
 * Items without any stored statement have nothing to adopt and stay open.
 */
async function acceptAll(): Promise<void> {
    const q = queue.value;
    if (!q || busy.value) return;
    busy.value = true;
    try {
        const res = await store.decideReview(props.pipelineId, props.node.node_id, {
            decision: "accepted",
            all_open: true,
        }, props.runId);
        if (!res) return;
        bulkNotice.value = t("runs.review.bulkDone", {
            n: (res.decided ?? 0).toLocaleString(locale.value),
            skipped: (res.skipped ?? 0).toLocaleString(locale.value),
        });
        // Up to the whole queue moved — a local patch would lie, reload.
        await load();
    } finally {
        busy.value = false;
    }
}

async function reopen(): Promise<void> {
    const item = current.value;
    const q = queue.value;
    if (!item?.decision || !q || busy.value) return;
    busy.value = true;
    try {
        const res = await store.decideReview(props.pipelineId, props.node.node_id, {
            figure_id: item.figure_id,
            decision: "reopen",
        }, props.runId);
        if (!res) return;
        const outcome = item.decision.outcome;
        q.counts[outcome] = Math.max(0, (q.counts[outcome] ?? 0) - 1);
        q.decided_total = Math.max(0, q.decided_total - 1);
        q.pending_total = res.pending;
        q.decided = q.decided.filter((i) => i.figure_id !== item.figure_id);
        q.open = [
            { ...item, decision: null,
              statements: item.statements.filter((s) => s.role !== "human") },
            ...q.open,
        ].sort((a, b) => a.figure_id - b.figure_id);
        selectedId.value = q.decided[0]?.figure_id ?? null;
    } finally {
        busy.value = false;
    }
}

function n(value: number): string {
    return value.toLocaleString(locale.value);
}
</script>

<template>
    <Dialog :open="true" @update:open="(v: boolean) => !v && emit('close')">
        <DialogContent
            class="flex h-[86vh] w-[95vw] max-w-[1100px] flex-col gap-0 p-0 sm:max-w-[1100px]"
        >
            <DialogHeader class="shrink-0 space-y-1 border-b px-4 py-3 text-left">
                <DialogTitle class="flex items-center gap-2 text-sm font-semibold">
                    <UserCheck class="size-4 text-primary" />
                    {{ nodeTitle(node) }}
                    <span v-if="queue" class="font-normal text-muted-foreground">
                        &#183; {{ t("runs.review.openCount", { n: n(queue.pending_total) }) }}
                        &#183; {{ t("runs.review.decidedCount", { n: n(queue.decided_total) }) }}
                    </span>
                </DialogTitle>
                <DialogDescription class="text-xs">
                    {{ t("runs.review.hint") }}
                </DialogDescription>
            </DialogHeader>

            <p v-if="loading && !queue" class="px-4 py-8 text-center text-sm text-muted-foreground">
                {{ t("runs.review.loading") }}
            </p>

            <div v-else-if="queue" class="flex min-h-0 flex-1">
                <!-- The queue itself: open first, the decided ones reachable. -->
                <aside class="flex w-72 shrink-0 flex-col border-r">
                    <div class="flex shrink-0 items-center gap-1 border-b p-2">
                        <button
                            class="rounded-full px-3 py-1 text-xs"
                            :class="tab === 'open' ? 'bg-primary/10 text-primary' : 'text-muted-foreground hover:text-foreground'"
                            @click="tab = 'open'"
                        >
                            {{ t("runs.review.tabOpen", { n: n(queue.pending_total) }) }}
                        </button>
                        <button
                            class="rounded-full px-3 py-1 text-xs"
                            :class="tab === 'decided' ? 'bg-primary/10 text-primary' : 'text-muted-foreground hover:text-foreground'"
                            @click="tab = 'decided'"
                        >
                            {{ t("runs.review.tabDecided", { n: n(queue.decided_total) }) }}
                        </button>
                    </div>
                    <!-- The wholesale pass: everything in first, rework after.
                         One press, every decision individually reversible. -->
                    <div
                        v-if="isAdmin && queue.pending_total > 0"
                        class="shrink-0 border-b px-2 py-2"
                    >
                        <Button
                            size="sm"
                            variant="outline"
                            class="h-7 w-full"
                            :disabled="busy"
                            @click="acceptAll"
                        >
                            <LoaderCircle v-if="busy" class="size-3.5 animate-spin" />
                            {{ t("runs.review.bulkAccept", { n: n(queue.pending_total) }) }}
                        </Button>
                        <p class="mt-1 px-1 text-[11px] leading-snug text-muted-foreground">
                            {{ t("runs.review.bulkHint") }}
                        </p>
                    </div>
                    <p
                        v-if="bulkNotice"
                        class="shrink-0 border-b px-3 py-1.5 text-[11px] text-primary"
                    >
                        {{ bulkNotice }}
                    </p>
                    <ScrollArea class="min-h-0 flex-1">
                        <p v-if="!items.length" class="px-4 py-6 text-center text-xs text-muted-foreground">
                            {{ tab === "open" ? t("runs.review.empty") : t("runs.review.emptyDecided") }}
                        </p>
                        <ul v-else class="divide-y">
                            <li v-for="item in items" :key="item.figure_id">
                                <button
                                    class="flex w-full items-center gap-2 px-3 py-1.5 text-left hover:bg-muted/50"
                                    :class="item.figure_id === selectedId ? 'bg-muted' : ''"
                                    @click="selectedId = item.figure_id"
                                >
                                    <img
                                        v-if="item.item_type && !brokenThumbs.has(item.figure_id)"
                                        :src="`${pictureUrl(item.figure_id, item.item_type, 72)}`"
                                        class="size-9 shrink-0 rounded-[4px] border object-cover"
                                        :alt="item.filename"
                                        loading="lazy"
                                        @error="brokenThumbs = new Set(brokenThumbs).add(item.figure_id)"
                                    />
                                    <span class="min-w-0 flex-1">
                                        <TooltipHint :text="item.filename" align="start">
                                            <span class="block truncate text-xs">
                                                {{ item.filename }}
                                            </span>
                                        </TooltipHint>
                                        <span class="block text-[11px] text-muted-foreground">
                                            {{ item.place }}
                                            &#183; {{ figureKindLabel(item) }}
                                        </span>
                                    </span>
                                    <TooltipHint
                                        v-if="item.decision"
                                        :text="item.decision.bulk ? t('runs.review.bulkTag') : ''"
                                    >
                                        <span
                                            class="shrink-0 rounded-[6px] px-1.5 py-px text-[11px]"
                                            :class="item.decision.bulk
                                                ? 'bg-muted text-muted-foreground'
                                                : 'bg-primary/10 text-primary'"
                                        >
                                            {{ portLabel(item.decision.outcome) }}
                                        </span>
                                    </TooltipHint>
                                </button>
                            </li>
                        </ul>
                        <p
                            v-if="tab === 'open' && queue.sampled"
                            class="px-3 py-2 text-[11px] text-muted-foreground"
                        >
                            {{ t("runs.review.sampled", { n: n(queue.open.length) }) }}
                        </p>
                    </ScrollArea>
                </aside>

                <!-- One item, with everything a decision needs. -->
                <ScrollArea class="min-w-0 flex-1">
                    <p v-if="!current" class="px-4 py-8 text-center text-sm text-muted-foreground">
                        {{ t("runs.review.empty") }}
                    </p>
                    <template v-else>
                        <section class="border-b px-4 py-3">
                            <div class="flex items-start gap-3">
                                <TooltipHint :text="t('runs.review.openPdf')">
                                    <a
                                        :href="fileHref(current.doc_id) ?? undefined"
                                        target="_blank"
                                        rel="noopener"
                                        :aria-label="t('runs.review.openPdf')"
                                        class="shrink-0"
                                    >
                                        <img
                                            v-if="current.item_type && !brokenThumbs.has(current.figure_id)"
                                            :src="`${pictureUrl(current.figure_id, current.item_type)}`"
                                            class="max-h-56 max-w-[45%] min-w-40 rounded-[10px] border object-contain"
                                            :alt="current.caption ?? current.filename"
                                        />
                                    </a>
                                </TooltipHint>
                                <div class="min-w-0 flex-1 text-xs">
                                    <p class="flex flex-wrap items-baseline gap-1.5">
                                        <span class="truncate font-medium text-sm">{{ current.filename }}</span>
                                        <span class="shrink-0 tabular-nums text-muted-foreground">
                                            {{ current.place }}
                                        </span>
                                        <span class="rounded-[6px] bg-muted px-1.5 py-px text-[11px]">
                                            {{ figureKindLabel(current) }}
                                        </span>
                                        <TooltipHint :text="t('runs.review.openPdf')">
                                            <a
                                                :href="fileHref(current.doc_id) ?? undefined"
                                                target="_blank"
                                                rel="noopener"
                                                class="shrink-0 rounded-[6px] p-1 text-muted-foreground hover:text-accent-blue"
                                                :aria-label="t('runs.review.openPdf')"
                                            >
                                                <ExternalLink class="size-3.5" />
                                            </a>
                                        </TooltipHint>
                                    </p>
                                    <p v-if="current.caption" class="mt-1 text-muted-foreground">
                                        {{ current.caption }}
                                    </p>
                                    <p
                                        v-if="current.decision"
                                        class="mt-2 rounded-[6px] bg-primary/10 px-2 py-1 text-primary"
                                    >
                                        {{ portLabel(current.decision.outcome) }}
                                        <template v-if="current.decision.bulk">
                                            &#183; {{ t("runs.review.bulkTag") }}
                                        </template>
                                        <template v-if="current.decision.decided_by || current.decision.at">
                                            &#183; {{ t("runs.review.decidedBy", {
                                                name: current.decision.decided_by ?? "—",
                                                date: fmtDate(current.decision.at),
                                            }) }}
                                        </template>
                                    </p>
                                </div>
                            </div>
                        </section>

                        <!-- Every statement the pipeline stored, named after the
                             step that made it. The comparison sentence is the
                             reason the item is here — it stays attached. -->
                        <section class="grid gap-3 px-4 py-3">
                            <p v-if="!current.statements.length" class="text-xs text-muted-foreground">
                                {{ t("runs.review.noStatements") }}
                            </p>
                            <article
                                v-for="s in current.statements"
                                :key="`${s.node_id}-${s.role}`"
                                class="overflow-hidden rounded-[10px] border"
                            >
                                <header class="flex flex-wrap items-center gap-2 border-b bg-muted/30 px-3 py-1.5">
                                    <span class="text-xs font-medium">
                                        {{ stepTitle(s) }}
                                    </span>
                                    <span
                                        v-if="s.verdict"
                                        class="rounded-[6px] px-1.5 py-px text-[11px]"
                                        :class="s.verdict === 'conflict'
                                            ? 'bg-destructive/10 text-destructive'
                                            : 'bg-primary/10 text-primary'"
                                    >
                                        {{ portLabel(s.verdict) }}
                                    </span>
                                    <Button
                                        v-if="isAdmin && !current.decision && s.text"
                                        size="sm"
                                        variant="outline"
                                        class="ml-auto h-6 px-2 text-[11px]"
                                        :disabled="busy"
                                        @click="decide('accepted', s.text)"
                                    >
                                        {{ t("runs.review.accept") }}
                                    </Button>
                                </header>
                                <p class="px-3 py-2 text-sm whitespace-pre-wrap">{{ s.text || "—" }}</p>
                                <p
                                    v-if="s.comparison"
                                    class="border-t px-3 py-1.5 text-[11px] text-muted-foreground whitespace-pre-wrap"
                                >
                                    {{ t("runs.review.comparison") }}: {{ s.comparison }}
                                </p>
                            </article>
                        </section>

                        <!-- The decision. Reading is for everyone; these write. -->
                        <section v-if="isAdmin && !current.decision" class="border-t px-4 py-3">
                            <h4 class="text-xs font-medium text-muted-foreground">
                                {{ t("runs.review.correctionTitle") }}
                            </h4>
                            <div class="group/scroll relative mt-1.5">
                                <Textarea
                                    ref="draftBox"
                                    v-model="draft"
                                    rows="5"
                                    class="resize-y"
                                    :aria-label="t('runs.review.correctionTitle')"
                                />
                                <ScrollThumb :target="draftEl" />
                            </div>
                            <div class="mt-2 flex flex-wrap items-center gap-2">
                                <Button
                                    size="sm"
                                    :disabled="busy || !draft.trim()"
                                    @click="decide('corrected', draft.trim())"
                                >
                                    <LoaderCircle v-if="busy" class="size-3.5 animate-spin" />
                                    {{ t("runs.review.applyCorrection") }}
                                </Button>
                                <Button
                                    size="sm"
                                    variant="outline"
                                    class="text-destructive"
                                    :disabled="busy"
                                    @click="decide('rejected')"
                                >
                                    {{ t("runs.review.reject") }}
                                </Button>
                            </div>
                        </section>
                        <section v-else-if="isAdmin && current.decision" class="border-t px-4 py-3">
                            <Button size="sm" variant="outline" :disabled="busy" @click="reopen">
                                <RotateCcw class="size-3.5" />
                                {{ t("runs.review.reopen") }}
                            </Button>
                        </section>
                        <p v-else class="border-t px-4 py-3 text-xs text-muted-foreground">
                            {{ t("runs.review.adminOnly") }}
                        </p>
                    </template>
                </ScrollArea>
            </div>
        </DialogContent>
    </Dialog>
</template>
