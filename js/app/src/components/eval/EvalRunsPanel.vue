<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { Workflow } from "@lucide/vue";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { etaParts, pct } from "@/lib/eta";
import type { EvalRun } from "@/stores/evalLab";

/**
 * The run history as list rows: name, status, progress bar, errors, judge
 * state. A click opens the run (review + leaderboard). The remaining-time
 * guess comes from the run's own measured pace — a guess labelled by its
 * unit, not a promise. New runs are laid out in the planner (`plan` event).
 */
const props = defineProps<{ runs: EvalRun[] }>();
const emit = defineEmits<{ open: [run: EvalRun]; plan: [] }>();

const { t, locale } = useI18n();

const rows = computed(() => props.runs.map((run) => {
    const finished = run.items.done + run.items.error;
    return {
        run,
        finished,
        pct: pct(finished, run.items.total),
        eta: run.status === "running" ? etaParts(run.remaining_s, locale.value) : null,
    };
}));

function statusVariant(run: EvalRun) {
    switch (run.status) {
        case "running": return "default" as const;
        case "paused": return "secondary" as const;
        case "done": return "outline" as const;
        default: return "destructive" as const;
    }
}
</script>

<template>
    <section>
        <div class="flex items-center gap-2 border-b px-4 py-2.5">
            <h2 class="text-sm font-semibold">{{ t("evalLab.runs.title") }}</h2>
            <span class="flex-1" />
            <Button size="sm" @click="emit('plan')">
                <Workflow class="size-4" />
                {{ t("evalLab.plan.new") }}
            </Button>
        </div>

        <p v-if="!rows.length" class="px-4 py-6 text-center text-sm text-muted-foreground">
            {{ t("evalLab.runs.empty") }}
        </p>

        <button
            v-for="{ run, finished, pct: fill, eta } in rows"
            :key="run.id"
            type="button"
            class="flex w-full items-center gap-3 border-b px-4 py-2.5 text-left last:border-b-0 hover:bg-accent/50"
            @click="emit('open', run)"
        >
            <div class="min-w-0 flex-1">
                <div class="flex items-center gap-2">
                    <span class="truncate text-sm font-medium">{{ run.name }}</span>
                    <Badge :variant="statusVariant(run)" class="shrink-0">
                        {{ t(`evalLab.status.${run.status}`) }}
                    </Badge>
                </div>
                <div class="mt-0.5 text-xs text-muted-foreground">
                    {{ run.catalog_name }} · {{ t("evalLab.runs.line", {
                        configs: run.configs.length, done: finished, total: run.items.total }) }}
                    <template v-if="run.items.error">
                        · <span class="text-destructive">{{ t("evalLab.run.errors", { n: run.items.error }) }}</span>
                    </template>
                    <template v-if="eta">
                        · ~{{ eta.value }} {{ t(`evalLab.eta.${eta.unit}`) }}
                    </template>
                    <template v-if="run.judge_state !== 'off'">
                        · {{ t("evalLab.run.judge") }}: {{ t(`evalLab.judgeState.${run.judge_state}`) }}
                    </template>
                </div>
                <div class="mt-1.5 h-1.5 overflow-hidden rounded-full bg-muted">
                    <div
                        class="h-full rounded-full transition-[width]"
                        :class="run.status === 'error' ? 'bg-destructive' : 'bg-primary'"
                        :style="{ width: `${fill}%` }"
                    />
                </div>
            </div>
        </button>
    </section>
</template>
