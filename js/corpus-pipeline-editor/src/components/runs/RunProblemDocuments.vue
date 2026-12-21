<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronDown, ChevronRight, ExternalLink, RefreshCw, RotateCcw } from "@lucide/vue";
import { Button, TooltipButton } from "../../ui/button";
import { TooltipHint } from "../../ui/tooltip";
import { useEditorHost } from "../../host";
import { useRunsStore } from "../../stores/runs";
import { useNodeLabel } from "../../lib/useNodeLabel";
import { openFileHref, type ProblemDocument, type ProblemDocuments } from "../../lib/runs";

/**
 * One run's trouble, seen from the corpus.
 *
 * The graph answers "what is failing in this step". This answers the question a
 * person actually starts from: which REPORTS are giving trouble — across every
 * step of this run. A report that fails in three steps is one line here and
 * three separate findings over there.
 *
 * It opens inside the run row it belongs to (RunList), because the answer is
 * that run's: the failures counted are the ones under its own step keys.
 *
 * Fetched on demand and on the refresh button, not with the five-second poll:
 * it joins three kinds of item to their documents, and nobody needs that twelve
 * times a minute.
 *
 * Each step with trouble heads the list with what it finished beside what it
 * gave up on, and each report says when it last failed. A bare list of 33
 * failures read on 8040 as "all the splitting is failing", under steps that
 * had finished twelve thousand items, the last failure hours before.
 */
const props = defineProps<{
    pipelineId: number;
    /** The RUN this card belongs to — its step keys are the ones every fetch
     *  below has to read. Null while the pipeline has never been started and
     *  the draft is drawn. */
    runId?: number | null;
    version: number;
}>();

const emit = defineEmits<{
    /** Show this step on the canvas, with its panel — where its errors are
     *  listed one by one and can be opened and retried. */
    (e: "step", nodeId: string): void;
}>();

const { t, locale } = useI18n();
const { stepTitle } = useNodeLabel();
const host = useEditorHost();
const { user } = host;
const store = useRunsStore();

const data = ref<ProblemDocuments | null>(null);
const loading = ref(false);
const busy = ref<number | null>(null);
const open = ref(new Set<number>());

async function load(): Promise<void> {
    loading.value = true;
    try {
        data.value = (await store.loadProblems(props.pipelineId, props.runId)) ?? null;
    } finally {
        loading.value = false;
    }
}

// The version counter ticks when the caller wants a fresh look (pipeline
// switched, a retry ran) — the list is otherwise left alone. The run is in the
// key because these are ITS step keys: one card per run row, and two rows of
// the same pipeline are two different answers.
watch(() => [props.pipelineId, props.runId ?? "", props.version].join("|"),
      () => void load(), { immediate: true });

function toggle(docId: number): void {
    const next = new Set(open.value);
    if (!next.delete(docId)) next.add(docId);
    open.value = next;
}

function fmtDate(iso: string): string {
    const d = new Date(iso);
    return Number.isNaN(d.getTime())
        ? iso
        : d.toLocaleString(locale.value, { dateStyle: "short", timeStyle: "short" });
}

function stepLabel(step: { label: string | null; node_id: string }): string {
    return stepTitle(step);
}

/** Put every failed item of this report back into the queue — one call per
 *  step it is stuck in, with the ids the overview already carries. */
async function retryDocument(doc: ProblemDocument): Promise<void> {
    busy.value = doc.doc_id;
    try {
        for (const step of doc.steps) {
            if (!step.target_ids.length) continue;
            await store.retry(props.pipelineId, step.node_id,
                              { target_ids: step.target_ids }, props.runId);
        }
        await load();
    } finally {
        busy.value = null;
    }
}

const documents = computed(() => data.value?.documents ?? []);
const steps = computed(() => data.value?.steps ?? []);
</script>

