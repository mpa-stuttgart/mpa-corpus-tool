<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { MarkerType, Panel, VueFlow, useVueFlow } from "@vue-flow/core";
import type { NodeChange } from "@vue-flow/core";
import { Background } from "@vue-flow/background";
import { MiniMap } from "@vue-flow/minimap";
import {
    AlertTriangle, ArrowLeft, Maximize, Minus, Moon, Play, Plus, Wand2,
} from "@lucide/vue";
import PlanInspector from "./PlanInspector.vue";
import PlanNode from "./PlanNode.vue";
import FilterBar from "@/components/filters/FilterBar.vue";
import { Button, TooltipButton } from "@/components/ui/button";
import PageHeader from "@/components/shell/PageHeader.vue";
import TourHelpButton from "@/components/tour/TourHelpButton.vue";
import PageShell from "@/components/shell/PageShell.vue";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useConfigs } from "@/composables/useConfigs";
import { useModels } from "@/composables/useModels";
import {
    ambiguousColumnKeys, buildPayload, duplicateColumn,
    emptyJudge, newColumn, planEstimate,
    planLayout, planProblems,
    PLAN_ROW_PITCH,
    type PlanColumn, type PlanFrame, type PlanPosition,
} from "@/lib/evalPlan";
import { emptyFilterState, toSearchParams, type FilterState } from "@/lib/filters";
import { useAuthStore } from "@/stores/auth";
import { useEvalLabStore, type EvalCatalog } from "@/stores/evalLab";

import "@vue-flow/core/dist/style.css";
import "@vue-flow/minimap/dist/style.css";
// The canvas theme is the editor package's (imported once in main.ts) — one
// VueFlow, one set of house tokens, whichever canvas drew first.

/**
 * The comparison-run planner (`/compare/catalogs/plan`) — the run laid out
 * the way the pipeline editor lays out a graph: the catalog feeds the
 * answering columns, the columns feed the judge, the judge the acceptance.
 * Click a station, and the inspector on the right carries its form; the left
 * column holds the run's frame — name, budget, corpus filters.
 *
 * Strictly local (decision 2026-08-17): the planner offers local models and
 * data states only; the backend refuses anything else at creation.
 *
 * The topology is fixed on purpose: what varies about a comparison run is
 * WHAT each station does, not how they wire. Rewiring stays off — but the
 * cards move like the pipeline editor's: drag them where the eye wants
 * them, the tidy button restores the computed arrangement. Positions are
 * session-local; the plan becomes a run, not a saved drawing.
 */
const { t, locale } = useI18n();
const route = useRoute();
const router = useRouter();
const auth = useAuthStore();
const store = useEvalLabStore();
const { defaultModel, load: loadModels } = useModels();
const { configs, activeId, load: loadConfigs } = useConfigs();
const { fitView, zoomIn, zoomOut } = useVueFlow();

/* --- plan state ------------------------------------------------------------ */

const catalogId = ref<number | null>(null);
const catalog = ref<EvalCatalog | null>(null);
const name = ref("");
const columns = ref<PlanColumn[]>([newColumn()]);
const judge = ref(emptyJudge());
const filters = ref<FilterState>(emptyFilterState());
const budgetMin = ref(15);
const submitting = ref(false);
const error = ref<string | null>(null);

type Selection =
    | { kind: "catalog" | "judge" | "result" }
    | { kind: "column"; key: number };
const selection = ref<Selection>({ kind: "catalog" });

onMounted(async () => {
    void loadModels();
    void loadConfigs();
    await store.loadCatalogs();
    const wanted = Number(route.query.catalog);
    const first = store.catalogs.find((c) => c.id === wanted)
        ?? store.catalogs[0];
    if (first) await pickCatalog(first.id);
});

// The first column takes the house default model once the catalog arrives.
watch(defaultModel, (model) => {
    if (model && columns.value.length === 1 && !columns.value[0].model) {
        columns.value[0].model = model;
    }
}, { immediate: true });

async function pickCatalog(id: number) {
    catalogId.value = id;
    try {
        catalog.value = await store.loadCatalog(id);
        if (!name.value.trim()) name.value = catalog.value.name;
    } catch (e) {
        error.value = (e as Error).message;
    }
}

const questionCount = computed(() => catalog.value?.question_count ?? 0);
const gtCount = computed(() => catalog.value?.gt_count ?? 0);

const selectedColumn = computed(() =>
    selection.value.kind === "column"
        ? columns.value.find((c) => c.key === (selection.value as { key: number }).key) ?? null
        : null);

