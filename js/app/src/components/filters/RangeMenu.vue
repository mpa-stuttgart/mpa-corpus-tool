<script setup lang="ts">
import { computed } from "vue";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Slider } from "@/components/ui/slider";
import { useI18n } from "vue-i18n";

/**
 * The from/to control of any COMPARABLE field, seeded from the `/api/filters`
 * min/max (shown as the input placeholders). Either bound is optional — an open
 * range is valid.
 *
 * It was `YearRangeMenu` and it was the year's, which was the only comparable
 * field the application knew. A field's declared type says whether it gets this
 * control (`fields.FIELD_TYPES`: `int` is the comparable one), so a deployment
 * whose reports carry a revision or a batch number gets the same two ends.
 */
const props = defineProps<{
    from: number | null;
    to: number | null;
    min: number | null;
    max: number | null;
}>();

const emit = defineEmits<{
    "update:from": [value: number | null];
    "update:to": [value: number | null];
}>();

const { t } = useI18n();

/**
 * Parse the input to a non-negative integer, or null when empty/invalid.
 *
 * The sign is dropped rather than rejected: a pasted "-2004" becomes 2004 and
 * the prop change syncs the field back, where a silent null would leave the
 * minus standing in a control that filters nothing. Non-negative because every
 * comparable fact an archive states about a file — a year, a revision, a count
 * — is; a field that needs negatives needs a control that says so.
 */
function parse(raw: string | number): number | null {
    const n = typeof raw === "number" ? raw : parseInt(String(raw).replace(/-/g, ""), 10);
    return Number.isFinite(n) ? Math.abs(Math.trunc(n)) : null;
}

/** Keep the sign keys out of the field — `min` only binds the spinner. */
function blockSign(event: KeyboardEvent) {
    if (event.key === "-" || event.key === "+" || event.key === "e" || event.key === "E") {
        event.preventDefault();
    }
}

/**
 * The slider, and when there is one.
 *
 * It needs two ends to sit between, so it appears once the corpus states both
 * (`/api/filters` reports min/max per comparable field) and they are not the
 * same number — a single-year holding has nothing to drag along. The fields
 * stay under it either way: dragging is for finding a span, typing is for
 * naming one, and neither replaces the other.
 */
const hasBounds = computed(() =>
    props.min !== null && props.max !== null && props.max > props.min);

/**
 * Where the handles sit. An open end rests on its bound, because "everything
 * up to 2022" and "1993 to 2022" select the same files — that is what lets an
 * unset filter show a full bar instead of a collapsed one at the far left.
 */
const handles = computed<number[]>(() => [
    props.from ?? props.min ?? 0,
    props.to ?? props.max ?? 0,
]);

/**
 * Dragging back onto a bound REOPENS that end rather than pinning it.
 *
 * Otherwise the first touch of the slider would write "1993–2022" into a filter
 * that was empty, and the badge would claim a restriction that restricts
 * nothing — and a later import from 1988 would silently fall outside a range
 * the user never meant to set.
 */
function drag(value: number[] | undefined) {
    if (!value || value.length < 2) return;
    const [low, high] = value;
    emit("update:from", low <= (props.min ?? low) ? null : low);
    emit("update:to", high >= (props.max ?? high) ? null : high);
}
</script>

<template>
    <div class="space-y-3 p-3">
        <!-- The span at a glance, and grabbable: the two ends of the holding
             are the whole scale, so where the bar sits IS how much of the
             corpus the filter keeps. -->
        <div v-if="hasBounds" class="space-y-1.5 px-1 pt-1">
            <Slider
                :model-value="handles"
                :min="props.min ?? 0"
                :max="props.max ?? 0"
                :step="1"
                :min-steps-between-thumbs="0"
                @update:model-value="drag"
            />
            <div class="flex justify-between text-[11px] text-muted-foreground tabular-nums">
                <span>{{ props.min }}</span>
                <span>{{ props.max }}</span>
            </div>
        </div>

        <div class="flex items-end gap-2">
        <div class="flex-1 space-y-1">
            <Label class="text-xs text-muted-foreground">{{ t("filters.range.from") }}</Label>
            <Input
                :model-value="props.from ?? ''"
                type="number"
                inputmode="numeric"
                min="0"
                :placeholder="min !== null ? String(min) : ''"
                class="h-8"
                @keydown="blockSign"
                @update:model-value="emit('update:from', parse($event))"
            />
        </div>
        <span class="pb-2 text-muted-foreground">–</span>
        <div class="flex-1 space-y-1">
            <Label class="text-xs text-muted-foreground">{{ t("filters.range.to") }}</Label>
            <Input
                :model-value="props.to ?? ''"
                type="number"
                inputmode="numeric"
                min="0"
                :placeholder="max !== null ? String(max) : ''"
                class="h-8"
                @keydown="blockSign"
                @update:model-value="emit('update:to', parse($event))"
            />
            </div>
        </div>
    </div>
</template>
