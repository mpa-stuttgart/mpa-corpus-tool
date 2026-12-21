<script setup lang="ts">
import { useRouter } from "vue-router";
import { SplitSquareHorizontal } from "@lucide/vue";
import HistoryDialog, { type HistoryEntry } from "./HistoryDialog.vue";
import { useComparisonHistoryStore, type ComparisonSummary } from "@/stores/comparisonHistory";

/**
 * History of the direct comparison — the counterpart of
 * {@link ChatHistoryDialog} for the `/compare` view: the user's past
 * comparisons, searchable by title and by what the columns answered, reopened
 * with a click. Opened from the comparison's own header, not the sidebar rail:
 * this list belongs to the tool it came from.
 */
const open = defineModel<boolean>("open", { default: false });

const router = useRouter();
const history = useComparisonHistoryStore();

async function openComparison(id: string) {
    // Address the comparison; the view loads it (and falls back to an empty
    // comparison if it turns out to be gone).
    await router.push({ name: "compare-run", params: { id } });
    open.value = false;
}

/** A row's title says what the comparison answered, where it is known. */
function previewOf(entry: HistoryEntry): string {
    return (entry as ComparisonSummary).preview || entry.title;
}
</script>

<template>
    <HistoryDialog
        v-model:open="open"
        v-model:query="history.query"
        :icon="SplitSquareHorizontal"
        catalog="comparisonHistory"
        :entries="history.comparisons"
        :loading="history.loading"
        :refresh="() => history.refresh()"
        :remove="(id) => history.deleteComparison(id)"
        :title-hint="previewOf"
        @select="openComparison"
    />
</template>
