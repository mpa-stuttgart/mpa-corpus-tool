<script setup lang="ts">
import { computed } from "vue";
import { useIntervalFn, useNow } from "@vueuse/core";
import { useSettingsStore } from "@/stores/settings";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * A live-updating relative timestamp ("3 min ago"), localized to the UI language.
 * Uses vueuse's `useNow` for a reactive clock (so the label refreshes on its own)
 * and `Intl.RelativeTimeFormat` for the wording — bilingual (de / en-US) with no
 * extra dependency. The absolute time is on the `title` for hover.
 */
const props = defineProps<{ date: string }>();
const settings = useSettingsStore();

// A shared reactive "now", refreshed every 30 s — enough for minute/hour labels.
const now = useNow({ scheduler: (tick) => useIntervalFn(tick, 30_000) });

const DIVISIONS: { amount: number; unit: Intl.RelativeTimeFormatUnit }[] = [
    { amount: 60, unit: "second" },
    { amount: 60, unit: "minute" },
    { amount: 24, unit: "hour" },
    { amount: 7, unit: "day" },
    { amount: 4.34524, unit: "week" },
    { amount: 12, unit: "month" },
    { amount: Number.POSITIVE_INFINITY, unit: "year" },
];

const label = computed(() => {
    const then = new Date(props.date).getTime();
    if (Number.isNaN(then)) return props.date;
    const rtf = new Intl.RelativeTimeFormat(settings.language, { numeric: "auto" });
    let delta = (then - now.value.getTime()) / 1000; // seconds, negative = past
    for (const div of DIVISIONS) {
        if (Math.abs(delta) < div.amount) return rtf.format(Math.round(delta), div.unit);
        delta /= div.amount;
    }
    return props.date;
});

const absolute = computed(() => {
    const d = new Date(props.date);
    return Number.isNaN(d.getTime()) ? props.date : d.toLocaleString(settings.language);
});
</script>

<template>
    <TooltipHint :text="absolute">
        <time :datetime="date">{{ label }}</time>
    </TooltipHint>
</template>
