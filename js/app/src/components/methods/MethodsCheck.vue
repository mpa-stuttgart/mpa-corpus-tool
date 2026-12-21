<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import {
    catalogReads, channelName, missingVectors, runName, vectorShare,
    type MethodChannel, type MethodRun, type MethodVerdict, type MethodsOverview, type Namer,
} from "@/lib/methods";

/**
 * Are the runs through? One group per pipeline, one row per run, and per run
 * one line per embedding step: items in scope, vectors stored, what has no
 * vector and why — no text, failed for good, still owed.
 *
 * Each group names what the catalog evaluation reads for that pipeline: its
 * head. When the head is a run, that run's verdict is the ranking's premise;
 * when the draft was edited after its last start, the head's own keys are
 * shown, because a ranking over them measures whatever stands under them.
 */
const props = defineProps<{ overview: MethodsOverview; namer: Namer }>();

const { t } = useI18n();

const groups = computed(() => props.overview.pipelines.map((pipeline) => ({
    pipeline,
    runs: props.overview.runs.filter((r) => r.pipeline_id === pipeline.id),
    reads: catalogReads(pipeline, props.overview.runs),
})));

const VERDICT_TONE: Record<MethodVerdict, string> = {
    complete: "bg-primary/10 text-primary",
    running: "bg-accent-blue/10 text-accent-blue-ink",
    incomplete: "bg-destructive/10 text-destructive",
    failures: "bg-destructive/10 text-destructive",
    empty: "bg-destructive/10 text-destructive",
    unknown: "border border-border text-muted-foreground",
};

function what(ch: MethodChannel): string {
    return channelName(ch, props.namer);
}

/** The reasons a channel's items lack a vector, as short clauses. */
function gaps(ch: MethodChannel): string[] {
    const n = props.namer.n;
    const out: string[] = [];
    if (ch.texts?.short) out.push(t("methods.check.noText", { n: n(ch.texts.short) }));
    if (ch.errors) out.push(t("methods.check.failed", { n: n(ch.errors) }));
    if (ch.pending) out.push(t("methods.check.owed", { n: n(ch.pending) }));
    return out;
}

function vectorLine(ch: MethodChannel): string {
    const n = props.namer.n;
    if (!ch.embed) return t("methods.value.noVector");
    const missing = missingVectors(ch);
    if (missing === null) {
        return ch.total !== null
            ? t("methods.check.unitsOverFiles", { n: n(ch.vectors), files: n(ch.total) })
            : n(ch.vectors);
    }
    return t("methods.value.ofScope", { n: n(ch.vectors), total: n(ch.total ?? 0) });
}

function barTone(run: MethodRun, ch: MethodChannel): string {
    const share = vectorShare(ch);
    if (share === null || share >= 100) return "bg-primary";
    return run.status === "running" ? "bg-accent-blue" : "bg-destructive";
}

function stepsLine(run: MethodRun): string | null {
    const s = run.steps;
    if (!s || (!s.pending && !s.errors)) return null;
    const n = props.namer.n;
    const parts: string[] = [];
    if (s.pending) parts.push(t("methods.check.stepsOwe", { steps: n(s.open), n: n(s.pending) }));
    if (s.errors) parts.push(t("methods.check.stepsFailed", { steps: n(s.failed), n: n(s.errors) }));
    return parts.join(" · ");
}

function sharedLine(ch: MethodChannel): string | null {
    const ids = ch.shared_with ?? [];
    if (!ids.length) return null;
    const names = ids
        .map((id) => props.overview.runs.find((r) => r.run_id === id))
        .filter((r): r is MethodRun => !!r)
        .map((r) => runName(r, t));
    return names.length ? t("methods.check.shared", { runs: names.join(", ") }) : null;
}
</script>

