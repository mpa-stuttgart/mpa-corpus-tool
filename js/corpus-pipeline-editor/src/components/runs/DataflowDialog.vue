<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { MoveRight } from "@lucide/vue";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
} from "../../ui/dialog";
import { TooltipHint } from "../../ui/tooltip";
import type { RunsPipeline } from "../../lib/runs";
import { useNodeLabel } from "../../lib/useNodeLabel";

/**
 * "How it all comes together", drawn: the storage side (what the run writes,
 * and under which key) and the search side (what the agent reads) as two
 * bands of labelled boxes — plus the LIVE counters of this run's projection
 * steps, so "did everything actually work" is a glance, not a query.
 *
 * Boxes over coordinates: the bands are flex rows of pills, so translation
 * lengths, themes and narrow screens cost nothing. The pipeline prop is the
 * polled runs payload — the counters move on their own while the dialog is
 * open.
 */
const props = defineProps<{ pipeline: RunsPipeline | null }>();
const emit = defineEmits<{ (e: "close"): void }>();
const { t } = useI18n();
const { stepTitle } = useNodeLabel();

/** The publication steps (one per element type) and the attribute step of the
 *  shown run — their counters ARE the "has it worked" answer. */
const projections = computed(() =>
    (props.pipeline?.nodes ?? []).filter((n) => n.kind === "store.item"));
const attributeNode = computed(() =>
    (props.pipeline?.nodes ?? []).find((n) => n.kind === "store.attributes") ?? null);

const rows = computed(() => {
    const out = [...projections.value];
    if (attributeNode.value) out.push(attributeNode.value);
    return out.map((n) => ({
        key: n.node_id,
        label: stepTitle(n),
        type: n.kind === "store.attributes"
            ? t("runs.dataflowDialog.state.attributes")
            : (n.item_type ?? ""),
        done: n.done,
        total: n.total,
        errors: n.errors,
        complete: n.total > 0 && n.done >= n.total && n.errors === 0,
    }));
});

/** The steps still FEEDING the projections. A projection counts only what has
 *  ARRIVED at it, so its checkmark alone reads as "run finished" while the
 *  bottleneck sits one step earlier — this list is what makes that visible. */
const upstreamOpen = computed(() =>
    (props.pipeline?.nodes ?? [])
        .filter((n) => n.trackable && n.pending > 0
            && n.kind !== "store.item" && n.kind !== "store.attributes")
        .map((n) => ({
            key: n.node_id,
            label: stepTitle(n),
            done: n.done,
            total: n.total,
        })));

/**
 * The two lists as ONE, in reading order: what is still feeding, then what has
 * been published.
 *
 * They were two `<ul>`s, and once every row carries a bar that stopped being a
 * free choice — a grid sizes its columns to its own content, so two grids
 * standing on top of each other put their bars a few pixels apart, and bars
 * that do not share a baseline cannot be compared. Which is the whole of what
 * a bar is for. They stay told apart by what already told them apart: the
 * amber and the "still working on" in front of the name.
 */
const stateRows = computed(() => [
    ...upstreamOpen.value.map((u) => ({ ...u, type: "", errors: 0,
                                        upstream: true, complete: false })),
    ...rows.value.map((r) => ({ ...r, upstream: false })),
]);

const runActive = computed(() =>
    (props.pipeline?.nodes ?? []).some((n) => n.trackable && n.pending > 0));

/**
 * How far along, as a percentage — the division the reader was doing by hand
 * once per row.
 *
 * A total of zero is not 0 % but "nothing to do", and an empty track says that
 * correctly; a full one would claim the step had finished work it never had.
 * Capped at 100, because `done` can pass `total` for a moment while a slice
 * lands and the count behind it has not been re-read yet, and a bar leaking
 * past its track reads as a rendering fault rather than as a race.
 */
function pct(done: number, total: number): number {
    if (total <= 0) return 0;
    return Math.min(100, Math.round((done / total) * 100));
}
</script>

