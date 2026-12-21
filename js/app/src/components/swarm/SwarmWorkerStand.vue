<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronRight, Flag, ListChecks, SearchX } from "@lucide/vue";
import AgentStepRow from "@/components/agent/AgentStepRow.vue";
import type { StandStep } from "@/composables/useAgent";
import { TooltipHint } from "@/components/ui/tooltip";
import SwarmStandFields from "./SwarmStandFields.vue";

/**
 * A row of a worker's work that says where it stands or why it stops
 * searching (2026-11-29: the lead manages its workers; nobody is asked).
 * `stand`: it took stock and goes on from its Stand — the row unfolds to its
 * three lines (what it has, what is open, what it tries next). `stalled`:
 * several calls in a row brought nothing new, and it writes its answer now.
 * `ceiling`: it reached its step ceiling, and it writes its answer now. A
 * fact about the worker, settled on arrival, in the chat's step-row style.
 */
const props = defineProps<{ step: StandStep; first?: boolean; last?: boolean }>();

const { t } = useI18n();

const open = ref(false);
const hasText = computed(() => props.step.what === "stand" && !!props.step.text);
function toggle() {
    if (hasText.value) open.value = !open.value;
}

const icon = computed(() =>
    props.step.what === "stand" ? ListChecks : props.step.what === "stalled" ? SearchX : Flag);

/** What happened, in a few words. */
const title = computed(() => t(`agent.swarm.stand.${props.step.what}`));

/** "nach Schritt 12 · 7 Fundstellen", "4 Aufrufe ohne Neues". */
const detail = computed(() => {
    const s = props.step;
    if (s.what === "stalled") {
        const dry = Math.max(1, s.dry ?? 1);
        return t("agent.swarm.stand.dry", { count: dry }, dry);
    }
    const bits: string[] = [];
    if (s.step !== undefined) bits.push(t("agent.swarm.stand.atStep", { step: s.step }));
    if (s.what === "stand" && s.sources !== undefined) {
        bits.push(t("agent.swarm.sources", { count: s.sources }, s.sources));
    }
    return bits.join(" · ");
});
</script>

<template>
    <AgentStepRow :first="first" :last="last" :expanded="open && hasText">
        <template #icon>
            <component :is="icon" class="size-3.5 text-muted-foreground" />
        </template>
        <div class="text-xs" data-worker-stand :data-stand-what="step.what">
            <!-- A button only where there are lines to unfold. -->
            <TooltipHint :text="hasText ? t('agent.swarm.stand.unfold') : undefined">
                <component
                    :is="hasText ? 'button' : 'div'"
                    :type="hasText ? 'button' : undefined"
                    class="flex w-full items-center gap-1.5 rounded px-1.5 py-1 text-left"
                    :class="hasText ? 'transition-colors hover:bg-accent/60 focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none' : ''"
                    :aria-expanded="hasText ? open : undefined"
                    @click="toggle"
                >
                    <span class="shrink-0 font-medium" data-stand-title>{{ title }}</span>
                    <span v-if="detail" class="min-w-0 flex-1 truncate tabular-nums text-muted-foreground">{{ detail }}</span>
                    <ChevronRight
                        v-if="hasText"
                        class="size-3.5 shrink-0 text-muted-foreground transition-transform"
                        :class="{ 'rotate-90': open }"
                    />
                </component>
            </TooltipHint>
            <SwarmStandFields
                v-if="open && hasText"
                :text="step.text!"
                class="mt-1 px-1.5"
            />
        </div>
    </AgentStepRow>
</template>
