<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronRight, FoldVertical } from "@lucide/vue";
import AgentStepRow from "./AgentStepRow.vue";
import type { CompactStep } from "@/composables/useAgent";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * The transcript condensed before a round (backend `compact_node`,
 * 2026-09-26): "Verlauf verdichtet". Either the older rounds were replaced by
 * the Stand a small model keeps — then the row names the rounds, the model,
 * its time and the tokens before and after, and unfolds to the Stand itself,
 * because that text is what the model remembers of the rounds it no longer
 * sees and a reader who thinks the answer forgot something has to be able to
 * check — or their tool results were stubbed down, and the row says how many
 * and what it saved. Settled on arrival: a fact about the run, not work in
 * progress.
 */
const props = defineProps<{ step: CompactStep; first?: boolean; last?: boolean }>();

const { t, locale } = useI18n();

const open = ref(false);
const hasText = computed(() => props.step.mode === "stand" && !!props.step.text);
function toggle() {
    if (hasText.value) open.value = !open.value;
}

const tokens = (value: number) => value.toLocaleString(locale.value);

/** "Runden 1–4 → Stand" or "3 frühere Werkzeug-Ergebnisse gekürzt". */
const what = computed(() =>
    props.step.mode === "stand"
        ? t("agent.compact.stand", { k: props.step.throughRound ?? 0 })
        : t("agent.compact.stub", { count: props.step.count }, props.step.count),
);

/** "qwen3:8b · 31.000 → 9.000 Token" — who, and what it saved; no durations. */
const meta = computed(() => {
    const bits: string[] = [];
    if (props.step.model) bits.push(props.step.model);
    if (props.step.beforeTokens !== undefined && props.step.afterTokens !== undefined) {
        bits.push(t("agent.compact.tokens", {
            before: tokens(props.step.beforeTokens), after: tokens(props.step.afterTokens) }));
    }
    return bits.join(" · ");
});
</script>

<template>
    <AgentStepRow :first="first" :last="last" :expanded="open && hasText">
        <template #icon>
            <FoldVertical class="size-3.5 text-muted-foreground" />
        </template>
        <div class="text-xs" data-compact-step :data-compact-mode="step.mode">
            <!-- A button only where there is a Stand to unfold. -->
            <TooltipHint :text="hasText ? t('agent.compact.open') : undefined">
                <component
                    :is="hasText ? 'button' : 'div'"
                    :type="hasText ? 'button' : undefined"
                    class="flex w-full items-center gap-1.5 rounded px-1.5 py-1 text-left"
                    :class="hasText ? 'transition-colors hover:bg-accent/60' : ''"
                    :aria-expanded="hasText ? open : undefined"
                    @click="toggle"
                >
                    <span class="shrink-0 font-medium">{{ t("agent.compact.title") }}</span>
                    <span class="min-w-0 flex-1 truncate text-muted-foreground">{{ what }}</span>
                    <span
                        v-if="meta"
                        class="shrink-0 tabular-nums text-muted-foreground"
                        translate="no"
                    >{{ meta }}</span>
                    <ChevronRight
                        v-if="hasText"
                        class="size-3.5 shrink-0 text-muted-foreground transition-transform"
                        :class="{ 'rotate-90': open }"
                    />
                </component>
            </TooltipHint>
            <pre
                v-if="open && hasText"
                class="mt-1 whitespace-pre-wrap break-words px-1.5 font-sans text-muted-foreground"
                data-compact-text
            >{{ step.text }}</pre>
        </div>
    </AgentStepRow>
</template>