/* Dragged card positions, by node id. A card someone placed stays put
 * through every edit; only the tidy button (and the first paint) hands the
 * arrangement back to the computed layout. */
const positions = ref<Record<string, PlanPosition>>({});

function tidy() {
    const layout = planLayout(columns.value.length);
    const next: Record<string, PlanPosition> = {
        catalog: layout.catalog, judge: layout.judge, result: layout.result,
    };
    columns.value.forEach((c, i) => { next[`column-${c.key}`] = layout.columns[i]; });
    positions.value = next;
    setTimeout(() => fitView({ padding: 0.2 }), 50);
}

/** Where a fresh column card appears: under the lowest one already placed,
 *  in the columns lane — the eye finds it without the camera moving. */
function nextColumnPosition(placed: Record<string, PlanPosition>): PlanPosition {
    const cards = Object.entries(placed)
        .filter(([id]) => id.startsWith("column-"))
        .map(([, p]) => p);
    if (!cards.length) return planLayout(1).columns[0];
    const lowest = cards.reduce((a, b) => (b.y > a.y ? b : a));
    return { x: lowest.x, y: lowest.y + PLAN_ROW_PITCH };
}

function insertColumns(fresh: PlanColumn[], after?: number) {
    if (!fresh.length) return;
    const at = after === undefined
        ? columns.value.length
        : columns.value.findIndex((c) => c.key === after) + 1;
    const next = [...columns.value];
    next.splice(at, 0, ...fresh);
    columns.value = next;
    const placed = { ...positions.value };
    for (const column of fresh) {
        placed[`column-${column.key}`] = nextColumnPosition(placed);
    }
    positions.value = placed;
    selection.value = { kind: "column", key: fresh[0].key };
}

function addColumn() {
    const last = columns.value[columns.value.length - 1];
    insertColumns([newColumn(defaultModel.value || last?.model || "",
                             last?.configId ?? null)]);
}

function duplicateSelected() {
    const sel = selectedColumn.value;
    if (!sel) return;
    insertColumns([duplicateColumn(sel)], sel.key);
}

/** The variant fan-out replaces its base column — the base is one point of
 *  the crossed space and would otherwise sit there twice. */
function expandSelected(fresh: PlanColumn[]) {
    const sel = selectedColumn.value;
    if (!sel || !fresh.length) return;
    insertColumns(fresh, sel.key);
    removeColumnByKey(sel.key, fresh[0].key);
}

function updateColumn(patch: Partial<PlanColumn>) {
    const sel = selectedColumn.value;
    if (!sel) return;
    columns.value = columns.value.map((c) =>
        c.key === sel.key ? { ...c, ...patch } : c);
}

function removeColumnByKey(key: number, nextSelected?: number) {
    const idx = columns.value.findIndex((c) => c.key === key);
    if (idx < 0) return;
    columns.value = columns.value.filter((c) => c.key !== key);
    const rest = { ...positions.value };
    delete rest[`column-${key}`];
    positions.value = rest;
    const neighbour = nextSelected !== undefined
        ? nextSelected
        : (columns.value[idx] ?? columns.value[idx - 1])?.key;
    selection.value = neighbour !== undefined
        ? { kind: "column", key: neighbour } : { kind: "catalog" };
}

function removeColumn() {
    const sel = selectedColumn.value;
    if (!sel || columns.value.length <= 1) return;
    removeColumnByKey(sel.key);
}

/* --- derived plan + preview ------------------------------------------------ */

const plan = computed<PlanFrame>(() => ({
    catalogId: catalogId.value ?? 0,
    name: name.value,
    columns: columns.value,
    judge: judge.value,
    filters: toSearchParams(filters.value),
    budgetMin: budgetMin.value,
    activeConfigId: activeId.value,
}));

const estimate = computed(() =>
    planEstimate(plan.value, questionCount.value, gtCount.value, locale.value));
const problems = computed(() => planProblems(plan.value, questionCount.value));

const judgeIsCandidate = computed(() =>
    judge.value.enabled && !!judge.value.model
    && columns.value.some((c) => c.model === judge.value.model));

/** One string instead of adjacent templates — Vue condenses the whitespace
 *  between them and the sentences would glue together. */
const previewText = computed(() => {
    const parts = [t(columns.value.length === 1
        ? "evalLab.plan.previewOne" : "evalLab.plan.preview", {
        configs: columns.value.length,
        questions: questionCount.value,
        items: estimate.value.items.toLocaleString(locale.value),
    })];
    if (estimate.value.judgeCalls) {
        parts.push(t("evalLab.create.previewJudge",
                     { calls: estimate.value.judgeCalls }));
    }
    if (estimate.value.eta) {
        parts.push(`${t("evalLab.create.previewEta",
                        { value: estimate.value.eta.value })} `
                   + `${t(`evalLab.eta.${estimate.value.eta.unit}`)}.`);
    }
    return parts.join(" ");
});

