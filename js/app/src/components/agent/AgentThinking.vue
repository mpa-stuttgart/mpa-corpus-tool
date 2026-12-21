<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronRight, Lightbulb, LoaderCircle, MessageSquareText } from "@lucide/vue";
import AgentStepRow from "./AgentStepRow.vue";
import StepDuration from "./StepDuration.vue";
import { renderMarkdown } from "@/lib/markdown";
import { useStreamReveal } from "@/composables/useStreamReveal";
import type { ThinkingStep } from "@/composables/useAgent";

/**
 * A model-reasoning entry in the step tree: "Überlegung" while it streams,
 * "Überlegt" once settled, unfolding to the reasoning rendered as markdown.
 *
 * Every row is its own toggle and starts folded (2026-11-06, "A row
 * unfolds only itself"). It was one stance for the browser — a click
 * on any row of a running turn opened every reasoning row, the ones still to
 * come and those of every later research included, until somebody clicked
 * again. Opening one thing changed what the next one did. Now a row opened
 * while it streams stays open and keeps its newest lines in view, and the
 * next round's row starts folded like any other.
 *
 * What the model WROTE beside its tool call (`said`) is not reasoning: it is
 * an intermediate message to the reader, and it stands in the open under the
 * row, whether the reasoning is folded or not. A round that only wrote is a
 * row of words without a fold.
 *
 * A streaming row shows its text in a bounded box that keeps its newest
 * lines in view (unless the reader scrolled up inside it); settled, the
 * text stands whole. It comes through the same reveal as the answer
 * (lib/streamReveal): a reading pace, never half a mark. Never how long it
 * took (2026-09-26) — except in the comparison, which measures exactly that
 * (`StepDuration`).
 */
const props = defineProps<{
    step: ThinkingStep;
    first?: boolean;
    last?: boolean;
}>();

const { t } = useI18n();

const open = ref(false);
function toggle() {
    open.value = !open.value;
}

/** A row of words only: the round wrote beside its call and reasoned
 *  nothing it showed. */
const wordsOnly = computed(() => !props.step.text.trim() && !props.step.active && !!props.step.said);
const saidHtml = computed(() => (props.step.said ? renderMarkdown(props.step.said) : ""));

const label = computed(() => (props.step.active ? t("agent.thinking") : t("agent.thought")));

const { shown } = useStreamReveal(
    () => props.step.text,
    () => props.step.active,
);
const html = computed(() => renderMarkdown(shown.value));

// The live box follows its newest lines until the reader scrolls up in it.
const box = ref<HTMLElement | null>(null);
const pinned = ref(true);
function onScroll() {
    const el = box.value;
    if (!el) return;
    pinned.value = el.scrollTop + el.clientHeight >= el.scrollHeight - 12;
}
watch(html, () => {
    if (!props.step.active || !pinned.value) return;
    void nextTick(() => {
        const el = box.value;
        if (el) el.scrollTop = el.scrollHeight;
    });
});
</script>

<template>
    <AgentStepRow :first="first" :last="last" :expanded="(open && !!shown) || !!saidHtml">
        <template #icon>
            <LoaderCircle v-if="step.active" class="size-3.5 animate-spin" />
            <MessageSquareText v-else-if="wordsOnly" class="size-3.5" />
            <Lightbulb v-else class="size-3.5" />
        </template>
        <div class="text-xs" data-thinking-step :data-thinking-open="open ? 'true' : 'false'">
            <button
                v-if="!wordsOnly"
                type="button"
                class="flex w-full items-center gap-1.5 rounded px-1.5 py-1 text-left text-muted-foreground transition-colors hover:bg-accent/60 hover:text-foreground"
                :aria-expanded="open"
                @click="toggle"
            >
                <span class="flex-1 truncate">{{ label }}</span>
                <StepDuration v-if="!step.active" :seconds="step.durationS" />
                <ChevronRight
                    class="size-3.5 shrink-0 transition-transform"
                    :class="{ 'rotate-90': open }"
                />
            </button>
            <div
                v-if="open && shown"
                ref="box"
                class="agent-md mt-1 pl-1.5 text-muted-foreground"
                :class="step.active ? 'max-h-56 overflow-y-auto pr-2' : ''"
                :data-thinking-live="step.active ? 'true' : undefined"
                @scroll.passive="onScroll"
                v-html="html"
            />
            <!-- What the model said beside its tool call: an intermediate
                 message, in the open and in the reader's colour — not the
                 answer, and not folded away with the reasoning. -->
            <div
                v-if="saidHtml"
                class="agent-md px-1.5 py-1 text-foreground/85"
                data-thinking-said
                v-html="saidHtml"
            />
        </div>
    </AgentStepRow>
</template>
