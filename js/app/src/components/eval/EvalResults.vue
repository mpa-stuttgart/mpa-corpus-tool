<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Download } from "@lucide/vue";
import { ScrollArea } from "@/components/ui/scroll-area";
import { TooltipButton } from "@/components/ui/button";
import { useEvalLabStore, type EvalResults } from "@/stores/evalLab";
import { apiUrl } from "@/lib/apiBase";

/**
 * The leaderboard of a run: per configuration the human votes, the judge's
 * grades and rankings, pace and errors — raw numbers side by side. No
 * composite score on purpose: which column matters (correctness against the
 * expected answers, the human picks, the speed) is the engineer's call, and
 * a weighted blend would only hide that call inside a constant.
 */
const props = defineProps<{ runId: number; refreshKey?: number }>();

const { t } = useI18n();
const store = useEvalLabStore();

const results = ref<EvalResults | null>(null);
const error = ref<string | null>(null);

async function load() {
    try {
        results.value = await store.loadResults(props.runId);
        error.value = null;
    } catch (e) {
        error.value = (e as Error).message;
    }
}
onMounted(load);
watch(() => [props.runId, props.refreshKey], () => void load());

const exportHref = computed(() => apiUrl(`/api/eval/runs/${props.runId}/export.csv`));

function fmt(value: number | null | undefined, digits = 1): string {
    return value === null || value === undefined ? "—" : value.toFixed(digits);
}
</script>

<template>
    <div class="flex h-full min-h-0 flex-col">
        <div class="flex items-center gap-3 border-b px-4 py-2 text-xs text-muted-foreground">
            <span v-if="results">
                {{ t("evalLab.results.reviewed", {
                    n: results.reviewed_questions, total: results.questions }) }}
                <template v-if="results.agreement.n">
                    · {{ t("evalLab.results.agreement", {
                        matched: results.agreement.matched, n: results.agreement.n }) }}
                </template>
            </span>
            <span class="flex-1" />
            <TooltipButton
                as="a"
                :href="exportHref"
                variant="ghost"
                size="icon-sm"
                :tooltip="t('evalLab.results.export')"
            >
                <Download class="size-4" />
            </TooltipButton>
        </div>

        <p v-if="error" class="px-4 py-3 text-xs text-destructive">{{ error }}</p>

        <ScrollArea v-else class="min-h-0 flex-1">
            <table v-if="results" class="w-full text-xs">
                <thead class="sticky top-0 bg-background/95 text-left">
                    <tr class="border-b text-muted-foreground">
                        <th class="px-4 py-2 font-medium">{{ t("evalLab.results.configuration") }}</th>
                        <th class="px-2 py-2 text-right font-medium">{{ t("evalLab.results.humanPicks") }}</th>
                        <th class="px-2 py-2 text-right font-medium">{{ t("evalLab.results.gtScore") }}</th>
                        <th class="px-2 py-2 text-right font-medium">{{ t("evalLab.results.gtVerdicts") }}</th>
                        <th class="px-2 py-2 text-right font-medium">{{ t("evalLab.results.rank") }}</th>
                        <th class="px-2 py-2 text-right font-medium">{{ t("evalLab.results.firsts") }}</th>
                        <th class="px-2 py-2 text-right font-medium">{{ t("evalLab.results.answers") }}</th>
                        <th class="px-2 py-2 text-right font-medium">{{ t("evalLab.results.errors") }}</th>
                        <th class="px-4 py-2 text-right font-medium">{{ t("evalLab.results.avgDuration") }}</th>
                    </tr>
                </thead>
                <tbody>
                    <tr
                        v-for="cfg in results.configs"
                        :key="cfg.run_config_id"
                        class="border-b last:border-b-0 hover:bg-accent/50"
                    >
                        <td class="px-4 py-2">
                            <div class="flex items-center gap-1.5 font-medium text-foreground">
                                <span class="min-w-0 truncate">{{ cfg.label }}</span>
                            </div>
                            <div class="text-muted-foreground">
                                {{ cfg.model }}<template v-if="cfg.config_name"> · {{ cfg.config_name }}</template>
                            </div>
                        </td>
                        <td class="px-2 py-2 text-right tabular-nums">{{ cfg.human_picks }}</td>
                        <td class="px-2 py-2 text-right tabular-nums">
                            {{ cfg.gt.n ? fmt(cfg.gt.avg_score) : "—" }}
                        </td>
                        <td class="px-2 py-2 text-right tabular-nums">
                            <template v-if="cfg.gt.n">
                                <span class="text-foreground">{{ cfg.gt.richtig }}</span>
                                / {{ cfg.gt.teilweise }}
                                / <span :class="cfg.gt.falsch ? 'text-destructive' : ''">{{ cfg.gt.falsch }}</span>
                            </template>
                            <template v-else>—</template>
                        </td>
                        <td class="px-2 py-2 text-right tabular-nums">
                            {{ cfg.rank.n ? fmt(cfg.rank.avg_rank, 2) : "—" }}
                        </td>
                        <td class="px-2 py-2 text-right tabular-nums">{{ cfg.rank.n ? cfg.rank.firsts : "—" }}</td>
                        <td class="px-2 py-2 text-right tabular-nums">{{ cfg.done }}</td>
                        <td class="px-2 py-2 text-right tabular-nums" :class="cfg.errors ? 'text-destructive' : ''">
                            {{ cfg.errors }}
                        </td>
                        <td class="px-4 py-2 text-right tabular-nums">
                            {{ cfg.avg_duration_s ? `${Math.round(cfg.avg_duration_s)} s` : "—" }}
                        </td>
                    </tr>
                </tbody>
            </table>
            <p v-if="results && (results.tie_votes || results.none_votes)" class="px-4 py-2 text-xs text-muted-foreground">
                {{ t("evalLab.results.tiesNote", { tie: results.tie_votes, none: results.none_votes }) }}
            </p>
        </ScrollArea>
    </div>
</template>