<template>
    <section data-methods="check">
        <div class="border-b px-4 py-2.5">
            <h2 class="text-sm font-semibold">{{ t("methods.check.title") }}</h2>
            <p class="mt-0.5 text-xs text-muted-foreground">{{ t("methods.check.lead") }}</p>
        </div>

        <div v-for="{ pipeline, runs, reads } in groups" :key="pipeline.id" class="border-b last:border-b-0">
            <!-- The group's head: the method's name and what a catalog
                 column over it reads. -->
            <div class="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 bg-panel-header px-4 py-2">
                <span class="text-sm font-medium">{{ pipeline.name }}</span>
                <span v-if="reads.state === 'run'" class="text-xs text-muted-foreground">
                    {{ t("methods.check.catalogRun", { run: runName(reads.run, t) }) }}
                </span>
                <span
                    v-else-if="reads.state === 'draft'"
                    class="text-xs text-destructive"
                    data-methods-draft
                >
                    {{ t("methods.check.catalogDraft") }}
                    <template v-for="ch in reads.channels" :key="ch.node_id">
                        · {{ what(ch) }}: {{ vectorLine(ch) }}
                    </template>
                </span>
                <span v-else class="text-xs text-muted-foreground">{{ t("methods.check.noRun") }}</span>
            </div>

            <div
                v-for="run in runs"
                :key="run.run_id"
                class="border-t px-4 py-2.5 first:border-t-0"
                :data-methods-run="run.run_id"
                :data-verdict="run.verdict"
            >
                <div class="flex flex-wrap items-center gap-2">
                    <span class="text-sm">{{ t("methods.runNumber", { number: run.number }) }}</span>
                    <span class="text-xs text-muted-foreground">{{ t(`methods.status.${run.status}`) }}</span>
                    <span
                        class="inline-flex shrink-0 items-center rounded-[6px] px-1.5 py-px text-[10px] font-medium"
                        :class="VERDICT_TONE[run.verdict]"
                    >
                        {{ t(`methods.verdict.${run.verdict}`) }}
                    </span>
                    <span
                        v-if="run.used"
                        class="inline-flex shrink-0 items-center rounded-[6px] border border-border px-1.5 py-px text-[10px] text-muted-foreground"
                    >
                        {{ t("methods.check.used") }}
                    </span>
                    <span
                        v-if="run.current"
                        class="inline-flex shrink-0 items-center rounded-[6px] border border-border px-1.5 py-px text-[10px] text-muted-foreground"
                    >
                        {{ t("methods.check.current") }}
                    </span>
                    <span class="flex-1" />
                    <RouterLink
                        :to="{ name: 'runs', params: { pipeline: String(run.pipeline_id), run: String(run.run_id) } }"
                        class="text-xs text-accent-blue-ink hover:underline"
                    >
                        {{ t("methods.check.openRun") }}
                    </RouterLink>
                </div>

                <p v-if="run.error" class="mt-1 text-xs text-destructive">
                    {{ t("methods.check.unreadable", { reason: run.error }) }}
                </p>
                <p v-else-if="!run.graph" class="mt-1 text-xs text-muted-foreground">
                    {{ t("methods.describe.noGraph") }}
                </p>

                <div v-for="ch in run.channels" :key="ch.node_id" class="mt-1.5">
                    <div class="flex flex-wrap items-baseline gap-x-2 text-xs">
                        <span class="font-medium">{{ what(ch) }}</span>
                        <span class="text-muted-foreground">
                            {{ ch.embed ? (ch.model || ch.vector_model) : "" }}<template v-if="ch.embed && ch.dim">
                                · {{ t("methods.value.dim", { n: namer.n(ch.dim) }) }}</template>
                        </span>
                        <span class="tabular-nums">{{ vectorLine(ch) }}</span>
                        <span v-if="gaps(ch).length" class="text-muted-foreground">
                            · {{ gaps(ch).join(" · ") }}
                        </span>
                    </div>
                    <div
                        v-if="vectorShare(ch) !== null"
                        class="mt-1 h-1 overflow-hidden rounded-full bg-muted"
                    >
                        <div
                            class="h-full rounded-full"
                            :class="barTone(run, ch)"
                            :style="{ width: `${vectorShare(ch)}%` }"
                        />
                    </div>
                    <p v-if="sharedLine(ch)" class="mt-0.5 text-[11px] text-muted-foreground">
                        {{ sharedLine(ch) }}
                    </p>
                </div>

                <!-- Owed work is news on a closed run, the normal state of an
                     open one. -->
                <p
                    v-if="stepsLine(run)"
                    class="mt-1.5 text-xs"
                    :class="run.status === 'running' ? 'text-muted-foreground' : 'text-destructive'"
                >
                    {{ stepsLine(run) }}
                </p>
            </div>
        </div>
    </section>
</template>