<template>
    <!-- An outlined card like the editor's palette blocks: the panel beside
         the canvas is a column of them, and a full-bleed band here would be the
         one thing on it that is not. -->
    <section class="overflow-hidden rounded-[10px] border">
        <header class="flex shrink-0 items-center gap-2 border-b px-3 py-2">
            <h3 class="text-xs font-medium">{{ t("runs.problems.title") }}</h3>
            <span v-if="data" class="text-xs text-muted-foreground">
                {{ t("runs.problems.count", { n: data.total }) }}
            </span>
            <TooltipButton
                size="icon-sm"
                variant="ghost"
                class="ml-auto"
                :tooltip="t('runs.refresh')"
                :disabled="loading"
                @click="load"
            >
                <RefreshCw />
            </TooltipButton>
        </header>

        <p v-if="loading && !data" class="px-3 py-2 text-xs text-muted-foreground">
            {{ t("runs.problems.loading") }}
        </p>
        <p v-else-if="!documents.length" class="px-3 py-2 text-xs text-muted-foreground">
            {{ t("runs.problems.empty") }}
        </p>

        <ul v-if="documents.length && steps.length" class="grid gap-0.5 border-b px-3 py-2 text-xs">
            <li
                v-for="step in steps"
                :key="step.node_id"
                class="flex items-baseline gap-2"
                data-problem-step
            >
                <TooltipHint :text="t('runs.problems.showStep')">
                    <button
                        type="button"
                        class="min-w-0 truncate text-left hover:text-accent-blue
                               focus-visible:ring-2 focus-visible:ring-accent-blue focus-visible:outline-none"
                        data-problem-step-open
                        @click="emit('step', step.node_id)"
                    >{{ stepLabel(step) }}</button>
                </TooltipHint>
                <span class="ml-auto shrink-0 tabular-nums text-muted-foreground">
                    <span v-if="step.errors" class="text-destructive">
                        {{ t("runs.problems.errors", { n: step.errors }) }}
                    </span>
                    <span v-if="step.errors && step.retrying"> &#183; </span>
                    <span v-if="step.retrying">
                        {{ t("runs.node.retrying", { n: step.retrying }) }}
                    </span>
                    &#183;
                    {{ step.done === null
                        ? t("runs.problems.stepCounting")
                        : t("runs.problems.stepDone", { n: step.done.toLocaleString(locale) }) }}
                </span>
            </li>
        </ul>

        <ul v-if="documents.length" class="divide-y">
            <li v-for="doc in documents" :key="doc.doc_id" class="px-3 py-1.5 text-xs">
                <div class="flex items-center gap-1.5">
                    <button
                        class="flex min-w-0 flex-1 items-center gap-1.5 text-left hover:text-primary"
                        :aria-expanded="open.has(doc.doc_id)"
                        @click="toggle(doc.doc_id)"
                    >
                        <component
                            :is="open.has(doc.doc_id) ? ChevronDown : ChevronRight"
                            class="size-3 shrink-0 text-muted-foreground"
                        />
                        <TooltipHint :text="doc.filename" align="start">
                            <span class="min-w-0 truncate">{{ doc.filename }}</span>
                        </TooltipHint>
                    </button>
                    <span v-if="doc.errors" class="shrink-0 tabular-nums text-destructive">
                        {{ t("runs.problems.errors", { n: doc.errors }) }}
                    </span>
                    <span v-if="doc.retrying" class="shrink-0 tabular-nums text-muted-foreground">
                        {{ t("runs.node.retrying", { n: doc.retrying }) }}
                    </span>
                    <span class="shrink-0 tabular-nums text-muted-foreground" data-problem-last>
                        {{ fmtDate(doc.last_at) }}
                    </span>
                    <TooltipHint :text="t('runs.problems.open')">
                        <a
                            :href="openFileHref(host, doc.doc_id, doc.project_id) ?? undefined"
                            target="_blank"
                            rel="noopener"
                            class="shrink-0 rounded-[6px] p-1 text-muted-foreground hover:text-accent-blue"
                            :aria-label="t('runs.problems.open')"
                        >
                            <ExternalLink class="size-3.5" />
                        </a>
                    </TooltipHint>
                </div>

                <div v-if="open.has(doc.doc_id)" class="mt-1 pl-4.5">
                    <ul class="grid gap-0.5">
                        <li
                            v-for="step in doc.steps"
                            :key="step.node_id"
                            class="flex items-baseline gap-2 text-muted-foreground"
                        >
                            <TooltipHint :text="t('runs.problems.showStep')">
                                <button
                                    type="button"
                                    class="min-w-0 truncate text-left hover:text-accent-blue
                                           focus-visible:ring-2 focus-visible:ring-accent-blue focus-visible:outline-none"
                                    @click="emit('step', step.node_id)"
                                >{{ stepLabel(step) }}</button>
                            </TooltipHint>
                            <span class="ml-auto shrink-0 tabular-nums">
                                <span v-if="step.errors" class="text-destructive">
                                    {{ t("runs.problems.errors", { n: step.errors }) }}
                                </span>
                                <span v-if="step.errors && step.retrying"> &#183; </span>
                                <span v-if="step.retrying">
                                    {{ t("runs.node.retrying", { n: step.retrying }) }}
                                </span>
                            </span>
                        </li>
                    </ul>
                    <p class="mt-1 flex items-center gap-2 text-muted-foreground">
                        <span>{{ t("runs.problems.last", { date: fmtDate(doc.last_at) }) }}</span>
                        <Button
                            v-if="user?.isAdmin"
                            size="sm"
                            variant="outline"
                            class="ml-auto h-6"
                            :disabled="busy === doc.doc_id"
                            @click="retryDocument(doc)"
                        >
                            <RotateCcw class="size-3" />
                            {{ t("runs.problems.retryDoc") }}
                        </Button>
                    </p>
                </div>
            </li>
        </ul>
    </section>
</template>
