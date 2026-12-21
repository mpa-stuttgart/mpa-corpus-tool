<script setup lang="ts">
import { computed, ref, useTemplateRef } from "vue";
import { unrefElement } from "@vueuse/core";
import { useI18n } from "vue-i18n";
import { Check, Layers } from "@lucide/vue";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { ALL, type AspectLevel } from "@/components/projects/aspectLevels";
import { useAspectLabels } from "@/components/projects/useAspectLabels";
import { levelRows, picked, pickLevel } from "@/lib/comparisonLevels";

/**
 * The third axis of a comparison column, beside model and data state: which
 * analysis levels the column reads that state at. A column limited to
 * "Minimal" answers as if the holdings had been analysed for minimal only —
 * no vectors, no figure descriptions — so one run can be held against itself
 * at two levels without computing anything twice.
 *
 * A multi-select over the levels the state's graph serves, with "Everything"
 * (as computed) below them; see `lib/comparisonLevels` for what a click does.
 */
const props = defineProps<{
    /** Every level the deployment defines, with its words. */
    levels: readonly AspectLevel[];
    /** The aspects the column's data state serves. */
    served: readonly string[];
    /** null = as computed. */
    modelValue: string[] | null;
    disabled?: boolean;
}>();
const emit = defineEmits<{ "update:modelValue": [value: string[] | null] }>();

const { t } = useI18n();
const { aspectName, aspectHint, describe } = useAspectLabels();
const open = ref(false);
/** The trigger, handed to the popover as its reference: under `<Tooltip>` the
 *  trigger anchors the tooltip (the nearest popper context wins), and a
 *  popover without an anchor is placed off-screen. */
const trigger = useTemplateRef("trigger");
const anchor = computed(() => unrefElement(trigger) ?? undefined);

const rows = computed(() => levelRows(props.levels, props.served, props.modelValue));
const limited = computed(() => props.modelValue !== null);
const label = computed(() => (limited.value
    ? describe(props.modelValue, props.levels)
    : t("comparison.levels.all")));

function click(aspect: string): void {
    const next = pickLevel(props.modelValue, aspect, rows.value);
    const same = next === props.modelValue
        || (next !== null && props.modelValue !== null
            && next.join("|") === [...props.modelValue].sort().join("|"));
    if (!same) emit("update:modelValue", next);
}
</script>

<template>
    <Popover v-if="served.length" v-model:open="open">
        <Tooltip>
            <TooltipTrigger as-child>
                <PopoverTrigger as-child>
                    <Button
                        ref="trigger"
                        variant="ghost"
                        size="sm"
                        class="h-7 max-w-40 gap-1.5 px-2 text-xs"
                        :class="limited ? 'text-foreground' : 'text-muted-foreground'"
                        :disabled="disabled"
                        :aria-label="t('comparison.levels.label')"
                        data-comparison-levels
                        :data-limited="limited ? 'true' : 'false'"
                    >
                        <Layers class="size-3.5 shrink-0" />
                        <span class="truncate">{{ label }}</span>
                    </Button>
                </PopoverTrigger>
            </TooltipTrigger>
            <TooltipContent v-if="!open">{{ t("comparison.levels.tooltip") }}</TooltipContent>
        </Tooltip>
        <PopoverContent :reference="anchor" align="start" class="w-80 p-3">
            <h3 class="text-sm font-medium">{{ t("comparison.levels.title") }}</h3>
            <p class="mt-1 mb-2 text-xs text-muted-foreground">
                {{ t("comparison.levels.hint") }}
            </p>
            <div class="flex flex-col gap-0.5">
                <template v-for="(aspect, index) in [...rows, ALL]" :key="aspect">
                    <span v-if="aspect === ALL && index > 0" class="mx-2 my-1 h-px bg-border" />
                    <button
                        type="button"
                        role="checkbox"
                        :aria-checked="picked(modelValue, aspect)"
                        class="flex items-start gap-2 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-accent"
                        :data-level="aspect"
                        @click="click(aspect)"
                    >
                        <span
                            class="mt-0.5 flex size-3.5 shrink-0 items-center justify-center rounded-[4px] border transition-colors"
                            :class="picked(modelValue, aspect)
                                ? 'border-primary bg-primary text-primary-foreground'
                                : 'border-muted-foreground/50'"
                        >
                            <Check v-if="picked(modelValue, aspect)" class="size-2.5" :stroke-width="3" />
                        </span>
                        <span class="flex min-w-0 flex-col">
                            <span class="text-sm">
                                {{ aspect === ALL ? t("comparison.levels.all") : aspectName(aspect, levels) }}
                            </span>
                            <span class="text-xs text-muted-foreground">
                                {{ aspect === ALL ? t("comparison.levels.allHint") : aspectHint(aspect, levels) }}
                            </span>
                        </span>
                    </button>
                </template>
            </div>
        </PopoverContent>
    </Popover>
</template>
