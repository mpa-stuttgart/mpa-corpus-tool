<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ChevronRight, LoaderCircle, ShieldCheck } from "@lucide/vue";
import AgentStepRow from "./AgentStepRow.vue";
import type { Verdict, VerifyStep } from "@/composables/useAgent";
import { renderSentence } from "@/lib/markdown";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * An answer checked against its pages (backend `verify_node`, 2026-10-13,
 * "An answer is checked against its pages"): every sentence that cites
 * a page was put to a model that did not write the answer, with that page's
 * text. The row counts what the check said — supported, partial,
 * unsupported, unchecked — and says when sentences of the answer were
 * corrected where they stood (2026-11-06); it unfolds to what was corrected
 * (what stood, struck through, and what stands now), then every claim with
 * its verdict, the page's own words that carry it, and why a claim stayed
 * unchecked. The marks on
 * the citation pills in the answer are the same verdicts (lib/agentStream
 * `verdictMarks`). Spinning while the verdicts arrive, settled with the
 * counts.
 */
const props = defineProps<{ step: VerifyStep; first?: boolean; last?: boolean }>();

const { t } = useI18n();

const open = ref(false);
const hasClaims = computed(() => props.step.verdicts.length > 0 || !!props.step.edits?.length);
function toggle() {
    if (hasClaims.value) open.value = !open.value;
}

/** "3 gestützt · 1 teilweise · 1 nicht gestützt": only what there is. */
const counts = computed(() => {
    const s = props.step;
    const parts: string[] = [];
    const add = (key: string, n: number | undefined) => {
        if (n) parts.push(t(`agent.verify.count.${key}`, { count: n }, n));
    };
    add("supported", s.supported);
    add("partial", s.partial);
    add("unsupported", s.unsupported);
    add("unchecked", s.unchecked);
    return parts.join(" · ");
});

const what = computed(() => {
    const s = props.step;
    if (s.active && s.mending) return t("agent.verify.mending", { count: s.mending }, s.mending);
    if (s.active) return t("agent.verify.checking", { count: s.claims }, s.claims);
    if (!s.verdicts.length && !counts.value) return t("agent.verify.nothing");
    return counts.value;
});

const TONE: Record<Verdict["verdict"], string> = {
    supported: "text-house-in",
    partial: "text-accent-amber-ink",
    unsupported: "text-destructive",
    unchecked: "text-muted-foreground",
};

function where(v: Verdict): string {
    if (!v.file) return "";
    return v.place ? `${v.file}, ${v.place}` : v.file;
}
</script>

<template>
    <AgentStepRow :first="first" :last="last" :expanded="open && hasClaims">
        <template #icon>
            <LoaderCircle v-if="step.active" class="size-3.5 animate-spin text-muted-foreground" />
            <ShieldCheck
                v-else
                class="size-3.5"
                :class="step.unsupported ? 'text-destructive' : step.partial ? 'text-accent-amber-ink' : 'text-muted-foreground'"
            />
        </template>
        <div class="text-xs" data-verify-step :data-verify-repair="step.repair ? 'true' : undefined">
            <TooltipHint :text="hasClaims ? t('agent.verify.open') : undefined">
                <component
                    :is="hasClaims ? 'button' : 'div'"
                    :type="hasClaims ? 'button' : undefined"
                    class="flex w-full items-center gap-1.5 rounded px-1.5 py-1 text-left"
                    :class="hasClaims ? 'transition-colors hover:bg-accent/60' : ''"
                    :aria-expanded="hasClaims ? open : undefined"
                    @click="toggle"
                >
                    <span class="shrink-0 font-medium">{{ t("agent.verify.title") }}</span>
                    <span class="min-w-0 flex-1 truncate text-muted-foreground" data-verify-counts>{{ what }}</span>
                    <!-- Sentences were corrected where they stood: the answer
                         above is the corrected one, its verdicts below. -->
                    <span
                        v-if="step.repair"
                        class="shrink-0 rounded-[6px] bg-accent-amber/15 px-1.5 py-px text-[10px] font-medium text-accent-amber-ink"
                        data-verify-repair
                    >{{ t("agent.verify.repair") }}</span>
                    <span v-if="step.model" class="shrink-0 text-muted-foreground" translate="no">{{ step.model }}</span>
                    <ChevronRight
                        v-if="hasClaims"
                        class="size-3.5 shrink-0 text-muted-foreground transition-transform"
                        :class="{ 'rotate-90': open }"
                    />
                </component>
            </TooltipHint>
            <div v-if="open && step.edits?.length" class="mt-1 space-y-1.5 px-1.5" data-verify-edits>
                <p class="text-[11px] font-medium text-muted-foreground">{{ t("agent.verify.edits") }}</p>
                <div v-for="(e, i) in step.edits" :key="`edit-${i}`" class="space-y-0.5" data-verify-edit>
                    <!-- eslint-disable-next-line vue/no-v-html -- renderSentence escapes raw HTML -->
                    <div class="agent-md text-xs text-muted-foreground line-through" v-html="renderSentence(e.before)" />
                    <!-- eslint-disable-next-line vue/no-v-html -- renderSentence escapes raw HTML -->
                    <div v-if="e.after" class="agent-md text-xs text-foreground/90" v-html="renderSentence(e.after)" />
                    <p v-else class="text-[11px] text-muted-foreground">{{ t("agent.verify.struck") }}</p>
                </div>
            </div>
            <ol v-if="open && step.verdicts.length" class="mt-1 space-y-1.5 px-1.5" data-verify-claims>
                <li
                    v-for="(v, i) in step.verdicts"
                    :key="i"
                    class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-2"
                    data-verify-claim
                    :data-verify-verdict="v.verdict"
                >
                    <span
                        class="mt-px inline-flex h-4 shrink-0 items-center rounded bg-primary/10 px-1 text-[0.75em] font-medium text-primary"
                        translate="no"
                    >[{{ v.no }}]</span>
                    <div class="min-w-0">
                        <!-- The sentence as the answer drew it: its formulas rendered. -->
                        <!-- eslint-disable-next-line vue/no-v-html -- renderSentence escapes raw HTML -->
                        <div class="agent-md text-xs text-foreground/90" v-html="renderSentence(v.sentence)" />
                        <p class="text-[11px]" :class="TONE[v.verdict]">
                            <span class="font-medium">{{ t(`agent.verify.verdict.${v.verdict}`) }}</span>
                            <span v-if="v.reason" class="text-muted-foreground" data-verify-reason>
                                · {{ t(`agent.verify.reason.${v.reason}`) }}
                            </span>
                            <span v-if="where(v)" class="text-muted-foreground"> · {{ where(v) }}</span>
                            <span v-if="v.located" class="text-muted-foreground" data-verify-located>
                                · {{ t("agent.verify.located") }}
                            </span>
                        </p>
                        <p v-if="v.quote" class="break-words text-[11px] text-muted-foreground" data-verify-quote>
                            {{ t("agent.verify.says") }}: „{{ v.quote }}“
                        </p>
                    </div>
                </li>
            </ol>
        </div>
    </AgentStepRow>
</template>
