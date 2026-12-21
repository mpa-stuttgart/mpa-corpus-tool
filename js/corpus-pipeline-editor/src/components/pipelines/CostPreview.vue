<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { CostChange, CostPreview } from "../../stores/pipelines";
import { useNodeLabel } from "../../lib/useNodeLabel";
import { ScrollArea } from "../../ui/scroll-area";

/**
 * What the draft would cost — one row per step whose fingerprint moved.
 *
 * The numbers were all there and the SHAPE was not: which of these drives the
 * cost, and whether the one that does spends a model. Read as a column of
 * counts that is an act of arithmetic; read as bars beside them it is a
 * glance. Amber where a model is spent, because that is the row whose cost is
 * minutes rather than seconds — and the one a person is deciding about.
 *
 * Its own component so it can be looked at with figures in it. Inside a
 * 1300-line view the only way to see this surface was to have a corpus, a
 * pipeline and an edit.
 *
 * Two numbers, and the page says which is which: the estimate over the files
 * in their analysis scope (`recompute`, what the bars are drawn from), and the
 * upper bound over every item of the type (`recompute_ungated`). The upper
 * bound alone once priced a deep reading of every page for a corpus whose
 * gates kept it to `full`, and read as a forecast.
 */
const props = defineProps<{ cost: CostPreview | null; loading: boolean }>();

const { t } = useI18n();
const { kindLabel } = useNodeLabel();

/** The largest row, which every bar is drawn against: the question is "which
 *  of these drives the cost", and that is an absolute comparison BETWEEN
 *  steps, not the share of each step being redone. */
const top = computed(() =>
    Math.max(1, ...(props.cost?.changed ?? []).map((c) => c.recompute ?? 0)));

/** The upper bound of a row, where it says more than the estimate. */
function upTo(c: CostChange): number | null {
    return c.recompute != null && c.recompute_ungated != null
        && c.recompute_ungated > c.recompute ? c.recompute_ungated : null;
}

/** Floored at 4 %, so a step with one item still has a mark: a bar of zero
 *  width reads as "nothing to do here", and the count beside it says
 *  otherwise. */
function share(n: number | null): number {
    return n == null || n <= 0 ? 0 : Math.max(4, Math.round((n / top.value) * 100));
}
</script>

<template>
    <p class="border-b border-background/20 px-3 py-1.5 text-xs font-medium">
        {{ t("pipeline.cost") }}
    </p>
    <p v-if="loading" class="px-3 py-2 text-xs">{{ t("pipeline.costLoading") }}</p>
    <p v-else-if="!cost?.changed.length" class="px-3 py-2 text-xs">
        {{ t("pipeline.costNone") }}
    </p>
    <template v-else>
        <p class="border-b border-background/20 px-3 py-1.5 text-xs opacity-80">
            {{ t("pipeline.costScope") }}
        </p>
        <ScrollArea class="max-h-72">
            <!-- The grid is on the LIST, and the rows inherit it: a grid per
                 row lines its own three columns up against nothing, and the
                 count column is as wide as its own number — so the bars came
                 out staggered by a few pixels each, which is exactly the
                 comparison they exist to make. -->
            <ul class="grid grid-cols-[minmax(0,1fr)_3.5rem_auto]">
                <li
                    v-for="c in cost.changed"
                    :key="c.node_id"
                    class="col-span-3 grid grid-cols-subgrid items-center gap-2
                           px-3 py-1 text-xs"
                >
                    <span class="min-w-0 truncate">
                        {{ c.label || kindLabel(c.kind) }}
                        <span class="ml-1 font-mono opacity-70">
                            {{ c.old_key?.slice(0, 6) ?? "—" }}
                            &#8594; {{ c.new_key.slice(0, 6) }}
                        </span>
                    </span>
                    <!-- Decorative: the count beside it is the same statement
                         in figures, and a screen reader gets that one. -->
                    <span
                        class="h-1.5 overflow-hidden rounded-full bg-background/25"
                        aria-hidden="true"
                    >
                        <span
                            class="block h-full rounded-full"
                            :class="c.has_model ? 'bg-accent-amber' : 'bg-background/70'"
                            :style="{ width: share(c.recompute) + '%' }"
                        />
                    </span>
                    <span class="flex shrink-0 flex-col text-right tabular-nums">
                        <span v-if="c.recompute == null">{{ t("pipeline.costCounting") }}</span>
                        <span v-else>{{ t("pipeline.costItems", { n: c.recompute }) }}</span>
                        <span v-if="upTo(c) != null" class="opacity-60">
                            {{ t("pipeline.costUpTo", { n: upTo(c) }) }}
                        </span>
                    </span>
                </li>
            </ul>
        </ScrollArea>
        <div class="border-t border-background/20 px-3 py-1.5 text-xs opacity-80">
            <!-- An unexplained colour is a riddle, and this one carries the
                 whole point of the amber. -->
            <p v-if="cost.model_steps" class="mb-1 flex items-center gap-1.5">
                <span
                    class="h-1.5 w-4 shrink-0 rounded-full bg-accent-amber"
                    aria-hidden="true"
                />
                {{ t("pipeline.costModel") }}
            </p>
            <p>
                {{ t("pipeline.costSummary", {
                    n: cost.recompute_total, steps: cost.model_steps }) }}
            </p>
            <p v-if="cost.recompute_ungated_total > cost.recompute_total" class="mt-1">
                {{ t("pipeline.costUpper", { n: cost.recompute_ungated_total }) }}
            </p>
            <p v-if="cost.counting" class="mt-1">{{ t("pipeline.costPending") }}</p>
        </div>
    </template>
</template>
