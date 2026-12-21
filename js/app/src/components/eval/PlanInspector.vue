<script setup lang="ts">
import { computed, onMounted } from "vue";
import { useI18n } from "vue-i18n";
import { AlertTriangle, Copy, Trash2 } from "@lucide/vue";
import PlanModelSelect from "./PlanModelSelect.vue";
import PlanVariants from "./PlanVariants.vue";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
    Select, SelectContent, SelectItem, SelectTrigger,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { useConfigs } from "@/composables/useConfigs";
import { type PlanColumn, type PlanEstimate, type PlanJudge } from "@/lib/evalPlan";
import type { EvalCatalog } from "@/stores/evalLab";

/**
 * The right column of the planner: the form of whatever station is selected
 * on the canvas. Hand-written per kind (unlike the pipeline inspector, which
 * renders a backend schema) — the plan has four station kinds and each wants
 * its own explanation, not a generic parameter list.
 *
 * Strictly local (decision 2026-08-17): every station names local models
 * only.
 */
const props = defineProps<{
    kind: "catalog" | "column" | "judge" | "result";
    catalog: EvalCatalog | null;
    catalogs: EvalCatalog[];
    column: PlanColumn | null;
    judge: PlanJudge;
    estimate: PlanEstimate;
    judgeIsCandidate: boolean;
    canRemoveColumn: boolean;
    columnCount: number;
}>();

const emit = defineEmits<{
    "pick-catalog": [id: number];
    "update-column": [patch: Partial<PlanColumn>];
    "duplicate-column": [];
    "expand-variants": [columns: PlanColumn[]];
    "remove-column": [];
    "update-judge": [patch: Partial<PlanJudge>];
}>();

const { t, locale } = useI18n();
const { configs, activeId, load: loadConfigs } = useConfigs();

onMounted(() => {
    void loadConfigs();
});

const gtCount = computed(() => props.catalog?.gt_count ?? 0);
const questionCount = computed(() => props.catalog?.question_count ?? 0);
const rankedCount = computed(() =>
    Math.max(0, questionCount.value - gtCount.value));

/** The columns' data-state select needs a non-empty sentinel per reka-ui. */
const statePick = computed(() => String(props.column?.configId
    ?? activeId.value ?? "__primary__"));

function pickState(value: string) {
    const id = Number(value);
    emit("update-column", { configId: Number.isFinite(id) ? id : null });
}

const previewQuestions = computed(() =>
    (props.catalog?.questions ?? []).slice(0, 8));
</script>

