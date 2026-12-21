<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import {
    ChevronDown,
    ChevronRight,
    Gavel,
    Pause,
    Play,
    Square,
    Trash2,
} from "@lucide/vue";
import EvalResults from "./EvalResults.vue";
import EvalReview from "./EvalReview.vue";
import { Badge } from "@/components/ui/badge";
import { TooltipButton } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { etaParts, pct } from "@/lib/eta";
import { useEvalLabStore, type EvalRun } from "@/stores/evalLab";

/**
 * One catalog run: the progress per configuration (the morning-after
 * question is "how far, how fast, how much longer"), the controls (pause,
 * cancel, re-judge, delete — admin), and the two working tabs: the
 * acceptance pass and the leaderboard. Polls every 5 s while the run or its
 * judge is still moving and the tab is visible.
 */
const props = defineProps<{ runId: number; canSteer: boolean }>();
const emit = defineEmits<{ deleted: [] }>();

const { t, locale } = useI18n();
const store = useEvalLabStore();

const run = ref<EvalRun | null>(null);
const error = ref<string | null>(null);
const tab = ref<"review" | "results">("review");
const showConfigs = ref(true);
// Bumped on every poll that changed counts — children reload off it.
const refreshKey = ref(0);

const active = computed(() =>
    run.value !== null
    && (run.value.status === "running"
        || ["pending", "running"].includes(run.value.judge_state)));

async function load() {
    try {
        const fresh = await store.loadRun(props.runId);
        const moved = JSON.stringify(fresh.items) !== JSON.stringify(run.value?.items)
            || fresh.status !== run.value?.status
            || fresh.judge_state !== run.value?.judge_state;
        run.value = fresh;
        if (moved) refreshKey.value++;
        error.value = null;
    } catch (e) {
        error.value = (e as Error).message;
    }
}

let timer: ReturnType<typeof setInterval> | null = null;
function schedule() {
    if (timer) clearInterval(timer);
    timer = setInterval(() => {
        if (document.visibilityState === "visible" && active.value) void load();
    }, 5000);
}
onMounted(() => {
    void load();
    schedule();
    document.addEventListener("visibilitychange", onVisible);
});
onBeforeUnmount(() => {
    if (timer) clearInterval(timer);
    document.removeEventListener("visibilitychange", onVisible);
});
function onVisible() {
    if (document.visibilityState === "visible" && active.value) void load();
}
watch(() => props.runId, () => {
    run.value = null;
    void load();
});

async function control(action: "pause" | "resume" | "cancel") {
    try {
        run.value = await store.controlRun(props.runId, action);
        error.value = null;
    } catch (e) {
        error.value = (e as Error).message;
    }
}

async function rejudge() {
    if (!run.value?.judge_model) return;
    try {
        run.value = await store.judgeRun(props.runId);
        error.value = null;
    } catch (e) {
        error.value = (e as Error).message;
    }
}

async function remove() {
    try {
        await store.deleteRun(props.runId);
        emit("deleted");
    } catch (e) {
        error.value = (e as Error).message;
    }
}

const statusVariant = computed(() => {
    switch (run.value?.status) {
        case "running": return "default";
        case "paused": return "secondary";
        case "done": return "outline";
        default: return "destructive";
    }
});

const eta = computed(() => etaParts(run.value?.remaining_s, locale.value));

function cfgPct(cfg: { counts: { done: number; error: number } }, total: number): number {
    return pct(cfg.counts.done + cfg.counts.error, total);
}

const perConfigTotal = computed(() => {
    const r = run.value;
    if (!r || !r.configs.length) return 0;
    return Math.round(r.items.total / r.configs.length);
});

const judgeGuidance = computed(() =>
    run.value?.options?.judge?.guidance ?? null);
</script>