/* --- canvas ---------------------------------------------------------------- */

function autoLabel(c: PlanColumn): string {
    if (c.label.trim()) return c.label;
    return c.model || t("evalLab.plan.columnUnnamed");
}

/** The data-state name of a local column ("Standard", "Advanced"). */
function stateName(c: PlanColumn): string {
    const id = c.configId ?? activeId.value;
    return configs.value.find((x) => x.id === id)?.name
        ?? t("evalLab.plan.statePrimary");
}

/** The data-state line of a local column card — the retrieval dimension is
 *  what many comparisons vary, so the card names it even when it is the
 *  adopted one. */
function stateLine(c: PlanColumn): string {
    const primary = c.configId === null || c.configId === activeId.value;
    const name = stateName(c);
    return primary && configs.value.length
        ? `${name} · ${t("pipeline.primary")}` : name;
}

/* The four kinds of card on the plan canvas, each at its position and with
 * its selection state. */

function catalogNode(position: PlanPosition, selected: boolean) {
    return {
        id: "catalog",
        type: "plan",
        position,
        data: {
            kind: "catalog" as const,
            title: catalog.value?.name ?? t("evalLab.plan.node.catalog"),
            lines: catalog.value
                ? [t("evalLab.catalogs.line",
                     { n: questionCount.value, gt: gtCount.value })]
                : [t("evalLab.plan.catalogNone")],
            badges: [],
            warn: !catalog.value,
            selected,
        },
    };
}

function columnNode(c: PlanColumn, i: number, position: PlanPosition, selected: boolean) {
    const badges = [{ key: c.think ? "think" : "noThink" }];
    return {
        id: `column-${c.key}`,
        type: "plan",
        position,
        data: {
            kind: "column" as const,
            title: t("evalLab.plan.columnTitle", { n: i + 1 }),
            model: autoLabel(c),
            lines: [stateLine(c)],
            badges,
            warn: !c.model.trim(),
            selected,
        },
    };
}

function judgeNode(position: PlanPosition, selected: boolean) {
    return {
        id: "judge",
        type: "plan",
        position,
        data: {
            kind: "judge" as const,
            title: t("evalLab.plan.node.judge"),
            model: judge.value.enabled && judge.value.model
                ? judge.value.model : null,
            lines: judge.value.enabled
                ? [] : [t("evalLab.create.judgeOff")],
            badges: [
                ...(judge.value.enabled && judge.value.guidance.trim()
                    ? [{ key: "guidance" }] : []),
            ],
            warn: judge.value.enabled && !judge.value.model,
            selected,
        },
    };
}

function resultNode(position: PlanPosition, selected: boolean) {
    return {
        id: "result",
        type: "plan",
        position,
        data: {
            kind: "result" as const,
            title: t("evalLab.plan.node.result"),
            lines: [
                t("evalLab.plan.resultItems", {
                    n: estimate.value.items.toLocaleString(locale.value) }),
                t("evalLab.plan.resultBlindShort"),
            ],
            badges: [],
            selected,
        },
    };
}

const flowNodes = computed(() => {
    const layout = planLayout(columns.value.length);
    const placed = positions.value;
    const sel = selection.value;
    return [
        catalogNode(placed.catalog ?? layout.catalog, sel.kind === "catalog"),
        ...columns.value.map((c, i) => columnNode(
            c, i, placed[`column-${c.key}`] ?? layout.columns[i],
            sel.kind === "column" && sel.key === c.key)),
        judgeNode(placed.judge ?? layout.judge, sel.kind === "judge"),
        resultNode(placed.result ?? layout.result, sel.kind === "result"),
    ];
});

const flowEdges = computed(() => {
    const judgeOn = judge.value.enabled;
    const marker = { type: MarkerType.ArrowClosed, width: 16, height: 16 };
    const edges = columns.value.flatMap((c) => {
        return [
            {
                id: `catalog->${c.key}`,
                source: "catalog",
                target: `column-${c.key}`,
                style: { stroke: "var(--pipeline-edge)", strokeWidth: 2 },
                markerEnd: marker,
            },
            {
                id: `${c.key}->sink`,
                source: `column-${c.key}`,
                target: judgeOn ? "judge" : "result",
                style: { stroke: "var(--pipeline-edge)", strokeWidth: 2 },
                markerEnd: marker,
            },
        ];
    });
    if (judgeOn) {
        edges.push({
            id: "judge->result",
            source: "judge",
            target: "result",
            style: { stroke: "var(--pipeline-edge)", strokeWidth: 2 },
            markerEnd: marker,
        });
    }
    return edges;
});

