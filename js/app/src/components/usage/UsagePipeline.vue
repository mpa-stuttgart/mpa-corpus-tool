<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { Info } from "@lucide/vue";
import { TooltipHint } from "@/components/ui/tooltip";
import { dayShares, stepTotals, type PipelineUsage } from "./usage";
import { useUsageFormat } from "./useUsageFormat";

/**
 * How long the pipeline ran, in real time: the union of its slices, so
 * twelve slices side by side count as the minute they took, not as twelve.
 * Beside it the slice time — the slices' durations added up, the parallel
 * effort — per step kind, with the items, and the wall and CPU time the
 * steps measured per item where they measure it ("CPU for n of m items").
 * Durations are what this page is about: it is one of the surfaces the rule
 * "The interface shows no durations" excepts.
 */
const props = defineProps<{ pipeline: PipelineUsage }>();

const { t } = useI18n();
const f = useUsageFormat();

const total = computed(() => stepTotals(props.pipeline.steps));
const shares = computed(() => dayShares(props.pipeline.days));
const ran = computed(() => props.pipeline.wall_ms > 0 || props.pipeline.steps.length > 0);
</script>

<template>
    <section class="grid gap-2" data-usage-pipeline>
        <h3 class="text-xs font-medium text-muted-foreground">{{ t("usage.pipeline.title") }}</h3>
        <p v-if="!ran" class="text-xs text-muted-foreground">{{ t("usage.pipeline.none") }}</p>
        <template v-else>
            <div class="grid grid-cols-2 gap-2 sm:grid-cols-4">
                <div class="rounded-[10px] border px-3 py-2" data-usage-wall>
                    <div class="flex items-center gap-1 text-xs text-muted-foreground">
                        {{ t("usage.pipeline.wall") }}
                        <TooltipHint :text="t('usage.pipeline.wallHint')">
                            <Info class="size-3" role="img" :aria-label="t('usage.pipeline.wallHint')" />
                        </TooltipHint>
                    </div>
                    <div class="text-lg font-medium tabular-nums">{{ f.duration(pipeline.wall_ms) }}</div>
                </div>
                <div class="rounded-[10px] border px-3 py-2">
                    <div class="flex items-center gap-1 text-xs text-muted-foreground">
                        {{ t("usage.pipeline.sliceTime") }}
                        <TooltipHint :text="t('usage.pipeline.sliceHint')">
                            <Info class="size-3" role="img" :aria-label="t('usage.pipeline.sliceHint')" />
                        </TooltipHint>
                    </div>
                    <div class="text-lg font-medium tabular-nums">{{ f.duration(total.slice_ms) }}</div>
                </div>
                <div class="rounded-[10px] border px-3 py-2">
                    <div class="text-xs text-muted-foreground">{{ t("usage.pipeline.items") }}</div>
                    <div class="text-lg font-medium tabular-nums">{{ f.count(total.items) }}</div>
                </div>
                <div class="rounded-[10px] border px-3 py-2" data-usage-cpu>
                    <div class="text-xs text-muted-foreground">{{ t("usage.pipeline.cpu") }}</div>
                    <div class="text-lg font-medium tabular-nums">{{ f.duration(total.cpu_ms) }}</div>
                    <div class="text-xs text-muted-foreground">
                        {{ t("usage.pipeline.coverage", { n: f.count(total.cpu_items), m: f.count(total.items) }) }}
                    </div>
                </div>
            </div>

            <div v-if="pipeline.pipelines.length > 1" class="grid gap-1 text-xs">
                <div class="text-muted-foreground">{{ t("usage.pipeline.pipelines") }}</div>
                <div v-for="p in pipeline.pipelines" :key="p.pipeline_id" class="flex justify-between gap-2">
                    <span>{{ p.name || `#${p.pipeline_id}` }}</span>
                    <span class="tabular-nums">{{ f.duration(p.wall_ms) }}</span>
                </div>
            </div>

            <div class="grid gap-1 text-xs" data-usage-days>
                <div class="text-muted-foreground">{{ t("usage.pipeline.days") }}</div>
                <div v-for="(d, i) in pipeline.days" :key="d.day" class="grid grid-cols-[6rem_1fr_6rem] items-center gap-2">
                    <span class="tabular-nums text-muted-foreground">{{ d.day }}</span>
                    <span class="h-1.5 rounded-full bg-muted">
                        <span class="block h-full rounded-full bg-primary" :style="{ width: `${shares[i] * 100}%` }" />
                    </span>
                    <span class="text-right tabular-nums">{{ f.duration(d.wall_ms) }}</span>
                </div>
            </div>

            <table class="w-full text-xs" data-usage-steps>
                <thead class="text-left">
                    <tr class="border-b text-muted-foreground">
                        <th class="py-1.5 pr-2 font-medium">{{ t("usage.pipeline.step") }}</th>
                        <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.pipeline.items") }}</th>
                        <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.pipeline.slices") }}</th>
                        <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.pipeline.sliceTime") }}</th>
                        <th class="px-2 py-1.5 text-right font-medium">{{ t("usage.pipeline.itemTime") }}</th>
                        <th class="py-1.5 pl-2 text-right font-medium">{{ t("usage.pipeline.cpu") }}</th>
                    </tr>
                </thead>
                <tbody>
                    <tr v-for="s in pipeline.steps" :key="`${s.kind}:${s.demand}`" class="border-b last:border-b-0">
                        <td class="py-1 pr-2 break-words">
                            {{ s.kind }}
                            <span v-if="s.demand" class="text-muted-foreground">· {{ t("usage.pipeline.demand") }}</span>
                        </td>
                        <td class="px-2 py-1 text-right tabular-nums">{{ f.count(s.items) }}</td>
                        <td class="px-2 py-1 text-right tabular-nums">{{ f.count(s.slices) }}</td>
                        <td class="px-2 py-1 text-right tabular-nums">{{ f.duration(s.slice_ms) }}</td>
                        <td class="px-2 py-1 text-right tabular-nums">
                            {{ f.duration(s.item_ms) }}
                            <span class="block text-muted-foreground">{{ t("usage.pipeline.measured", { n: f.count(s.ms_items), m: f.count(s.items) }) }}</span>
                        </td>
                        <td class="py-1 pl-2 text-right tabular-nums">
                            {{ s.cpu_items ? f.duration(s.cpu_ms) : "–" }}
                            <span class="block text-muted-foreground">{{ t("usage.pipeline.measured", { n: f.count(s.cpu_items), m: f.count(s.items) }) }}</span>
                        </td>
                    </tr>
                </tbody>
            </table>
        </template>
    </section>
</template>
