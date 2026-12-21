<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronRight, NotebookPen } from "@lucide/vue";
import AgentStepRow from "./AgentStepRow.vue";
import type { LedgerStep } from "@/composables/useAgent";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * The lead's progress ledger after a round (backend `agentgraph/ledger.py`,
 * 2026-10-13, "The lead agent keeps a progress ledger"): a small model
 * judged whether the round moved the research or repeats itself. The row
 * says which, how many rounds in a row stood still, and when that put a
 * note in front of the lead — plan anew or answer — or forced the answer.
 * It unfolds to what the ledger says is missing and what comes next.
 * Settled on arrival: a fact about the run, not work in progress.
 */
const props = defineProps<{ step: LedgerStep; first?: boolean; last?: boolean }>();

const { t } = useI18n();

const open = ref(false);
const hasDetail = computed(() => !!props.step.missing || !!props.step.next);
function toggle() {
    if (hasDetail.value) open.value = !open.value;
}

/** "kommt voran" / "nichts Neues · wiederholt sich" / "unentschieden". */
const what = computed(() => {
    const s = props.step;
    const parts: string[] = [];
    if (s.progress === true && s.loop !== true) parts.push(t("agent.ledger.moving"));
    else if (s.progress === false || s.loop === true) parts.push(t("agent.ledger.still"));
    else parts.push(t("agent.ledger.unsaid"));
    if (s.loop === true) parts.push(t("agent.ledger.loop"));
    if (s.dry > 0) parts.push(t("agent.ledger.dry", { count: s.dry }, s.dry));
    return parts.join(" · ");
});

const stalledTone = computed(() => props.step.forced
    ? "bg-destructive/10 text-destructive"
    : "bg-accent-amber/15 text-accent-amber-ink");
</script>

<template>
    <AgentStepRow :first="first" :last="last" :expanded="open && hasDetail">
        <template #icon>
            <NotebookPen
                class="size-3.5"
                :class="step.stalled || step.forced ? 'text-accent-amber-ink' : 'text-muted-foreground'"
            />
        </template>
        <div
            class="text-xs"
            data-ledger-step
            :data-ledger-progress="step.progress === null ? 'unsaid' : step.progress ? 'yes' : 'no'"
            :data-ledger-stalled="step.stalled ? 'true' : undefined"
        >
            <TooltipHint :text="hasDetail ? t('agent.ledger.open') : undefined">
                <component
                    :is="hasDetail ? 'button' : 'div'"
                    :type="hasDetail ? 'button' : undefined"
                    class="flex w-full items-center gap-1.5 rounded px-1.5 py-1 text-left"
                    :class="hasDetail ? 'transition-colors hover:bg-accent/60' : ''"
                    :aria-expanded="hasDetail ? open : undefined"
                    @click="toggle"
                >
                    <span class="shrink-0 font-medium">{{ t("agent.ledger.title") }}</span>
                    <span class="min-w-0 flex-1 truncate text-muted-foreground" data-ledger-what>{{ what }}</span>
                    <span
                        v-if="step.stalled || step.forced"
                        class="shrink-0 rounded-[6px] px-1.5 py-px text-[10px] font-medium"
                        :class="stalledTone"
                        data-ledger-mark
                    >{{ t(step.forced ? "agent.ledger.forced" : "agent.ledger.stalled") }}</span>
                    <span v-if="step.model" class="shrink-0 text-muted-foreground" translate="no">{{ step.model }}</span>
                    <ChevronRight
                        v-if="hasDetail"
                        class="size-3.5 shrink-0 text-muted-foreground transition-transform"
                        :class="{ 'rotate-90': open }"
                    />
                </component>
            </TooltipHint>
            <dl
                v-if="open && hasDetail"
                class="mt-1 grid grid-cols-[auto_minmax(0,1fr)] gap-x-2 gap-y-0.5 px-1.5 text-muted-foreground"
                data-ledger-detail
            >
                <template v-if="step.missing">
                    <dt>{{ t("agent.ledger.missing") }}</dt>
                    <dd class="break-words text-foreground/90">{{ step.missing }}</dd>
                </template>
                <template v-if="step.next">
                    <dt>{{ t("agent.ledger.next") }}</dt>
                    <dd class="break-words text-foreground/90">{{ step.next }}</dd>
                </template>
                <template v-if="step.newSources !== undefined">
                    <dt>{{ t("agent.ledger.newSources") }}</dt>
                    <dd class="tabular-nums text-foreground/90">{{ step.newSources }}</dd>
                </template>
            </dl>
        </div>
    </AgentStepRow>
</template>
