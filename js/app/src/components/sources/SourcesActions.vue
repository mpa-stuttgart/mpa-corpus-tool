<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { FilterX } from "@lucide/vue";
import { TooltipButton } from "@/components/ui/button";
import { useSourcesStore } from "@/stores/sources";
import { useSearchStore } from "@/stores/search";

const { t } = useI18n();
const sources = useSourcesStore();
const search = useSearchStore();
</script>

<template>
    <!-- Holdings tab: reset filters (only when a filter is active). -->
    <TooltipButton
        v-if="sources.effectiveMode === 'all' && search.hasFilters"
        variant="ghost"
        size="icon-sm"
        :tooltip="t('filters.reset')"
        side="bottom"
        @click="search.resetFilters()"
    >
        <FilterX class="size-4" />
    </TooltipButton>
</template>
