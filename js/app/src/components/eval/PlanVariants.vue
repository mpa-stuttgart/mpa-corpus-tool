<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { AlertTriangle, Grid2x2Plus } from "@lucide/vue";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { useConfigs } from "@/composables/useConfigs";
import { useModels } from "@/composables/useModels";
import {
    expandVariants, MAX_PLAN_COLUMNS, type PlanColumn,
} from "@/lib/evalPlan";

/**
 * The factorial fan-out of the planner: tick the values each dimension
 * should take — models, data states, thinking — and one column per crossing
 * replaces the base column. This is what a comparison run is FOR: the
 * leaderboard answers "which point of this space works best", and nobody
 * should have to click sixteen columns together by hand to ask it.
 *
 * The defaults are the base column's own values, so the count starts at 1
 * and every further tick reads as "…and additionally with this". The model
 * axis is the local catalog — the lab is strictly local (2026-08-17).
 */
const props = defineProps<{
    column: PlanColumn;
    /** Columns in the plan right now (for the backend's ceiling). */
    columnCount: number;
}>();

const emit = defineEmits<{ expand: [columns: PlanColumn[]] }>();

const { t } = useI18n();
const { models } = useModels();
const { configs, activeId } = useConfigs();

const pickedModels = ref<string[]>([]);
const pickedStates = ref<number[]>([]);
const pickedThink = ref<boolean[]>([]);

/** Reset to the base column's own point whenever another column is picked
 *  on the canvas — stale ticks from the previous column would fan out the
 *  wrong thing. */
watch(() => props.column.key, () => {
    pickedModels.value = props.column.model ? [props.column.model] : [];
    const state = props.column.configId ?? activeId.value;
    pickedStates.value = state !== null ? [state] : [];
    pickedThink.value = [props.column.think];
}, { immediate: true });

function toggle<T>(list: T[], value: T): T[] {
    return list.includes(value)
        ? list.filter((v) => v !== value) : [...list, value];
}

const variants = computed(() => {
    if (!pickedModels.value.length || !pickedThink.value.length) return [];
    const states = pickedStates.value.length
        ? pickedStates.value : [props.column.configId];
    return expandVariants(props.column, {
        models: pickedModels.value,
        configIds: states,
        think: pickedThink.value,
    });
});

const resulting = computed(() =>
    props.columnCount - 1 + variants.value.length);
const tooMany = computed(() => resulting.value > MAX_PLAN_COLUMNS);

function apply() {
    if (variants.value.length < 2 || tooMany.value) return;
    emit("expand", variants.value);
}
</script>

<template>
    <div class="grid gap-2 rounded-[10px] border p-2.5">
        <span class="flex items-center gap-1.5 text-xs font-medium">
            <Grid2x2Plus class="size-3.5" />
            {{ t("evalLab.plan.variants.title") }}
        </span>
        <p class="text-xs text-muted-foreground">
            {{ t("evalLab.plan.variants.hint") }}
        </p>

        <fieldset class="grid gap-1">
            <legend class="pb-1 text-xs text-muted-foreground">
                {{ t("evalLab.plan.variants.models") }}
            </legend>
            <label
                v-for="m in models"
                :key="m.name"
                class="flex items-center gap-2 text-sm"
            >
                <Checkbox
                    :model-value="pickedModels.includes(m.name)"
                    @update:model-value="pickedModels = toggle(pickedModels, m.name)"
                />
                <span class="min-w-0 truncate">{{ m.name }}</span>
            </label>
        </fieldset>

        <fieldset class="grid gap-1">
            <legend class="pb-1 text-xs text-muted-foreground">
                {{ t("evalLab.plan.variants.states") }}
            </legend>
            <label
                v-for="c in configs"
                :key="c.id"
                class="flex items-center gap-2 text-sm"
            >
                <Checkbox
                    :model-value="pickedStates.includes(c.id)"
                    @update:model-value="pickedStates = toggle(pickedStates, c.id)"
                />
                <span class="min-w-0 flex-1 truncate">
                    {{ c.name }}<template v-if="c.active"> · {{ t("pipeline.primary") }}</template>
                </span>
                <span class="shrink-0 text-xs text-muted-foreground">{{ c.embed_model }}</span>
            </label>
        </fieldset>

        <fieldset class="grid gap-1">
            <legend class="pb-1 text-xs text-muted-foreground">
                {{ t("evalLab.plan.variants.think") }}
            </legend>
            <label class="flex items-center gap-2 text-sm">
                <Checkbox
                    :model-value="pickedThink.includes(true)"
                    @update:model-value="pickedThink = toggle(pickedThink, true)"
                />
                {{ t("evalLab.plan.variants.thinkOn") }}
            </label>
            <label class="flex items-center gap-2 text-sm">
                <Checkbox
                    :model-value="pickedThink.includes(false)"
                    @update:model-value="pickedThink = toggle(pickedThink, false)"
                />
                {{ t("evalLab.plan.variants.thinkOff") }}
            </label>
        </fieldset>

        <p class="text-xs tabular-nums text-muted-foreground">
            {{ t("evalLab.plan.variants.count", { n: variants.length },
                 variants.length) }}
        </p>
        <p
            v-if="tooMany"
            class="flex items-start gap-1.5 text-xs text-muted-foreground"
        >
            <AlertTriangle class="mt-0.5 size-3.5 shrink-0" />
            {{ t("evalLab.plan.variants.tooMany",
                 { max: MAX_PLAN_COLUMNS, n: resulting }) }}
        </p>
        <Button
            size="sm"
            variant="outline"
            :disabled="variants.length < 2 || tooMany"
            @click="apply"
        >
            {{ t("evalLab.plan.variants.apply", { n: variants.length },
                 variants.length) }}
        </Button>
    </div>
</template>