<template>
    <div class="flex h-full flex-col">
        <header class="flex shrink-0 items-center gap-2 border-b px-3 py-2">
            <h2 class="min-w-0 flex-1 truncate text-sm font-semibold">
                {{ t(`evalLab.plan.node.${kind}`) }}
            </h2>
        </header>

        <ScrollArea class="min-h-0 flex-1">
            <div class="grid gap-4 p-3">
                <!-- Catalog station: which questions the night answers. -->
                <template v-if="kind === 'catalog'">
                    <div class="grid gap-1.5">
                        <Label class="text-xs text-muted-foreground">
                            {{ t("evalLab.plan.catalogPick") }}
                        </Label>
                        <Select
                            :model-value="catalog ? String(catalog.id) : ''"
                            @update:model-value="emit('pick-catalog', Number($event))"
                        >
                            <SelectTrigger
                                size="sm"
                                class="w-full"
                                :aria-label="t('evalLab.plan.catalogPick')"
                            >
                                <span class="truncate" :class="catalog ? '' : 'text-muted-foreground'">
                                    {{ catalog?.name ?? t("evalLab.plan.catalogNone") }}
                                </span>
                            </SelectTrigger>
                            <SelectContent>
                                <SelectItem
                                    v-for="c in catalogs"
                                    :key="c.id"
                                    :value="String(c.id)"
                                >
                                    <span class="flex flex-col">
                                        <span>{{ c.name }}</span>
                                        <span class="text-xs text-muted-foreground">
                                            {{ t("evalLab.catalogs.line", {
                                                n: c.question_count, gt: c.gt_count }) }}
                                        </span>
                                    </span>
                                </SelectItem>
                                <p
                                    v-if="!catalogs.length"
                                    class="px-2 py-1.5 text-xs text-muted-foreground"
                                >
                                    {{ t("evalLab.plan.catalogEmpty") }}
                                </p>
                            </SelectContent>
                        </Select>
                        <p class="text-xs text-muted-foreground">
                            {{ t("evalLab.plan.catalogHint") }}
                        </p>
                    </div>
                    <div v-if="previewQuestions.length" class="grid gap-1.5">
                        <Label class="text-xs text-muted-foreground">
                            {{ t("evalLab.plan.catalogPreview") }}
                        </Label>
                        <ol class="grid gap-1 rounded-[10px] border p-2.5 text-xs">
                            <li
                                v-for="q in previewQuestions"
                                :key="q.id"
                                class="flex items-baseline gap-1.5"
                            >
                                <span class="shrink-0 tabular-nums text-muted-foreground">
                                    {{ q.position }}.
                                </span>
                                <span class="min-w-0 flex-1">{{ q.question }}</span>
                                <span
                                    v-if="q.ground_truth"
                                    class="shrink-0 rounded-[6px] bg-primary/10 px-1.5 py-px text-[10px] font-medium text-primary"
                                >
                                    {{ t("evalLab.plan.gtBadge") }}
                                </span>
                            </li>
                            <li
                                v-if="questionCount > previewQuestions.length"
                                class="text-muted-foreground"
                            >
                                {{ t("evalLab.plan.catalogMore", {
                                    n: questionCount - previewQuestions.length }) }}
                            </li>
                        </ol>
                    </div>
                </template>

                <!-- Column station: one answering configuration. -->
                <template v-else-if="kind === 'column' && column">
                    <div class="grid gap-1.5">
                        <Label class="text-xs text-muted-foreground">
                            {{ t("evalLab.plan.columnModel") }}
                        </Label>
                        <PlanModelSelect
                            :model-value="column.model"
                            :ariaLabel="t('evalLab.plan.columnModel')"
                            @update:model-value="emit('update-column', { model: $event })"
                        />
                        <p class="text-xs text-muted-foreground">
                            {{ t("evalLab.plan.localOnly") }}
                        </p>
                    </div>

                    <div class="grid gap-1.5">
                        <Label class="text-xs text-muted-foreground">
                            {{ t("evalLab.plan.columnState") }}
                        </Label>
                        <Select :model-value="statePick" @update:model-value="pickState(String($event))">
                            <SelectTrigger
                                size="sm"
                                class="w-full"
                                :aria-label="t('evalLab.plan.columnState')"
                            >
                                <span class="truncate">
                                    {{ configs.find((c) => String(c.id) === statePick)?.name
                                        ?? t("evalLab.plan.statePrimary") }}
                                </span>
                            </SelectTrigger>
                            <SelectContent>
                                <SelectItem
                                    v-for="c in configs"
                                    :key="c.id"
                                    :value="String(c.id)"
                                >
                                    <span class="flex flex-col">
                                        <span>
                                            {{ c.name }}<template v-if="c.active"> · {{ t("pipeline.primary") }}</template>
                                        </span>
                                        <span class="text-xs text-muted-foreground">
                                            {{ c.embed_model }} · {{ t(`documents.settings.configs.mode.${c.retrieval}`) }}
                                        </span>
                                    </span>
                                </SelectItem>
                            </SelectContent>
                        </Select>
                    </div>

                    <label class="flex items-center gap-2 text-sm">
                        <Switch
                            :model-value="column.think"
                            :aria-label="t('evalLab.create.think')"
                            @update:model-value="emit('update-column', { think: Boolean($event) })"
                        />
                        {{ t("evalLab.create.think") }}
                    </label>

                    <div class="grid gap-1.5">
                        <Label class="text-xs text-muted-foreground">
                            {{ t("evalLab.plan.columnLabel") }}
                        </Label>
                        <Input
                            :model-value="column.label"
                            :placeholder="t('evalLab.plan.columnLabelAuto')"
                            @update:model-value="emit('update-column', { label: String($event) })"
                        />
                    </div>

                    <!-- The factorial fan-out from this column. -->
                    <PlanVariants
                        :column="column"
                        :column-count="columnCount"
                        @expand="emit('expand-variants', $event)"
                    />
                </template>

                <!-- Judge station. -->
                <template v-else-if="kind === 'judge'">
                    <label class="flex items-center gap-2 text-sm">
                        <Switch
                            :model-value="judge.enabled"
                            :aria-label="t('evalLab.plan.judgeEnabled')"
                            @update:model-value="emit('update-judge', { enabled: Boolean($event) })"
                        />
                        {{ t("evalLab.plan.judgeEnabled") }}
                    </label>
                    <p v-if="!judge.enabled" class="text-xs text-muted-foreground">
                        {{ t("evalLab.plan.judgeOffHint") }}
                    </p>

                    <template v-if="judge.enabled">
                        <div class="grid gap-1.5">
                            <Label class="text-xs text-muted-foreground">
                                {{ t("evalLab.plan.judgeModel") }}
                            </Label>
                            <PlanModelSelect
                                :model-value="judge.model"
                                :ariaLabel="t('evalLab.plan.judgeModel')"
                                @update:model-value="emit('update-judge', { model: $event })"
                            />
                            <!-- Waits for a person to decide, so --accent-amber. -->
                            <p
                                v-if="judgeIsCandidate"
                                class="flex items-start gap-1.5 text-xs text-accent-amber-ink"
                            >
                                <AlertTriangle class="mt-0.5 size-3.5 shrink-0" />
                                {{ t("evalLab.create.judgeSelf") }}
                            </p>
                        </div>

                        <div class="grid gap-1.5">
                            <Label class="text-xs text-muted-foreground">
                                {{ t("evalLab.plan.judgeGuidance") }}
                            </Label>
                            <Textarea
                                :model-value="judge.guidance"
                                rows="4"
                                class="text-sm"
                                :placeholder="t('evalLab.plan.judgeGuidancePlaceholder')"
                                @update:model-value="emit('update-judge', {
                                    guidance: String($event) })"
                            />
                            <p class="text-xs text-muted-foreground">
                                {{ t("evalLab.plan.judgeGuidanceHint") }}
                            </p>
                        </div>

                        <!-- The two procedures, with this catalog's numbers. -->
                        <div class="grid gap-1.5 rounded-[10px] border p-2.5 text-xs">
                            <span class="font-medium">
                                {{ t("evalLab.plan.judgeProcedures") }}
                            </span>
                            <p class="text-muted-foreground">
                                {{ t("evalLab.plan.judgeGt", { n: gtCount }) }}
                            </p>
                            <p class="text-muted-foreground">
                                {{ t("evalLab.plan.judgeRank", { n: rankedCount }) }}
                            </p>
                            <p class="tabular-nums text-muted-foreground">
                                {{ t("evalLab.plan.judgeCalls", {
                                    n: estimate.judgeCalls.toLocaleString(locale) }) }}
                            </p>
                        </div>
                    </template>
                </template>

                <!-- Result station: what the run produces (read-only). -->
                <template v-else>
                    <div class="grid gap-1.5 rounded-[10px] border p-2.5 text-xs">
                        <span class="font-medium">{{ t("evalLab.plan.resultWhat") }}</span>
                        <p class="tabular-nums text-muted-foreground">
                            {{ t("evalLab.plan.resultItems", {
                                n: estimate.items.toLocaleString(locale) }) }}
                        </p>
                        <p v-if="estimate.judgeCalls" class="tabular-nums text-muted-foreground">
                            {{ t("evalLab.plan.judgeCalls", {
                                n: estimate.judgeCalls.toLocaleString(locale) }) }}
                        </p>
                    </div>
                    <p class="text-xs text-muted-foreground">
                        {{ t("evalLab.plan.resultBlind") }}
                    </p>
                    <p class="text-xs text-muted-foreground">
                        {{ t("evalLab.plan.resultExport") }}
                    </p>
                </template>
            </div>
        </ScrollArea>

        <div v-if="kind === 'column'" class="flex shrink-0 items-center gap-1 border-t p-2">
            <Button
                size="sm"
                variant="ghost"
                @click="emit('duplicate-column')"
            >
                <Copy class="size-4" />
                {{ t("evalLab.plan.duplicateColumn") }}
            </Button>
            <Button
                size="sm"
                variant="ghost"
                class="ml-auto"
                :disabled="!canRemoveColumn"
                @click="emit('remove-column')"
            >
                <Trash2 class="size-4" />
                {{ t("evalLab.plan.removeColumn") }}
            </Button>
        </div>
    </div>
</template>