function onNodeClick({ node }: { node: { id: string } }) {
    if (node.id === "catalog") selection.value = { kind: "catalog" };
    else if (node.id === "judge") selection.value = { kind: "judge" };
    else if (node.id === "result") selection.value = { kind: "result" };
    else if (node.id.startsWith("column-")) {
        selection.value = { kind: "column",
                            key: Number(node.id.slice("column-".length)) };
    }
}

/** Dragging writes the card's place back — the same loop as the pipeline
 *  editor, minus the dirty flag (a plan is not a saved drawing). */
function onNodesChange(changes: NodeChange[]) {
    for (const change of changes) {
        if (change.type === "position" && change.position) {
            positions.value = { ...positions.value,
                                [change.id]: { x: change.position.x,
                                               y: change.position.y } };
        }
    }
}

// The camera moves on the first paint and on the tidy button — never while
// someone is working (a canvas that jumps under the hand loses the drag).
onMounted(tidy);

/* --- guard + submit --------------------------------------------------------- */

watch(
    () => auth.ready && auth.user?.isAdmin,
    (ok) => {
        if (auth.ready && !ok) void router.push({ name: "home" });
    },
);

function toOverview() {
    void router.push({ name: "compare-catalogs" });
}

/** Columns whose automatic name would collide (same model, same state —
 *  thinking is the varied dimension) get the difference spelled into an
 *  explicit label, so the leaderboard rows stay tellable. */
function disambiguatedColumns(): PlanColumn[] {
    const ambiguous = ambiguousColumnKeys(columns.value);
    if (!ambiguous.size) return columns.value;
    return columns.value.map((c) => {
        if (!ambiguous.has(c.key)) return c;
        const parts = [c.model, stateName(c),
                       t(c.think ? "evalLab.plan.variants.thinkOn"
                           : "evalLab.plan.variants.thinkOff")];
        return { ...c, label: parts.filter(Boolean).join(" · ") };
    });
}

async function start() {
    if (problems.value.length || submitting.value) return;
    submitting.value = true;
    error.value = null;
    try {
        const run = await store.createRun(buildPayload(
            { ...plan.value, columns: disambiguatedColumns() }));
        void router.push({ name: "compare-catalog-run",
                           params: { runId: String(run.id) } });
    } catch (e) {
        error.value = (e as Error).message;
    } finally {
        submitting.value = false;
    }
}
</script>

