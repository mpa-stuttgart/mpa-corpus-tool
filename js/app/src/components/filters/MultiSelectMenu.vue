<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import type { FilterValue } from "@/composables/useFilters";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * Checkbox list for a multi-select filter (document type, process, …). Shows
 * each value's plain-text label (falling back to its code) and its document
 * count. A filter field appears for long lists (e.g. the top-40 standards).
 *
 * A value may carry an icon. It is inlined rather than shown as an image, so it
 * takes `currentColor` and follows the theme instead of being a coloured
 * rectangle that goes wrong in dark mode — the same rule the file-type icons of
 * the plugins follow, and the same sanitiser (`mpa_corpus.svg`), applied where
 * the value is served rather than here.
 */
const props = withDefaults(
    defineProps<{
        modelValue: string[];
        options: readonly FilterValue[];
        loading?: boolean;
        /** Show the filter field automatically above this many options. */
        filterThreshold?: number;
    }>(),
    { loading: false, filterThreshold: 12 },
);

const emit = defineEmits<{ "update:modelValue": [value: string[]] }>();

const { t } = useI18n();

const needle = ref("");

const showFilter = computed(() => props.options.length > props.filterThreshold);

const shown = computed(() => {
    const q = needle.value.trim().toLowerCase();
    if (!q) return props.options;
    return props.options.filter(
        (o) =>
            o.value.toLowerCase().includes(q) ||
            (o.label?.toLowerCase().includes(q) ?? false),
    );
});

// The reka ScrollArea only scrolls when its viewport (height: 100%) has a
// *definite* height to resolve against — a bare max-height stays indefinite and
// lets long lists (Verfahren, Norm) overflow instead. So we give the list an
// explicit height that grows to fit its rows yet is capped at half the viewport
// (and never past the space Popover reports on small screens; spec: no page
// scroll).
const ROW_PX = 32; // one option row: text-sm line + py-1.5
const LIST_PAD_PX = 8; // ul p-1 (top + bottom)
const FILTER_PX = 49; // filter header: input h-8 + p-2 + border-b

const listStyle = computed(() => {
    const wanted = shown.value.length * ROW_PX + LIST_PAD_PX;
    const reserved = showFilter.value ? FILTER_PX : 0;
    return {
        height: `min(${wanted}px, calc(min(50vh, var(--reka-popover-content-available-height, 50vh)) - ${reserved}px))`,
    };
});

function label(o: FilterValue): string {
    return o.label || o.value;
}

function isChecked(value: string): boolean {
    return props.modelValue.includes(value);
}

function toggle(value: string) {
    const next = isChecked(value)
        ? props.modelValue.filter((w) => w !== value)
        : [...props.modelValue, value];
    emit("update:modelValue", next);
}
</script>

<template>
    <div class="flex flex-col">
        <div v-if="showFilter" class="border-b p-2">
            <Input
                v-model="needle"
                type="text"
                :placeholder="t('filters.filterValues')"
                class="h-8"
                autocomplete="off"
            />
        </div>

        <p v-if="loading" class="px-3 py-6 text-center text-xs text-muted-foreground">
            {{ t("filters.loading") }}
        </p>
        <p
            v-else-if="shown.length === 0"
            class="px-3 py-6 text-center text-xs text-muted-foreground"
        >
            {{ t("filters.noValues") }}
        </p>

        <ScrollArea v-else :style="listStyle">
            <ul class="p-1">
                <li v-for="o in shown" :key="o.value">
                    <label
                        class="flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-sm hover:bg-accent"
                    >
                        <Checkbox
                            :model-value="isChecked(o.value)"
                            @update:model-value="toggle(o.value)"
                        />
                        <span
                            v-if="o.icon"
                            class="inline-flex size-4 shrink-0 items-center justify-center [&>svg]:h-full [&>svg]:w-full"
                            v-html="o.icon"
                        />
                        <TooltipHint :text="label(o)">
                        <span class="min-w-0 flex-1 truncate">
                            {{ label(o) }}
                            <span
                                v-if="o.label && o.label !== o.value"
                                class="text-muted-foreground"
                            >
                                · {{ o.value }}
                            </span>
                        </span>
                        </TooltipHint>
                        <span class="shrink-0 text-xs tabular-nums text-muted-foreground">
                            {{ o.docs }}
                        </span>
                    </label>
                </li>
            </ul>
        </ScrollArea>
    </div>
</template>
