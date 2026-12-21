<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { TooltipHint } from "@/components/ui/tooltip";
import { useUsageFormat } from "./useUsageFormat";

/**
 * "≈" beside a token count that includes estimates, with how many: a model a
 * plugin's own service reached (PaddleOCR-VL behind the layout parser) reports
 * no tokens, so they are estimated from the image size and the answer.
 */
defineProps<{ n: number }>();

const { t } = useI18n();
const f = useUsageFormat();
</script>

<template>
    <TooltipHint v-if="n > 0" :text="t('usage.models.estimatedCell', { n: f.count(n) })">
        <span
            class="ml-1 text-muted-foreground"
            role="img"
            :aria-label="t('usage.models.estimatedCell', { n: f.count(n) })"
            data-usage-estimated
        >≈</span>
    </TooltipHint>
</template>