<template>
    <Dialog :open="true" @update:open="(v: boolean) => !v && emit('close')">
        <DialogContent class="max-w-2xl">
            <DialogHeader>
                <DialogTitle>{{ t("runs.dataflowDialog.title") }}</DialogTitle>
                <DialogDescription>
                    {{ t("runs.dataflowDialog.intro") }}
                </DialogDescription>
            </DialogHeader>

            <div class="grid grid-cols-[minmax(0,1fr)] gap-4 text-xs">
                <!-- Band 1: storage — what the run writes. -->
                <section class="grid gap-1.5">
                    <h4 class="font-medium text-muted-foreground">
                        {{ t("runs.dataflowDialog.store.title") }}
                    </h4>
                    <div class="flex flex-wrap items-center gap-1.5">
                        <span class="rounded-[6px] border px-2 py-1">
                            {{ t("runs.dataflowDialog.store.file") }}
                        </span>
                        <MoveRight class="size-3.5 shrink-0 text-muted-foreground" />
                        <TooltipHint :text="t('runs.dataflowDialog.keyNote')">
                            <span class="rounded-[6px] border px-2 py-1">
                                {{ t("runs.dataflowDialog.store.item") }}
                            </span>
                        </TooltipHint>
                        <MoveRight class="size-3.5 shrink-0 text-muted-foreground" />
                        <TooltipHint :text="t('runs.dataflowDialog.hint.bm25')">
                            <span class="rounded-[6px] border border-accent-blue/50 px-2 py-1">
                                {{ t("runs.dataflowDialog.store.fts") }}
                            </span>
                        </TooltipHint>
                        <TooltipHint :text="t('runs.dataflowDialog.hint.vector')">
                            <span class="rounded-[6px] border border-accent-blue/50 px-2 py-1">
                                {{ t("runs.dataflowDialog.store.vector") }}
                            </span>
                        </TooltipHint>
                    </div>
                    <div class="flex flex-wrap items-center gap-1.5">
                        <span class="rounded-[6px] border px-2 py-1">
                            {{ t("runs.dataflowDialog.store.file") }}
                        </span>
                        <MoveRight class="size-3.5 shrink-0 text-muted-foreground" />
                        <span class="rounded-[6px] border px-2 py-1">
                            {{ t("runs.dataflowDialog.store.attrs") }}
                        </span>
                        <MoveRight class="size-3.5 shrink-0 text-muted-foreground" />
                        <span class="rounded-[6px] border px-2 py-1">
                            {{ t("runs.dataflowDialog.store.filters") }}
                        </span>
                    </div>
                    <p class="text-muted-foreground">
                        {{ t("runs.dataflowDialog.keyNote") }}
                    </p>
                </section>

                <!-- Band 2: search — what the agent reads. -->
                <section class="grid gap-1.5">
                    <h4 class="font-medium text-muted-foreground">
                        {{ t("runs.dataflowDialog.search.title") }}
                    </h4>
                    <div class="flex flex-wrap items-center gap-1.5">
                        <span class="rounded-[6px] border px-2 py-1">
                            {{ t("runs.dataflowDialog.search.query") }}
                        </span>
                        <MoveRight class="size-3.5 shrink-0 text-muted-foreground" />
                        <TooltipHint :text="t('runs.dataflowDialog.hint.bm25')">
                            <span class="rounded-[6px] border border-accent-blue/50 px-2 py-1">
                                {{ t("runs.dataflowDialog.store.fts") }}
                            </span>
                        </TooltipHint>
                        <span class="text-muted-foreground">+</span>
                        <TooltipHint :text="t('runs.dataflowDialog.hint.vector')">
                            <span class="rounded-[6px] border border-accent-blue/50 px-2 py-1">
                                {{ t("runs.dataflowDialog.search.vector") }}
                            </span>
                        </TooltipHint>
                        <MoveRight class="size-3.5 shrink-0 text-muted-foreground" />
                        <span class="rounded-[6px] border px-2 py-1">
                            {{ t("runs.dataflowDialog.search.fusion") }}
                        </span>
                        <MoveRight class="size-3.5 shrink-0 text-muted-foreground" />
                        <span class="rounded-[6px] border px-2 py-1">
                            {{ t("runs.dataflowDialog.search.cite") }}
                        </span>
                        <MoveRight class="size-3.5 shrink-0 text-muted-foreground" />
                        <span class="rounded-[6px] border px-2 py-1">
                            {{ t("runs.dataflowDialog.search.pdf") }}
                        </span>
                    </div>
                    <p class="text-muted-foreground">
                        {{ t("runs.dataflowDialog.search.note") }}
                    </p>
                </section>

                <!-- Live state: the projection counters of the shown run. -->
                <section v-if="rows.length" class="grid gap-1">
                    <h4 class="font-medium text-muted-foreground">
                        {{ t("runs.dataflowDialog.state.title") }}
                    </h4>
                    <!-- Says it before the checkmarks can mislead: a ✓ below
                         means "everything that ARRIVED is searchable" — while
                         steps upstream still feed, the run is not done. -->
                    <p
                        :class="runActive
                            ? 'text-accent-amber-ink'
                            : 'text-emerald-600 dark:text-emerald-400'"
                    >
                        {{ runActive
                            ? t("runs.dataflowDialog.state.running")
                            : t("runs.dataflowDialog.state.finished") }}
                    </p>
                    <!-- "n of m" is a division the reader has to do, once
                         per row, to answer the only question they came with:
                         how far along is this. The bar does it.

                         ONE list, and the grid on it: a grid sizes its columns
                         to its own content, so the two lists this used to be
                         put their bars a few pixels apart — and bars that do
                         not share a baseline cannot be compared, which is the
                         whole of what a bar is for. What still tells the two
                         apart is what always did: the amber, and the "still
                         working on" in front of the name. -->
                    <ul class="grid grid-cols-[minmax(0,1fr)_4rem_auto_auto] gap-x-2 gap-y-0.5">
                        <li
                            v-for="r in stateRows"
                            :key="r.key"
                            class="col-span-4 grid grid-cols-subgrid items-center tabular-nums"
                            :class="r.upstream ? 'text-muted-foreground' : ''"
                        >
                            <span class="min-w-0 truncate">
                                <template v-if="r.upstream">
                                    {{ t("runs.dataflowDialog.state.upstream",
                                         { label: r.label }) }}
                                </template>
                                <template v-else>
                                    {{ r.label }}
                                    <span v-if="r.type" class="text-muted-foreground">
                                        · {{ r.type }}</span>
                                </template>
                            </span>
                            <!-- Decorative: the count beside it is the same
                                 statement in figures. -->
                            <span
                                class="h-1.5 overflow-hidden rounded-full bg-muted"
                                aria-hidden="true"
                            >
                                <span
                                    class="block h-full rounded-full"
                                    :class="r.upstream
                                        ? 'bg-accent-amber'
                                        : r.complete
                                          ? 'bg-emerald-600 dark:bg-emerald-400'
                                          : 'bg-accent-blue'"
                                    :style="{ width: pct(r.done, r.total) + '%' }"
                                />
                            </span>
                            <span
                                class="text-right"
                                :class="r.complete
                                    ? 'text-emerald-600 dark:text-emerald-400'
                                    : 'text-muted-foreground'"
                            >
                                {{ r.done.toLocaleString() }} / {{ r.total.toLocaleString() }}
                                <template v-if="r.complete">
                                    ✓
                                </template>
                            </span>
                            <span v-if="r.errors" class="text-destructive">
                                {{ t("runs.dataflowDialog.state.errors", { n: r.errors }) }}
                            </span>
                        </li>
                    </ul>
                    <p class="text-muted-foreground">
                        {{ t("runs.dataflowDialog.state.note") }}
                    </p>
                </section>
            </div>
        </DialogContent>
    </Dialog>
</template>