<template>
    <div class="flex h-full min-h-0 flex-col">
        <p v-if="error" class="border-b px-4 py-2 text-xs text-destructive">{{ error }}</p>

        <template v-if="run">
            <!-- Run header: status, pace, controls -->
            <div class="flex flex-wrap items-center gap-2 border-b px-4 py-2">
                <Badge :variant="statusVariant">{{ t(`evalLab.status.${run.status}`) }}</Badge>
                <span class="text-xs text-muted-foreground">
                    {{ t("evalLab.run.progressLine", {
                        done: run.items.done + run.items.error, total: run.items.total }) }}
                    <template v-if="run.items.error">
                        · <span class="text-destructive">{{ t("evalLab.run.errors", { n: run.items.error }) }}</span>
                    </template>
                    <template v-if="run.status === 'running' && eta">
                        · {{ t("evalLab.run.remaining") }} ~{{ eta.value }} {{ t(`evalLab.eta.${eta.unit}`) }}
                    </template>
                </span>
                <span class="text-xs text-muted-foreground">
                    · {{ t("evalLab.run.judge") }}: {{ t(`evalLab.judgeState.${run.judge_state}`) }}
                    <template v-if="run.judge_model"> ({{ run.judge_model }})</template>
                </span>
                <span class="flex-1" />
                <template v-if="canSteer">
                    <TooltipButton
                        v-if="run.status === 'running'"
                        variant="ghost" size="icon-sm"
                        :tooltip="t('evalLab.run.pause')"
                        @click="control('pause')"
                    >
                        <Pause class="size-4" />
                    </TooltipButton>
                    <TooltipButton
                        v-if="run.status === 'paused'"
                        variant="ghost" size="icon-sm"
                        :tooltip="t('evalLab.run.resume')"
                        @click="control('resume')"
                    >
                        <Play class="size-4" />
                    </TooltipButton>
                    <TooltipButton
                        v-if="run.status === 'running' || run.status === 'paused'"
                        variant="ghost" size="icon-sm"
                        :tooltip="t('evalLab.run.cancel')"
                        @click="control('cancel')"
                    >
                        <Square class="size-4" />
                    </TooltipButton>
                    <TooltipButton
                        v-if="run.judge_model && run.status !== 'running' && run.status !== 'paused'"
                        variant="ghost" size="icon-sm"
                        :disabled="run.judge_state === 'running' || run.judge_state === 'pending'"
                        :tooltip="t('evalLab.run.rejudge')"
                        @click="rejudge"
                    >
                        <Gavel class="size-4" />
                    </TooltipButton>
                    <TooltipButton
                        v-if="run.status !== 'running' && run.status !== 'paused'"
                        variant="ghost" size="icon-sm"
                        :tooltip="t('evalLab.run.delete')"
                        @click="remove"
                    >
                        <Trash2 class="size-4" />
                    </TooltipButton>
                </template>
            </div>

            <p v-if="run.judge_state === 'error' && run.judge_error" class="border-b px-4 py-2 text-xs text-destructive">
                {{ t("evalLab.run.judgeFailed") }}: {{ run.judge_error }}
            </p>

            <p
                v-if="judgeGuidance"
                class="border-b px-4 py-2 text-xs text-muted-foreground"
            >
                {{ t("evalLab.run.judgeGuidance") }}: {{ judgeGuidance }}
            </p>

            <!-- Per-configuration progress -->
            <div class="border-b px-4 py-2">
                <button
                    type="button"
                    class="inline-flex items-center gap-1 text-xs font-medium text-muted-foreground hover:text-foreground"
                    @click="showConfigs = !showConfigs"
                >
                    <component :is="showConfigs ? ChevronDown : ChevronRight" class="size-3.5" />
                    {{ t("evalLab.run.configurations", { n: run.configs.length }) }}
                </button>
                <ul v-if="showConfigs" class="mt-1.5 space-y-1.5">
                    <li v-for="cfg in run.configs" :key="cfg.id" class="flex items-center gap-3 text-xs">
                        <span class="flex w-64 min-w-0 items-center gap-1.5">
                            <span class="min-w-0 truncate">{{ cfg.label }}</span>
                        </span>
                        <div class="h-1.5 min-w-24 flex-1 overflow-hidden rounded-full bg-muted">
                            <div
                                class="h-full rounded-full bg-primary transition-[width]"
                                :style="{ width: `${cfgPct(cfg, perConfigTotal)}%` }"
                            />
                        </div>
                        <span class="w-20 text-right tabular-nums text-muted-foreground">
                            {{ cfg.counts.done }}/{{ perConfigTotal }}
                        </span>
                        <span
                            class="w-14 text-right tabular-nums"
                            :class="cfg.counts.error ? 'text-destructive' : 'text-muted-foreground'"
                        >
                            {{ cfg.counts.error ? t("evalLab.run.errShort", { n: cfg.counts.error }) : "" }}
                        </span>
                        <span class="w-16 text-right tabular-nums text-muted-foreground">
                            {{ cfg.avg_duration_s ? `Ø ${Math.round(cfg.avg_duration_s)} s` : "" }}
                        </span>
                    </li>
                </ul>
            </div>

            <!-- Working tabs -->
            <div class="flex items-center border-b px-4 py-1.5">
                <Tabs v-model="tab">
                    <TabsList class="inline-flex h-8 items-center gap-1 rounded-full bg-muted p-0.5">
                        <TabsTrigger value="review" class="rounded-full px-3 py-1.5 text-xs">
                            {{ t("evalLab.tabs.review") }}
                        </TabsTrigger>
                        <TabsTrigger value="results" class="rounded-full px-3 py-1.5 text-xs">
                            {{ t("evalLab.tabs.results") }}
                        </TabsTrigger>
                    </TabsList>
                </Tabs>
            </div>

            <div class="min-h-0 flex-1">
                <EvalReview v-if="tab === 'review'" :run-id="runId" :refresh-key="refreshKey" />
                <EvalResults v-else :run-id="runId" :refresh-key="refreshKey" />
            </div>
        </template>
    </div>
</template>