<template>
    <PageShell>
        <template #header>
            <PageHeader
                :title="t('evalLab.plan.title')"
                :note="t('evalLab.plan.subtitle')"
            >
                <template #lead>
                    <TooltipButton
                        variant="ghost"
                        size="icon-sm"
                        :tooltip="t('evalLab.back')"
                        @click="toOverview"
                    >
                        <ArrowLeft class="size-4" />
                    </TooltipButton>
                </template>
                <template #actions>
                    <TourHelpButton :tours="['eval', 'compare']" />
                    <Button
                        size="sm"
                        :disabled="problems.length > 0 || submitting"
                        @click="start"
                    >
                        <Play class="size-4" />
                        {{ t("evalLab.create.start") }}
                    </Button>
                </template>
            </PageHeader>
        </template>

        <div class="flex min-h-0 flex-1">
            <!-- The run's frame: name, budget, filters. -->
            <aside
                class="flex w-80 shrink-0 flex-col border-r"
                :aria-label="t('evalLab.plan.frameAria')"
            >
                <ScrollArea class="min-h-0 flex-1">
                    <div class="grid gap-4 p-3">
                        <div class="grid gap-1.5">
                            <Label for="plan-name" class="text-xs text-muted-foreground">
                                {{ t("evalLab.create.name") }}
                            </Label>
                            <Input id="plan-name" v-model="name" />
                        </div>

                        <div class="grid gap-1.5">
                            <Label for="plan-budget" class="text-xs text-muted-foreground">
                                {{ t("evalLab.create.budget") }}
                            </Label>
                            <div class="flex items-center gap-2">
                                <Input
                                    id="plan-budget"
                                    v-model.number="budgetMin"
                                    type="number"
                                    min="1"
                                    max="60"
                                    class="h-8 w-24 text-right tabular-nums"
                                />
                                <span class="text-sm text-muted-foreground">
                                    {{ t("evalLab.create.budgetUnit") }}
                                </span>
                            </div>
                        </div>

                        <div class="grid gap-1.5">
                            <Label class="text-xs text-muted-foreground">
                                {{ t("evalLab.create.filters") }}
                            </Label>
                            <FilterBar v-model="filters" compact />
                        </div>

                        <!-- The honest preview. Bordered, not tinted: muted
                             text on a tinted panel lands under the 4.5:1 the
                             size needs (axe finding 2026-08-17). -->
                        <section class="grid gap-1.5 rounded-[10px] border p-3 text-xs">
                            <p class="flex items-start gap-2 text-muted-foreground">
                                <Moon class="mt-0.5 size-3.5 shrink-0" />
                                <span>{{ previewText }}</span>
                            </p>
                            <p class="text-muted-foreground">
                                {{ t("evalLab.plan.previewLocal") }}
                            </p>
                        </section>

                        <ul v-if="problems.length" class="grid gap-1">
                            <li
                                v-for="p in problems"
                                :key="p.key"
                                class="flex items-start gap-1.5 text-xs text-muted-foreground"
                            >
                                <AlertTriangle class="mt-0.5 size-3.5 shrink-0" />
                                {{ t(`evalLab.plan.problem.${p.key}`, p.params ?? {}) }}
                            </li>
                        </ul>
                        <p v-if="error" class="text-xs text-destructive">{{ error }}</p>
                    </div>
                </ScrollArea>
            </aside>

            <!-- The plan on canvas. -->
            <div class="min-w-0 flex-1 bg-muted/30">
                <VueFlow
                    :nodes="flowNodes"
                    :edges="flowEdges"
                    :default-viewport="{ zoom: 0.9 }"
                    :min-zoom="0.3"
                    :max-zoom="1.6"
                    :nodes-connectable="false"
                    :edges-updatable="false"
                    @node-click="onNodeClick"
                    @nodes-change="onNodesChange"
                >
                    <template #node-plan="nodeProps">
                        <PlanNode v-bind="nodeProps" />
                    </template>
                    <Background :gap="16" />
                    <MiniMap pannable zoomable />

                    <Panel position="top-left">
                        <Button size="sm" variant="outline" @click="addColumn">
                            <Plus class="size-4" />
                            {{ t("evalLab.plan.addColumn") }}
                        </Button>
                    </Panel>

                    <Panel position="bottom-left">
                        <div class="flex flex-col overflow-hidden rounded-[10px] border bg-card">
                            <TooltipButton
                                size="icon-sm"
                                variant="ghost"
                                class="rounded-none"
                                :tooltip="t('pipeline.controls.tidy')"
                                @click="tidy"
                            >
                                <Wand2 />
                            </TooltipButton>
                            <div class="h-px bg-border" />
                            <TooltipButton
                                size="icon-sm"
                                variant="ghost"
                                class="rounded-none"
                                :tooltip="t('pipeline.controls.zoomIn')"
                                @click="zoomIn()"
                            >
                                <Plus />
                            </TooltipButton>
                            <div class="h-px bg-border" />
                            <TooltipButton
                                size="icon-sm"
                                variant="ghost"
                                class="rounded-none"
                                :tooltip="t('pipeline.controls.zoomOut')"
                                @click="zoomOut()"
                            >
                                <Minus />
                            </TooltipButton>
                            <div class="h-px bg-border" />
                            <TooltipButton
                                size="icon-sm"
                                variant="ghost"
                                class="rounded-none"
                                :tooltip="t('pipeline.controls.fit')"
                                @click="fitView({ padding: 0.2 })"
                            >
                                <Maximize />
                            </TooltipButton>
                        </div>
                    </Panel>
                </VueFlow>
            </div>

            <!-- The selected station's form. -->
            <aside
                class="w-80 shrink-0 border-l"
                :aria-label="t('evalLab.plan.inspectorAria')"
            >
                <PlanInspector
                    :kind="selection.kind"
                    :catalog="catalog"
                    :catalogs="store.catalogs"
                    :column="selectedColumn"
                    :judge="judge"
                    :estimate="estimate"
                    :judge-is-candidate="judgeIsCandidate"
                    :can-remove-column="columns.length > 1"
                    :column-count="columns.length"
                    @pick-catalog="pickCatalog"
                    @update-column="updateColumn"
                    @duplicate-column="duplicateSelected"
                    @expand-variants="expandSelected"
                    @remove-column="removeColumn"
                    @update-judge="judge = { ...judge, ...$event }"
                />
            </aside>
        </div>
    </PageShell>
</template>
