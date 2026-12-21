<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import {
    describeRun, featureRows, largestDifferences, runName,
    type FeatureGroup, type MethodRun, type MethodsOverview, type Namer,
} from "@/lib/methods";

/**
 * What the methods are made of and where they differ.
 *
 * The columns are runs, picked above the table (by default one per pipeline:
 * the run its draft is). The rows are features; a row whose values differ is
 * marked, and the rows that are the same in every column fold away under one
 * line — what two methods share is not what a comparison is looking for. The
 * largest differences come first as sentences, how the methods WORK before
 * how much they hold, and each column is described once more in words.
 */
const props = defineProps<{ overview: MethodsOverview; namer: Namer }>();
const columns = defineModel<number[]>("columns", { required: true });

const { t } = useI18n();

/** Every run a column can be: one with a graph to describe — in the order
 *  the pipelines are listed, newest run first within each. */
const candidates = computed(() => {
    const order = new Map(props.overview.pipelines.map((p, i) => [p.id, i]));
    return props.overview.runs
        .filter((r) => r.graph)
        .sort((a, b) => ((order.get(a.pipeline_id) ?? 0) - (order.get(b.pipeline_id) ?? 0))
                        || b.number - a.number);
});

const chosen = computed<MethodRun[]>(() => columns.value
    .map((id) => props.overview.runs.find((r) => r.run_id === id))
    .filter((r): r is MethodRun => !!r && r.graph));

function toggle(id: number) {
    columns.value = columns.value.includes(id)
        ? columns.value.filter((x) => x !== id)
        : [...columns.value, id];
}

const rows = computed(() => featureRows(chosen.value, props.namer));
const differences = computed(() => largestDifferences(rows.value));
const differing = computed(() => rows.value.filter((r) => r.differs));
const same = computed(() => rows.value.filter((r) => !r.differs));
const showSame = ref(false);

const GROUPS: FeatureGroup[] = ["text", "vectors", "models", "search", "graph"];

function groupRows(list: typeof rows.value, group: FeatureGroup) {
    return list.filter((r) => r.group === group);
}

const descriptions = computed(() => chosen.value.map((run) => ({
    run, sentences: describeRun(run, props.namer),
})));
</script>

<template>
    <section data-methods="matrix">
        <div class="border-b px-4 py-2.5">
            <h2 class="text-sm font-semibold">{{ t("methods.matrix.title") }}</h2>
            <p class="mt-0.5 text-xs text-muted-foreground">{{ t("methods.matrix.lead") }}</p>
        </div>

        <!-- The columns: a pill per run, pressed when it is in the table. -->
        <div class="flex flex-wrap items-center gap-1.5 border-b px-4 py-2">
            <span class="mr-1 text-xs text-muted-foreground">{{ t("methods.matrix.columns") }}</span>
            <button
                v-for="run in candidates"
                :key="run.run_id"
                type="button"
                class="inline-flex shrink-0 items-center rounded-[6px] border px-1.5 py-px text-[11px] transition-colors focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
                :class="columns.includes(run.run_id)
                    ? 'border-primary bg-primary text-primary-foreground'
                    : 'border-border text-muted-foreground hover:bg-accent'"
                :aria-pressed="columns.includes(run.run_id)"
                @click="toggle(run.run_id)"
            >
                {{ runName(run, t) }}
            </button>
        </div>

        <p v-if="chosen.length < 2" class="border-b px-4 py-3 text-xs text-muted-foreground">
            {{ t("methods.matrix.pickTwo") }}
        </p>

        <!-- The largest differences, as sentences. -->
        <div v-if="chosen.length >= 2" class="border-b px-4 py-2.5" data-methods="differences">
            <h3 class="text-xs font-semibold">{{ t("methods.matrix.largest") }}</h3>
            <p v-if="!differences.length" class="mt-1 text-xs text-muted-foreground">
                {{ t("methods.matrix.noDifferences") }}
            </p>
            <ul v-else class="mt-1.5 space-y-1.5">
                <li
                    v-for="row in differences"
                    :key="row.key"
                    class="grid gap-x-3 text-xs sm:grid-cols-[14rem_1fr]"
                >
                    <span class="font-medium">{{ row.label }}</span>
                    <span class="flex flex-wrap gap-x-4 gap-y-0.5">
                        <span v-for="(value, i) in row.values" :key="i">
                            <span class="text-muted-foreground">{{ runName(chosen[i], t) }}:</span>
                            {{ value }}
                        </span>
                    </span>
                </li>
            </ul>
        </div>

        <!-- The table. Scrolls sideways inside itself on a narrow screen, never
             the page. -->
        <div v-if="chosen.length" class="overflow-x-auto border-b">
            <table class="w-full min-w-[36rem] border-collapse text-xs">
                <thead>
                    <tr class="border-b bg-panel-header">
                        <th class="w-56 px-4 py-2 text-left font-medium text-muted-foreground">
                            {{ t("methods.matrix.feature") }}
                        </th>
                        <th
                            v-for="run in chosen"
                            :key="run.run_id"
                            class="px-3 py-2 text-left font-medium"
                        >
                            {{ runName(run, t) }}
                        </th>
                    </tr>
                </thead>
                <tbody>
                    <template v-for="group in GROUPS" :key="group">
                        <tr
                            v-for="row in groupRows(differing, group)"
                            :key="row.key"
                            class="border-b align-top"
                            data-differs
                        >
                            <th
                                class="border-l-2 border-l-accent-blue px-4 py-1.5 text-left font-normal"
                                scope="row"
                            >
                                {{ row.label }}
                            </th>
                            <td v-for="(value, i) in row.values" :key="i" class="px-3 py-1.5 tabular-nums">
                                {{ value }}
                            </td>
                        </tr>
                    </template>
                    <tr v-if="same.length" class="border-b">
                        <td :colspan="chosen.length + 1" class="px-4 py-1.5">
                            <button
                                type="button"
                                class="text-xs text-muted-foreground hover:text-foreground"
                                :aria-expanded="showSame"
                                @click="showSame = !showSame"
                            >
                                {{ t(showSame ? "methods.matrix.hideSame" : "methods.matrix.showSame",
                                     { n: same.length }) }}
                            </button>
                        </td>
                    </tr>
                    <template v-if="showSame">
                        <template v-for="group in GROUPS" :key="group">
                            <tr
                                v-for="row in groupRows(same, group)"
                                :key="row.key"
                                class="border-b align-top text-muted-foreground"
                            >
                                <th class="border-l-2 border-l-transparent px-4 py-1.5 text-left font-normal" scope="row">
                                    {{ row.label }}
                                </th>
                                <td v-for="(value, i) in row.values" :key="i" class="px-3 py-1.5 tabular-nums">
                                    {{ value }}
                                </td>
                            </tr>
                        </template>
                    </template>
                </tbody>
            </table>
        </div>

        <!-- Each column once more, in words. -->
        <div v-if="chosen.length" class="px-4 pt-4" data-methods="descriptions">
            <h3 class="text-xs font-semibold">{{ t("methods.matrix.described") }}</h3>
            <div v-for="{ run, sentences } in descriptions" :key="run.run_id" class="mt-2 border-b pb-3 last:border-b-0">
                <p class="text-sm font-medium">{{ runName(run, t) }}</p>
                <p class="mt-0.5 text-xs leading-relaxed text-muted-foreground">
                    {{ sentences.join(" ") }}
                </p>
            </div>
        </div>
    </section>
</template>
