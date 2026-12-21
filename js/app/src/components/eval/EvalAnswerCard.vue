<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import {
    AlertTriangle, ChevronDown, ChevronRight, FileText, Wrench,
} from "@lucide/vue";
import type { EvalBlindItem, EvalReveal, EvalStep } from "@/stores/evalLab";
import { renderAnswer } from "@/lib/markdown";
import { sourceHighlight } from "@/lib/eval";
import type { ItemAddress } from "@/lib/citations";
import type { Source } from "@/stores/sources";

/**
 * One stored answer of a catalog run, in full: the same markdown the live
 * chat renders (citation buttons included), the source list, and the step
 * protocol that says HOW the answer came to be — tools, hit counts,
 * durations, subagents. Blind by default: the header names only the letter;
 * the configuration chip appears once `reveal` is handed in (after the vote).
 *
 * Citation clicks and source rows emit `open-source`; the parent opens the
 * report at the cited place as an overlay so the review stays on screen.
 */
const props = defineProps<{
    item: EvalBlindItem;
    reveal?: EvalReveal | null;
}>();
const emit = defineEmits<{
    "open-source": [payload: { file: string; item: ItemAddress | null;
                               highlight: string[] }];
}>();

const { t } = useI18n();

const html = computed(() =>
    props.item.answer ? renderAnswer(props.item.answer, props.item.sources) : "");

const showSteps = ref(false);
const showSources = ref(false);

function sourceByNo(no: number): Source | undefined {
    return props.item.sources.find((s) => s.no === no);
}

/** Delegated citation clicks from the rendered markdown (same contract as the
 *  chat column: `[data-citation]` carries the source number). */
function onAnswerClick(event: MouseEvent) {
    const target = (event.target as HTMLElement).closest("[data-citation]");
    if (!target) return;
    const no = Number(target.getAttribute("data-citation"));
    const source = sourceByNo(no);
    if (source?.file) openSource(source);
}

function openSource(source: Source) {
    emit("open-source", {
        file: source.file,
        item: source.item_type ? source : null,
        highlight: sourceHighlight(source),
    });
}

function stepLine(step: EvalStep): string {
    const parts = [step.tool];
    if (step.args) parts.push(step.args);
    return parts.join(" · ");
}
</script>

<template>
    <section class="flex min-w-0 flex-col rounded-lg border bg-card">
        <header class="flex items-center gap-2 border-b px-3 py-2">
            <span class="inline-flex size-6 shrink-0 items-center justify-center rounded-md bg-primary/10 text-xs font-semibold">
                {{ item.letter }}
            </span>
            <span class="text-sm font-medium">{{ t("evalLab.review.answer") }} {{ item.letter }}</span>
            <span
                v-if="reveal"
                class="inline-flex min-w-0 items-center gap-1 truncate rounded-full bg-accent-blue/10 px-2 py-0.5 text-xs text-accent-blue-ink"
            >
                {{ reveal.label }}
            </span>
        </header>

        <div class="min-w-0 flex-1 px-3 py-2">
            <p v-if="item.status === 'error'" class="flex items-start gap-2 text-xs text-destructive">
                <AlertTriangle class="mt-0.5 size-3.5 shrink-0" />
                <span>{{ t("evalLab.review.failed") }}<template v-if="item.error"> — {{ item.error }}</template></span>
            </p>
            <p v-else-if="item.status !== 'done'" class="text-xs text-muted-foreground">
                {{ t("evalLab.review.pending") }}
            </p>
            <!-- eslint-disable-next-line vue/no-v-html -- renderAnswer escapes raw HTML -->
            <div v-else class="agent-md text-sm" @click="onAnswerClick" v-html="html" />
        </div>

        <footer v-if="item.status === 'done'" class="border-t px-3 py-1.5 text-xs">
            <div class="flex flex-wrap items-center gap-3">
                <button
                    v-if="item.steps.length"
                    type="button"
                    class="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground"
                    @click="showSteps = !showSteps"
                >
                    <component :is="showSteps ? ChevronDown : ChevronRight" class="size-3.5" />
                    <Wrench class="size-3.5" />
                    {{ t("evalLab.review.steps", { n: item.steps.length }) }}
                </button>
                <button
                    v-if="item.sources.length"
                    type="button"
                    class="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground"
                    @click="showSources = !showSources"
                >
                    <component :is="showSources ? ChevronDown : ChevronRight" class="size-3.5" />
                    <FileText class="size-3.5" />
                    {{ t("evalLab.review.sources", { n: item.sources.length }) }}
                </button>
            </div>

            <ul v-if="showSteps" class="mt-1.5 space-y-0.5">
                <li
                    v-for="(step, i) in item.steps"
                    :key="i"
                    class="flex items-baseline gap-2 text-muted-foreground"
                >
                    <span class="min-w-0 flex-1 truncate">{{ stepLine(step) }}</span>
                    <span v-if="step.count !== undefined && step.count !== null" class="shrink-0 tabular-nums">{{ step.count }}</span>
                </li>
            </ul>

            <ul v-if="showSources" class="mt-1.5 space-y-0.5">
                <li v-for="s in item.sources" :key="s.no">
                    <button
                        type="button"
                        class="inline-flex max-w-full items-baseline gap-1.5 text-left text-muted-foreground hover:text-foreground"
                        @click="openSource(s)"
                    >
                        <span class="shrink-0 font-medium">[{{ s.no }}]</span>
                        <span class="min-w-0 truncate">{{ s.file }}</span>
                        <span v-if="s.place" class="shrink-0 tabular-nums">{{ s.place }}</span>
                    </button>
                </li>
            </ul>
        </footer>
    </section>
</template>
