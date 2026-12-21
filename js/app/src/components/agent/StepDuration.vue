<script setup lang="ts">
import { computed, inject } from "vue";
import { useI18n } from "vue-i18n";
import { formatElapsed, SHOW_DURATIONS } from "@/lib/turnTiming";

/**
 * How long one step took — drawn only where a surface asked for durations
 * (`SHOW_DURATIONS`, the comparison tool). Everywhere else the step rows say
 * nothing about time ("The interface shows no durations"), and this renders
 * nothing.
 */
const props = defineProps<{ seconds?: number }>();
const { locale } = useI18n();
const shown = inject(SHOW_DURATIONS, false);
const text = computed(() => (shown && props.seconds !== undefined
    ? formatElapsed(props.seconds * 1000, String(locale.value))
    : ""));
</script>

<template>
    <span
        v-if="text"
        data-step-duration
        class="shrink-0 tabular-nums text-muted-foreground"
    >{{ text }}</span>
</template>
